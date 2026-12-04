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
"""

from __future__ import annotations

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


def export_raw_trace(store: Store, run_id: str) -> RawTrace:
    run = store.db.get_run(run_id)
    if run is None:
        raise NotFoundError(f"run not found: {run_id}")
    events = [
        RawEvent(event_id=e.event_id, sequence_number=e.sequence_number, type=e.event_type.value, name=e.name,
                 agent=e.agent_id, parent_span=e.parent_event_id, status=e.status.value, started_at=e.started_at,
                 completed_at=e.completed_at, inputs=_inputs(e), outputs=e.outputs, error=e.error)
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
