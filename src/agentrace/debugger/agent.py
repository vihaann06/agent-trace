"""Debugging agents that diagnose failed runs through ``DebugToolbox``.

Two implementations share one output contract (``Diagnosis``):

* ``ScriptedDebugger`` — deterministic, no LLM. Starts at the failing
  validation, takes its backward artifact slice, and picks the upstream event
  with the largest same-format line/row loss between what it read and what it
  wrote. This is a *demo heuristic baseline*, not general diagnosis.
* ``LLMDebugger`` — a model drives the same tools through native function
  calling (Anthropic Messages API, manual tool loop) and must finish by calling
  ``submit_diagnosis``. Requires the optional ``anthropic`` package and
  credentials.

Diagnoses are hypotheses about likely root causes, supported by cited trace
evidence; they are not verified causal conclusions. Counterfactual validation
(fork + re-run) is how a hypothesis gets tested.
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from agentrace.debugger.tools import TOOL_SPECS, DebugToolbox
from agentrace.storage.home import Store

DEFAULT_MODEL = "claude-opus-5-5"


class Diagnosis(BaseModel):
    root_cause_event_id: str
    explanation: str
    evidence_event_ids: list[str] = Field(default_factory=list)
    affected_artifact_ids: list[str] = Field(default_factory=list)
    recommended_checkpoint_id: str | None = None
    confidence: Literal["low", "medium", "high"]


class DiagnosisMetrics(BaseModel):
    tool_calls: int
    response_chars: int
    events_inspected: int
    total_events: int
    fraction_inspected: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    turns: int | None = None
    tool_counts: dict[str, int] | None = None  # trace-tool calls by tool name (submit_diagnosis excluded)


class DiagnosisResult(BaseModel):
    mode: Literal["scripted", "llm"]
    run_id: str
    # graph: AgenTrace's tools (dependency graph, files, diffs); raw: only the run's raw trace in the
    # prompt, as conventional tracing would show it (evaluation baseline, debugger/raw_trace.py);
    # span_diffs: the spans + file-diff span events through Alyx/Phoenix-style query tools (span_tools.py)
    condition: Literal["graph", "raw", "raw_diffs", "span_diffs"] = "graph"
    diagnosis: Diagnosis | None
    metrics: DiagnosisMetrics
    error: str | None = None


def _metrics(toolbox: DebugToolbox, run_id: str, **extra: Any) -> DiagnosisMetrics:
    total = len(toolbox.store.db.list_events(run_id))
    inspected = len(toolbox.metrics.inspected_event_ids)
    return DiagnosisMetrics(
        tool_calls=toolbox.metrics.tool_calls,
        response_chars=toolbox.metrics.response_chars,
        events_inspected=inspected,
        total_events=total,
        fraction_inspected=round(inspected / total, 3) if total else 0.0,
        **extra,
    )


# ---------------------------------------------------------------------------
# Deterministic baseline
# ---------------------------------------------------------------------------


class ScriptedDebugger:
    """Deterministic demo heuristic over the same tool interface an LLM would use."""

    def __init__(self, toolbox: DebugToolbox):
        self.tb = toolbox

    def _result(self, name: str, args: dict[str, Any]) -> Any:
        payload = self.tb.call(name, args)
        if "error" in payload:
            raise RuntimeError(payload["error"])
        if payload.get("truncated"):
            raise RuntimeError(f"{name} response truncated")
        return payload["result"]

    def _lines(self, artifact_version_id: str) -> int | None:
        art = self._result("get_artifact", {"artifact_version_id": artifact_version_id, "max_chars": 50_000})
        if not art["is_text"] or art.get("text") is None:
            return None
        return len(art["text"].splitlines())

    def diagnose(self, run_id: str) -> DiagnosisResult:
        try:
            diagnosis = self._diagnose(run_id)
            return DiagnosisResult(mode="scripted", run_id=run_id, diagnosis=diagnosis, metrics=_metrics(self.tb, run_id))
        except RuntimeError as exc:
            return DiagnosisResult(mode="scripted", run_id=run_id, diagnosis=None, metrics=_metrics(self.tb, run_id), error=str(exc))

    def _diagnose(self, run_id: str) -> Diagnosis:
        summary = self._result("get_run_summary", {"run_id": run_id})
        failed = [v for v in summary["validations"] if v["status"] == "failed"]
        if not failed:
            raise RuntimeError("no failed validation in this run")
        validation_id = failed[0]["event_id"]

        upstream = self._result("get_dependencies", {"node_id": validation_id})
        upstream_events = [
            n for n in upstream["nodes"]
            if n["node_type"] == "event" and n["node_id"] != validation_id and n["run_id"] == run_id
        ]

        best: tuple[float, dict[str, Any], dict[str, Any]] | None = None
        for node in sorted(upstream_events, key=lambda n: n.get("sequence_number", 0)):
            detail = self._result("get_event", {"event_id": node["node_id"]})
            for r in detail["reads"]:
                for w in detail["writes"]:
                    if r["path"].rsplit(".", 1)[-1] != w["path"].rsplit(".", 1)[-1]:
                        continue  # only compare same-format read -> write pairs
                    before, after = self._lines(r["artifact_version_id"]), self._lines(w["artifact_version_id"])
                    if not before or after is None:
                        continue
                    loss = (before - after) / before
                    if loss > 0 and (best is None or loss > best[0]):
                        best = (loss, detail, {"read": r, "write": w, "before": before, "after": after})

        if best is None:
            first = min(upstream_events, key=lambda n: n.get("sequence_number", 0), default=None)
            if first is None:
                raise RuntimeError("validation has no upstream events")
            return Diagnosis(
                root_cause_event_id=first["node_id"],
                explanation="No same-format data loss found upstream; defaulting to the earliest upstream event.",
                evidence_event_ids=[validation_id],
                confidence="low",
            )

        loss, detail, pair = best
        root_id = detail["event"]["event_id"]
        downstream = self._result("get_dependents", {"node_id": root_id})
        upstream_ids = {n["node_id"] for n in upstream["nodes"]}
        path_nodes = [n for n in downstream["nodes"] if n["node_id"] in upstream_ids]
        checkpoints = detail["checkpoint_ids_before_event"]
        return Diagnosis(
            root_cause_event_id=root_id,
            explanation=(
                f"[scripted heuristic] Event #{detail['event']['sequence_number']} {detail['event']['name']} "
                f"read {pair['read']['path']} ({pair['before']} lines) and wrote {pair['write']['path']} "
                f"({pair['after']} lines): {loss:.0%} of lines lost, the largest same-format loss on the "
                f"failing validation's upstream artifact slice. Inputs: {json.dumps(detail['event']['inputs'])}. "
                "This is a hypothesis; confirm by forking from the checkpoint before it."
            ),
            evidence_event_ids=sorted(
                {n["node_id"] for n in path_nodes if n["node_type"] == "event"} | {validation_id}
            ),
            affected_artifact_ids=[n["node_id"] for n in path_nodes if n["node_type"] == "artifact"],
            recommended_checkpoint_id=checkpoints[0] if checkpoints else None,
            confidence="medium",
        )


# ---------------------------------------------------------------------------
# LLM debugger (Anthropic Messages API, manual tool loop)
# ---------------------------------------------------------------------------

SUBMIT_TOOL: dict[str, Any] = {
    "name": "submit_diagnosis",
    "description": "Submit your final root-cause hypothesis. Call exactly once, when done investigating.",
    "input_schema": {
        "type": "object",
        "properties": {
            "root_cause_event_id": {"type": "string", "description": "evt_… id of the most likely root-cause event"},
            "explanation": {"type": "string", "description": "How the fault propagated to the observed failure"},
            "evidence_event_ids": {"type": "array", "items": {"type": "string"}},
            "affected_artifact_ids": {"type": "array", "items": {"type": "string"}},
            "recommended_checkpoint_id": {"type": ["string", "null"], "description": "ckpt_… to fork from, if any"},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        },
        "required": ["root_cause_event_id", "explanation", "evidence_event_ids", "affected_artifact_ids",
                     "recommended_checkpoint_id", "confidence"],
        "additionalProperties": False,
    },
}

SYSTEM_PROMPT = """You are a debugging agent investigating a failed AI-agent execution recorded by AgenTrace.

