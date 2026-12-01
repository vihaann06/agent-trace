"""HttpSink against a real ingest server over HTTP: the remote-agent path end to end."""

from __future__ import annotations

import logging
import threading
import time

import pytest

from agentrace import AgenTrace, HttpSink
from agentrace.core.controls import request_stop, send_message
from agentrace.core.keys import create_key, revoke_key
from agentrace.core.queries import TraceQueries
from agentrace.demo import run_demo
from agentrace.demo.sales_agent import ADAPTER_NAME, PROJECT, TASK, SalesReportAgent, create_demo_workspace
from agentrace.models import Edge, EdgeType, EventStatus, EventType, RunStatus, new_id, utcnow
from agentrace.sdk.sinks import HttpSinkError, LocalSink, default_sink
from agentrace.storage.home import Store
from tests.helpers import free_port, running_ingest_server, wait_for


@pytest.fixture
def server_store(tmp_path):
    """The server's data directory (the agent's machine uses a different one)."""
    s = Store.open(tmp_path / "server-home")
    yield s
    s.close()


@pytest.fixture
def key(server_store):
    return create_key(server_store, PROJECT).secret


@pytest.fixture
def server(server_store):
    with running_ingest_server(server_store) as url:
        yield url


def make_sink(url, key, tmp_path, **kw) -> HttpSink:
    kw.setdefault("control_poll_interval", 0.05)
    kw.setdefault("linger", 0.02)
    return HttpSink(url, key, home=tmp_path / "agent-home", **kw)


def run_remote_demo(sink, tmp_path, step_delay: float = 0.0, during=None) -> str:
    """Run the demo agent on 'the agent's machine', sending to ``sink``. ``during(run_id)`` runs in a
    thread once the run has started (to steer or stop it like the dashboard would)."""
    ws = create_demo_workspace(tmp_path / new_id("ws"))
    trace = AgenTrace(project=PROJECT, workspace=ws, sink=sink)
    agent = SalesReportAgent(trace, step_delay=step_delay)
    with trace.run(task=TASK, adapter=agent, adapter_name=ADAPTER_NAME) as run:
        if during:
            threading.Thread(target=during, args=(run.run_id,), daemon=True).start()
        agent.run()
    return run.run_id


def test_remote_run_arrives_complete_and_matches_a_local_run(server, server_store, key, tmp_path):
    sink = make_sink(server, key, tmp_path)
    assert sink.project == PROJECT
    run_id = run_remote_demo(sink, tmp_path)
    # the tracer flushed at run end: everything is on the server already, nothing left behind
    assert sink.stats().queued == sink.stats().in_flight == sink.stats().blobs_to_upload == 0
    sink.close()
    assert sink.spool_dir.exists() and not any(sink.spool_dir.glob("pending/*/*"))

    q = TraceQueries(server_store)
    summary = q.get_run_summary(run_id)
    assert summary.run.status is RunStatus.COMPLETED
    assert summary.validations[0].status is EventStatus.FAILED  # the planted bug, recorded remotely
    local = run_demo(server_store)
    assert len(server_store.db.list_events(run_id)) == len(server_store.db.list_events(local))
    assert sorted(e.edge_type.value for e in server_store.db.list_edges([run_id])) == \
        sorted(e.edge_type.value for e in server_store.db.list_edges([local]))
    for version in server_store.db.list_artifact_versions(run_id=run_id):  # every file's contents arrived
        q.get_artifact_bytes(version.artifact_version_id)
    report = next(v for v in server_store.db.list_artifact_versions(run_id=run_id) if v.path == "out/report.md")
    assert b"Revenue" in q.get_artifact_bytes(report.artifact_version_id)[1]
    assert server_store.db.get_run_source(run_id) is not None


def test_dashboard_steering_reaches_a_remote_agent(server, server_store, key, tmp_path):
    sink = make_sink(server, key, tmp_path)

    def steer(run_id):
        wait_for(lambda: server_store.db.get_run(run_id))
        send_message(server_store, run_id, "Deduplicate on order_id, not customer_id.")

    run_id = run_remote_demo(sink, tmp_path, step_delay=0.3, during=steer)
    sink.close()
    events = server_store.db.list_events(run_id)
    message = next(e for e in events if e.event_type is EventType.USER_MESSAGE)
    dedupe = next(e for e in events if e.name == "deduplicate")
    assert message.sequence_number < dedupe.sequence_number and dedupe.inputs["key"] == "order_id"
    (validation,) = TraceQueries(server_store).get_run_summary(run_id).validations
    assert validation.status is EventStatus.SUCCEEDED
    (control,) = server_store.db.list_controls(run_id)
    assert control.delivered_event_id == message.event_id
    assert any(e.edge_type is EdgeType.STEERED for e in server_store.db.list_edges([run_id]))


def test_dashboard_stop_reaches_a_remote_agent(server, server_store, key, tmp_path):
    sink = make_sink(server, key, tmp_path)

    def stop(run_id):
        wait_for(lambda: server_store.db.get_run(run_id))
        request_stop(server_store, run_id)

    run_id = run_remote_demo(sink, tmp_path, step_delay=0.3, during=stop)
    sink.close()
    run = server_store.db.get_run(run_id)
    assert run.status is RunStatus.STOPPED
    assert server_store.db.list_controls(run_id)[0].delivered_at is not None
    assert len(server_store.db.list_checkpoints(run_id)) < 6  # it really stopped early


