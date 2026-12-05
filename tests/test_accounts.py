"""Accounts: Supabase sessions on the dashboard API, and each user seeing only their own data."""

from __future__ import annotations

import time
import uuid

import jwt
import pytest
from fastapi.testclient import TestClient

from agentrace.demo.sales_agent import CORRECTIVE_INSTRUCTION, PROJECT
from agentrace.server.app import create_app
from agentrace.server.auth import AuthConfig
from agentrace.server.ingest_app import create_ingest_app
from tests.helpers import record_demo

SUPABASE = "https://example-ref.supabase.co"
SECRET = "test-jwt-secret-at-least-32-bytes-long"
ALICE, BOB = str(uuid.uuid4()), str(uuid.uuid4())


def token(user_id: str, email: str = "user@example.com", *, secret: str = SECRET, aud: str = "authenticated",
          role: str = "authenticated", exp_in: float = 3600, issuer: str = f"{SUPABASE}/auth/v1") -> str:
    claims = {"sub": user_id, "email": email, "aud": aud, "role": role, "iss": issuer,
              "exp": int(time.time() + exp_in), "user_metadata": {"display_name": email.split("@")[0].title()}}
    return jwt.encode(claims, secret, algorithm="HS256")


def bearer(user_id: str, email: str = "user@example.com") -> dict[str, str]:
    return {"Authorization": f"Bearer {token(user_id, email)}"}


@pytest.fixture
def app(store):
    return create_app(store=store, auth=AuthConfig(supabase_url=SUPABASE, jwt_secret=SECRET))


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def alice_run(client):
    r = client.post("/demo/runs", headers=bearer(ALICE))
    assert r.status_code == 200, r.text
    return r.json()["run_id"]


def test_sign_in_is_required_except_health(client):
    assert client.get("/health").status_code == 200
    for path in ["/me", "/agents", "/runs", "/runs/overview", "/launchers", "/runs/run_x/summary"]:
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.json()["error"]["code"] == "unauthorized"
    assert client.post("/demo/runs").status_code == 401


@pytest.mark.parametrize("bad", [
    token(ALICE, secret="another-secret-that-is-long-enough-123"),
    token(ALICE, exp_in=-60),
    token(ALICE, aud="somebody-else"),
    token(ALICE, role="anon"),
    token(ALICE, issuer="https://other.supabase.co/auth/v1"),
    "not-a-jwt",
])
def test_bad_sessions_are_rejected(client, bad):
    assert client.get("/agents", headers={"Authorization": f"Bearer {bad}"}).status_code == 401


def test_me(client):
    me = client.get("/me", headers=bearer(ALICE, "alice@example.com")).json()
    assert me == {"name": "Alice", "mode": "accounts", "user_id": ALICE, "email": "alice@example.com"}


def test_agents_are_private(client, store):
    r = client.post("/agents", headers=bearer(ALICE), json={"name": "Support bot"})
    assert r.status_code == 200, r.text
    agent_id = r.json()["summary"]["agent"]["agent_id"]
    assert r.json()["summary"]["agent"]["owner_id"] == ALICE
    assert store.db.get_api_key(r.json()["summary"]["active_key"]["key_id"]).owner_id == ALICE

    assert [a["agent"]["agent_id"] for a in client.get("/agents", headers=bearer(ALICE)).json()] == [agent_id]
    assert client.get("/agents", headers=bearer(BOB)).json() == []
    for method, path in [("get", f"/agents/{agent_id}"), ("delete", f"/agents/{agent_id}"),
                         ("post", f"/agents/{agent_id}/keys")]:
        r = getattr(client, method)(path, headers=bearer(BOB))
        assert r.status_code == 404, path
        assert r.json()["error"]["message"] == f"agent not found: {agent_id}"
    assert client.get(f"/agents/{agent_id}", headers=bearer(ALICE)).status_code == 200


