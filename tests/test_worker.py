"""Forking a remote run end to end: dashboard -> fork job -> agentrace worker on "the agent's machine"."""

import threading

import pytest
from fastapi.testclient import TestClient

from agentrace import AgenTrace, HttpSink
from agentrace.core.keys import create_key
from agentrace.core.queries import TraceQueries
from agentrace.demo import CORRECTIVE_INSTRUCTION
from agentrace.demo.sales_agent import ADAPTER_NAME, PROJECT, TASK, SalesReportAgent, create_demo_workspace
from agentrace.models import EdgeType, EventStatus, ForkJobStatus, RunStatus
from agentrace.sdk.worker import ForkWorker
from agentrace.server.app import create_app
from agentrace.storage.home import Store
from tests.helpers import running_ingest_server, wait_for


@pytest.fixture
def server_store(tmp_path):
    s = Store.open(tmp_path / "server-home")
    yield s
    s.close()


def _remote_demo_run(url, key, tmp_path) -> str:
    sink = HttpSink(url, key, home=tmp_path / "agent-home", linger=0.01)
    trace = AgenTrace(project=PROJECT, workspace=create_demo_workspace(tmp_path / "ws"), sink=sink)
    agent = SalesReportAgent(trace)
    with trace.run(task=TASK, adapter=agent, adapter_name=ADAPTER_NAME) as run:
        agent.run()
    sink.close()
    return run.run_id


def test_fork_a_remote_run_through_the_worker(server_store, tmp_path):
    key = create_key(server_store, PROJECT).secret
    with running_ingest_server(server_store) as url, TestClient(create_app(store=server_store)) as dash:
        parent = _remote_demo_run(url, key, tmp_path)
        q = TraceQueries(server_store)
        assert q.get_run_summary(parent).validations[0].status is EventStatus.FAILED  # the planted bug

        checkpoint = next(c for c in q.list_checkpoints(parent) if c.boundary_event_name == "deduplicate")
        assert (checkpoint.fork_mode, checkpoint.worker_online) == ("worker", False)
        fork = dash.post(f"/checkpoints/{checkpoint.checkpoint_id}/fork",
                         json={"instruction": CORRECTIVE_INSTRUCTION, "background": True}).json()
        assert fork["mode"] == "worker"

        worker = ForkWorker(url, key, home=tmp_path / "agent-home", poll_wait=1)  # the demo adapter is registered
        thread = threading.Thread(target=worker.run_forever, daemon=True)
        thread.start()
        try:
            view = wait_for(lambda: (v := dash.get(f"/fork-jobs/{fork['job_id']}").json())["job"]["status"]
                            in ("completed", "failed") and v, timeout=30)
        finally:
            worker.stop()
            thread.join(5)
            worker.sink.close()

        assert view["job"]["status"] == ForkJobStatus.COMPLETED.value, view["job"]["error"]
        assert view["run_started"] and view["worker_online"]
        branch = q.get_run_summary(fork["run_id"])
        assert branch.run.status is RunStatus.COMPLETED
        assert branch.run.parent_run_id == parent and branch.run.forked_from_checkpoint_id == checkpoint.checkpoint_id
        assert branch.run.instruction == CORRECTIVE_INSTRUCTION
        assert branch.validations[0].status is EventStatus.SUCCEEDED  # the fork fixed it
        assert branch.remote is not None  # it came back through the ingest API
        restored = [e for e in server_store.db.list_edges([fork["run_id"]]) if e.edge_type is EdgeType.RESTORED_FROM]
        assert restored  # restored files link back to the parent's versions
        assert any(i["run"]["run_id"] == fork["run_id"] for i in
                   dash.get("/runs/overview", params={"project_id": PROJECT}).json())


def test_worker_reports_a_missing_adapter(server_store, tmp_path):
    key = create_key(server_store, PROJECT).secret
    with running_ingest_server(server_store) as url, TestClient(create_app(store=server_store)) as dash:
        parent = _remote_demo_run(url, key, tmp_path)
        checkpoint = TraceQueries(server_store).list_checkpoints(parent)[0]
        fork = dash.post(f"/checkpoints/{checkpoint.checkpoint_id}/fork",
                         json={"instruction": "x", "adapter_name": "not-registered-here"}).json()
        worker = ForkWorker(url, key, home=tmp_path / "agent-home", poll_wait=1)
        assignment = worker.client.next_job(1, worker.name)
        assert worker.run_job(assignment) is False
        worker.sink.close()
        job = dash.get(f"/fork-jobs/{fork['job_id']}").json()["job"]
        assert job["status"] == "failed" and "not-registered-here" in job["error"]