def test_server_down_then_sync_later(server_store, key, tmp_path):
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    sink = make_sink(url, key, tmp_path)  # unreachable: warns, does not raise
    assert sink.project is None
    started = time.monotonic()
    run_id = run_remote_demo(sink, tmp_path)
    assert time.monotonic() - started < 5  # the agent was not held up by the dead server
    sink.close(timeout=1)
    assert any(sink.spool_dir.glob("pending/*/*.jsonl")) and any(sink.spool_dir.glob("blobs/*"))
    assert server_store.db.get_run(run_id) is None

    with running_ingest_server(server_store, port=port):
        later = make_sink(url, key, tmp_path)  # e.g. `agentrace sync`, or the agent's next run
        assert later.flush(timeout=10)
        later.close()
    assert server_store.db.get_run(run_id).status is RunStatus.COMPLETED
    assert TraceQueries(server_store).get_run_summary(run_id).validations[0].status is EventStatus.FAILED
    assert not any(later.spool_dir.glob("pending/*/*")) and not any(later.spool_dir.glob("blobs/*"))


def test_bad_key_fails_fast(server, tmp_path):
    with pytest.raises(HttpSinkError, match="rejected the API key"):
        make_sink(server, "at_live_0000000000000000_" + "x" * 43, tmp_path)


def test_revoked_key_keeps_everything_for_later(server, server_store, key, tmp_path, caplog):
    sink = make_sink(server, key, tmp_path)
    revoke_key(server_store, key)
    with caplog.at_level(logging.WARNING, logger="agentrace"):
        run_id = run_remote_demo(sink, tmp_path)
        sink.close(timeout=2)
    assert sink.stats().key_rejected
    assert "rejected the API key" in caplog.text
    assert any(sink.spool_dir.glob("pending/*/*.jsonl"))

    fresh = create_key(server_store, PROJECT).secret  # a replacement key finds the saved run
    later = make_sink(server, fresh, tmp_path)
    assert later.flush(timeout=10)
    later.close()
    assert server_store.db.get_run(run_id).status is RunStatus.COMPLETED


def test_project_must_match_the_key(server, key, tmp_path):
    sink = make_sink(server, key, tmp_path)
    trace = AgenTrace(project="not-the-keys-project", workspace=tmp_path, sink=sink)
    with pytest.raises(HttpSinkError, match="sends runs for project"):
        with trace.run(task="t"):
            pass
    sink.close()


def test_one_refused_record_does_not_take_its_batch_down(server, server_store, key, tmp_path):
    local_run = run_demo(server_store)  # not this key's to touch
    sink = make_sink(server, key, tmp_path, batch_size=1000, linger=0.5)
    ws = create_demo_workspace(tmp_path / "ws")
    trace = AgenTrace(project=PROJECT, workspace=ws, sink=sink)
    agent = SalesReportAgent(trace)
    with trace.run(task=TASK, adapter=agent, adapter_name=ADAPTER_NAME) as run:
        sink.write_edge(Edge(edge_id=new_id("edge"), run_id=local_run, source_node_id="a", target_node_id="b",
                             edge_type=EdgeType.SEQUENTIAL, created_at=utcnow()))
        agent.run()
    sink.close()
    assert sink.stats().dropped == 1
    assert server_store.db.get_run(run.run_id).status is RunStatus.COMPLETED
    assert len(server_store.db.list_edges([local_run])) == len(server_store.db.list_edges([run_demo(server_store)]))


def test_env_vars_switch_the_default_sink(server, key, tmp_path, monkeypatch):
    home = tmp_path / "agent-home"
    assert isinstance(default_sink(home), LocalSink)
    monkeypatch.setenv("AGENTRACE_API_URL", server)
    monkeypatch.setenv("AGENTRACE_API_KEY", key)
    trace = AgenTrace(project=PROJECT, workspace=tmp_path, home=home)
    assert isinstance(trace.sink, HttpSink) and trace.sink.project == PROJECT
    trace.sink.close()
    monkeypatch.delenv("AGENTRACE_API_KEY")
    with pytest.raises(HttpSinkError, match="set both"):
        default_sink(home)


def test_sync_command(server_store, key, tmp_path, monkeypatch, capsys):
    from agentrace.cli import main

    port = free_port()
    url = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("AGENTRACE_API_URL", url)
    monkeypatch.setenv("AGENTRACE_API_KEY", key)
    home = str(tmp_path / "agent-home")

    offline = make_sink(url, key, tmp_path)
    run_id = run_remote_demo(offline, tmp_path)
    offline.close(timeout=1)
    assert main(["--home", home, "sync", "--timeout", "2"]) == 1  # still down
    assert "cannot reach" in capsys.readouterr().err

    with running_ingest_server(server_store, port=port):
        assert main(["--home", home, "sync"]) == 0
    out = capsys.readouterr().out
    assert f"project {PROJECT!r}" in out and "everything is delivered" in out
    assert server_store.db.get_run(run_id).status is RunStatus.COMPLETED

    monkeypatch.delenv("AGENTRACE_API_URL")
    assert main(["--home", home, "sync"]) == 1
