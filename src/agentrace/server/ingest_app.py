"""The ingest API: the only part of AgenTrace that remote agents can reach.

This is a separate FastAPI app from the dashboard API (``server.app``) and is
served on its own address (``agentrace serve --ingest-host ...``). It has only
the ``/v1`` routes in ``agentrace.ingest.protocol``, every one of which except
``/v1/health`` needs an API key. The dashboard API, which can read every run,
steer, stop, fork and launch agents, stays on the loopback address and is never
reachable through this app.

Request bodies are size-limited while they are read, before any parsing.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from agentrace import __version__
from agentrace.core.errors import AuthenticationError, InvalidRequestError, PayloadTooLargeError
from agentrace.core.keys import authenticate
from agentrace.ingest import service
from agentrace.ingest.protocol import (
    BlobCheckRequest,
    BlobCheckResult,
    BlobStored,
    IngestBatch,
    IngestResult,
    WhoAmI,
)
from agentrace.models import ApiKey, RunControl
from agentrace.server.errors import install_error_handlers
from agentrace.storage.home import Store

logger = logging.getLogger("agentrace.ingest")
MiB = 1 << 20


def _env_bytes(name: str, default: int) -> int:
    value = os.environ.get(name)
    return int(value) if value else default


@dataclass(frozen=True)
class IngestLimits:
    max_batch_bytes: int = field(default_factory=lambda: _env_bytes("AGENTRACE_MAX_BATCH_BYTES", 16 * MiB))
    max_blob_bytes: int = field(default_factory=lambda: _env_bytes("AGENTRACE_MAX_BLOB_BYTES", 64 * MiB))


async def _read_body(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise PayloadTooLargeError(f"request body is {declared} bytes; the limit is {limit}")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise PayloadTooLargeError(f"request body exceeds the limit of {limit} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def _parse(model, body: bytes):
    try:
        return model.model_validate_json(body)
    except ValidationError as exc:
        raise InvalidRequestError(f"invalid {model.__name__}: {exc.errors(include_url=False)}") from None


def _store(request: Request) -> Store:
    return request.app.state.store


def require_key(request: Request) -> ApiKey:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthenticationError("missing API key; send the header 'Authorization: Bearer <key>'")
    return authenticate(_store(request), token.strip())


router = APIRouter(prefix="/v1")


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.get("/whoami")
def whoami(key: ApiKey = Depends(require_key)) -> WhoAmI:
    return WhoAmI(key_id=key.key_id, project_id=key.project_id, name=key.name, server_version=__version__)


@router.post("/ingest")
async def ingest(request: Request, key: ApiKey = Depends(require_key)) -> IngestResult:
    batch = _parse(IngestBatch, await _read_body(request, request.app.state.limits.max_batch_bytes))
    result = await run_in_threadpool(service.apply_batch, _store(request), key, batch)
    logger.debug("batch %s from %s: %d records", batch.batch_id, key.key_id, result.accepted)
    return result


@router.post("/blobs/check")
async def check_blobs(request: Request, key: ApiKey = Depends(require_key)) -> BlobCheckResult:
    body = _parse(BlobCheckRequest, await _read_body(request, 1 * MiB))
    return BlobCheckResult(missing=await run_in_threadpool(service.missing_blobs, _store(request), body.hashes))


@router.put("/blobs/{content_hash}")
async def put_blob(request: Request, content_hash: str, key: ApiKey = Depends(require_key)) -> BlobStored:
    data = await _read_body(request, request.app.state.limits.max_blob_bytes)
    return await run_in_threadpool(service.store_blob, _store(request), content_hash, data)


@router.get("/runs/{run_id}/controls")
def run_controls(request: Request, run_id: str, key: ApiKey = Depends(require_key)) -> list[RunControl]:
    return service.pending_controls(_store(request), key, run_id)


def create_ingest_app(
    home: str | Path | None = None, store: Store | None = None, limits: IngestLimits | None = None
) -> FastAPI:
    app = FastAPI(title="AgenTrace ingest", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store or Store.open(home)
    app.state.limits = limits or IngestLimits()
    install_error_handlers(app)
    app.include_router(router)
    return app
