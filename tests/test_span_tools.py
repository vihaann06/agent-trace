"""The span_diffs evaluation baseline: OpenTelemetry-style spans behind Alyx/Phoenix-style query tools."""

import json
import re

import pytest

from agentrace.core.queries import TraceQueries
from agentrace.debugger.agent import RAW_SUBMIT_TOOL, SPAN_SYSTEM_PROMPT, LLMDebugger
from agentrace.debugger.raw_trace import workspace_changes
from agentrace.debugger.span_tools import OUTPUT_LIMIT, SPAN_TOOL_SPECS, SpanToolbox, export_spans
from agentrace.debugger.tools import DebugToolbox
from agentrace.demo import run_demo
from tests.test_debugger import FakeClient, _block

GRAPH_IDS = re.compile(r"\b(art|ckpt|edge|ctl)_[0-9a-f]{16}\b")
jq = pytest.importorskip("jq")


@pytest.fixture
def failed(store):
    return run_demo(store)


def test_spans_hold_the_raw_diffs_data_and_no_graph_information(store, failed):
    trace = export_spans(store, failed)
    events = store.db.list_events(failed)
    assert [s["span_id"] for s in trace["spans"]] == [e.event_id for e in events]  # scored on the same ids
    text = json.dumps(trace, default=str)
    assert not GRAPH_IDS.search(text)
    for word in ("READ_FROM", "WROTE", "content_hash", "artifact_version", "checkpoint"):
        assert word not in text
    diffs = {s["span_id"]: [ev["attributes"] for ev in s["events"]] for s in trace["spans"] if s["events"]}
    expected = workspace_changes(store, failed)
    assert diffs.keys() == expected.keys()
    for event_id, changes in expected.items():  # exactly the raw_diffs file changes, as span events
        assert [(a["file.path"], a["change"], a["diff"]) for a in diffs[event_id]] == \
            [(c.path, c.change, c.diff) for c in changes]
    assert all(not s["events"] for s in export_spans(store, failed, diffs=False)["spans"])
    validation = next(s for s in trace["spans"] if s["span_kind"] == "EVALUATOR")
    assert json.loads(validation["attributes"]["output.value"])["passed"] is False


def test_tools(store, failed):
    tb = SpanToolbox(store, failed)
    preview = tb.call("get_trace_preview")["result"]
    assert len(preview["spans"]) == len(tb.trace["spans"])
    assert all(len(v) <= 100 + 20 for s in preview["spans"] for v in s["attributes"].values() if isinstance(v, str))

    dedupe = next(s for s in tb.trace["spans"] if s["name"] == "deduplicate")
    hits = tb.call("grep_json", {"pattern": "customer_id", "context_lines": 0})["result"]
    assert hits["matching_lines"] > 0 and dedupe["span_id"] in hits["output"]

    out = tb.call("jq", {"program": '[.spans[] | select(.name == "deduplicate") | .span_id]'})["result"]
    assert out == [dedupe["span_id"]]
    assert "error" in tb.call("jq", {"program": ".spans[] | ("})  # a jq syntax error is reported, not raised

    full = tb.call("get_span", {"span_id": dedupe["span_id"]})["result"]
    assert json.loads(full["span_json"]) == json.loads(json.dumps(dedupe, default=str))
    assert "error" in tb.call("get_span", {"span_id": "evt_nope"})
    assert tb.metrics.tool_calls == 6 and dedupe["span_id"] in tb.metrics.inspected_event_ids


def test_output_cap_asks_for_a_narrower_query(store, failed):
    tb = SpanToolbox(store, failed)
    tb.trace["spans"][0]["attributes"]["output.value"] = "x" * (OUTPUT_LIMIT + 1)
    tb._lines = None
    assert "over the 10000 limit" in tb.call("jq", {"program": ".spans[0]"})["error"]
    assert "exceeds" in tb.call("grep_json", {"pattern": "."})["error"]  # every line matches
    hit = tb.call("grep_json", {"pattern": "x{50}", "context_lines": 0})["result"]
    assert hit["matching_lines"] == 1 and len(hit["output"]) < 1000  # a long line shows a window around the match


def test_span_diffs_condition(store, failed):
    dedupe = next(e.event_id for e in store.db.list_events(failed) if e.name == "deduplicate")
    seen = {}

    def turn1(req):
        seen.update(req)
        return [_block(type="tool_use", id="t1", name="get_trace_preview", input={}),
                _block(type="tool_use", id="t2", name="get_dependencies", input={"node_id": dedupe})], "tool_use"

    def turn2(req):
        ok, graph_tool = req["messages"][-1]["content"]
        assert ok["is_error"] is False and graph_tool["is_error"] is True  # no AgenTrace tools here
        return [_block(type="tool_use", id="t3", name="submit_diagnosis", input={
            "root_cause_event_id": dedupe, "explanation": "x", "evidence_event_ids": [dedupe],
            "confidence": "high"})], "tool_use"

    toolbox = DebugToolbox(store)
    result = LLMDebugger(toolbox, client=FakeClient([turn1, turn2]), condition="span_diffs").diagnose(failed)
    assert seen["system"] == SPAN_SYSTEM_PROMPT and seen["tools"] == [*SPAN_TOOL_SPECS, RAW_SUBMIT_TOOL]
    assert failed in seen["messages"][0]["content"] and "<trace>" not in seen["messages"][0]["content"]
    assert result.condition == "span_diffs" and result.diagnosis.root_cause_event_id == dedupe
    assert result.metrics.tool_counts == {"get_trace_preview": 1, "get_dependencies": 1}
    assert result.metrics.tool_calls == 2 and toolbox.metrics.tool_calls == 0  # AgenTrace's toolbox unused
    assert TraceQueries(store).list_checkpoints(failed)  # (the run has checkpoints; the tools never show them)
