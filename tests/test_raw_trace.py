"""The raw evaluation condition: a conventional trace, with none of AgenTrace's graph information."""

import json
import re

import pytest

from agentrace.cli import main
from agentrace.core.queries import TraceQueries
from agentrace.core.replay import fork_from_checkpoint
from agentrace.debugger.agent import RAW_SUBMIT_TOOL, RAW_SYSTEM_PROMPT, LLMDebugger
from agentrace.debugger.raw_trace import export_raw_trace, render
from agentrace.debugger.tools import DebugToolbox
from agentrace.demo import CORRECTIVE_INSTRUCTION, run_demo
from tests.test_debugger import FakeClient, _block

GRAPH_IDS = re.compile(r"\b(art|ckpt|edge|ctl)_[0-9a-f]{16}\b")


@pytest.fixture
def failed_and_fork(store):
    run_id = run_demo(store)
    ckpt = next(c for c in TraceQueries(store).list_checkpoints(run_id) if c.boundary_event_name == "deduplicate")
    fork = fork_from_checkpoint(store, ckpt.checkpoint_id, CORRECTIVE_INSTRUCTION)
    return run_id, fork.run_id


def test_raw_trace_has_every_event_and_no_graph_information(store, failed_and_fork):
    for run_id in failed_and_fork:
        trace = export_raw_trace(store, run_id)
        events = store.db.list_events(run_id)
        assert [e.event_id for e in trace.events] == [e.event_id for e in events]  # ids kept for scoring
        text = render(trace)
        assert not GRAPH_IDS.search(text), GRAPH_IDS.search(text)
        for word in ("READ_FROM", "WROTE", "RESTORED_FROM", "forked_from", "parent_run", "content_hash"):
            assert word not in text
        dumped = trace.model_dump()
        assert set(dumped) == {"run_id", "task", "status", "started_at", "completed_at", "error", "events"}
        assert set(dumped["events"][0]) == {"event_id", "sequence_number", "type", "name", "agent", "parent_span",
                                            "status", "started_at", "completed_at", "inputs", "outputs", "error",
                                            "workspace_changes"}
        assert all(e.workspace_changes is None for e in trace.events)  # no file information in raw
    failed = export_raw_trace(store, failed_and_fork[0])
    (validation,) = [e for e in failed.events if e.type == "validation"]
    assert validation.status == "failed" and validation.outputs["passed"] is False  # the failure is visible
    dedupe = next(e for e in failed.events if e.name == "deduplicate")
    assert dedupe.inputs["key"] == "customer_id"  # the evidence a debugger needs is still there


def test_raw_diffs_adds_each_events_file_diffs_and_nothing_else(store, failed_and_fork):
    run_id = failed_and_fork[0]
    raw, with_diffs = export_raw_trace(store, run_id), export_raw_trace(store, run_id, diffs=True)
    assert [e.model_dump(exclude={"workspace_changes"}) for e in raw.events] == \
        [e.model_dump(exclude={"workspace_changes"}) for e in with_diffs.events]
    text = render(with_diffs)
    assert not GRAPH_IDS.search(text)
    for word in ("READ_FROM", "WROTE", "content_hash", "artifact_version"):
        assert word not in text
    writers = {v.produced_by_event_id for v in store.db.list_artifact_versions(run_id=run_id) if v.produced_by_event_id}
    changed = [e for e in with_diffs.events if e.workspace_changes]
    assert changed and {e.event_id for e in changed} <= writers
    for e in changed:
        for c in e.workspace_changes:
            assert c["change"] in ("created", "modified", "deleted")
            assert c["diff"].startswith(f"--- a/{c['path']}\n+++ b/{c['path']}\n")


def test_raw_diffs_condition_uses_its_own_prompt(store, failed_and_fork):
    from agentrace.debugger.agent import RAW_DIFFS_SYSTEM_PROMPT

    run_id = failed_and_fork[0]
    seen = {}

    def submit(req):
        seen.update(req)
        return [_block(type="tool_use", id="t1", name="submit_diagnosis", input={
            "root_cause_event_id": "evt_x", "explanation": "x", "evidence_event_ids": [], "confidence": "low"})], "tool_use"

    result = LLMDebugger(DebugToolbox(store), client=FakeClient([submit]), condition="raw_diffs").diagnose(run_id)
    assert seen["system"] == RAW_DIFFS_SYSTEM_PROMPT and seen["tools"] == [RAW_SUBMIT_TOOL]
    assert "workspace_changes" in seen["messages"][0]["content"] and result.condition == "raw_diffs"


def test_raw_condition_gives_the_trace_and_only_the_submit_tool(store, failed_and_fork):
    run_id = failed_and_fork[0]
    dedupe = next(e.event_id for e in store.db.list_events(run_id) if e.name == "deduplicate")
    seen = {}

    def turn1(req):
        seen.update(req)
        return [_block(type="tool_use", id="t1", name="get_event", input={"event_id": dedupe})], "tool_use"

    def turn2(req):
        assert req["messages"][-1]["content"][0]["is_error"] is True  # no trace tools in this condition
        return [_block(type="tool_use", id="t2", name="submit_diagnosis", input={
            "root_cause_event_id": dedupe, "explanation": "deduplicated on customer_id",
            "evidence_event_ids": [dedupe], "confidence": "high"})], "tool_use"

    toolbox = DebugToolbox(store)
    result = LLMDebugger(toolbox, client=FakeClient([turn1, turn2]), condition="raw").diagnose(run_id)
    assert seen["system"] == RAW_SYSTEM_PROMPT and seen["tools"] == [RAW_SUBMIT_TOOL]
    prompt = seen["messages"][0]["content"]
    assert "<trace>" in prompt and dedupe in prompt and not GRAPH_IDS.search(prompt)
    assert result.condition == "raw" and result.diagnosis.root_cause_event_id == dedupe
    assert result.diagnosis.affected_artifact_ids == [] and result.diagnosis.recommended_checkpoint_id is None
    m = result.metrics
    assert (m.tool_calls, m.fraction_inspected, m.turns) == (0, 1.0, 2)
    assert m.response_chars == len(render(export_raw_trace(store, run_id)))
    assert toolbox.metrics.tool_calls == 0  # the toolbox was never called


def test_graph_condition_is_unchanged(store, failed_and_fork):
    run_id = failed_and_fork[0]
    dedupe = next(e.event_id for e in store.db.list_events(run_id) if e.name == "deduplicate")

    def submit(req):
        assert any(t["name"] == "get_dependencies" for t in req["tools"])
        return [_block(type="tool_use", id="t1", name="submit_diagnosis", input={
            "root_cause_event_id": dedupe, "explanation": "x", "evidence_event_ids": [], "affected_artifact_ids": [],
            "recommended_checkpoint_id": None, "confidence": "low"})], "tool_use"

    result = LLMDebugger(DebugToolbox(store), client=FakeClient([submit])).diagnose(run_id)
    assert result.condition == "graph" and result.diagnosis is not None
    with pytest.raises(ValueError):
        LLMDebugger(DebugToolbox(store), condition="nope")


@pytest.mark.sqlite_only
def test_cli_raw_trace(store, failed_and_fork, capsys):
    run_id = failed_and_fork[0]
    assert main(["--home", str(store.home), "raw-trace", run_id]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert json.loads(lines[0])["run_id"] == run_id and len(lines) == 1 + len(store.db.list_events(run_id))
    assert main(["--home", str(store.home), "raw-trace", run_id, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["events"]
