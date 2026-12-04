"""Credentials never reach the trace store."""

from agentrace import AgenTrace
from agentrace.models import EventType
from agentrace.sdk.redact import Redactor

OPENROUTER = "sk-or-v1-" + "a1" * 32
AGENTRACE = "at_live_29750a6857014402_" + "x" * 43
AWS = "AKIA" + "ABCDEFGHIJKLMNOP"


def test_patterns_and_fields():
    r = Redactor()
    text = f"key={OPENROUTER} aws {AWS}\nAuthorization: Bearer abcdefghijklmnop1234\nOPENAI_API_KEY='sk-proj-zzzzzzzzzzzzzzzzzzzzzz'"
    out = r.text(text)
    for secret in (OPENROUTER, AWS, "abcdefghijklmnop1234", "sk-proj-zzzzzzzzzzzzzzzzzzzzzz"):
        assert secret not in out
    assert "[REDACTED:openrouter_key]" in out and "Bearer [REDACTED:bearer]" in out and "OPENAI_API_KEY=" in out
    value = {"headers": {"Authorization": "token123"}, "api_key": "hunter2", "usage": {"prompt_tokens": 10},
             "nested": [{"password": "pw"}, AGENTRACE], "max_tokens": 5}
    red = r.value(value)
    assert red["headers"]["Authorization"] == "[REDACTED]" and red["api_key"] == "[REDACTED]"
    assert red["nested"][0]["password"] == "[REDACTED]" and red["nested"][1] == "[REDACTED:agentrace_key]"
    assert red["usage"] == {"prompt_tokens": 10} and red["max_tokens"] == 5  # not credentials
    assert r.text("nothing secret here: sk-short, token count 42") == "nothing secret here: sk-short, token count 42"


class Adapter:
    def __init__(self):
        self.state = {"messages": [f"use {OPENROUTER}"], "api_key": "keep-shape"}

    def save_state(self):
        return self.state

    def restore_state(self, state):
        self.state = state

    def resume(self, instruction=None):
        return None


def test_tracer_redacts_events_task_errors_and_checkpoint_state(store, workspace):
    trace = AgenTrace(project="p", workspace=workspace, store=store)
    with trace.run(task=f"call the API with {OPENROUTER}", adapter=Adapter(), adapter_name="x") as run:
        with trace.event(EventType.TOOL_CALL, "http", {"url": "https://x", "api_key": "hunter2"}, checkpoint=True) as ev:
            ev.set_outputs({"echo": f"got {AGENTRACE}"})
        try:
            with trace.event(EventType.TOOL_CALL, "boom", {}):
                raise RuntimeError(f"auth failed for {AWS}")
        except RuntimeError:
            pass
    dumped = store.db.get_run(run.run_id).model_dump_json() + "".join(e.model_dump_json() for e in store.db.list_events(run.run_id))
    dumped += "".join(c.model_dump_json() for c in store.db.list_checkpoints(run.run_id))
    for secret in (OPENROUTER, AGENTRACE, AWS, "hunter2"):
        assert secret not in dumped
    (ckpt,) = store.db.list_checkpoints(run.run_id)
    assert ckpt.agent_state["api_key"] == "keep-shape"  # state: patterns only, its fields are kept


def test_redaction_can_be_turned_off(store, workspace):
    trace = AgenTrace(project="p", workspace=workspace, store=store, redact=False)
    with trace.run(task=f"t {OPENROUTER}") as run:
        pass
    assert OPENROUTER in store.db.get_run(run.run_id).task
