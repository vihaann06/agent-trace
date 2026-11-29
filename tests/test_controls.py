import pytest

from agentrace.core.controls import list_controls, request_stop, send_message
from agentrace.core.errors import ConflictError, InvalidRequestError
from agentrace.models import EdgeType, EventStatus, EventType, RunStatus
from tests.conftest import edges_of


def test_steering_is_delivered_as_event_and_linked_to_next_model_call(trace, store):
    @trace.model
    def call_model(messages):
        return {"saw": messages}

    delivered = []
    with trace.run(task="t") as run:
        send_message(store, run.run_id, "  focus on order_id  ")
        assert [c.text for c in store.db.list_controls(run.run_id, pending_only=True)] == ["focus on order_id"]
        delivered = trace.take_steering()
        call_model(delivered)
        assert trace.take_steering() == []  # delivered once
    assert delivered == ["focus on order_id"]

    events = store.db.list_events(run.run_id)
    msg = next(e for e in events if e.event_type is EventType.USER_MESSAGE)
    model = next(e for e in events if e.event_type is EventType.MODEL_CALL)
    assert msg.inputs["text"] == "focus on order_id" and msg.sequence_number < model.sequence_number
    (steered,) = edges_of(store, run.run_id, EdgeType.STEERED)
    assert (steered.source_node_id, steered.target_node_id) == (msg.event_id, model.event_id)
    assert steered.metadata["evidence"] == "steering"
    (control,) = list_controls(store, run.run_id)
    assert control.delivered_event_id == msg.event_id and control.delivered_at is not None


def test_stop_request_ends_run_at_next_step(trace, store):
    calls = []

    @trace.tool
    def work(i):
        calls.append(i)

    with trace.run(task="t") as run:
        work(0)
        stop = request_stop(store, run.run_id)
        assert request_stop(store, run.run_id).control_id == stop.control_id  # idempotent
        assert trace.stop_requested()
        work(1)  # raises RunStopped before running; trace.run absorbs it
        work(2)  # pragma: no cover - never reached
    assert calls == [0]
    stored = store.db.get_run(run.run_id)
    assert stored.status is RunStatus.STOPPED and stored.error is None
    last = store.db.list_events(run.run_id)[-1]
    assert last.event_type is EventType.AGENT_END and last.outputs == {"run_status": "stopped"}
    assert [e.name for e in store.db.list_events(run.run_id) if e.event_type is EventType.TOOL_CALL] == ["work"]
    assert all(e.status is EventStatus.SUCCEEDED for e in store.db.list_events(run.run_id))
    assert store.db.list_controls(run.run_id, pending_only=True) == []


def test_stop_is_not_swallowed_by_except_exception(trace, store):
    @trace.tool
    def work():
        pass

    with trace.run(task="t") as run:
        request_stop(store, run.run_id)
        try:
            work()
        except Exception:  # agent code catching everything still stops
            pytest.fail("RunStopped must not be an Exception")
    assert store.db.get_run(run.run_id).status is RunStatus.STOPPED


def test_controls_only_for_running_runs(trace, store):
    with trace.run(task="t") as run:
        pass
    with pytest.raises(ConflictError):
        send_message(store, run.run_id, "hi")
    with pytest.raises(ConflictError):
        request_stop(store, run.run_id)
    with trace.run(task="t2") as run2:
        with pytest.raises(InvalidRequestError):
            send_message(store, run2.run_id, "   ")
