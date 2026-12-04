"""Compare a fork with the run it was forked from: where they diverge and how they ended.

Both runs share everything before the checkpoint. From there, ``compare_fork`` lists the steps
each one took, their validations, and the files that ended differently (as unified diffs between
the original's and the fork's final versions).
"""

from __future__ import annotations

import difflib
import json
from typing import Any

from pydantic import BaseModel

from agentrace.core.errors import InvalidRequestError, NotFoundError
from agentrace.core.queries import TraceQueries
from agentrace.models import Event, EventType
from agentrace.storage.home import Store

MAX_DIFF_CHARS = 20_000


class Step(BaseModel):
    event_id: str
    sequence_number: int
    type: str
    name: str
    status: str
    summary: str


class Outcome(BaseModel):
    run_id: str
    status: str
    passed: bool | None  # the last validation's result (None: no validation)
    validation_event_id: str | None
    model_calls: int  # after the checkpoint
    steps: list[Step]


class FileDelta(BaseModel):
    path: str
    change: str  # different | only_original | only_fork
    diff: str


class RunComparison(BaseModel):
    run_id: str
    parent_run_id: str
    checkpoint_id: str
    fork_sequence_number: int  # the original's events from here on were replaced by the fork's
    instruction: str | None
    original: Outcome
    fork: Outcome
    files: list[FileDelta]


def _summary(e: Event) -> str:
    def short(text: Any, n: int = 110) -> str:
        s = text if isinstance(text, str) else json.dumps(text, default=str)
        s = " ".join(s.split())
        return s if len(s) <= n else s[: n - 1] + "…"

    if e.event_type is EventType.MODEL_CALL and isinstance(e.outputs, dict):
        calls = e.outputs.get("tool_calls") or []
        if calls:
            return "→ " + ", ".join(c.get("name", "?") for c in calls if isinstance(c, dict))
        return short(e.outputs.get("content") or "")
    if e.event_type is EventType.TOOL_CALL and isinstance(e.inputs, dict):
        main = e.inputs.get("path") or e.inputs.get("target") or e.inputs.get("pattern")
        return short(f"{main}" if main else e.inputs)
    if e.event_type is EventType.VALIDATION:
        passed = e.outputs.get("passed") if isinstance(e.outputs, dict) else None
        return "passed" if passed else "failed" if passed is False else e.status.value
    if e.event_type is EventType.USER_MESSAGE and isinstance(e.inputs, dict):
        return short(e.inputs.get("text") or "")
    return ""


def _outcome(store: Store, run_id: str, from_seq: int) -> Outcome:
    run = store.db.get_run(run_id)
    events = [e for e in store.db.list_events(run_id) if e.sequence_number >= from_seq]
    validations = [e for e in events if e.event_type is EventType.VALIDATION]
    last = validations[-1] if validations else None
    passed = None
    if last is not None:
        passed = last.outputs.get("passed") if isinstance(last.outputs, dict) else last.status.value == "succeeded"
    steps = [Step(event_id=e.event_id, sequence_number=e.sequence_number, type=e.event_type.value, name=e.name,
                  status=e.status.value, summary=_summary(e))
             for e in events if e.event_type in (EventType.MODEL_CALL, EventType.TOOL_CALL, EventType.VALIDATION,
                                                 EventType.USER_MESSAGE)]
    return Outcome(run_id=run_id, status=run.status.value, passed=passed,
                   validation_event_id=last.event_id if last else None,
                   model_calls=sum(e.event_type is EventType.MODEL_CALL for e in events), steps=steps)


def _text(store: Store, content_hash: str) -> list[str]:
    data = store.blobs.get(content_hash)
    try:
        return data.decode("utf-8").splitlines(keepends=True)
    except UnicodeDecodeError:
        return [f"(binary, {len(data)} bytes)\n"]


def compare_fork(store: Store, run_id: str) -> RunComparison:
    run = store.db.get_run(run_id)
    if run is None:
        raise NotFoundError(f"run not found: {run_id}")
    if not run.parent_run_id or not run.forked_from_checkpoint_id:
        raise InvalidRequestError(f"run {run_id} is not a fork")
    checkpoint = store.db.get_checkpoint(run.forked_from_checkpoint_id)
    if checkpoint is None:
        raise NotFoundError(f"checkpoint not found: {run.forked_from_checkpoint_id}")
    q = TraceQueries(store)
    final_original = {a.path: a for a in q.get_run_summary(run.parent_run_id).final_artifacts}
    final_fork = {a.path: a for a in q.get_run_summary(run_id).final_artifacts}
    files = []
    for path in sorted(set(final_original) | set(final_fork)):
        a, b = final_original.get(path), final_fork.get(path)
        if a and b and a.content_hash == b.content_hash:
            continue
        diff = "".join(difflib.unified_diff(_text(store, a.content_hash) if a else [],
                                            _text(store, b.content_hash) if b else [],
                                            f"original/{path}", f"fork/{path}"))
        if len(diff) > MAX_DIFF_CHARS:
            diff = diff[:MAX_DIFF_CHARS] + "\n… (diff truncated)\n"
        files.append(FileDelta(path=path, change="different" if a and b else "only_original" if a else "only_fork",
                               diff=diff))
    return RunComparison(
        run_id=run_id, parent_run_id=run.parent_run_id, checkpoint_id=checkpoint.checkpoint_id,
        fork_sequence_number=checkpoint.sequence_number, instruction=run.instruction,
        original=_outcome(store, run.parent_run_id, checkpoint.sequence_number),
        fork=_outcome(store, run_id, 0), files=files)
