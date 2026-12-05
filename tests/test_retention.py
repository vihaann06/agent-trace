"""Deleting runs (and their forks) and reclaiming unused file snapshots."""

import pytest
from fastapi.testclient import TestClient

from agentrace.cli import main
from agentrace.core.errors import ConflictError
from agentrace.core.queries import TraceQueries
from agentrace.core.replay import fork_from_checkpoint
from agentrace.core.retention import delete_run, gc_blobs
from agentrace.demo import CORRECTIVE_INSTRUCTION, run_demo
from agentrace.server.app import create_app


@pytest.fixture
def parent_and_fork(store):
    run_id = run_demo(store)
    ckpt = next(c for c in TraceQueries(store).list_checkpoints(run_id) if c.boundary_event_name == "deduplicate")
    return run_id, fork_from_checkpoint(store, ckpt.checkpoint_id, CORRECTIVE_INSTRUCTION).run_id


def test_a_run_with_forks_needs_cascade(store, parent_and_fork):
    parent, fork = parent_and_fork
    with pytest.raises(ConflictError):
        delete_run(store, parent)
    assert store.db.get_run(parent) is not None
    deleted = delete_run(store, parent, cascade=True)
    assert set(deleted.run_ids) == {parent, fork}
    for r in (parent, fork):
        assert store.db.get_run(r) is None and store.db.list_events(r) == [] and store.db.list_checkpoints(r) == []
        assert store.db.list_artifact_versions(run_id=r) == []
    assert not (store.workspaces_dir / fork).exists()


def test_deleting_a_fork_keeps_the_parent_and_gc_frees_only_unused_blobs(store, parent_and_fork):
    parent, fork = parent_and_fork
    before = set(store.blobs.all_hashes())
    delete_run(store, fork)
    assert store.db.get_run(parent) is not None
    assert gc_blobs(store, min_age_s=3600).blobs == 0  # everything is younger than an hour
    freed = gc_blobs(store, min_age_s=0)
    after = set(store.blobs.all_hashes())
    assert after == before - (before - store.db.referenced_content_hashes())
    assert freed.blobs == len(before - after)
    TraceQueries(store).get_run_summary(parent)  # the parent's files are all still readable
    for v in store.db.list_artifact_versions(run_id=parent):
        if v.content_hash:
            store.blobs.get(v.content_hash)


@pytest.mark.sqlite_only
def test_api_and_cli(store, parent_and_fork, capsys):
    parent, fork = parent_and_fork
    with TestClient(create_app(store=store)) as c:
        assert c.delete(f"/runs/{parent}").status_code == 409
        assert c.delete(f"/runs/{fork}").json() == {"run_ids": [fork]}
        assert c.delete(f"/runs/{fork}").status_code == 404
    assert main(["--home", str(store.home), "delete-run", parent]) == 0
    assert main(["--home", str(store.home), "gc", "--min-age-hours", "0"]) == 0
    assert "removed" in capsys.readouterr().out


def test_gc_keeps_snapshots_another_database_still_uses(store, tmp_path):
    from agentrace.core.retention import gc_blobs

    kept = store.blobs.put(b"used by a run in the server's Postgres database")
    gone = store.blobs.put(b"used by nobody")
    r = gc_blobs(store, min_age_s=0, also_used={kept})
    assert store.blobs.exists(kept) and not store.blobs.exists(gone) and r.blobs >= 1
