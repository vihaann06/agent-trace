"""Span tools: the strongest existing way to give an LLM a trace, reproduced as an evaluation baseline.

Observability platforms record an agent run as OpenTelemetry spans (OpenInference conventions:
``openinference.span.kind``, ``input.value`` / ``output.value`` as JSON strings, ``tool.name``,
status). Their trace-debugging assistants hand those spans to a model through query tools rather than
pasting the whole trace. This module reproduces Arize's published Alyx toolset (the most detailed
public description of such an assistant, "AI Agent Debugging: Four Lessons from Shipping Alyx to
Production"), over the same runs AgenTrace recorded:

* ``get_trace_preview``: the whole trace with every string value cut to 100 characters (keys,
  nesting and list lengths kept), like Alyx's ``LargeJson`` preview, sliced if still too large;
* ``grep_json``: a regex search across the serialized spans with surrounding lines, like
  ``grep -B2 -A2`` over JSON; output capped at 10,000 characters;
* ``jq``: a jq program run over the trace JSON; output capped at 10,000 characters;
* ``get_span``: one span in full, paged (Phoenix's span access).

The ``span_diffs`` condition adds the workspace file changes to the spans, as an OpenTelemetry
span event (``workspace.file_changed`` with the path, the kind of change and a unified diff) on
the span of the event that changed them: what instrumenting the agent to diff its workspace after
every step (a git commit per step) would record. The data is exactly what the ``raw_diffs``
condition puts in the prompt (``raw_trace.workspace_changes``); only the access differs. No
dependency edges, artifact versions, read tracking or checkpoints: those are AgenTrace's.

Span ids are the trace's event ids, so diagnoses are scored against the same ground truth.
"""

from __future__ import annotations

import json
import re
from typing import Any

from agentrace.debugger.raw_trace import export_raw_trace, workspace_changes
from agentrace.debugger.tools import ToolboxMetrics
from agentrace.storage.home import Store

OUTPUT_LIMIT = 10_000  # Alyx: hard cap on jq / grep_json output, enforced in code
PREVIEW_STRING_CHARS = 100  # Alyx LargeJson preview: every string value cut to 100 characters
PREVIEW_LIMIT = 80_000  # ~20k tokens (Alyx's partial_data_token_limit), then plain slicing
SPAN_PAGE = 12_000  # get_span page size (the AgenTrace tools' response cap)
LINE_WINDOW = 150  # grep_json: characters shown on each side of a match within a long line

KIND = {"model_call": "LLM", "tool_call": "TOOL", "agent_start": "AGENT", "agent_end": "AGENT",
        "validation": "EVALUATOR", "user_message": "CHAIN"}

_S = {"type": "string"}


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


SPAN_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_trace_preview",
        "description": "Preview of the whole trace: trace metadata and every span with all attributes and span "
        "events, but each string value cut to 100 characters (keys, nesting and list lengths are kept). Start "
        "here, then use grep_json, jq or get_span for full values.",
        "input_schema": _obj({}, []),
    },
    {
        "name": "grep_json",
        "description": "Regex search (Python syntax, case-insensitive) across the serialized trace, like grep -B/-A "
        "over pretty-printed JSON. Returns matching lines (long lines: 150 characters around the match) with their "
        "span ids and context lines. Use get_span or jq for full values. Output capped at 10,000 characters: narrow the pattern if it is exceeded.",
        "input_schema": _obj({"pattern": _S, "context_lines": {"type": "integer", "minimum": 0, "maximum": 10}},
                             ["pattern"]),
    },
    {
        "name": "jq",
        "description": "Run a jq program over the trace JSON ({trace_id, task, status, error, spans: [...]}; each "
        "span: span_id, parent_id, name, span_kind, status_code, status_message, start_time, end_time, "
        "attributes, events). input.value and output.value are JSON strings (use fromjson). Output capped at "
        "10,000 characters: make the query more specific if it is exceeded.",
        "input_schema": _obj({"program": _S}, ["program"]),
    },
    {
        "name": "get_span",
        "description": "One span in full (all attributes and span events), as JSON, paged by characters.",
        "input_schema": _obj({"span_id": _S, "offset": {"type": "integer", "minimum": 0}}, ["span_id"]),
    },
]
SPAN_TOOL_NAMES = [t["name"] for t in SPAN_TOOL_SPECS]


class OutputTooLarge(Exception):
    """Alyx's RecoverableException: the model is asked for a more specific query."""


def export_spans(store: Store, run_id: str, diffs: bool = True) -> dict[str, Any]:
    """The run as an OpenInference-style trace: {trace_id, task, status, error, spans}."""
    trace = export_raw_trace(store, run_id)
    changes = workspace_changes(store, run_id) if diffs else {}
    spans = []
    for e in trace.events:
        attrs: dict[str, Any] = {"openinference.span.kind": KIND.get(e.type, "CHAIN"), "agent.name": e.agent}
        if e.inputs is not None:
            attrs["input.value"] = json.dumps(e.inputs, default=str)
            attrs["input.mime_type"] = "application/json"
        if e.outputs is not None:
            attrs["output.value"] = json.dumps(e.outputs, default=str)
            attrs["output.mime_type"] = "application/json"
        if e.type == "tool_call":
            attrs["tool.name"] = e.name
        events = [{"name": "workspace.file_changed", "timestamp": str(e.completed_at or e.started_at),
                   "attributes": {"file.path": c.path, "change": c.change, "diff": c.diff}}
                  for c in changes.get(e.event_id, [])]
        spans.append({
            "span_id": e.event_id, "parent_id": e.parent_span, "name": e.name, "span_kind": attrs["openinference.span.kind"],
            "status_code": "ERROR" if e.status == "failed" else "OK" if e.status == "succeeded" else "UNSET",
            "status_message": e.error, "start_time": str(e.started_at), "end_time": str(e.completed_at),
            "attributes": attrs, "events": events,
        })
    return {"trace_id": trace.run_id, "task": trace.task, "status": trace.status, "error": trace.error,
            "span_count": len(spans), "spans": spans}


