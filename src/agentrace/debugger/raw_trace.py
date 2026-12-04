"""Raw traces: a run as a conventional tracing tool shows it. Evaluation only (H1 baseline).

The "raw" debugging condition sees what LangSmith- or OpenTelemetry-style tracing records:
the run's task and status, and its events in order, each with its inputs, outputs, error
and timing (and the span it is nested in). It sees none of what AgenTrace adds on top:

* artifact versions (``art_…``): no file snapshots, contents, hashes or diffs;
* dependency edges of any kind (READ_FROM, WROTE, INVOKED, TOOL_RESULT, STEERED, ...);
* checkpoints (``ckpt_…``) and fork lineage (parent run, checkpoint, revised instruction);
* which files an event read or wrote.

What the agent itself saw or produced stays: tool inputs and results (including file text
a read tool returned), model replies and reasoning, validation results. Event ids stay too,
so a diagnosis made from the raw trace is scored against the same ground truth.

The "raw_diffs" condition (``export_raw_trace(..., diffs=True)``) adds one thing: after each
event, the workspace files it changed, as unified diffs: what committing the workspace to git
after every step and running ``git diff`` would give. It holds the same file changes AgenTrace
records, without the graph (no edges, no artifact or checkpoint ids, no read tracking), so
comparing it with the graph condition isolates what AgenTrace's queries add over the data.
"""

from __future__ import annotations

import difflib
import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from agentrace.core.errors import NotFoundError
from agentrace.models import Event, EventType
from agentrace.storage.home import Store


class RawEvent(BaseModel):
    event_id: str
    sequence_number: int
    type: str
    name: str
    agent: str
    parent_span: str | None  # the event this one is nested in (span tree, not data flow)
    status: str
    started_at: datetime
    completed_at: datetime | None
    inputs: Any = None
    outputs: Any = None
    error: str | None = None
    workspace_changes: list[dict[str, str]] | None = None  # raw_diffs only: files this event changed


class FileChange(BaseModel):
    path: str
    change: str  # created | modified | deleted
    diff: str


class RawTrace(BaseModel):
    run_id: str
    task: str
    status: str
    started_at: datetime
    completed_at: datetime | None
    error: str | None
    events: list[RawEvent]


def _inputs(event: Event) -> Any:
    """An event's inputs, minus what the AgenTrace SDK itself added to its own marker events."""
    inputs = event.inputs
    if event.event_type is EventType.AGENT_START and event.agent_id == "main" and isinstance(inputs, dict):
        return {"task": inputs.get("task")}  # drops forked_from_checkpoint_id and the fork's instruction
    if event.event_type is EventType.USER_MESSAGE and isinstance(inputs, dict):
        return {"text": inputs.get("text")}  # drops AgenTrace's control id
    return inputs


def _text(store: Store, content_hash: str | None) -> list[str] | None:
    if content_hash is None:
        return None
    data = store.blobs.get(content_hash)
    try:
        return data.decode("utf-8").splitlines(keepends=True)
    except UnicodeDecodeError:
        return [f"(binary file, {len(data)} bytes)\n"]


def workspace_changes(store: Store, run_id: str) -> dict[str, list[FileChange]]:
    """Per event: the files it changed, each as a unified diff against the file just before."""
    current: dict[str, str | None] = {}  # path -> content hash, as the run went
    changes: dict[str, list[FileChange]] = {}
    for v in store.db.list_artifact_versions(run_id=run_id):  # in the order they were recorded
        before = current.get(v.path)
        current[v.path] = v.content_hash
        if v.produced_by_event_id is None or before == v.content_hash:
            continue  # the run's starting files, or an unchanged rewrite
        old, new = _text(store, before), _text(store, v.content_hash)
        kind = "created" if old is None else "deleted" if new is None else "modified"
        diff = "".join(difflib.unified_diff(old or [], new or [], f"a/{v.path}", f"b/{v.path}"))
        changes.setdefault(v.produced_by_event_id, []).append(FileChange(path=v.path, change=kind, diff=diff))
    return changes


def export_raw_trace(store: Store, run_id: str, diffs: bool = False) -> RawTrace:
    run = store.db.get_run(run_id)
    if run is None:
        raise NotFoundError(f"run not found: {run_id}")
    changes = workspace_changes(store, run_id) if diffs else {}
    events = [
        RawEvent(event_id=e.event_id, sequence_number=e.sequence_number, type=e.event_type.value, name=e.name,
                 agent=e.agent_id, parent_span=e.parent_event_id, status=e.status.value, started_at=e.started_at,
                 completed_at=e.completed_at, inputs=_inputs(e), outputs=e.outputs, error=e.error,
                 workspace_changes=[c.model_dump() for c in changes[e.event_id]] if e.event_id in changes else None)
        for e in store.db.list_events(run_id)
    ]
    return RawTrace(run_id=run.run_id, task=run.task, status=run.status.value, started_at=run.started_at,
                    completed_at=run.completed_at, error=run.error, events=events)


def render(trace: RawTrace) -> str:
    """Compact text for a model's context: a header, then one JSON object per event, in order."""
    header = {"run_id": trace.run_id, "task": trace.task, "status": trace.status, "error": trace.error,
              "started_at": trace.started_at, "completed_at": trace.completed_at, "events": len(trace.events)}
    lines = [json.dumps(header, default=str)]
    for e in trace.events:
        lines.append(json.dumps(e.model_dump(mode="json", exclude_none=True), default=str))
    return "\n".join(lines)
