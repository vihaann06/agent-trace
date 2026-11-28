import pytest
from fastapi.testclient import TestClient

from agentrace.demo import CORRECTIVE_INSTRUCTION
from agentrace.server.app import create_app
from agentrace.storage.home import Store


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


@pytest.fixture
def client(home):
    store = Store.open(home)
    with TestClient(create_app(store=store)) as c:
        yield c
    store.close()


@pytest.fixture
def demo_run(client):
    r = client.post("/demo/runs")
    assert r.status_code == 200
    return r.json()["run_id"]


def _events(client, run_id):
    return {e["name"]: e for e in client.get(f"/runs/{run_id}/events").json()}


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and "sales-report-demo" in body["adapters"]


def test_run_inspection_endpoints(client, demo_run):
    runs = client.get("/runs").json()
    assert [r["run_id"] for r in runs] == [demo_run]
    assert client.get(f"/runs/{demo_run}").json()["status"] == "completed"

    summary = client.get(f"/runs/{demo_run}/summary").json()
    assert summary["validations"][0]["status"] == "failed"

    events = client.get(f"/runs/{demo_run}/events").json()
    assert [e["sequence_number"] for e in events] == list(range(len(events)))
    tools = client.get(f"/runs/{demo_run}/events", params={"event_type": "tool_call"}).json()
    assert len(tools) == 6

    graph = client.get(f"/runs/{demo_run}/graph").json()
    node_ids = {n["node_id"] for n in graph["nodes"]}
    assert all(e["source_node_id"] in node_ids and e["target_node_id"] in node_ids for e in graph["edges"])

    ckpts = client.get(f"/runs/{demo_run}/checkpoints").json()
    assert len(ckpts) == 6 and all(c["resumable"] for c in ckpts)

    hits = client.get(f"/runs/{demo_run}/search", params={"q": "customer_id", "event_type": "tool_call"}).json()
    assert "deduplicate" in {h["name"] for h in hits}

    hist = client.get(f"/runs/{demo_run}/files/history", params={"path": "work/deduped.csv"}).json()
    assert [v["producer_name"] for v in hist["versions"]] == ["deduplicate"]


def test_event_artifact_and_slice_endpoints(client, demo_run):
    ev = _events(client, demo_run)
    dedupe = client.get(f"/events/{ev['deduplicate']['event_id']}").json()
    assert [w["path"] for w in dedupe["writes"]] == ["work/deduped.csv"]
    assert dedupe["checkpoint_ids"]

    diff = client.get(f"/events/{ev['deduplicate']['event_id']}/diff").json()
    assert diff["changes"][0]["path"] == "work/deduped.csv" and diff["changes"][0]["diff"]

    up = client.get(f"/nodes/{ev['validate_report']['event_id']}/dependencies").json()
    labels = {n["label"] for n in up["nodes"]}
    assert any("deduplicate" in l for l in labels)
    assert not any("summarize_catalog" in l for l in labels)
    down = client.get(
        f"/nodes/{ev['deduplicate']['event_id']}/dependents", params={"depth": 2}
    ).json()
    assert down["depth_limit"] == 2

    art_id = dedupe["writes"][0]["artifact_version_id"]
    assert client.get(f"/artifacts/{art_id}").json()["path"] == "work/deduped.csv"
    preview = client.get(f"/artifacts/{art_id}/preview").json()
    assert preview["is_text"] and preview["text"].startswith("order_id,")
    raw = client.get(f"/artifacts/{art_id}/content")
    assert raw.headers["content-type"].startswith("text/csv")
    assert raw.content.decode() == preview["text"]


def test_fork_endpoint_creates_passing_branch(client, demo_run):
    ckpt = next(
        c for c in client.get(f"/runs/{demo_run}/checkpoints").json()
        if c["boundary_event_name"] == "deduplicate"
    )
    r = client.post(f"/checkpoints/{ckpt['checkpoint_id']}/fork", json={"instruction": CORRECTIVE_INSTRUCTION})
    assert r.status_code == 200, r.text
    fork = r.json()
    assert fork["status"] == "completed" and fork["parent_run_id"] == demo_run
    assert client.get(f"/runs/{fork['run_id']}/summary").json()["validations"][0]["status"] == "succeeded"
    assert client.get(f"/runs/{demo_run}/summary").json()["validations"][0]["status"] == "failed"
    assert client.get(f"/runs/{demo_run}/summary").json()["child_run_ids"] == [fork["run_id"]]


def test_error_responses(client, demo_run):
    for url in ("/runs/run_missing", "/events/evt_missing", "/artifacts/art_missing", "/checkpoints/ckpt_x"):
        r = client.get(url)
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    ev = _events(client, demo_run)["deduplicate"]["event_id"]
    r = client.get(f"/nodes/{ev}/dependencies", params={"edge_types": "BOGUS"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_request"
    r = client.get(f"/nodes/{ev}/dependencies", params={"depth": -1})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    r = client.post("/checkpoints/ckpt_missing/fork", json={})
    assert r.status_code == 404


def test_stream_emits_update_and_done(client, demo_run):
    with client.stream("GET", f"/runs/{demo_run}/stream") as r:
        body = "".join(r.iter_text())
    assert "event: update" in body and "event: done" in body


def test_persistence_across_server_restart(home):
    store = Store.open(home)
    with TestClient(create_app(store=store)) as c:
        run_id = c.post("/demo/runs").json()["run_id"]
        n_events = len(c.get(f"/runs/{run_id}/events").json())
    store.close()

    with TestClient(create_app(home=home)) as c2:
        assert c2.get(f"/runs/{run_id}").json()["run_id"] == run_id
        assert len(c2.get(f"/runs/{run_id}/events").json()) == n_events
        ckpt = c2.get(f"/runs/{run_id}/checkpoints").json()[0]["checkpoint_id"]
        assert c2.post(f"/checkpoints/{ckpt}/fork", json={}).json()["status"] == "completed"


def test_load_adapter_modules(monkeypatch):
    from agentrace.core.replay import registered_adapters
    from agentrace.server.app import load_adapter_modules

    assert load_adapter_modules("") == []
    monkeypatch.setenv("AGENTRACE_ADAPTER_MODULES", " agentrace.demo , ")
    assert load_adapter_modules() == ["agentrace.demo"]
    assert "sales-report-demo" in registered_adapters()
