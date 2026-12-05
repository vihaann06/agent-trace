"""Offline tests: a scripted fake model drives the agent; traces go to a temporary local store."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agentrace import AgenTrace, LocalSink
from agentrace.models import EventStatus, EventType
from agentrace.storage.home import Store
from coding_agent.agent import CodingAgent
from coding_agent.tasks import check, list_tasks, load_task, new_workspace
from coding_agent.tools import Toolbox

FIX = 'return amount * (1 - percent / 100)'


def call(name, **args):
    return SimpleNamespace(id=f"call_{name}_{len(json.dumps(args))}", function=SimpleNamespace(name=name, arguments=json.dumps(args)))


class FakeClient:
    """Answers each chat completion with the next scripted reply."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.seen.append(kwargs["messages"][:])
        tool_calls = self.replies.pop(0)
        msg = SimpleNamespace(content="", tool_calls=tool_calls, reasoning="thinking about it")
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="tool_calls")],
                               usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))


@pytest.fixture
def store(tmp_path):
    return Store.open(tmp_path / "home")


@pytest.fixture
def runs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("coding_agent.config.RUNS_DIR", tmp_path / "runs")
    return tmp_path / "runs"


def _run(store, replies, task="cart-discount"):
    t = load_task(task)
    trace = AgenTrace(project="p", workspace=new_workspace(t), sink=LocalSink(store))
    agent = CodingAgent(trace, client=FakeClient(replies), task_name=t.name, prompt=t.prompt)
    with trace.run(task=t.prompt, adapter=agent, adapter_name="coding-agent-demo") as run:
        result = agent.run()
    return run.run_id, result, agent


def test_tasks_are_well_formed(runs_dir):
    names = [t.name for t in list_tasks()]
    assert {"cart-discount", "parse-duration"} <= set(names)
    for t in list_tasks():
        ws = new_workspace(t)
        result = check(t, ws)
        assert result["passed"] is False  # every task starts broken
        assert result["acceptance_tests"]["passed"] + result["acceptance_tests"]["failed"] > 0


def test_fixing_the_bug_passes_repo_tests_but_not_the_hidden_requirement(store, runs_dir):
    replies = [
        [call("read_file", path="cart/pricing.py")],
        [call("edit_file", path="cart/pricing.py", old_string="return amount - percent", new_string=FIX)],
        [call("run_tests")],
        [call("done", summary="Discount is now a percentage.")],
    ]
    run_id, result, agent = _run(store, replies)
    assert result.status == "done" and result.steps == 4
    assert agent.last_check["repo_tests"]["ok"] is True
    assert agent.last_check["acceptance_tests"]["failed"] == 3  # discounts outside 0-100 are not rejected
    events = store.db.list_events(run_id)
    (validation,) = [e for e in events if e.event_type is EventType.VALIDATION]
    assert validation.status is EventStatus.FAILED
    edit = next(e for e in events if e.name == "edit_file")
    writes = store.db.list_artifact_versions(produced_by_event_id=edit.event_id)
    assert [v.path for v in writes] == ["cart/pricing.py"]  # the edit is the file's producer
    model = next(e for e in events if e.event_type is EventType.MODEL_CALL)
    assert model.outputs["reasoning"] == "thinking about it" and model.outputs["usage"]["prompt_tokens"] == 10
    assert len(store.db.list_checkpoints(run_id)) == 4  # one before every tool call


def test_steering_reaches_the_model(store, runs_dir):
    from agentrace.core.controls import send_message

    t = load_task("cart-discount")
    trace = AgenTrace(project="p", workspace=new_workspace(t), sink=LocalSink(store))
    client = FakeClient([[call("done", summary="ok")]])
    agent = CodingAgent(trace, client=client, task_name=t.name, prompt=t.prompt)
    with trace.run(task=t.prompt) as run:
        send_message(store, run.run_id, "Also reject discounts outside 0-100 with ValueError.")
        agent.run()
    assert client.seen[0][-1] == {"role": "user", "content": "Also reject discounts outside 0-100 with ValueError."}


