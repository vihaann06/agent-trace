"""LLM-facing debugging tools.

Provider-neutral JSON-Schema tool specs plus a dispatcher (``DebugToolbox``)
that calls the same ``TraceQueries`` / replay functions as the REST API and
dashboard. Handlers only reshape results into compact JSON; they contain no
debugging logic of their own.

The toolbox also records every call (name, arguments, response size, event
ids inspected) so evaluation code can measure diagnosis cost (H1): number of
tool calls, characters returned, and fraction of the trace inspected.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from agentrace.core.errors import AgenTraceError
from agentrace.core.queries import DependencySlice, TraceQueries
from agentrace.core.replay import fork_from_checkpoint
from agentrace.storage.home import Store

DEFAULT_MAX_CHARS = 12_000

_EDGE_TYPES_DESC = (
    "Edge filter: a preset ('default' = artifact flow + subagent boundaries, "
    "'artifact', 'with_context' = also INVOKED/TOOL_RESULT loop-convention edges, "
    "'all' = also SEQUENTIAL temporal order) or a comma-separated list of "
    "READ_FROM, WROTE, RESTORED_FROM, INVOKED, TOOL_RESULT, SPAWNED, RETURNED, SEQUENTIAL."
)


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_S = {"type": "string"}
_I = {"type": "integer", "minimum": 0}

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_run_summary",
        "description": "Overview of a run: task, status, revised instruction (for forks), event counts, "
        "failed events, validation results, final artifacts, checkpoint count and child forks. Start here.",
        "input_schema": _obj({"run_id": _S}, ["run_id"]),
    },
    {
        "name": "list_events",
        "description": "Compact chronological event list (id, sequence, type, name, status, short error). "
        "No inputs/outputs; use get_event for details.",
        "input_schema": _obj(
            {
                "run_id": _S,
                "event_type": {"type": "string", "enum": ["model_call", "tool_call", "agent_start", "agent_end", "validation"]},
                "status": {"type": "string", "enum": ["running", "succeeded", "failed"]},
                "offset": _I,
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            ["run_id"],
        ),
    },
    {
        "name": "get_event",
        "description": "Full details of one event: inputs, outputs, error, the artifact versions it read "
        "(declared) and wrote (observed via workspace diff), non-sequential edges, and checkpoints before it.",
        "input_schema": _obj({"event_id": _S}, ["event_id"]),
    },
    {
        "name": "search_events",
        "description": "Case-insensitive substring search over event names, inputs, outputs and errors.",
        "input_schema": _obj(
            {
                "run_id": _S,
                "query": _S,
                "event_type": {"type": "string", "enum": ["model_call", "tool_call", "agent_start", "agent_end", "validation"]},
                "status": {"type": "string", "enum": ["running", "succeeded", "failed"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            ["run_id", "query"],
        ),
    },
    {
        "name": "get_dependencies",
        "description": "Backward dependency slice: everything the node (event 'evt_…' or artifact version "
        "'art_…') transitively depends on, with hop depth and typed edges (producer -> consumer). "
        "Edges record observed/declared data flow, not proven causation.",
        "input_schema": _obj(
            {
                "node_id": _S,
                "depth": {"type": "integer", "minimum": 1},
                "edge_types": {"type": "string", "description": _EDGE_TYPES_DESC},
                "max_nodes": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            ["node_id"],
        ),
    },
    {
        "name": "get_dependents",
        "description": "Forward dependency slice: everything that transitively depends on the node.",
        "input_schema": _obj(
            {
                "node_id": _S,
                "depth": {"type": "integer", "minimum": 1},
                "edge_types": {"type": "string", "description": _EDGE_TYPES_DESC},
                "max_nodes": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            ["node_id"],
        ),
    },
    {
        "name": "get_file_history",
        "description": "All versions of a workspace path (ancestors first when run_id is given) with "
        "the producing event of each version.",
        "input_schema": _obj({"path": _S, "run_id": _S}, ["path"]),
    },
    {
        "name": "get_diff",
        "description": "File changes produced by an event, with unified text diffs against each file's previous version.",
        "input_schema": _obj({"event_id": _S}, ["event_id"]),
    },
    {
        "name": "get_artifact",
        "description": "Metadata of an artifact version and (optionally) its text content preview.",
        "input_schema": _obj(
            {
                "artifact_version_id": _S,
                "include_content": {"type": "boolean"},
                "max_chars": {"type": "integer", "minimum": 100, "maximum": 50_000},
            },
            ["artifact_version_id"],
        ),
    },
    {
        "name": "list_checkpoints",
        "description": "Checkpoints of a run. Each is captured immediately BEFORE a tool call and can restore "
        "the workspace files and agent state at that boundary.",
        "input_schema": _obj({"run_id": _S}, ["run_id"]),
    },
    {
        "name": "fork_checkpoint",
        "description": "Restore a checkpoint into an isolated workspace and resume the agent as a new branch "
        "with a revised instruction. The original run is never modified. Requires explicit authorization; "
        "returns an error when forking is not enabled.",
        "input_schema": _obj({"checkpoint_id": _S, "instruction": _S}, ["checkpoint_id", "instruction"]),
    },
]

TOOL_NAMES = [t["name"] for t in TOOL_SPECS]


def anthropic_tools(specs: list[dict[str, Any]] = TOOL_SPECS) -> list[dict[str, Any]]:
    """Specs in Anthropic Messages API format (already native)."""
    return [dict(t) for t in specs]


def openai_tools(specs: list[dict[str, Any]] = TOOL_SPECS) -> list[dict[str, Any]]:
    """Specs in OpenAI-style function-calling format (for provider comparisons)."""
    return [
        {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
        for t in specs
    ]


@dataclass
class ToolCallRecord:
    name: str
    arguments: dict[str, Any]
    response_chars: int
    error: str | None = None
    truncated: bool = False


@dataclass
class ToolboxMetrics:
    tool_calls: int = 0
    response_chars: int = 0
    inspected_event_ids: set[str] = field(default_factory=set)


def _compact_slice(s: DependencySlice) -> dict[str, Any]:
    return {
        "root_id": s.root_id,
        "direction": s.direction,
        "edge_types": [e.value for e in s.edge_types],
        "truncated": s.truncated,
        "nodes": [n.model_dump(mode="json", exclude_none=True) for n in s.nodes],
        "edges": [
            {
                "source": e.source_node_id,
                "target": e.target_node_id,
                "type": e.edge_type.value,
                "evidence": e.metadata.get("evidence"),
            }
            for e in s.edges
        ],
    }


class DebugToolbox:
    def __init__(
        self,
        store: Store,
        *,
        allow_fork: bool = False,
        max_chars: int = DEFAULT_MAX_CHARS,
    ):
        self.store = store
        self.queries = TraceQueries(store)
        self.allow_fork = allow_fork
        self.max_chars = max_chars
        self.log: list[ToolCallRecord] = []
        self.metrics = ToolboxMetrics()
        self._handlers: dict[str, Callable[..., Any]] = {
            "get_run_summary": self._get_run_summary,
            "list_events": self._list_events,
            "get_event": self._get_event,
            "search_events": self._search_events,
            "get_dependencies": self._get_dependencies,
            "get_dependents": self._get_dependents,
            "get_file_history": self._get_file_history,
            "get_diff": self._get_diff,
            "get_artifact": self._get_artifact,
            "list_checkpoints": self._list_checkpoints,
            "fork_checkpoint": self._fork_checkpoint,
        }

    # ------------------------------------------------------------- dispatch

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Execute a tool. Always returns a JSON-serializable dict (``{"error": ...}`` on failure)."""
        args = dict(arguments or {})
        handler = self._handlers.get(name)
        error = None
        try:
            if handler is None:
                raise AgenTraceError(f"unknown tool {name!r}; available: {TOOL_NAMES}")
            result = handler(**args)
        except TypeError as exc:  # bad / missing arguments
            error, result = f"invalid arguments: {exc}", None
        except (AgenTraceError, ValueError, KeyError) as exc:
            error, result = f"{type(exc).__name__}: {exc}", None
        payload = {"error": error} if error else {"result": result}
        text = json.dumps(payload, default=str)
        truncated = len(text) > self.max_chars
        if truncated:
            payload = {
                "truncated": True,
                "note": f"response exceeded {self.max_chars} chars; narrow the query "
                "(limit/offset, depth, max_nodes, edge_types) to see everything",
                "partial_json": text[: self.max_chars],
            }
            text = json.dumps(payload)
        self.log.append(ToolCallRecord(name, args, len(text), error, truncated))
        self.metrics.tool_calls += 1
        self.metrics.response_chars += len(text)
        return payload

    def call_json(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        return json.dumps(self.call(name, arguments), default=str)

    # ------------------------------------------------------------- handlers

    def _get_run_summary(self, run_id: str) -> Any:
        return self.queries.get_run_summary(run_id).model_dump(mode="json")

    def _list_events(self, run_id: str, event_type=None, status=None, offset: int = 0, limit: int = 100) -> Any:
        from agentrace.core.queries import EventSummary

        events = self.queries.list_events(run_id, event_type, status, offset, limit)
        return [EventSummary.of(e).model_dump(mode="json", exclude_none=True) for e in events]

    def _get_event(self, event_id: str) -> Any:
        detail = self.queries.get_event(event_id)
        self.metrics.inspected_event_ids.add(event_id)
        compact_edge = lambda e: {  # noqa: E731
            "source": e.source_node_id, "target": e.target_node_id,
            "type": e.edge_type.value, "evidence": e.metadata.get("evidence"),
        }
        artifact = lambda a: {  # noqa: E731
            "artifact_version_id": a.artifact_version_id, "path": a.path,
            "change_type": a.change_type.value, "content_hash": a.content_hash,
            "size_bytes": a.size_bytes,
        }
        return {
            "event": detail.event.model_dump(mode="json"),
            "reads": [artifact(a) for a in detail.reads],
            "writes": [artifact(a) for a in detail.writes],
            "incoming_edges": [compact_edge(e) for e in detail.incoming],
            "outgoing_edges": [compact_edge(e) for e in detail.outgoing],
            "checkpoint_ids_before_event": detail.checkpoint_ids,
        }

    def _search_events(self, run_id: str, query: str, event_type=None, status=None, limit: int = 20) -> Any:
        hits = self.queries.search_events(run_id, query, event_type, status, limit)
        return [h.model_dump(mode="json", exclude_none=True) for h in hits]

    def _get_dependencies(self, node_id: str, depth=None, edge_types=None, max_nodes: int = 100) -> Any:
        return _compact_slice(self.queries.get_dependencies(node_id, depth, edge_types, max_nodes))

    def _get_dependents(self, node_id: str, depth=None, edge_types=None, max_nodes: int = 100) -> Any:
        return _compact_slice(self.queries.get_dependents(node_id, depth, edge_types, max_nodes))

    def _get_file_history(self, path: str, run_id: str | None = None) -> Any:
        return self.queries.get_file_history(path, run_id).model_dump(mode="json")

    def _get_diff(self, event_id: str) -> Any:
        self.metrics.inspected_event_ids.add(event_id)
        return self.queries.get_diff(event_id).model_dump(mode="json")

    def _get_artifact(self, artifact_version_id: str, include_content: bool = True, max_chars: int = 4000) -> Any:
        content = self.queries.get_artifact_content(artifact_version_id, max_bytes=max_chars)
        out: dict[str, Any] = {"version": content.version.model_dump(mode="json"), "is_text": content.is_text}
        if include_content:
            out["text"] = content.text
            out["content_truncated"] = content.truncated
        return out

    def _list_checkpoints(self, run_id: str) -> Any:
        return [c.model_dump(mode="json") for c in self.queries.list_checkpoints(run_id)]

    def _fork_checkpoint(self, checkpoint_id: str, instruction: str) -> Any:
        if not self.allow_fork:
            raise AgenTraceError(
                "forking is disabled for this session; it requires explicit authorization "
                "(DebugToolbox(allow_fork=True) / --allow-fork)"
            )
        return fork_from_checkpoint(self.store, checkpoint_id, instruction).model_dump(mode="json")
