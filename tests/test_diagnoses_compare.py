"""Diagnosing a run from the dashboard, and comparing a fork with its original."""

import pytest
from fastapi.testclient import TestClient

from agentrace.core import diagnoses
from agentrace.core.queries import TraceQueries
from agentrace.core.replay import fork_from_checkpoint
from agentrace.demo import CORRECTIVE_INSTRUCTION, run_demo
from agentrace.server.app import create_app
from tests.test_debugger import FakeClient, _block


@pytest.fixture
def failed(store):
    return run_demo(store)


def _dedupe(store, run_id):
    return next(e for e in store.db.list_events(run_id) if e.name == "deduplicate")


def test_diagnosis_runs_in_the_background_and_is_kept(store, failed):
    dedupe = _dedupe(store, failed)
    seen = {}

    def submit(req):
        seen["tools"] = [t["name"] for t in req["tools"]]
        return [_block(type="tool_use", id="t1", name="submit_diagnosis", input={
            "root_cause_event_id": dedupe.event_id, "explanation": "Deduplicated on customer_id.",
            "evidence_event_ids": [dedupe.event_id], "affected_artifact_ids": [],
            "recommended_checkpoint_id": None, "confidence": "high"})], "tool_use"

    app = create_app(store=store)
    app.state.diagnosis_client_factory = lambda: FakeClient([submit])
    with TestClient(app) as c:
        assert c.get(f"/runs/{failed}/diagnosis").json() is None
        started = c.post(f"/runs/{failed}/diagnosis").json()
        assert started["status"] == "running"
        diagnoses.wait(failed)
        job = c.get(f"/runs/{failed}/diagnosis").json()
    assert "fork_checkpoint" not in seen["tools"]  # read-only
    assert job["status"] == "done" and job["root_cause_event_id"] == dedupe.event_id and job["confidence"] == "high"
    ckpt = store.db.get_checkpoint(job["recommended_checkpoint_id"])
    assert ckpt.boundary_event_id == dedupe.event_id  # derived: the checkpoint just before the root cause
    assert "Deduplicated on customer_id." in job["suggested_instruction"]
    assert diagnoses.get(store, failed).status == "done"  # kept on disk for a restarted server
    assert (store.home / "diagnoses" / f"{failed}.json").is_file()


def test_diagnosis_without_claude_configured_is_a_clear_400(store, failed, monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # no .env here
    with TestClient(create_app(store=store)) as c:
        r = c.post(f"/runs/{failed}/diagnosis")
    assert r.status_code == 400 and "OPENROUTER_API_KEY" in r.json()["error"]["message"]


def test_failed_debugger_call_is_reported_on_the_job(store, failed):
    def boom(req):
        raise RuntimeError("model unavailable")

    diagnoses.start(store, failed, client_factory=lambda: FakeClient([boom]))
    diagnoses.wait(failed)
    job = diagnoses.get(store, failed)
    assert job.status == "failed" and "model unavailable" in job.error


def test_compare_fork_with_original(store, failed):
    ckpt = next(c for c in TraceQueries(store).list_checkpoints(failed) if c.boundary_event_name == "deduplicate")
    fork = fork_from_checkpoint(store, ckpt.checkpoint_id, CORRECTIVE_INSTRUCTION)
    with TestClient(create_app(store=store)) as c:
        cmp = c.get(f"/runs/{fork.run_id}/compare").json()
        not_fork = c.get(f"/runs/{failed}/compare")
    assert not_fork.status_code == 400
    assert cmp["parent_run_id"] == failed and cmp["checkpoint_id"] == ckpt.checkpoint_id
    assert cmp["original"]["passed"] is False and cmp["fork"]["passed"] is True
    assert cmp["instruction"] == CORRECTIVE_INSTRUCTION
    assert cmp["original"]["steps"][0]["sequence_number"] >= cmp["fork_sequence_number"]
    assert cmp["files"] and all(f["diff"].startswith("--- original/") for f in cmp["files"])
