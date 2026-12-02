"""HTTP client for the ingest API (standard library only, so agent owners need no extra dependency).

Failures are sorted into what the caller should do about them:

* ``RetryableError``: network trouble, timeouts, 408/429 and 5xx. Try again later.
* ``KeyRejectedError``: 401. The key is wrong or revoked; retrying will not help.
* ``RejectedError``: any other 4xx. The server refused this request's content.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import TypeVar

from pydantic import BaseModel, TypeAdapter

from agentrace.core.fork_jobs import ForkAssignment
from agentrace.ingest.protocol import (
    WORKER_HEADER,
    JobFinish,
    BlobCheckRequest,
    BlobCheckResult,
    BlobStored,
    IngestBatch,
    IngestResult,
    WhoAmI,
)
from agentrace.models import ForkJob, RunControl

M = TypeVar("M", bound=BaseModel)
_CONTROLS = TypeAdapter(list[RunControl])


class TransportError(Exception):
    pass


class RetryableError(TransportError):
    pass


class RejectedError(TransportError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class KeyRejectedError(RejectedError):
    pass


def _error_detail(body: bytes) -> tuple[str, str]:
    try:
        error = json.loads(body)["error"]
        return str(error["code"]), str(error["message"])
    except (ValueError, KeyError, TypeError):
        return "error", body[:300].decode("utf-8", "replace")


class IngestClient:
    def __init__(self, base_url: str, api_key: str, timeout: float = 10.0):
        if not base_url.startswith(("http://", "https://")):
            raise ValueError(f"AgenTrace API URL must start with http:// or https://, got {base_url!r}")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._api_key = api_key

    def _request(self, method: str, path: str, body: bytes | None = None,
                 content_type: str = "application/json", timeout: float | None = None,
                 extra_headers: dict[str, str] | None = None) -> bytes:
        """The response body (empty for 204 No Content)."""
        from agentrace import __version__

        headers = {"Authorization": f"Bearer {self._api_key}", "User-Agent": f"agentrace-sdk/{__version__}",
                   **(extra_headers or {})}
        if body is not None:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(self.base_url + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            code, message = _error_detail(exc.read())
            if exc.code == 401:
                raise KeyRejectedError(401, code, message) from None
            if exc.code in (408, 429) or exc.code >= 500:
                raise RetryableError(f"{exc.code} {code}: {message}") from None
            raise RejectedError(exc.code, code, message) from None
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            raise RetryableError(f"cannot reach {self.base_url}: {getattr(exc, 'reason', exc)}") from None

    def _json(self, model: type[M], method: str, path: str, payload: BaseModel | None = None) -> M:
        body = payload.model_dump_json().encode() if payload is not None else None
        return model.model_validate_json(self._request(method, path, body))

    def whoami(self) -> WhoAmI:
        return self._json(WhoAmI, "GET", "/v1/whoami")

    def missing_blobs(self, hashes: list[str]) -> list[str]:
        return self._json(BlobCheckResult, "POST", "/v1/blobs/check", BlobCheckRequest(hashes=hashes)).missing

    def put_blob(self, content_hash: str, data: bytes) -> BlobStored:
        raw = self._request("PUT", f"/v1/blobs/{content_hash}", data, "application/octet-stream")
        return BlobStored.model_validate_json(raw)

    def ingest(self, batch: IngestBatch) -> IngestResult:
        return self._json(IngestResult, "POST", "/v1/ingest", batch)

    def pending_controls(self, run_id: str) -> list[RunControl]:
        return _CONTROLS.validate_json(self._request("GET", f"/v1/runs/{run_id}/controls"))

    # ---------------------------------------------------- agentrace worker

    def get_blob(self, content_hash: str) -> bytes:
        return self._request("GET", f"/v1/blobs/{content_hash}")

    def next_job(self, wait: float, worker: str) -> ForkAssignment | None:
        """Long-poll for a fork job; None if none arrived within ``wait`` seconds."""
        raw = self._request("GET", f"/v1/jobs/next?wait={wait:g}", timeout=wait + self.timeout,
                            extra_headers={WORKER_HEADER: worker})
        return ForkAssignment.model_validate_json(raw) if raw.strip() else None

    def finish_job(self, job_id: str, status: str, error: str | None = None) -> ForkJob:
        return self._json(ForkJob, "POST", f"/v1/jobs/{job_id}/finish", JobFinish(status=status, error=error))
