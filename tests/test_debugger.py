import json
from types import SimpleNamespace

import pytest

from agentrace.debugger.agent import LLMDebugger, ScriptedDebugger
from agentrace.debugger.tools import TOOL_NAMES, TOOL_SPECS, DebugToolbox, openai_tools
from agentrace.demo import CORRECTIVE_INSTRUCTION, run_demo


@pytest.fixture
def demo(store):
    run_id = run_demo(store)
    events = {e.name: e for e in store.db.list_events(run_id)}
    return run_id, events


def test_tool_specs_are_well_formed():
    assert len(set(TOOL_NAMES)) == len(TOOL_NAMES) == 11
    for spec in TOOL_SPECS:
        schema = spec["input_schema"]
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert set(schema["required"]) <= set(schema["properties"])
        assert spec["description"]
    assert openai_tools()[0]["function"]["parameters"] == TOOL_SPECS[0]["input_schema"]


def test_toolbox_uses_core_queries(store, demo):
    run_id, ev = demo
    tb = DebugToolbox(store)
    summary = tb.call("get_run_summary", {"run_id": run_id})["result"]
    assert summary["validations"][0]["status"] == "failed"
    events = tb.call("list_events", {"run_id": run_id, "event_type": "tool_call"})["result"]
    assert [e["name"] for e in events][:2] == ["inspect_dataset", "clean_dataset"]
    deps = tb.call("get_dependencies", {"node_id": ev["validate_report"].event_id})["result"]
    assert {"source", "target", "type", "evidence"} <= set(deps["edges"][0])
    assert tb.call("search_events", {"run_id": run_id, "query": "customer_id"})["result"]
    assert tb.call("get_diff", {"event_id": ev["deduplicate"].event_id})["result"]["changes"]
    assert tb.metrics.tool_calls == 5
    assert tb.metrics.inspected_event_ids == {ev["deduplicate"].event_id}


def test_toolbox_errors_and_size_limit(store, demo):
    run_id, ev = demo
    tb = DebugToolbox(store, max_chars=500)
    assert "error" in tb.call("get_event", {"event_id": "evt_nope"})
    assert "error" in tb.call("get_event", {"wrong_arg": 1})
    assert "error" in tb.call("no_such_tool", {})
    big = tb.call("list_events", {"run_id": run_id})
    assert big["truncated"] and len(big["partial_json"]) == 500
    assert tb.log[-1].truncated


def test_fork_requires_authorization(store, demo):
    run_id, ev = demo
    ckpt = DebugToolbox(store).call("get_event", {"event_id": ev["deduplicate"].event_id})["result"][
        "checkpoint_ids_before_event"
    ][0]
    denied = DebugToolbox(store).call("fork_checkpoint", {"checkpoint_id": ckpt, "instruction": "x"})
    assert "authorization" in denied["error"]
    assert len(store.db.list_runs()) == 1
    allowed = DebugToolbox(store, allow_fork=True).call(
        "fork_checkpoint", {"checkpoint_id": ckpt, "instruction": CORRECTIVE_INSTRUCTION}
    )
    assert allowed["result"]["status"] == "completed"


def test_scripted_debugger_finds_root_cause(store, demo):
    run_id, ev = demo
    tb = DebugToolbox(store)
    result = ScriptedDebugger(tb).diagnose(run_id)
    d = result.diagnosis
    assert d.root_cause_event_id == ev["deduplicate"].event_id
    assert store.db.get_checkpoint(d.recommended_checkpoint_id).boundary_event_id == ev["deduplicate"].event_id
    assert ev["validate_report"].event_id in d.evidence_event_ids
    assert ev["summarize_catalog"].event_id not in d.evidence_event_ids
    affected = {store.db.get_artifact_version(a).path for a in d.affected_artifact_ids}
    assert affected == {"work/deduped.csv", "out/analysis.json", "out/report.md"}
    assert 0 < result.metrics.fraction_inspected < 1


def _block(**kw):
    return SimpleNamespace(**kw)


class FakeClient:
    """Mimics anthropic.Anthropic().beta.messages.create with a scripted conversation."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=lambda o: o.__dict__)))
        content, stop = self.script.pop(0)(kwargs)
        return SimpleNamespace(content=content, stop_reason=stop,
                               usage=SimpleNamespace(input_tokens=100, output_tokens=20))


def test_llm_debugger_tool_loop_with_fake_model(store, demo):
    run_id, ev = demo
    dedupe = ev["deduplicate"].event_id

    def turn1(_):
        return [_block(type="text", text="Looking."),
                _block(type="tool_use", id="t1", name="get_run_summary", input={"run_id": run_id}),
                _block(type="tool_use", id="t2", name="get_event", input={"event_id": dedupe})], "tool_use"

    def turn2(req):
        results = req["messages"][-1]["content"]
        assert [r["tool_use_id"] for r in results] == ["t1", "t2"]  # all results in one user message
        ckpt = json.loads(results[1]["content"])["result"]["checkpoint_ids_before_event"][0]
        return [_block(type="tool_use", id="t3", name="submit_diagnosis", input={
            "root_cause_event_id": dedupe, "explanation": "dedupe on customer_id dropped orders",
            "evidence_event_ids": [dedupe], "affected_artifact_ids": [],
            "recommended_checkpoint_id": ckpt, "confidence": "high"})], "tool_use"

    client = FakeClient([turn1, turn2])
    result = LLMDebugger(DebugToolbox(store), client=client).diagnose(run_id)
    assert result.error is None
    assert result.diagnosis.root_cause_event_id == dedupe
    assert result.metrics.input_tokens == 200 and result.metrics.turns == 2
    tools = {t["name"] for t in client.requests[0]["tools"]}
    assert "fork_checkpoint" not in tools and "submit_diagnosis" in tools
    assert client.requests[0]["model"] == "claude-opus-5-5"


def test_llm_debugger_rejects_invalid_submission_then_accepts(store, demo):
    run_id, ev = demo

    def bad(_):
        return [_block(type="tool_use", id="t1", name="submit_diagnosis", input={"explanation": "?"})], "tool_use"

    def good(req):
        assert req["messages"][-1]["content"][0]["is_error"] is True
        return [_block(type="tool_use", id="t2", name="submit_diagnosis", input={
            "root_cause_event_id": "evt_x", "explanation": "e", "evidence_event_ids": [],
            "affected_artifact_ids": [], "recommended_checkpoint_id": None, "confidence": "low"})], "tool_use"

    result = LLMDebugger(DebugToolbox(store), client=FakeClient([bad, good])).diagnose(run_id)
    assert result.diagnosis.confidence == "low"