The trace is a typed dependency graph. Events (evt_…) are model calls, tool calls, agent start/end markers and validations. Artifact versions (art_…) are immutable snapshots of workspace files. Edges point producer -> consumer:
- WROTE: event -> artifact version it produced (observed by diffing the workspace).
- READ_FROM: artifact version -> event that declared reading it.
- INVOKED / TOOL_RESULT: agent-loop convention linking model calls and tool calls.
- SEQUENTIAL: temporal order only, never a data dependency.
An edge shows that data could have flowed, not that it caused the outcome. Use inputs, outputs and diffs to judge causation.

Your job:
1. Understand the task and the observed failure (start with get_run_summary).
2. Inspect the failing event and walk its upstream dependencies.
3. Identify the earliest event whose behaviour introduced the fault (the root cause), not merely where it surfaced.
4. Cite specific event and artifact ids as evidence.
5. Recommend the checkpoint immediately before the root-cause event, so it can be re-run with a corrected instruction.
The root cause must be one of the run's model calls or tool calls: not the task statement, an agent start/end marker, or the validation itself.
Inspect only what you need. When done, call submit_diagnosis exactly once."""

# --- the raw condition (evaluation baseline): the same task, with only a conventional trace ---

RAW_SYSTEM_PROMPT = """You are a debugging agent investigating a failed AI-agent execution.

