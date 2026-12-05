"""Agents (dashboard API) and fork jobs (dashboard + ingest API)."""

import pytest
from fastapi.testclient import TestClient

from agentrace.core.agents import slugify
from agentrace.core.keys import authenticate, create_key
from agentrace.ingest.service import apply_batch, store_blob
from agentrace.server.app import create_app
from agentrace.server.ingest_app import create_ingest_app
from tests.helpers import record_demo


@pytest.fixture
def dash(store):
    with TestClient(create_app(store=store, ingest_url="http://100.64.0.1:8001")) as c:
        yield c


@pytest.fixture
def ingest(store):
    with TestClient(create_ingest_app(store=store)) as c:
        yield c


def test_slugify():
    assert slugify("  Customer Support Bot! ") == "customer-support-bot"
    assert slugify("Ünïcode ✨") == "unicode"
    assert slugify("!!!") == "agent"


def test_me(dash, monkeypatch):
    monkeypatch.setenv("AGENTRACE_USER_NAME", "Vihaan")
    assert dash.get("/me").json() == {"name": "Vihaan", "mode": "single-user", "user_id": None, "email": None}


def test_create_agent_shows_the_key_once_and_waits_for_a_run(dash, store):
    r = dash.post("/agents", json={"name": "Support Bot", "description": "answers tickets"})
    assert r.status_code == 200
    body = r.json()
    agent, key = body["summary"]["agent"], body["api_key"]
    assert agent["project_id"] == "support-bot" and agent["description"] == "answers tickets"
    assert body["summary"]["status"] == "waiting" and body["summary"]["run_count"] == 0
    assert authenticate(store, key).project_id == "support-bot"

    detail = dash.get(f"/agents/{agent['agent_id']}").json()
    assert key not in str(detail)  # never shown again
    assert detail["setup"]["ingest_url"] == "http://100.64.0.1:8001"
    assert detail["setup"]["project_id"] == "support-bot" and detail["setup"]["install"]
    assert [a["agent"]["agent_id"] for a in dash.get("/agents").json()] == [agent["agent_id"]]

    second = dash.post("/agents", json={"name": "Support Bot"}).json()  # same name: unique project
    assert second["summary"]["agent"]["project_id"] == "support-bot-2"
    assert dash.post("/agents", json={"name": "   "}).status_code == 400
    assert dash.get("/agents/agt_nope").status_code == 404


def test_first_run_connects_the_agent_and_scopes_its_workspace(dash, store, tmp_path):
    created = dash.post("/agents", json={"name": "Sales Report Demo"}).json()  # project sales-report-demo
    agent_id, secret = created["summary"]["agent"]["agent_id"], created["api_key"]
    sink = record_demo(tmp_path)
    apply_batch(store, authenticate(store, secret), sink.batches(10_000)[0])

    summary = dash.get(f"/agents/{agent_id}").json()["summary"]
    assert summary["status"] == "connected" and summary["run_count"] == 1 and summary["last_run_at"]
    own = dash.get("/runs/overview", params={"project_id": "sales-report-demo"}).json()
    assert [i["run"]["run_id"] for i in own] == [sink.records[0].data["run_id"]]
    assert dash.get("/runs/overview", params={"project_id": "other"}).json() == []


def test_regenerating_a_key_revokes_the_old_one(dash, store):
    created = dash.post("/agents", json={"name": "Bot"}).json()
    old = created["api_key"]
    new = dash.post(f"/agents/{created['summary']['agent']['agent_id']}/keys").json()["api_key"]
    assert new != old and authenticate(store, new).project_id == "bot"
    from agentrace.core.errors import AuthenticationError

    with pytest.raises(AuthenticationError):
        authenticate(store, old)


def _remote_run(store, tmp_path, project="sales-report-demo"):
    key = create_key(store, project)
    sink = record_demo(tmp_path, project=project)
    for h, data in sink.blobs.items():
        store_blob(store, h, data)
    apply_batch(store, key.key, sink.batches(10_000)[0])
    return key, sink.records[0].data["run_id"]