def test_runs_started_from_the_dashboard_belong_to_whoever_started_them(client, store, alice_run):
    assert store.db.run_owner(alice_run) == ALICE
    assert [i["run"]["run_id"] for i in client.get("/runs/overview", headers=bearer(ALICE)).json()] == [alice_run]
    assert client.get("/runs/overview", headers=bearer(BOB)).json() == []
    assert client.get("/runs", headers=bearer(BOB)).json() == []


def test_another_users_run_is_not_found_anywhere(client, store, alice_run):
    events = client.get(f"/runs/{alice_run}/events", headers=bearer(ALICE)).json()
    event_id = events[1]["event_id"]
    version = store.db.list_artifact_versions(run_id=alice_run)[0].artifact_version_id
    checkpoint = store.db.list_checkpoints(alice_run)[0].checkpoint_id
    reads = [f"/runs/{alice_run}", f"/runs/{alice_run}/summary", f"/runs/{alice_run}/events",
             f"/runs/{alice_run}/search?q=x", f"/runs/{alice_run}/graph", f"/runs/{alice_run}/checkpoints",
             f"/runs/{alice_run}/files/history?path=report.md", f"/runs/{alice_run}/controls",
             f"/runs/{alice_run}/compare", f"/runs/{alice_run}/diagnosis", f"/runs/{alice_run}/stream",
             f"/events/{event_id}", f"/events/{event_id}/diff", f"/nodes/{event_id}/dependencies",
             f"/nodes/{event_id}/dependents", f"/artifacts/{version}", f"/artifacts/{version}/preview",
             f"/artifacts/{version}/content", f"/checkpoints/{checkpoint}"]
    for path in reads:
        assert client.get(path, headers=bearer(ALICE)).status_code != 404, path
        r = client.get(path, headers=bearer(BOB))
        assert r.status_code == 404, path
        assert r.json()["error"]["code"] == "not_found"
    writes = [("post", f"/runs/{alice_run}/messages", {"text": "hi"}), ("post", f"/runs/{alice_run}/stop", None),
              ("post", f"/runs/{alice_run}/diagnosis", None), ("delete", f"/runs/{alice_run}", None),
              ("post", f"/checkpoints/{checkpoint}/fork", {"instruction": "x"})]
    for method, path, body in writes:
        kwargs = {"json": body} if body is not None else {}
        assert getattr(client, method)(path, headers=bearer(BOB), **kwargs).status_code == 404, path
    assert store.db.get_run(alice_run) is not None
    assert store.db.child_run_ids(alice_run) == []


@pytest.mark.parametrize("background", [False, True])
def test_forks_belong_to_the_forker(client, store, alice_run, background):
    checkpoint = next(c for c in client.get(f"/runs/{alice_run}/checkpoints", headers=bearer(ALICE)).json()
                      if c["boundary_event_name"] == "deduplicate")["checkpoint_id"]
    r = client.post(f"/checkpoints/{checkpoint}/fork", headers=bearer(ALICE),
                    json={"instruction": CORRECTIVE_INSTRUCTION, "background": background})
    assert r.status_code == 200, r.text
    fork = r.json()["run_id"]
    assert store.db.run_owner(fork) == ALICE
    assert client.get(f"/runs/{fork}/summary", headers=bearer(BOB)).status_code == 404
    assert client.get(f"/runs/{alice_run}/summary", headers=bearer(ALICE)).json()["child_run_ids"] == [fork]


def test_stream_and_downloads_accept_the_token_in_the_url(client, store, alice_run):
    version = store.db.list_artifact_versions(run_id=alice_run)[0].artifact_version_id
    alice, bob = token(ALICE), token(BOB)
    assert client.get(f"/artifacts/{version}/content?access_token={alice}").status_code == 200
    assert client.get(f"/artifacts/{version}/content?access_token={bob}").status_code == 404
    with client.stream("GET", f"/runs/{alice_run}/stream?access_token={alice}") as r:
        assert r.status_code == 200
    # nowhere else
    assert client.get(f"/runs/{alice_run}/summary?access_token={alice}").status_code == 401