You are given the run's trace: its task, its status, and its events in order. Each event is a model call, a tool call, a user message, an agent start/end marker, or a validation (a check of the result), with its inputs, outputs and error.

1. Find the failing validation or failed event: the observed failure.
2. Work out how the fault arose, from the events' inputs and outputs.
3. Identify the earliest event whose behaviour introduced the fault (the root cause), not merely where it surfaced.
4. Cite specific event ids as evidence.
The root cause must be one of the run's model calls or tool calls: not the task statement, an agent start/end marker, or the validation itself.
When done, call submit_diagnosis exactly once."""

# raw_diffs: the raw trace plus each event's file diffs (like a git commit after every step)
RAW_DIFFS_SYSTEM_PROMPT = RAW_SYSTEM_PROMPT.replace(
    "with its inputs, outputs and error.",
    "with its inputs, outputs and error. An event that changed files in the workspace also lists them under "
    "workspace_changes, each with a unified diff (observed by diffing the workspace after every event, like a git "
    "commit after each step).",
)
assert RAW_DIFFS_SYSTEM_PROMPT != RAW_SYSTEM_PROMPT

# span_diffs: the same data as raw_diffs, as OpenTelemetry spans behind trace-query tools (span_tools.py)
SPAN_SYSTEM_PROMPT = """You are a debugging agent investigating a failed AI-agent execution.

The run was traced with OpenTelemetry (OpenInference conventions) and you can query its trace with tools. Each span is a model call (LLM), a tool call (TOOL), a user message, an agent start/end marker (AGENT), or a validation (EVALUATOR, a check of the result), with its inputs and outputs (input.value / output.value) and status. A span whose step changed files in the workspace carries a workspace.file_changed span event for each file, with a unified diff (observed by diffing the workspace after every step, like a git commit after each step). Span ids (evt_...) identify the run's events.

