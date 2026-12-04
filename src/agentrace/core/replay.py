"""Forking a new execution branch from a checkpoint.

Workflow (``fork_from_checkpoint``):

1. Load the checkpoint and its run.
2. Materialize the checkpoint's workspace manifest into a new isolated
   directory (``$AGENTRACE_HOME/workspaces/<new_run_id>``).
3. Build a fresh agent through the registered adapter factory, bound to a
   tracer on the new workspace, and restore the serialized agent state.
4. Start a new run (``parent_run_id`` / ``forked_from_checkpoint_id`` set),
   whose baseline artifact versions are linked to the originals with
   ``RESTORED_FROM`` edges.
5. ``adapter.resume(instruction)``: the adapter must re-plan the pending step
   so the revised instruction can change the next action.

The original run, its workspace and its artifacts are never modified.
Only adapter-managed state and supported workspace files are restored;
external side effects (APIs, databases, processes) are not.
"""

from __future__ import annotations

import importlib
import os
import sys

from typing import Literal

from pydantic import BaseModel

from agentrace.core.checkpoints import restore_checkpoint_workspace
from agentrace.core.errors import InvalidRequestError, NotFoundError
from agentrace.models import RunStatus, new_id
from agentrace.sdk.adapters import AdapterFactory
from agentrace.sdk.tracer import AgenTrace
from agentrace.storage.home import Store

_ADAPTERS: dict[str, AdapterFactory] = {}


def load_adapter_modules(spec: str | None = None) -> list[str]:
    """Import the modules named in AGENTRACE_ADAPTER_MODULES (comma-separated) so that the agent
    adapters they register with ``register_adapter`` can resume forks in this server. Modules are
    resolved from the current working directory too (as with ``python -m``)."""
    spec = os.environ.get("AGENTRACE_ADAPTER_MODULES", "") if spec is None else spec
    names = [m.strip() for m in spec.split(",") if m.strip()]
    if names and os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())
    for name in names:
        importlib.import_module(name)
    return names


def register_adapter(name: str, factory: AdapterFactory) -> None:
    _ADAPTERS[name] = factory


def registered_adapters() -> list[str]:
    return sorted(_ADAPTERS)


def get_adapter_factory(name: str) -> AdapterFactory:
    try:
        return _ADAPTERS[name]
    except KeyError:
        raise InvalidRequestError(
            f"no agent adapter registered under {name!r}; registered: {registered_adapters()}"
        ) from None


class ForkResult(BaseModel):
    run_id: str
    parent_run_id: str
    checkpoint_id: str
    workspace_path: str
    instruction: str | None
    status: RunStatus
    error: str | None = None
    # "worker": a remote run; the fork was queued as job_id for the agent's own worker, and
    # run_id will exist once the worker starts it.
    mode: Literal["local", "worker"] = "local"
    job_id: str | None = None


def check_forkable(store: Store, checkpoint_id: str, adapter_name: str | None = None):
    """Validate a fork request up front. Returns (checkpoint, parent run, adapter name, factory)."""
    checkpoint = store.db.get_checkpoint(checkpoint_id)
    if checkpoint is None:
        raise NotFoundError(f"checkpoint not found: {checkpoint_id}")
    parent = store.db.get_run(checkpoint.run_id)
    if parent is None:  # pragma: no cover - FK guarantees this
        raise NotFoundError(f"run not found: {checkpoint.run_id}")
    if store.db.get_run_source(parent.run_id) is not None:
        # The agent's code and tools live on the machine that sent the run; this server
        # must never execute a remote run's adapter (or trust its saved state) itself.
        raise InvalidRequestError(
            f"run {parent.run_id} was sent by a remote agent; it is forked by the agent's worker "
            "(agentrace.core.fork_jobs), not here"
        )
    name = adapter_name or parent.adapter_name
    if not name:
        raise InvalidRequestError(
            f"run {parent.run_id} was recorded without an adapter_name; it cannot be resumed"
        )
    return checkpoint, parent, name, get_adapter_factory(name)


def fork_from_checkpoint(
    store: Store,
    checkpoint_id: str,
    instruction: str | None = None,
    *,
    adapter_name: str | None = None,
    run_id: str | None = None,
) -> ForkResult:
    """Fork and run the new branch to completion. ``run_id`` may be chosen by the caller
    (to start the fork in a background thread and show it while it runs)."""
    checkpoint, parent, name, factory = check_forkable(store, checkpoint_id, adapter_name)
    run_id = run_id or new_id("run")
    workspace = restore_checkpoint_workspace(store, checkpoint, store.workspaces_dir / run_id)
    trace = AgenTrace(project=parent.project_id, workspace=workspace, store=store)
    adapter = factory(trace)
    adapter.restore_state(checkpoint.agent_state)

    error = None
    try:
        with trace.run(
            task=parent.task,
            adapter=adapter,
            adapter_name=name,
            run_id=run_id,
            parent_run_id=parent.run_id,
            forked_from_checkpoint_id=checkpoint.checkpoint_id,
            instruction=instruction,
            restored_manifest=checkpoint.workspace_manifest,
        ):
            adapter.resume(instruction)
    except Exception as exc:  # the failure is recorded on the run; report it to the caller
        error = f"{type(exc).__name__}: {exc}"

    run = store.db.get_run(run_id)
    assert run is not None
    return ForkResult(
        run_id=run_id,
        parent_run_id=parent.run_id,
        checkpoint_id=checkpoint.checkpoint_id,
        workspace_path=str(workspace),
        instruction=instruction,
        status=run.status,
        error=error,
    )