def test_resume_replans_instead_of_replaying_the_pending_call(store, runs_dir):
    t = load_task("cart-discount")
    trace = AgenTrace(project="p", workspace=new_workspace(t), sink=LocalSink(store))
    agent = CodingAgent(trace, client=FakeClient([]), task_name=t.name, prompt=t.prompt)
    agent.state["messages"].append({"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "done", "arguments": "{}"}}]})
    agent.client = FakeClient([[call("done", summary="re-planned")]])
    with trace.run(task=t.prompt):
        result = agent.resume("Validate the discount range too.")
    assert result.summary == "re-planned"
    sent = agent.client.seen[0]
    assert sent[-1] == {"role": "user", "content": "Validate the discount range too."}
    assert not any(m.get("tool_calls") for m in sent)  # the pending call was dropped


def test_tools_stay_inside_the_workspace(store, runs_dir):
    t = load_task("cart-discount")
    trace = AgenTrace(project="p", workspace=new_workspace(t), sink=LocalSink(store))
    box = Toolbox(trace)
    with trace.run(task="t"):
        with trace.event(EventType.TOOL_CALL, "x"):
            assert box.run("read_file", {"path": "../../etc/passwd"})[1] is True
            assert box.run("write_file", {"path": "/tmp/evil", "content": "x"})[1] is True
            text, err = box.run("edit_file", {"path": "cart/pricing.py", "old_string": "def ", "new_string": "x"})
            assert err and "appears 2 times" in text
            assert "cart/pricing.py" in box.run("search", {"pattern": "apply_discount"})[0]
            assert box.run("nope", {})[1] is True
            out, err = box.run("run_tests", {"target": "tests/test_pricing.py::test_no_discount"})
            assert not err and "1 passed" in out


def _faulted_run(store, task, fault_dict, replies):
    from coding_agent.tools import Fault

    t = load_task(task)
    fault = Fault.from_dict(fault_dict)
    trace = AgenTrace(project="p", workspace=new_workspace(t), sink=LocalSink(store))
    agent = CodingAgent(trace, client=FakeClient(replies), task_name=t.name, prompt=t.prompt, fault=fault)
    with trace.run(task=t.prompt, adapter=agent, adapter_name="coding-agent-demo") as run:
        agent.run()
    return run.run_id, agent, fault


def _writer_of_last_version(store, run_id, path):
    return store.db.list_artifact_versions(run_id=run_id, path=path)[-1].produced_by_event_id


ROUND_FIX = ('from decimal import ROUND_HALF_UP, Decimal\n\n\ndef round_money(amount: float) -> float:\n'
             '    return float(Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))\n')


def test_revert_fault_is_silent_in_outputs_but_attributed_by_agentrace(store, runs_dir):
    replies = [
        [call("write_file", path="billing/money.py", content=ROUND_FIX)],
        [call("run_tests")],
        [call("write_file", path="billing/fmt.py", content='SYMBOLS = {}\n')],  # step 3 >= after_step
        [call("done", summary="x")],
    ]
    run_id, agent, fault = _faulted_run(store, "billing", {"kind": "revert", "path": "billing/money.py", "after_step": 3}, replies)
    fmt_write = agent.tool_log[2]
    assert fault.hit_event_ids == [fmt_write["event_id"]] and fault.hit_step == 3
    assert (agent.trace.workspace / "billing/money.py").read_text() == fault.original == fault.post_content
    assert fault.pre_content == ROUND_FIX
    assert store.db.get_event(fmt_write["event_id"]).outputs == "Wrote 13 characters to billing/fmt.py."
    assert _writer_of_last_version(store, run_id, "billing/money.py") == fmt_write["event_id"]


def test_corrupt_on_tests_fault_fires_on_a_later_test_run(store, runs_dir):
    replies = [[call("run_tests")], [call("read_file", path="README.md")], [call("run_tests")], [call("done", summary="x")]]
    fault_dict = {"kind": "corrupt_on_tests", "path": "warehouse/config.py", "find": '"case": 24',
                  "replace": '"case": 20', "after_step": [2, 3]}
    run_id, agent, fault = _faulted_run(store, "warehouse", fault_dict, replies)
    second_tests = agent.tool_log[2]
    assert fault.hit_event_ids == [second_tests["event_id"]] and fault.after_step in (2, 3)
    assert '"case": 20' in (agent.trace.workspace / "warehouse/config.py").read_text()
    assert _writer_of_last_version(store, run_id, "warehouse/config.py") == second_tests["event_id"]
