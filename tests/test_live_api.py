"""Live runs over the API: background launches and forks, steering and stopping."""

import time

import pytest
from fastapi.testclient import TestClient

import agentrace.demo.sales_agent as sales_agent
from agentrace.demo import CORRECTIVE_INSTRUCTION
from agentrace.server.app import create_app
from agentrace.storage.home import Store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(sales_agent, "LIVE_STEP_DELAY_S", 0.25)  # ~2 s per demo run
    store = Store.open(tmp_path / "home")
    with TestClient(create_app(store=store)) as c:
        yield c
    store.close()


def wait_done(client, run_id, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.1)
    raise AssertionError(f"{run_id} still running")


def test_launch_runs_in_background_and_is_listed_live(client):
    assert "sales-report-demo" in {l["name"] for l in client.get("/launchers").json()}
    run_id = client.post("/launchers/sales-report-demo/runs").json()["run_id"]
    items = {i["run"]["run_id"]: i for i in client.get("/runs/overview").json()}
    assert items[run_id]["run"]["status"] == "running"  # returned while the agent works
    assert wait_done(client, run_id)["status"] == "completed"
    item = next(i for i in client.get("/runs/overview").json() if i["run"]["run_id"] == run_id)
    assert item["validation"] == "failed" and item["event_count"] == 16 and item["pending_controls"] == 0


def test_steering_a_live_run_over_the_api(client):
    run_id = client.post("/launchers/sales-report-demo/runs").json()["run_id"]
    r = client.post(f"/runs/{run_id}/messages", json={"text": CORRECTIVE_INSTRUCTION})
    assert r.status_code == 200 and r.json()["kind"] == "message"
    wait_done(client, run_id)
    summary = client.get(f"/runs/{run_id}/summary").json()
    assert summary["validations"][0]["status"] == "succeeded"
    (control,) = client.get(f"/runs/{run_id}/controls").json()
    assert control["delivered_event_id"]
    event = client.get(f"/events/{control['delivered_event_id']}").json()["event"]
    assert event["event_type"] == "user_message" and event["inputs"]["text"] == CORRECTIVE_INSTRUCTION


def test_stopping_a_live_run_over_the_api(client):
    run_id = client.post("/launchers/sales-report-demo/runs").json()["run_id"]
    assert client.post(f"/runs/{run_id}/stop").json()["kind"] == "stop"
    run = wait_done(client, run_id)
    assert run["status"] == "stopped"
    tools = client.get(f"/runs/{run_id}/events", params={"event_type": "tool_call"}).json()
    assert len(tools) < 6
    # controls are refused once the run is over
    r = client.post(f"/runs/{run_id}/messages", json={"text": "hi"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"
    assert client.post(f"/runs/{run_id}/stop").status_code == 409


def test_background_fork_and_errors(client):
    run_id = client.post("/demo/runs").json()["run_id"]  # synchronous, fast (no delay)
    ckpt = next(c for c in client.get(f"/runs/{run_id}/checkpoints").json() if c["boundary_event_name"] == "deduplicate")
    fork = client.post(f"/checkpoints/{ckpt['checkpoint_id']}/fork",
                       json={"instruction": CORRECTIVE_INSTRUCTION, "background": True}).json()
    assert fork["status"] == "running" and fork["parent_run_id"] == run_id
    assert wait_done(client, fork["run_id"])["status"] == "completed"
    assert client.get(f"/runs/{fork['run_id']}/summary").json()["validations"][0]["status"] == "succeeded"

    assert client.post("/launchers/nope/runs").status_code == 400
    assert client.post("/checkpoints/ckpt_missing/fork", json={"background": True}).status_code == 404
    assert client.post("/runs/run_missing/messages", json={"text": "x"}).status_code == 404
