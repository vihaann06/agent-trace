"""End-to-end: agent traced by the SDK -> inspected via API -> diagnosed -> recovered by fork."""

import runpy
from pathlib import Path

from fastapi.testclient import TestClient

from agentrace.debugger.agent import ScriptedDebugger
from agentrace.debugger.tools import DebugToolbox
from agentrace.demo import CORRECTIVE_INSTRUCTION, run_demo
from agentrace.server.app import create_app
from agentrace.storage.home import Store

REPO = Path(__file__).resolve().parents[1]


def test_failure_diagnosis_and_recovery_end_to_end(tmp_path):
    home = tmp_path / "home"

    # 1. The agent runs with its own SDK store (as a separate process would).
    sdk_store = Store.open(home)
    run_id = run_demo(sdk_store)
    original_ws = Path(sdk_store.db.get_run(run_id).workspace_path)
    original_files = {p.relative_to(original_ws): p.read_bytes() for p in original_ws.rglob("*") if p.is_file()}
    sdk_store.close()

    # 2. The server opens the same home independently and sees the full trace.
    with TestClient(create_app(home=home)) as api:
        summary = api.get(f"/runs/{run_id}/summary").json()
        assert summary["run"]["status"] == "completed"
        (validation,) = summary["validations"]
        assert validation["status"] == "failed"

        # 3. Upstream traversal from the failure excludes unrelated work.
        up = api.get(f"/nodes/{validation['event_id']}/dependencies").json()
        labels = " ".join(n["label"] for n in up["nodes"])
        assert "deduplicate" in labels and "summarize_catalog" not in labels

        # 4. Diagnosis through the LLM tool interface (deterministic scripted baseline).
        store = Store.open(home)
        result = ScriptedDebugger(DebugToolbox(store)).diagnose(run_id)
        root = api.get(f"/events/{result.diagnosis.root_cause_event_id}").json()["event"]
        assert root["name"] == "deduplicate" and root["inputs"]["key"] == "customer_id"

        # 5. Fork from the recommended checkpoint with a corrective instruction.
        fork = api.post(
            f"/checkpoints/{result.diagnosis.recommended_checkpoint_id}/fork",
            json={"instruction": CORRECTIVE_INSTRUCTION},
        ).json()
        assert fork["status"] == "completed" and fork["error"] is None
        fork_summary = api.get(f"/runs/{fork['run_id']}/summary").json()
        assert fork_summary["validations"][0]["status"] == "succeeded"
        assert fork_summary["run"]["parent_run_id"] == run_id

        # 6. Both branches remain inspectable; the original is untouched.
        assert api.get(f"/runs/{run_id}/summary").json()["validations"][0]["status"] == "failed"
        assert {p.relative_to(original_ws): p.read_bytes() for p in original_ws.rglob("*") if p.is_file()} == original_files
        reports = {
            rid: api.get(
                f"/artifacts/{next(a['artifact_version_id'] for a in s['final_artifacts'] if a['path'] == 'out/report.md')}/content"
            ).text
            for rid, s in ((run_id, summary), (fork["run_id"], fork_summary))
        }
        assert "Total revenue: $1481.80" in reports[run_id]
        assert "Total revenue: $2191.19" in reports[fork["run_id"]]
        store.close()


def test_example_script_runs(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENTRACE_HOME", str(tmp_path / "home"))
    runpy.run_path(str(REPO / "examples" / "demo_agent.py"), run_name="__main__")
    out = capsys.readouterr().out
    assert "validation failed" in out and "validation succeeded" in out
