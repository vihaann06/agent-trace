"""Tests for the Qwen tool-calling harness.

Offline tests drive the harness with a scripted fake OpenAI client (no model needed). The live
test runs the real task against a Qwen server and is skipped unless QWEN_LIVE=1, e.g.:

    mlx_lm.server --model mlx-community/Qwen3-4B-Instruct-2507-4bit --port 8080 &
    QWEN_LIVE=1 pytest tests/qwen_harness -k live -s
"""

import json
import os
from types import SimpleNamespace

import pytest

from agentrace.core.queries import TraceQueries
from agentrace.core.replay import fork_from_checkpoint, registered_adapters
from agentrace.models import EdgeType, EventStatus, EventType
from agentrace.server.app import load_adapter_modules
from tests.qwen_harness import harness
from tests.qwen_harness.harness import repair_escaped_python, run_task

GOOD_SCRIPT = (
    "import csv, json, os\n"
    "os.makedirs('out', exist_ok=True)\n"
    "rows = {r['order_id']: r for r in csv.DictReader(open('data/sales.csv'))}.values()\n"
    "by_region = {}\n"
    "for r in rows:\n"
    "    region = r['region'].strip().title()\n"
    "    by_region[region] = by_region.get(region, 0) + int(r['quantity']) * float(r['unit_price'])\n"
    "json.dump({'total_revenue': round(sum(by_region.values()), 2), 'revenue_by_region': by_region},\n"
    "          open('out/summary.json', 'w'))\n"
    "open('out/report.md', 'w').write('Total revenue: %.2f\\n' % sum(by_region.values()))\n"
)


def _call(name, **args):
    return SimpleNamespace(id=f"call_{name}", function=SimpleNamespace(name=name, arguments=json.dumps(args)))


def _response(*calls, content=None):
    message = SimpleNamespace(content=content, tool_calls=list(calls) or None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="tool_calls" if calls else "stop")],
                           usage=SimpleNamespace(prompt_tokens=100, completion_tokens=10))