def _cut(value: Any, n: int = PREVIEW_STRING_CHARS) -> Any:
    if isinstance(value, str):
        return value if len(value) <= n else value[:n] + f"…(+{len(value) - n} chars)"
    if isinstance(value, list):
        return [_cut(v, n) for v in value]
    if isinstance(value, dict):
        return {k: _cut(v, n) for k, v in value.items()}
    return value


class SpanToolbox:
    """The span tools over one run's trace. Same metrics interface as ``DebugToolbox``."""

    def __init__(self, store: Store, run_id: str, diffs: bool = True):
        self.store = store
        self.run_id = run_id
        self.trace = export_spans(store, run_id, diffs=diffs)
        self.by_id = {s["span_id"]: s for s in self.trace["spans"]}
        self.metrics = ToolboxMetrics()
        self._lines: list[tuple[str | None, str]] | None = None

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})
        handler = {"get_trace_preview": self._preview, "grep_json": self._grep, "jq": self._jq,
                   "get_span": self._get_span}.get(name)
        try:
            if handler is None:
                raise ValueError(f"unknown tool {name!r}; available: {SPAN_TOOL_NAMES}")
            payload: dict[str, Any] = {"result": handler(**args)}
        except OutputTooLarge as exc:
            payload = {"error": str(exc)}
        except TypeError as exc:
            payload = {"error": f"invalid arguments: {exc}"}
        except (ValueError, KeyError, re.error) as exc:
            payload = {"error": f"{type(exc).__name__}: {exc}"}
        self.metrics.tool_calls += 1
        self.metrics.response_chars += len(json.dumps(payload, default=str))
        return payload

    # ------------------------------------------------------------------ tools

    def _preview(self) -> Any:
        preview = _cut(self.trace)
        text = json.dumps(preview, default=str)
        if len(text) <= PREVIEW_LIMIT:
            return preview
        return {"truncated": True, "note": f"preview exceeded {PREVIEW_LIMIT} chars; showing the first part. Use "
                "grep_json, jq or get_span for the rest.", "partial_json": text[:PREVIEW_LIMIT]}

    def _grep(self, pattern: str, context_lines: int = 2) -> Any:
        rx = re.compile(pattern, re.IGNORECASE)
        if self._lines is None:
            self._lines = []
            header = {k: v for k, v in self.trace.items() if k != "spans"}
            self._lines += [(None, line) for line in json.dumps(header, indent=1, default=str).splitlines()]
            for s in self.trace["spans"]:
                self._lines += [(s["span_id"], line) for line in json.dumps(s, indent=1, default=str).splitlines()]
        hits, shown, out_chars = 0, set(), 0
        blocks = []
        def clip(j: int) -> str:  # long JSON string values: a window around the match, else the line's start
            line = self._lines[j][1]
            m = rx.search(line) if j == i else None
            if len(line) <= LINE_WINDOW * 2:
                return line
            if m is None:
                return line[:LINE_WINDOW] + "…"
            lo = max(0, m.start() - LINE_WINDOW)
            return ("…" if lo else "") + line[lo: m.end() + LINE_WINDOW] + "…"

        for i, (span_id, line) in enumerate(self._lines):
            if not rx.search(line):
                continue
            hits += 1
            lo, hi = max(0, i - context_lines), min(len(self._lines), i + context_lines + 1)
            block = [f"{j}:{clip(j)}" for j in range(lo, hi) if j not in shown]
            shown.update(range(lo, hi))
            if not block:
                continue
            text = f"--- span {span_id or '(trace)'}\n" + "\n".join(block)
            out_chars += len(text)
            if out_chars > OUTPUT_LIMIT:
                raise OutputTooLarge(f"output exceeds {OUTPUT_LIMIT} characters ({hits}+ matching lines); use a "
                                     "more specific pattern or fewer context lines")
            if span_id:
                self.metrics.inspected_event_ids.add(span_id)
            blocks.append(text)
        return {"matching_lines": hits, "output": "\n".join(blocks)}

    def _jq(self, program: str) -> Any:
        import jq  # optional: pip install -e '.[eval]'

        try:
            results = jq.compile(program).input_value(self.trace).all()
        except ValueError as exc:
            raise ValueError(f"jq error: {exc}") from exc
        text = json.dumps(results[0] if len(results) == 1 else results, default=str)
        if len(text) > OUTPUT_LIMIT:
            raise OutputTooLarge(f"output is {len(text)} characters, over the {OUTPUT_LIMIT} limit; make the query "
                                 "more specific (select fewer spans or fields, or slice strings)")
        for span_id in set(re.findall(r"evt_[0-9a-f]{16}", text)) & self.by_id.keys():
            self.metrics.inspected_event_ids.add(span_id)
        return results[0] if len(results) == 1 else results

    def _get_span(self, span_id: str, offset: int = 0) -> Any:
        span = self.by_id.get(span_id)
        if span is None:
            raise KeyError(f"no span {span_id!r} in this trace")
        self.metrics.inspected_event_ids.add(span_id)
        text = json.dumps(span, indent=1, default=str)
        page = text[offset: offset + SPAN_PAGE]
        out: dict[str, Any] = {"span_json": page, "total_chars": len(text)}
        if offset + SPAN_PAGE < len(text):
            out["next_offset"] = offset + SPAN_PAGE
        return out