def test_runs_sent_with_an_agents_key_belong_to_the_agents_owner(client, store, tmp_path):
    created = client.post("/agents", headers=bearer(ALICE), json={"name": "Sales report"}).json()
    project = created["summary"]["agent"]["project_id"]
    sink = record_demo(tmp_path, project=project)
    with TestClient(create_ingest_app(store=store)) as ingest:
        auth = {"Authorization": f"Bearer {created['api_key']}"}
        for h, data in sink.blobs.items():
            assert ingest.put(f"/v1/blobs/{h}", headers=auth, content=data).status_code == 200
        for batch in sink.batches(40):
            assert ingest.post("/v1/ingest", headers=auth, content=batch.model_dump_json()).status_code == 200
    run_id = sink.records[0].data["run_id"]
    assert store.db.run_owner(run_id) == ALICE

    agent_id = created["summary"]["agent"]["agent_id"]
    summary = client.get(f"/agents/{agent_id}", headers=bearer(ALICE)).json()["summary"]
    assert (summary["status"], summary["run_count"]) == ("connected", 1)
    items = client.get(f"/runs/overview?project_id={project}", headers=bearer(ALICE)).json()
    assert [i["run"]["run_id"] for i in items] == [run_id] and items[0]["remote"]["key_name"] == "Sales report"
    assert client.get(f"/runs/overview?project_id={project}", headers=bearer(BOB)).json() == []
    assert client.get(f"/runs/{run_id}/events", headers=bearer(BOB)).status_code == 404


def test_same_project_name_for_two_users_stays_separate(client, store):
    """Launcher runs use a fixed project id; one user's runs never show up under another's agent."""
    bob_run = client.post("/demo/runs", headers=bearer(BOB)).json()["run_id"]
    created = client.post("/agents", headers=bearer(ALICE), json={"name": PROJECT}).json()
    agent = created["summary"]["agent"]
    assert agent["project_id"] != PROJECT  # taken by Bob's runs, so Alice's agent gets its own
    assert created["summary"]["run_count"] == 0
    assert [i["run"]["run_id"] for i in client.get("/runs/overview", headers=bearer(BOB)).json()] == [bob_run]


def test_serving_postgres_needs_accounts():
    from agentrace.server.serve import Listener, ServeError, serve

    with pytest.raises(ServeError, match="AGENTRACE_SUPABASE_URL"):
        serve(Listener("127.0.0.1", 0), database_url="postgresql://nobody@localhost/none")


def test_tokens_signed_with_the_projects_published_keys(store, monkeypatch):
    """Supabase projects sign sessions with an asymmetric key (ES256) published as a JWKS."""
    import json

    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private.public_key()))
    jwk.update(kid="key-1", alg="ES256", use="sig")
    fetched = []
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: fetched.append(self.uri) or {"keys": [jwk]})

    app = create_app(store=store, auth=AuthConfig(supabase_url=SUPABASE))
    claims = {"sub": ALICE, "aud": "authenticated", "role": "authenticated", "iss": f"{SUPABASE}/auth/v1",
              "exp": int(time.time() + 600), "email": "alice@example.com"}
    good = jwt.encode(claims, private, algorithm="ES256", headers={"kid": "key-1"})
    other = jwt.encode(claims, ec.generate_private_key(ec.SECP256R1()), algorithm="ES256", headers={"kid": "key-1"})
    with TestClient(app) as c:
        assert c.get("/me", headers={"Authorization": f"Bearer {good}"}).json()["user_id"] == ALICE
        assert c.get("/me", headers={"Authorization": f"Bearer {other}"}).status_code == 401
        assert c.get("/me", headers={"Authorization": f"Bearer {token(ALICE)}"}).status_code == 401  # HS256 refused
    assert fetched[0] == f"{SUPABASE}/auth/v1/.well-known/jwks.json"