class FakeOpenAI:
    """Mimics openai.OpenAI().chat.completions.create with a scripted list of responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs["messages"])))
        assert kwargs["tools"] == harness.TOOLS
        return self.responses.pop(0)


def _script(escaped: bool):
    # a small model's double-escaped newlines: literal backslash-n between statements
    content = GOOD_SCRIPT.replace("\n", "\\n") if escaped else GOOD_SCRIPT
    return [
        _response(_call("list_files")),
        _response(_call("read_file", path="data/sales.csv")),
        _response(_call("write_file", path="process.py", content=content)),
        _response(_call("run_python", path="process.py")),
        _response(_call("done", summary="computed revenue")),
    ]


def test_repair_only_touches_mangled_python():
    fixed, note = repair_escaped_python("a.py", 'x = "a\\nb"\\nprint(x)  # done\\ny = 2')
    assert fixed == 'x = "a\\nb"\nprint(x)  # done\ny = 2' and note
    assert repair_escaped_python("a.txt", "x\\ny") == ("x\\ny", None)
    assert repair_escaped_python("a.py", 'print("a\\nb")') == ('print("a\\nb")', None)


def test_harness_run_is_traced(store, tmp_path):
    client = FakeOpenAI(_script(escaped=True))
    run_id, result = run_task(store, tmp_path / "ws", client=client, model="fake-qwen")
    assert result.status == "done" and result.steps == 5

    q = TraceQueries(store)
    events = q.list_events(run_id)
    assert [(e.event_type, e.name) for e in events if e.event_type is not EventType.MODEL_CALL] == [
        (EventType.AGENT_START, "main"), (EventType.TOOL_CALL, "list_files"), (EventType.TOOL_CALL, "read_file"),
        (EventType.TOOL_CALL, "write_file"), (EventType.TOOL_CALL, "run_python"), (EventType.TOOL_CALL, "done"),
        (EventType.VALIDATION, "validate_summary"), (EventType.AGENT_END, "main"),
    ]
    model_calls = [e for e in events if e.event_type is EventType.MODEL_CALL]
    assert len(model_calls) == 5 and model_calls[0].outputs["tool_calls"][0]["name"] == "list_files"
    assert model_calls[1].inputs["new_messages"][-1]["role"] == "tool"  # only the delta is recorded

    by_name = {e.name: e for e in events}
    assert "converted to real line breaks" in by_name["write_file"].outputs  # repair reported
    (validation,) = q.get_run_summary(run_id).validations
    assert validation.status is EventStatus.SUCCEEDED and validation.outputs["reported_total"] == "2191.19"

    # artifact flow: write_file -> process.py -> run_python -> out/summary.json -> validation
    run_py = q.get_event(by_name["run_python"].event_id)
    assert [a.path for a in run_py.reads] == ["process.py"]
    assert sorted(a.path for a in run_py.writes) == ["out/report.md", "out/summary.json"]
    up = q.get_dependencies(validation.event_id)
    labels = {n.label for n in up.nodes}
    assert {"out/summary.json", "process.py", "data/sales.csv"} <= labels
    assert any("run_python" in l for l in labels) and any("write_file" in l for l in labels)
    assert not any("list_files" in l for l in labels)
    invoked = [e for e in store.db.list_edges([run_id]) if e.edge_type is EdgeType.INVOKED]
    assert len(invoked) == 5

    # a checkpoint before every tool call, holding the chat history as agent state
    ckpts = store.db.list_checkpoints(run_id)
    assert len(ckpts) == 5
    assert ckpts[0].agent_state["messages"][-1]["tool_calls"][0]["function"]["name"] == "list_files"


def test_failed_script_marks_tool_event_failed(store, tmp_path):
    client = FakeOpenAI([
        _response(_call("write_file", path="bad.py", content="import pandas\n")),
        _response(_call("run_python", path="bad.py")),
        _response(content="I give up."),
        _response(content="Really."),
    ])
    run_id, result = run_task(store, tmp_path / "ws", client=client, model="fake-qwen")
    assert result.status == "no_tool_calls"
    run_py = next(e for e in store.db.list_events(run_id) if e.name == "run_python")
    assert run_py.status is EventStatus.FAILED and "standard library" in run_py.outputs
    assert "standard library" in client.requests[2][-1]["content"]  # the model saw the hint


def test_fork_replans_with_instruction(store, tmp_path, monkeypatch):
    run_id, _ = run_task(store, tmp_path / "ws", client=FakeOpenAI(_script(escaped=False)), model="fake-qwen")
    before_run_python = next(
        c for c in store.db.list_checkpoints(run_id)
        if store.db.get_event(c.boundary_event_id).name == "run_python"
    )
    fork_client = FakeOpenAI([_response(_call("run_python", path="process.py")),
                              _response(_call("done", summary="again"))])
    monkeypatch.setattr(harness, "make_client", lambda base_url=None: fork_client)
    result = fork_from_checkpoint(store, before_run_python.checkpoint_id, "Double-check the totals.")
    assert result.error is None

    first_request = fork_client.requests[0]
    assert first_request[-1] == {"role": "user", "content": "Double-check the totals."}
    assert first_request[-2]["role"] == "tool"  # the pending run_python call was dropped, not replayed
    tools = [e.name for e in store.db.list_events(result.run_id) if e.event_type is EventType.TOOL_CALL]
    assert tools == ["run_python", "done"]
    (v,) = TraceQueries(store).get_run_summary(result.run_id).validations
    assert v.status is EventStatus.SUCCEEDED


def test_server_loads_adapter_modules():
    assert load_adapter_modules("tests.qwen_harness.harness") == ["tests.qwen_harness.harness"]
    assert "qwen-harness" in registered_adapters()


@pytest.mark.skipif(os.environ.get("QWEN_LIVE") != "1", reason="set QWEN_LIVE=1 with a Qwen server running")
def test_live_qwen_run_is_traced(store, tmp_path):
    run_id, result = run_task(store, tmp_path / "ws")
    events = store.db.list_events(run_id)
    assert any(e.event_type is EventType.MODEL_CALL for e in events)
    assert any(e.event_type is EventType.TOOL_CALL for e in events)
    assert len(TraceQueries(store).get_run_summary(run_id).validations) == 1
    print(f"live run {run_id}: {result.status} after {result.steps} steps")


def test_steering_message_reaches_the_model(store, tmp_path):
    from agentrace import AgenTrace
    from agentrace.core.controls import send_message

    harness.create_workspace(tmp_path / "ws")
    trace = AgenTrace(project=harness.PROJECT, workspace=tmp_path / "ws", store=store)
    client = FakeOpenAI(_script(escaped=False))
    agent = harness.QwenAgent(trace, client=client, model="fake-qwen")
    with trace.run(task=harness.TASK, adapter=agent, adapter_name=harness.ADAPTER_NAME) as run:
        send_message(store, run.run_id, "Write outputs under out/.")
        agent.run()
    assert client.requests[0][-1] == {"role": "user", "content": "Write outputs under out/."}
    first_model = next(e for e in store.db.list_events(run.run_id) if e.event_type is EventType.MODEL_CALL)
    assert first_model.inputs["new_messages"][-1]["content"] == "Write outputs under out/."
    assert any(e.edge_type is EdgeType.STEERED for e in store.db.list_edges([run.run_id]))
