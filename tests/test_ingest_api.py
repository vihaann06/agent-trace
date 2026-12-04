import pytest
from fastapi.testclient import TestClient

from agentrace.core.controls import send_message
from agentrace.core.keys import create_key, revoke_key
from agentrace.demo.sales_agent import PROJECT
from agentrace.server.ingest_app import IngestLimits, create_ingest_app
from agentrace.storage.blobs import sha256_bytes
from tests.helpers import record_demo


@pytest.fixture
def created(store):
    return create_key(store, PROJECT)


@pytest.fixture
def client(store):
    with TestClient(create_ingest_app(store=store, limits=IngestLimits(max_batch_bytes=1 << 20,
                                                                        max_blob_bytes=1024))) as c:
        yield c


@pytest.fixture
def auth(created):
    return {"Authorization": f"Bearer {created.secret}"}


def test_health_needs_no_key_but_everything_else_does(client):
    assert client.get("/v1/health").json() == {"status": "ok"}
    for method, path in [("get", "/v1/whoami"), ("post", "/v1/ingest"), ("post", "/v1/blobs/check"),
                         ("put", "/v1/blobs/" + "0" * 64), ("get", "/v1/runs/run_x/controls")]:
        r = getattr(client, method)(path)
        assert r.status_code == 401, path
        assert r.headers["www-authenticate"] == "Bearer"
        assert r.json()["error"]["code"] == "unauthorized"


@pytest.mark.parametrize("header", ["Bearer nope", "Basic abc", "at_live_x", "Bearer "])
def test_bad_credentials_are_rejected(client, header):
    assert client.get("/v1/whoami", headers={"Authorization": header}).status_code == 401


def test_whoami_and_revocation(client, store, created, auth):
    me = client.get("/v1/whoami", headers=auth).json()
    assert (me["key_id"], me["project_id"], me["protocol"]) == (created.key.key_id, PROJECT, 1)
    revoke_key(store, created.key.key_id)
    assert client.get("/v1/whoami", headers=auth).status_code == 401


def test_dashboard_routes_do_not_exist_here(client, auth):
    for path in ["/runs", "/runs/overview", "/launchers", "/health", "/docs", "/openapi.json"]:
        assert client.get(path, headers=auth).status_code == 404, path
    assert client.post("/demo/runs", headers=auth).status_code == 404
    assert client.post("/checkpoints/ckpt_x/fork", headers=auth, json={}).status_code == 404


def test_upload_blobs_then_ingest_a_run(client, store, auth, tmp_path):
    sink = record_demo(tmp_path)
    hashes = sorted(sink.blobs)
    missing = client.post("/v1/blobs/check", headers=auth, json={"hashes": hashes}).json()["missing"]
    assert missing == hashes
    for h in missing:
        r = client.put(f"/v1/blobs/{h}", headers=auth, content=sink.blobs[h])
        assert r.status_code == 200 and r.json() == {"content_hash": h, "size_bytes": len(sink.blobs[h])}
    assert client.post("/v1/blobs/check", headers=auth, json={"hashes": hashes}).json()["missing"] == []

    for batch in sink.batches(50):
        r = client.post("/v1/ingest", headers=auth, content=batch.model_dump_json())
        assert r.status_code == 200, r.text
        assert r.json()["missing_blobs"] == []
    run_id = sink.records[0].data["run_id"]
    assert store.db.get_run(run_id).status.value == "completed"


def test_controls_endpoint(client, store, auth, tmp_path):
    sink = record_demo(tmp_path)
    first = sink.batches(1)[0]  # just the run record, still "running"
    r = client.post("/v1/ingest", headers=auth, content=first.model_dump_json())
    run_id = sink.records[0].data["run_id"]
    assert r.json()["controls"] == {run_id: []}
    control = send_message(store, run_id, "hello")
    pending = client.get(f"/v1/runs/{run_id}/controls", headers=auth).json()
    assert [c["control_id"] for c in pending] == [control.control_id]
    other = create_key(store, "other").secret
    r = client.get(f"/v1/runs/{run_id}/controls", headers={"Authorization": f"Bearer {other}"})
    assert r.status_code == 403


def test_errors_map_to_statuses(client, store, auth, tmp_path):
    sink = record_demo(tmp_path)
    data = b"x" * 10
    assert client.put(f"/v1/blobs/{sha256_bytes(b'y')}", headers=auth, content=data).status_code == 400
    assert client.put(f"/v1/blobs/{sha256_bytes(b'z' * 2000)}", headers=auth, content=b"z" * 2000).status_code == 413
    assert client.post("/v1/ingest", headers=auth, content=b"{not json").status_code == 400
    assert client.post("/v1/ingest", headers=auth, content=b"x" * (2 << 20)).status_code == 413

    other = {"Authorization": f"Bearer {create_key(store, 'other').secret}"}
    r = client.post("/v1/ingest", headers=other, content=sink.batches(10_000)[0].model_dump_json())
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"

    event_only = sink.batches(10_000)[0].model_copy(update={"records": sink.records[3:4]})
    assert client.post("/v1/ingest", headers=auth, content=event_only.model_dump_json()).status_code == 404
