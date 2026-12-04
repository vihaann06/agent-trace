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

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import ValidationError

from agentrace import __version__
from agentrace.core import fork_jobs
from agentrace.core.errors import AuthenticationError, ForbiddenError, InvalidRequestError, PayloadTooLargeError
from agentrace.core.keys import authenticate
from agentrace.ingest import service
from agentrace.ingest.protocol import (
    HASH_RE,
    MAX_JOB_WAIT_S,
    WORKER_HEADER,
    BlobCheckRequest,
    BlobCheckResult,
    BlobStored,
    IngestBatch,
    IngestResult,
    JobFinish,
    WhoAmI,
)
from agentrace.models import ApiKey, ForkJob, ForkJobStatus, RunControl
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


@router.get("/blobs/{content_hash}")
def get_blob(request: Request, content_hash: str, key: ApiKey = Depends(require_key)) -> Response:
    """File contents, for a worker restoring a checkpoint. Only contents that a run of the key's own
    project recorded: knowing a hash is not enough to read someone else's file."""
    store = _store(request)
    if not HASH_RE.match(content_hash):
        raise InvalidRequestError(f"not a sha256 hex digest: {content_hash!r}")
    if not store.db.blob_visible_to_project(content_hash, key.project_id) or not store.blobs.exists(content_hash):
        raise ForbiddenError("no file with these contents in this project")
    return Response(content=store.blobs.get(content_hash), media_type="application/octet-stream")


@router.get("/jobs/next", response_model=None)
async def next_job(request: Request, wait: float = Query(25, ge=0, le=MAX_JOB_WAIT_S),
                   key: ApiKey = Depends(require_key)) -> fork_jobs.ForkAssignment | Response:
    """Long-poll for a fork job of the key's project; 204 if none arrives within ``wait`` seconds."""
    store, worker = _store(request), request.headers.get(WORKER_HEADER, "worker")
    deadline = time.monotonic() + wait
    while True:
        assignment = await run_in_threadpool(fork_jobs.claim_next, store, key, worker)
        if assignment is not None:
            return assignment
        if time.monotonic() >= deadline or await request.is_disconnected():
            return Response(status_code=204)
        await asyncio.sleep(0.5)


@router.post("/jobs/{job_id}/finish")
async def finish_job(request: Request, job_id: str, key: ApiKey = Depends(require_key)) -> ForkJob:
    body = _parse(JobFinish, await _read_body(request, 64 * 1024))
    try:
        status = ForkJobStatus(body.status)
    except ValueError:
        raise InvalidRequestError(f"unknown status {body.status!r}") from None
    return await run_in_threadpool(fork_jobs.finish, _store(request), key, job_id, status, body.error)


def create_ingest_app(
    home: str | Path | None = None, store: Store | None = None, limits: IngestLimits | None = None
) -> FastAPI:
    app = FastAPI(title="AgenTrace ingest", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store or Store.open(home)
    app.state.limits = limits or IngestLimits()
    install_error_handlers(app)
    app.include_router(router)
    return app
