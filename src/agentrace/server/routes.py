"""REST endpoints. Thin wrappers over ``TraceQueries`` and ``replay``; no logic of their own."""

from __future__ import annotations

import threading

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from agentrace.core.queries import (
    ArtifactContent,
    CheckpointSummary,
    DependencySlice,
    EventDetail,
    EventDiff,
    EventSummary,
    FileHistory,
    RunGraph,
    RunSummary,
    TraceQueries,
)
from agentrace.core.replay import ForkResult, fork_from_checkpoint, registered_adapters
from agentrace.models import ArtifactVersion, Checkpoint, Event, Run
from agentrace.server.streaming import run_updates
from agentrace.storage.home import Store

router = APIRouter()
_fork_lock = threading.Lock()  # MVP 0: one fork/demo execution at a time


def _q(request: Request) -> TraceQueries:
    return request.app.state.queries


def _store(request: Request) -> Store:
    return request.app.state.store


class ForkRequest(BaseModel):
    instruction: str | None = None
    adapter_name: str | None = None


class DemoRunResponse(BaseModel):
    run_id: str


# ---------------------------------------------------------------------- meta


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "adapters": registered_adapters()}


# ---------------------------------------------------------------------- runs


@router.get("/runs")
def list_runs(request: Request, project_id: str | None = None) -> list[Run]:
    return _q(request).list_runs(project_id)


@router.get("/runs/{run_id}")
def get_run(request: Request, run_id: str) -> Run:
    return _q(request).get_run(run_id)


@router.get("/runs/{run_id}/summary")
def get_run_summary(request: Request, run_id: str) -> RunSummary:
    return _q(request).get_run_summary(run_id)


@router.get("/runs/{run_id}/events")
def list_events(
    request: Request,
    run_id: str,
    event_type: str | None = None,
    status: str | None = None,
    offset: int = Query(0, ge=0),
    limit: int | None = Query(None, ge=1, le=5000),
) -> list[Event]:
    return _q(request).list_events(run_id, event_type, status, offset, limit)


@router.get("/runs/{run_id}/search")
def search_events(
    request: Request,
    run_id: str,
    q: str | None = None,
    event_type: str | None = None,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=500),
) -> list[EventSummary]:
    return _q(request).search_events(run_id, q, event_type, status, limit)


@router.get("/runs/{run_id}/graph")
def get_run_graph(request: Request, run_id: str) -> RunGraph:
    return _q(request).get_run_graph(run_id)


@router.get("/runs/{run_id}/checkpoints")
def list_checkpoints(request: Request, run_id: str) -> list[CheckpointSummary]:
    return _q(request).list_checkpoints(run_id)


@router.get("/runs/{run_id}/files/history")
def file_history(request: Request, run_id: str, path: str) -> FileHistory:
    return _q(request).get_file_history(path, run_id)


@router.get("/runs/{run_id}/stream")
async def stream_run(request: Request, run_id: str) -> StreamingResponse:
    """Server-Sent Events: emits `update` whenever the run's events or status change."""
    _q(request).get_run(run_id)
    return StreamingResponse(
        run_updates(request, _store(request), run_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# -------------------------------------------------------------------- events


@router.get("/events/{event_id}")
def get_event(request: Request, event_id: str) -> EventDetail:
    return _q(request).get_event(event_id)


@router.get("/events/{event_id}/diff")
def get_diff(request: Request, event_id: str) -> EventDiff:
    return _q(request).get_diff(event_id)


# --------------------------------------------------------------------- graph


@router.get("/nodes/{node_id}/dependencies")
def get_dependencies(
    request: Request,
    node_id: str,
    depth: int | None = Query(None, ge=0),
    edge_types: str | None = None,
    max_nodes: int = Query(200, ge=1, le=2000),
) -> DependencySlice:
    return _q(request).get_dependencies(node_id, depth, edge_types, max_nodes)


@router.get("/nodes/{node_id}/dependents")
def get_dependents(
    request: Request,
    node_id: str,
    depth: int | None = Query(None, ge=0),
    edge_types: str | None = None,
    max_nodes: int = Query(200, ge=1, le=2000),
) -> DependencySlice:
    return _q(request).get_dependents(node_id, depth, edge_types, max_nodes)


# ----------------------------------------------------------------- artifacts


@router.get("/artifacts/{artifact_version_id}")
def get_artifact(request: Request, artifact_version_id: str) -> ArtifactVersion:
    return _q(request).get_artifact(artifact_version_id)


@router.get("/artifacts/{artifact_version_id}/preview")
def get_artifact_preview(request: Request, artifact_version_id: str) -> ArtifactContent:
    return _q(request).get_artifact_content(artifact_version_id)


@router.get("/artifacts/{artifact_version_id}/content")
def get_artifact_content(request: Request, artifact_version_id: str) -> Response:
    """Raw bytes of the version (downloadable), served with its media type."""
    version, data = _q(request).get_artifact_bytes(artifact_version_id)
    filename = version.path.rsplit("/", 1)[-1].replace('"', "")
    return Response(
        content=data,
        media_type=version.media_type,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


# --------------------------------------------------------------- checkpoints


@router.get("/checkpoints/{checkpoint_id}")
def get_checkpoint(request: Request, checkpoint_id: str) -> Checkpoint:
    return _q(request).get_checkpoint(checkpoint_id)


@router.post("/checkpoints/{checkpoint_id}/fork")
def fork_checkpoint(request: Request, checkpoint_id: str, body: ForkRequest) -> ForkResult:
    """Restore the checkpoint into an isolated workspace and resume as a new branch."""
    with _fork_lock:
        return fork_from_checkpoint(
            _store(request), checkpoint_id, body.instruction, adapter_name=body.adapter_name
        )


# ---------------------------------------------------------------------- demo


@router.post("/demo/runs")
def start_demo_run(request: Request) -> DemoRunResponse:
    """Run the bundled deterministic faulty agent on a fresh workspace."""
    from agentrace.demo import run_demo

    with _fork_lock:
        return DemoRunResponse(run_id=run_demo(_store(request)))
