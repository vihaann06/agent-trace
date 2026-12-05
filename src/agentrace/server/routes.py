"""REST endpoints. Thin wrappers over ``TraceQueries`` and ``replay``; no logic of their own.

With accounts on, each route first checks (``server.access``) that what it is asked about
belongs to the signed-in user, and runs it starts are that user's (``acting_as``)."""

from __future__ import annotations

import threading

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from agentrace.core import controls, diagnoses, fork_jobs, retention
from agentrace.core.compare import RunComparison, compare_fork
from agentrace.core.launchers import LauncherInfo, get_launcher, list_launchers
from agentrace.core.queries import (
    ArtifactContent,
    CheckpointSummary,
    DependencySlice,
    EventDetail,
    EventDiff,
    EventSummary,
    FileHistory,
    RunGraph,
    RunListItem,
    RunSummary,
    TraceQueries,
)
from agentrace.core.replay import ForkResult, check_forkable, fork_from_checkpoint, registered_adapters
from agentrace.models import ArtifactVersion, Checkpoint, Event, Run, RunControl, RunStatus, new_id
from agentrace.server.access import Access
from agentrace.server.runner import start_in_background
from agentrace.server.streaming import run_updates
from agentrace.storage.home import Store
from agentrace.storage.ownership import acting_as

router = APIRouter()
_fork_lock = threading.Lock()  # MVP 0: one fork/demo execution at a time


def _q(request: Request) -> TraceQueries:
    return request.app.state.queries


def _store(request: Request) -> Store:
    return request.app.state.store


def _access(request: Request) -> Access:
    return Access.of(request)


class ForkRequest(BaseModel):
    instruction: str | None = None
    adapter_name: str | None = None
    background: bool = False  # return at once with status "running"; watch the run live


class MessageRequest(BaseModel):
    text: str


class DemoRunResponse(BaseModel):
    run_id: str


# ---------------------------------------------------------------------- meta


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "adapters": registered_adapters()}


# ---------------------------------------------------------------------- runs


@router.get("/runs")
def list_runs(request: Request, project_id: str | None = None) -> list[Run]:
    return _q(request).list_runs(project_id, owner_id=_access(request).owner)


@router.get("/runs/overview")
def list_run_items(request: Request, project_id: str | None = None) -> list[RunListItem]:
    """Runs with event counts, validation outcome and queued controls (for the runs panel),
    optionally only one project's (an agent's workspace)."""
    return _q(request).list_run_items(project_id, owner_id=_access(request).owner)


@router.get("/runs/{run_id}")
def get_run(request: Request, run_id: str) -> Run:
    _access(request).run(run_id)
    return _q(request).get_run(run_id)


@router.get("/runs/{run_id}/summary")
def get_run_summary(request: Request, run_id: str) -> RunSummary:
    _access(request).run(run_id)
    return _q(request).get_run_summary(run_id)


@router.delete("/runs/{run_id}")
def delete_run(request: Request, run_id: str, cascade: bool = False) -> retention.Deleted:
    """Delete a run (and, with cascade=true, its forks). Snapshots are reclaimed by `agentrace gc`."""
    _access(request).run(run_id)
    return retention.delete_run(_store(request), run_id, cascade=cascade)


@router.get("/runs/{run_id}/compare")
def get_comparison(request: Request, run_id: str) -> RunComparison:
    """A fork against the run it was forked from: steps after the checkpoint, outcomes, files."""
    _access(request).run(run_id)
    return compare_fork(_store(request), run_id)


@router.get("/runs/{run_id}/diagnosis")
def get_diagnosis(request: Request, run_id: str) -> diagnoses.DiagnosisJob | None:
    _access(request).run(run_id)
    _q(request).get_run(run_id)  # 404 for an unknown run
    return diagnoses.get(_store(request), run_id)


@router.post("/runs/{run_id}/diagnosis")
def start_diagnosis(request: Request, run_id: str) -> diagnoses.DiagnosisJob:
    """Claude diagnoses the run through AgenTrace's tools, read-only, in the background."""
    _access(request).run(run_id)
    factory = getattr(request.app.state, "diagnosis_client_factory", None) or diagnoses.default_client
    return diagnoses.start(_store(request), run_id, client_factory=factory)


@router.get("/runs/{run_id}/events")
def list_events(
    request: Request,
    run_id: str,
    event_type: str | None = None,
    status: str | None = None,
    offset: int = Query(0, ge=0),
    limit: int | None = Query(None, ge=1, le=5000),
) -> list[Event]:
    _access(request).run(run_id)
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
    _access(request).run(run_id)
    return _q(request).search_events(run_id, q, event_type, status, limit)


@router.get("/runs/{run_id}/graph")
def get_run_graph(request: Request, run_id: str) -> RunGraph:
    _access(request).run(run_id)
    return _q(request).get_run_graph(run_id)


@router.get("/runs/{run_id}/checkpoints")
def list_checkpoints(request: Request, run_id: str) -> list[CheckpointSummary]:
    _access(request).run(run_id)
    return _q(request).list_checkpoints(run_id)


@router.get("/runs/{run_id}/files/history")
def file_history(request: Request, run_id: str, path: str) -> FileHistory:
    _access(request).run(run_id)
    return _q(request).get_file_history(path, run_id)


