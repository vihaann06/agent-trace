from decimal import Decimal
from pathlib import Path

from agentrace.core.queries import TraceQueries
from agentrace.core.replay import fork_from_checkpoint
from agentrace.demo import CORRECTIVE_INSTRUCTION, run_demo
from agentrace.demo.sales_agent import SEED_DIR, expected_total_revenue
from agentrace.models import EventStatus, EventType


def test_ground_truth():
    assert expected_total_revenue((SEED_DIR / "data/sales.csv").read_text()) == Decimal("2191.19")


def _event(store, run_id, name):
    return next(e for e in store.db.list_events(run_id) if e.name == name)


def test_demo_fails_validation_with_traceable_root_cause(store):
    run_id = run_demo(store)
    q = TraceQueries(store)
    summary = q.get_run_summary(run_id)
    (validation,) = summary.validations
    assert validation.status is EventStatus.FAILED
    assert validation.outputs["reported_total"] != validation.outputs["expected_total"]

    upstream = q.get_dependencies(validation.event_id)
    names = {n.label.split(" ", 1)[1] for n in upstream.nodes if n.node_type == "event"}
    paths = {n.path for n in upstream.nodes if n.node_type == "artifact"}
    assert "deduplicate" in names
    assert {"write_report", "compute_metrics", "clean_dataset", "validate_report"} <= names
    # unrelated work is excluded from the artifact dependency slice
    assert "summarize_catalog" not in names
    assert not any("catalog" in p or "products" in p for p in paths)
    assert {"out/report.md", "out/analysis.json", "work/deduped.csv", "data/sales.csv"} <= paths

    dedupe = _event(store, run_id, "deduplicate")
    assert dedupe.inputs["key"] == "customer_id"
    downstream = q.get_dependents(dedupe.event_id)
    assert validation.event_id in {n.node_id for n in downstream.nodes}


def test_demo_recovery_via_fork(store):
    run_id = run_demo(store)
    q = TraceQueries(store)
    original_report = Path(store.db.get_run(run_id).workspace_path, "out/report.md").read_bytes()
    ckpt = next(c for c in q.list_checkpoints(run_id) if c.boundary_event_name == "deduplicate")
    # The checkpoint state holds the pending (faulty) call; the instruction must override it.
    state = q.get_checkpoint(ckpt.checkpoint_id).agent_state
    assert state["pending_action"]["args"]["key"] == "customer_id"

    result = fork_from_checkpoint(store, ckpt.checkpoint_id, CORRECTIVE_INSTRUCTION)
    assert result.error is None
    fork_events = store.db.list_events(result.run_id)
    # resumed at the dedupe step: earlier steps (inspect, clean) are not re-executed
    tool_names = [e.name for e in fork_events if e.event_type is EventType.TOOL_CALL]
    assert tool_names == ["deduplicate", "summarize_catalog", "compute_metrics", "write_report"]
    assert _event(store, result.run_id, "deduplicate").inputs["key"] == "order_id"

    (fork_validation,) = q.get_run_summary(result.run_id).validations
    assert fork_validation.status is EventStatus.SUCCEEDED
    assert fork_validation.outputs["reported_total"] == "2191.19"

    # original branch intact and still failing
    (orig_validation,) = q.get_run_summary(run_id).validations
    assert orig_validation.status is EventStatus.FAILED
    assert Path(store.db.get_run(run_id).workspace_path, "out/report.md").read_bytes() == original_report
    assert q.get_run_summary(run_id).child_run_ids == [result.run_id]


def test_steering_a_live_demo_run_fixes_the_root_cause(store, tmp_path):
    """A message queued while the run is in progress reaches the planner before #6 deduplicate."""
    from agentrace import AgenTrace
    from agentrace.core.controls import send_message
    from agentrace.demo.sales_agent import ADAPTER_NAME, PROJECT, TASK, SalesReportAgent, create_demo_workspace
    from agentrace.models import EdgeType

    ws = create_demo_workspace(tmp_path / "ws")
    trace = AgenTrace(project=PROJECT, workspace=ws, store=store)
    agent = SalesReportAgent(trace)
    with trace.run(task=TASK, adapter=agent, adapter_name=ADAPTER_NAME) as run:
        send_message(store, run.run_id, CORRECTIVE_INSTRUCTION)
        agent.run()
    events = store.db.list_events(run.run_id)
    assert events[1].event_type is EventType.USER_MESSAGE
    assert _event(store, run.run_id, "deduplicate").inputs["key"] == "order_id"
    (validation,) = TraceQueries(store).get_run_summary(run.run_id).validations
    assert validation.status is EventStatus.SUCCEEDED
    assert any(e.edge_type is EdgeType.STEERED for e in store.db.list_edges([run.run_id]))


def test_fork_accepts_preset_run_id(store):
    run_id = run_demo(store)
    q = TraceQueries(store)
    ckpt = next(c for c in q.list_checkpoints(run_id) if c.boundary_event_name == "deduplicate")
    result = fork_from_checkpoint(store, ckpt.checkpoint_id, CORRECTIVE_INSTRUCTION, run_id="run_preset123")
    assert result.run_id == "run_preset123" and store.db.get_run("run_preset123").parent_run_id == run_id


def test_launchers_registered():
    from agentrace.core.launchers import list_launchers

    assert "sales-report-demo" in {l.name for l in list_launchers()}