def test_fork_job_lifecycle(dash, ingest, store, tmp_path):
    key, run_id = _remote_run(store, tmp_path)
    auth = {"Authorization": f"Bearer {key.secret}", "X-AgenTrace-Worker": "laptop"}
    checkpoint = store.db.list_checkpoints(run_id)[2]
    assert dash.get(f"/runs/{run_id}/checkpoints").json()[0]["worker_online"] is False

    assert ingest.get("/v1/jobs/next", params={"wait": 0}, headers=auth).status_code == 204  # nothing yet
    assert dash.get(f"/runs/{run_id}/checkpoints").json()[0]["worker_online"] is True  # the poll was a heartbeat

    fork = dash.post(f"/checkpoints/{checkpoint.checkpoint_id}/fork", json={"instruction": "use order_id"}).json()
    view = dash.get(f"/fork-jobs/{fork['job_id']}").json()
    assert (view["job"]["status"], view["worker_online"], view["run_started"]) == ("queued", True, False)

    other = {"Authorization": f"Bearer {create_key(store, 'other').secret}"}
    assert ingest.get("/v1/jobs/next", params={"wait": 0}, headers=other).status_code == 204  # not its project

    got = ingest.get("/v1/jobs/next", params={"wait": 0}, headers=auth).json()
    assert got["job"]["job_id"] == fork["job_id"] and got["job"]["worker"] == "laptop"
    assert got["checkpoint"]["checkpoint_id"] == checkpoint.checkpoint_id and got["task"]
    assert got["job"]["instruction"] == "use order_id"
    assert ingest.get("/v1/jobs/next", params={"wait": 0}, headers=auth).status_code == 204  # claimed once

    for entry in checkpoint.workspace_manifest.entries.values():  # the worker can fetch what it restores
        r = ingest.get(f"/v1/blobs/{entry.content_hash}", headers=auth)
        assert r.status_code == 200 and r.content
    some_hash = next(iter(checkpoint.workspace_manifest.entries.values())).content_hash
    assert ingest.get(f"/v1/blobs/{some_hash}", headers=other).status_code == 403  # another project cannot
    assert dash.post(f"/fork-jobs/{fork['job_id']}/cancel").status_code == 409  # running: too late

    assert ingest.post(f"/v1/jobs/{fork['job_id']}/finish", headers=other, json={"status": "completed"}).status_code == 403
    done = ingest.post(f"/v1/jobs/{fork['job_id']}/finish", headers=auth, json={"status": "failed", "error": "boom"})
    assert done.json()["status"] == "failed" and done.json()["error"] == "boom"


def test_queued_fork_can_be_cancelled(dash, ingest, store, tmp_path):
    key, run_id = _remote_run(store, tmp_path)
    checkpoint = store.db.list_checkpoints(run_id)[0]
    fork = dash.post(f"/checkpoints/{checkpoint.checkpoint_id}/fork", json={}).json()
    assert dash.post(f"/fork-jobs/{fork['job_id']}/cancel").json()["job"]["status"] == "cancelled"
    auth = {"Authorization": f"Bearer {key.secret}"}
    assert ingest.get("/v1/jobs/next", params={"wait": 0}, headers=auth).status_code == 204


def test_long_poll_waits_then_gives_up(ingest, store):
    import time

    auth = {"Authorization": f"Bearer {create_key(store, 'p').secret}"}
    started = time.monotonic()
    assert ingest.get("/v1/jobs/next", params={"wait": 1}, headers=auth).status_code == 204
    assert time.monotonic() - started >= 0.9
    assert ingest.get("/v1/jobs/next", params={"wait": 999}, headers=auth).status_code == 422


def test_deleting_an_agent_removes_everything_it_sent(dash, ingest, store, tmp_path):
    from agentrace.models import RunStatus

    created = dash.post("/agents", json={"name": "Sales Report Demo"}).json()  # project sales-report-demo
    agent_id, secret = created["summary"]["agent"]["agent_id"], created["api_key"]
    sink = record_demo(tmp_path / "a")
    for h, data in sink.blobs.items():
        store_blob(store, h, data)
    apply_batch(store, authenticate(store, secret), sink.batches(10_000)[0])
    run_id = sink.records[0].data["run_id"]
    auth = {"Authorization": f"Bearer {secret}", "X-AgenTrace-Worker": "laptop"}
    assert ingest.get("/v1/jobs/next", params={"wait": 0}, headers=auth).status_code == 204  # worker heartbeat
    checkpoint = store.db.list_checkpoints(run_id)[0]
    job = dash.post(f"/checkpoints/{checkpoint.checkpoint_id}/fork", json={}).json()["job_id"]  # a queued fork
    run = store.db.get_run(run_id)
    store.db.write_run(run.model_copy(update={"status": RunStatus.RUNNING}))  # still in progress

    other = dash.post("/agents", json={"name": "Other"}).json()
    _, other_run = _remote_run(store, tmp_path / "b", project="other")

    deleted = dash.delete(f"/agents/{agent_id}").json()
    assert deleted["project_id"] == "sales-report-demo" and deleted["run_ids"] == [run_id]
    assert dash.get(f"/agents/{agent_id}").status_code == 404
    assert [a["agent"]["agent_id"] for a in dash.get("/agents").json()] == [other["summary"]["agent"]["agent_id"]]
    assert store.db.get_run(run_id) is None and not store.db.list_events(run_id)
    assert dash.get(f"/fork-jobs/{job}").status_code == 404
    assert store.db.worker_heartbeat("sales-report-demo") is None
    assert ingest.get("/v1/jobs/next", params={"wait": 0}, headers=auth).status_code == 401  # its key is dead
    assert store.db.get_run(other_run) is not None  # other agents keep their runs
    assert dash.delete(f"/agents/{agent_id}").status_code == 404


def test_dashboard_origin_may_delete(dash):
    """The browser asks first (CORS preflight); DELETE must be allowed for the dashboard's origin."""
    from agentrace.server.app import DEFAULT_CORS

    origin = DEFAULT_CORS.split(",")[0]
    for path in ("/agents/agt_x", "/runs/run_x"):
        r = dash.options(path, headers={"Origin": origin, "Access-Control-Request-Method": "DELETE"})
        assert r.status_code == 200 and "DELETE" in r.headers["access-control-allow-methods"]