@router.get("/runs/{run_id}/stream")
async def stream_run(request: Request, run_id: str) -> StreamingResponse:
    """Server-Sent Events: emits `update` whenever the run's events or status change."""
    _access(request).run(run_id)
    _q(request).get_run(run_id)
    return StreamingResponse(
        run_updates(request, _store(request), run_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ------------------------------------------------------------ live control


@router.get("/runs/{run_id}/controls")
def list_controls(request: Request, run_id: str) -> list[RunControl]:
    _access(request).run(run_id)
    return controls.list_controls(_store(request), run_id)


@router.post("/runs/{run_id}/messages")
def send_message(request: Request, run_id: str, body: MessageRequest) -> RunControl:
    """Queue a steering message; the agent receives it before its next model call."""
    _access(request).run(run_id)
    return controls.send_message(_store(request), run_id, body.text)


@router.post("/runs/{run_id}/stop")
def stop_run(request: Request, run_id: str) -> RunControl:
    """Ask a running agent to stop at its next step (the current call finishes first)."""
    _access(request).run(run_id)
    return controls.request_stop(_store(request), run_id)


@router.get("/launchers")
def launchers() -> list[LauncherInfo]:
    return list_launchers()


@router.post("/launchers/{name}/runs")
def launch(request: Request, name: str) -> DemoRunResponse:
    """Start a registered agent in the background; returns once its run exists."""
    launcher = get_launcher(name)
    store = _store(request)
    run_id = new_id("run")
    with acting_as(_access(request).owner):
        start_in_background(store, run_id, lambda: launcher.start(store, run_id))
    return DemoRunResponse(run_id=run_id)


# -------------------------------------------------------------------- events


@router.get("/events/{event_id}")
def get_event(request: Request, event_id: str) -> EventDetail:
    _access(request).event(event_id)
    return _q(request).get_event(event_id)


@router.get("/events/{event_id}/diff")
def get_diff(request: Request, event_id: str) -> EventDiff:
    _access(request).event(event_id)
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
    _access(request).node(node_id)
    return _q(request).get_dependencies(node_id, depth, edge_types, max_nodes)


@router.get("/nodes/{node_id}/dependents")
def get_dependents(
    request: Request,
    node_id: str,
    depth: int | None = Query(None, ge=0),
    edge_types: str | None = None,
    max_nodes: int = Query(200, ge=1, le=2000),
) -> DependencySlice:
    _access(request).node(node_id)
    return _q(request).get_dependents(node_id, depth, edge_types, max_nodes)


# ----------------------------------------------------------------- artifacts


@router.get("/artifacts/{artifact_version_id}")
def get_artifact(request: Request, artifact_version_id: str) -> ArtifactVersion:
    _access(request).artifact(artifact_version_id)
    return _q(request).get_artifact(artifact_version_id)


@router.get("/artifacts/{artifact_version_id}/preview")
def get_artifact_preview(request: Request, artifact_version_id: str) -> ArtifactContent:
    _access(request).artifact(artifact_version_id)
    return _q(request).get_artifact_content(artifact_version_id)


@router.get("/artifacts/{artifact_version_id}/content")
def get_artifact_content(request: Request, artifact_version_id: str) -> Response:
    """Raw bytes of the version (downloadable), served with its media type."""
    _access(request).artifact(artifact_version_id)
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
    _access(request).checkpoint(checkpoint_id)
    return _q(request).get_checkpoint(checkpoint_id)


@router.post("/checkpoints/{checkpoint_id}/fork")
def fork_checkpoint(request: Request, checkpoint_id: str, body: ForkRequest) -> ForkResult:
    """Restore the checkpoint into an isolated workspace and resume as a new branch.

    With ``background: true`` the branch runs in a thread and the response (status
    ``running``) comes back as soon as the new run exists, so it can be watched live."""
    access = _access(request)
    access.checkpoint(checkpoint_id)
    with acting_as(access.owner):
        return _fork(_store(request), checkpoint_id, body)


def _fork(store: Store, checkpoint_id: str, body: ForkRequest) -> ForkResult:
    checkpoint = store.db.get_checkpoint(checkpoint_id)
    if checkpoint is not None and fork_jobs.remote_project(store, checkpoint.run_id) is not None:
        job = fork_jobs.enqueue(store, checkpoint_id, body.instruction, body.adapter_name)
        return ForkResult(run_id=job.run_id, parent_run_id=job.parent_run_id, checkpoint_id=checkpoint_id,
                          workspace_path="", instruction=job.instruction, status=RunStatus.RUNNING,
                          mode="worker", job_id=job.job_id)
    if body.background:
        checkpoint, parent, name, _ = check_forkable(store, checkpoint_id, body.adapter_name)
        run_id = new_id("run")
        start_in_background(store, run_id, lambda: fork_from_checkpoint(
            store, checkpoint_id, body.instruction, adapter_name=name, run_id=run_id))
        return ForkResult(run_id=run_id, parent_run_id=parent.run_id, checkpoint_id=checkpoint_id,
                          workspace_path=str(store.workspaces_dir / run_id), instruction=body.instruction,
                          status=RunStatus.RUNNING)
    with _fork_lock:
        return fork_from_checkpoint(store, checkpoint_id, body.instruction, adapter_name=body.adapter_name)


# ---------------------------------------------------------------------- demo


@router.post("/demo/runs")
def start_demo_run(request: Request) -> DemoRunResponse:
    """Run the bundled deterministic faulty agent on a fresh workspace."""
    from agentrace.demo import run_demo

    with _fork_lock, acting_as(_access(request).owner):
        return DemoRunResponse(run_id=run_demo(_store(request)))
