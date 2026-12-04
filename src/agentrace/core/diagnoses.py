"""Diagnoses requested from the dashboard.

``start`` runs the LLM debugger on a finished run in a background thread: Claude reads the run
through AgenTrace's tools (the graph condition), read-only (no forking). The result is kept as JSON
in ``$AGENTRACE_HOME/diagnoses/<run_id>.json`` so it survives restarts; ``get`` returns it, or the
running job. The dashboard shows the root cause in the graph and offers the recommended checkpoint
with a ready-made instruction, so the user (not the debugger) decides whether to fork.

Claude is reached with ANTHROPIC_API_KEY, or through OpenRouter with OPENROUTER_API_KEY; either
may live in the server's environment or in a ``.env`` file in its working directory.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel

from agentrace.core.errors import InvalidRequestError, NotFoundError
from agentrace.models import RunStatus, utcnow
from agentrace.storage.home import Store

ClientFactory = Callable[[], Any]


class DiagnosisJob(BaseModel):
    run_id: str
    status: Literal["running", "done", "failed"]
    model: str
    started_at: datetime
    finished_at: datetime | None = None
    root_cause_event_id: str | None = None
    explanation: str | None = None
    evidence_event_ids: list[str] = []
    confidence: str | None = None
    recommended_checkpoint_id: str | None = None
    suggested_instruction: str | None = None
    cost_usd: float | None = None
    tool_calls: int | None = None
    error: str | None = None


_running: dict[str, DiagnosisJob] = {}
_lock = threading.Lock()


def fork_instruction(explanation: str) -> str:
    """What to tell the agent when forking from the diagnosed checkpoint."""
    return ("A review of an earlier attempt at this work found this problem:\n\n" + explanation.strip()
            + "\n\nTake it into account as you continue.")


def _path(store: Store, run_id: str) -> Path:
    return store.home / "diagnoses" / f"{run_id}.json"


def get(store: Store, run_id: str) -> DiagnosisJob | None:
    with _lock:
        if run_id in _running:
            return _running[run_id]
    path = _path(store, run_id)
    return DiagnosisJob.model_validate_json(path.read_text()) if path.is_file() else None


def _load_dotenv(path: Path) -> None:
    if path.is_file():
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            key = key.strip().removeprefix("export ").strip()
            if sep and key and not key.startswith("#") and value.strip() and not os.environ.get(key):
                os.environ[key] = value.strip().strip("'\"")


def default_client() -> Any:
    _load_dotenv(Path.cwd() / ".env")
    if os.environ.get("ANTHROPIC_API_KEY"):
        return None  # LLMDebugger creates its own Anthropic client
    if os.environ.get("OPENROUTER_API_KEY"):
        from agentrace.debugger.openrouter import OpenRouterAnthropic

        return OpenRouterAnthropic()
    raise InvalidRequestError(
        "diagnosis needs Claude: set ANTHROPIC_API_KEY or OPENROUTER_API_KEY for the server (or in its .env)"
    )


def _checkpoint_before(store: Store, run_id: str, event_id: str | None) -> str | None:
    event = store.db.get_event(event_id) if event_id else None
    if event is None or event.run_id != run_id:
        return None
    after = [c for c in store.db.list_checkpoints(run_id) if c.sequence_number >= event.sequence_number]
    return min(after, key=lambda c: c.sequence_number).checkpoint_id if after else None


def start(store: Store, run_id: str, client_factory: ClientFactory = default_client,
          model: str | None = None) -> DiagnosisJob:
    from agentrace.debugger.agent import DEFAULT_MODEL, LLMDebugger
    from agentrace.debugger.tools import DebugToolbox

    run = store.db.get_run(run_id)
    if run is None:
        raise NotFoundError(f"run not found: {run_id}")
    if run.status is RunStatus.RUNNING:
        raise InvalidRequestError("the run is still running; diagnose it when it has finished")
    with _lock:
        if run_id in _running:
            return _running[run_id]
    client = client_factory()  # raises before anything starts if Claude is not configured
    model = model or os.environ.get("AGENTRACE_DEBUG_MODEL") or DEFAULT_MODEL
    job = DiagnosisJob(run_id=run_id, status="running", model=model, started_at=utcnow())
    with _lock:
        _running[run_id] = job

    def body() -> None:
        try:
            result = LLMDebugger(DebugToolbox(store, allow_fork=False), model=model, client=client).diagnose(run_id)
            d = result.diagnosis
            if d is None:
                done = job.model_copy(update={"status": "failed", "error": result.error or "no diagnosis"})
            else:
                ckpt = d.recommended_checkpoint_id
                if not ckpt or (store.db.get_checkpoint(ckpt) or None) is None:
                    ckpt = _checkpoint_before(store, run_id, d.root_cause_event_id)
                done = job.model_copy(update={
                    "status": "done", "root_cause_event_id": d.root_cause_event_id, "explanation": d.explanation,
                    "evidence_event_ids": d.evidence_event_ids, "confidence": d.confidence,
                    "recommended_checkpoint_id": ckpt, "suggested_instruction": fork_instruction(d.explanation),
                    "tool_calls": result.metrics.tool_calls})
            done.cost_usd = round(getattr(client, "total_cost_usd", 0.0), 4) if client is not None else None
        except Exception as exc:  # reported on the job, not raised in a thread
            done = job.model_copy(update={"status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        done.finished_at = utcnow()
        path = _path(store, run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(done.model_dump_json(indent=2))
        with _lock:
            _running.pop(run_id, None)

    threading.Thread(target=body, name=f"agentrace-diagnose-{run_id}", daemon=True).start()
    return job


def wait(run_id: str, timeout: float = 30.0) -> None:
    """Tests: block until a running diagnosis finishes."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with _lock:
            if run_id not in _running:
                return
        time.sleep(0.02)
    raise TimeoutError(run_id)


def dumps(job: DiagnosisJob | None) -> str:
    return json.dumps(job.model_dump(mode="json") if job else None)