1. Find the failing validation or failed span: the observed failure (start with get_trace_preview).
2. Work out how the fault arose, from the spans' inputs, outputs and file changes.
3. Identify the earliest span whose behaviour introduced the fault (the root cause), not merely where it surfaced.
4. Cite specific span ids as evidence.
The root cause must be one of the run's model calls or tool calls: not the task statement, an agent start/end marker, or the validation itself.
Inspect only what you need. When done, call submit_diagnosis exactly once."""

# no artifact or checkpoint fields: the raw trace has neither
RAW_SUBMIT_TOOL: dict[str, Any] = {
    "name": "submit_diagnosis",
    "description": SUBMIT_TOOL["description"],
    "input_schema": {
        "type": "object",
        "properties": {k: v for k, v in SUBMIT_TOOL["input_schema"]["properties"].items()
                       if k in ("root_cause_event_id", "explanation", "evidence_event_ids", "confidence")},
        "required": ["root_cause_event_id", "explanation", "evidence_event_ids", "confidence"],
        "additionalProperties": False,
    },
}


class LLMDebugger:
    def __init__(self, toolbox: DebugToolbox, model: str | None = None, client: Any = None, max_turns: int = 30,
                 condition: Literal["graph", "raw", "raw_diffs", "span_diffs"] = "graph"):
        """``condition="raw"``: the evaluation baseline. The model gets the run's raw trace in its
        prompt and no trace tools, only submit_diagnosis; the toolbox is used only to read the store.
        ``condition="raw_diffs"``: the same, with each event's workspace file diffs in the trace.
        ``condition="span_diffs"``: the raw_diffs data as OpenTelemetry spans, through span query tools."""
        if condition not in ("graph", "raw", "raw_diffs", "span_diffs"):
            raise ValueError(f"condition must be 'graph', 'raw', 'raw_diffs' or 'span_diffs', not {condition!r}")
        self.tb = toolbox
        self.model = model or os.environ.get("AGENTRACE_DEBUG_MODEL") or DEFAULT_MODEL
        self.client = client
        self.max_turns = max_turns
        self.condition = condition
        self.span_tb = None  # span_diffs: the SpanToolbox over the run being diagnosed

    def _client(self) -> Any:
        if self.client is None:
            if not os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("OPENROUTER_API_KEY"):
                from agentrace.debugger.openrouter import OpenRouterAnthropic  # Claude through OpenRouter

                self.client = OpenRouterAnthropic()
                return self.client
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover - depends on optional extra
                raise RuntimeError("LLM mode needs the optional dependency: pip install -e '.[llm]'") from exc
            self.client = anthropic.Anthropic()
        return self.client

    def _setup(self, run_id: str, failure_hint: str | None):
        """(system prompt, tools, first user message, metrics function) for this condition."""
        hint = f" Observed failure: {failure_hint}" if failure_hint else ""
        if self.condition in ("raw", "raw_diffs"):
            from agentrace.debugger.raw_trace import export_raw_trace, render

            trace = export_raw_trace(self.tb.store, run_id, diffs=self.condition == "raw_diffs")
            text = render(trace)
            total = len(trace.events)

            def metrics(**extra: Any) -> DiagnosisMetrics:  # the whole trace was shown, no tool calls
                return DiagnosisMetrics(tool_calls=0, response_chars=len(text), events_inspected=total,
                                        total_events=total, fraction_inspected=1.0 if total else 0.0, **extra)

            prompt = f"Diagnose run {run_id}.{hint}\n\n<trace>\n{text}\n</trace>"
            system = RAW_DIFFS_SYSTEM_PROMPT if self.condition == "raw_diffs" else RAW_SYSTEM_PROMPT
            return system, [RAW_SUBMIT_TOOL], prompt, metrics
        if self.condition == "span_diffs":
            from agentrace.debugger.span_tools import SPAN_TOOL_SPECS, SpanToolbox

            self.span_tb = tb = SpanToolbox(self.tb.store, run_id, diffs=True)
            total = len(self.tb.store.db.list_events(run_id))

            def span_metrics(**extra: Any) -> DiagnosisMetrics:
                n = len(tb.metrics.inspected_event_ids)
                return DiagnosisMetrics(tool_calls=tb.metrics.tool_calls, response_chars=tb.metrics.response_chars,
                                        events_inspected=n, total_events=total,
                                        fraction_inspected=round(n / total, 3) if total else 0.0, **extra)

            return (SPAN_SYSTEM_PROMPT, [*SPAN_TOOL_SPECS, RAW_SUBMIT_TOOL],
                    f"Diagnose the run traced as {run_id}.{hint}", span_metrics)
        tools = [dict(t) for t in TOOL_SPECS if self.tb.allow_fork or t["name"] != "fork_checkpoint"] + [SUBMIT_TOOL]
        return SYSTEM_PROMPT, tools, f"Diagnose run {run_id}.{hint}", lambda **extra: _metrics(self.tb, run_id, **extra)

    def diagnose(self, run_id: str, failure_hint: str | None = None) -> DiagnosisResult:
        client = self._client()
        system, tools, prompt, base_metrics = self._setup(run_id, failure_hint)
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        input_tokens = output_tokens = 0
        nudged = False
        tool_counts: dict[str, int] = {}
        result = lambda **kw: DiagnosisResult(mode="llm", run_id=run_id, condition=self.condition, **kw)  # noqa: E731

        for turn in range(1, self.max_turns + 1):
            response = client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                tools=tools,
                messages=messages,
                output_config={"effort": "high"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            usage = getattr(response, "usage", None)
            input_tokens += getattr(usage, "input_tokens", 0) or 0
            output_tokens += getattr(usage, "output_tokens", 0) or 0
            metrics = lambda: base_metrics(input_tokens=input_tokens, output_tokens=output_tokens,  # noqa: E731
                                           turns=turn, tool_counts=dict(tool_counts))

            if response.stop_reason == "refusal":
                return result(diagnosis=None, metrics=metrics(), error="model refused the request")
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "pause_turn":
                continue

            tool_uses = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
            if not tool_uses:
                if response.stop_reason == "max_tokens" or nudged:
                    return result(diagnosis=None, metrics=metrics(),
                                  error=f"ended without submit_diagnosis (stop_reason={response.stop_reason})")
                nudged = True
                messages.append({"role": "user", "content": "Please call submit_diagnosis with your conclusion."})
                continue

            results, diagnosis = [], None
            for block in tool_uses:
                if block.name == "submit_diagnosis":
                    try:
                        diagnosis = Diagnosis.model_validate(block.input)
                        content, is_error = "Diagnosis recorded.", False
                    except ValidationError as exc:
                        content, is_error = f"Invalid diagnosis: {exc}", True
                elif self.condition in ("raw", "raw_diffs"):  # only submit_diagnosis exists in the raw conditions
                    content, is_error = f"Unknown tool {block.name!r}; call submit_diagnosis.", True
                else:
                    tool_counts[block.name] = tool_counts.get(block.name, 0) + 1
                    tb = self.span_tb if self.condition == "span_diffs" else self.tb
                    payload = tb.call(block.name, block.input)
                    content, is_error = json.dumps(payload, default=str), "error" in payload
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": is_error})
            if diagnosis is not None:
                return result(diagnosis=diagnosis, metrics=metrics())
            messages.append({"role": "user", "content": results})

        return result(diagnosis=None,
                      metrics=base_metrics(input_tokens=input_tokens, output_tokens=output_tokens, turns=self.max_turns,
                                           tool_counts=dict(tool_counts)),
                      error=f"no diagnosis within {self.max_turns} turns")


# ---------------------------------------------------------------------------
# CLI entry (agentrace diagnose)
# ---------------------------------------------------------------------------


def main(args: argparse.Namespace) -> int:
    import agentrace.demo  # noqa: F401  (registers the demo adapter for authorized forks)

    store = Store.open(args.home)
    toolbox = DebugToolbox(store, allow_fork=args.allow_fork)
    if args.mode == "llm":
        result = LLMDebugger(toolbox, model=args.model, condition=args.condition).diagnose(args.run_id)
    else:
        result = ScriptedDebugger(toolbox).diagnose(args.run_id)
    print(result.model_dump_json(indent=2))
    return 0 if result.diagnosis else 1
