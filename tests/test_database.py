import sqlite3

import pytest

from agentrace.models import (
    ArtifactVersion,
    ChangeType,
    Edge,
    EdgeType,
    Event,
    EventStatus,
    EventType,
    Run,
    RunStatus,
    new_id,
    utcnow,
)
from agentrace.storage.database import Database


def _run(db: Database, **kw) -> Run:
    run = Run(
        run_id=new_id("run"),
        project_id="p",
        task="t",
        started_at=utcnow(),
        workspace_path="/tmp/ws",
        **kw,
    )
    db.insert_run(run)
    return run


def _event(db: Database, run_id: str, seq: int, **kw) -> Event:
    ev = Event(
        event_id=new_id("evt"),
        run_id=run_id,
        agent_id="main",
        sequence_number=seq,
        event_type=kw.pop("event_type", EventType.TOOL_CALL),
        name=kw.pop("name", f"e{seq}"),
        started_at=utcnow(),
        **kw,
    )
    db.insert_event(ev)
    return ev


def test_event_recording_and_ordering(tmp_path):
    db = Database(tmp_path / "a.db")
    run = _run(db)
    # insert out of order; retrieval must be by sequence number
    for seq in (2, 0, 1):
        _event(db, run.run_id, seq, inputs={"seq": seq, "nested": [1, {"x": None}]})
    events = db.list_events(run.run_id)
    assert [e.sequence_number for e in events] == [0, 1, 2]
    assert events[0].inputs == {"seq": 0, "nested": [1, {"x": None}]}
    assert db.next_sequence_number(run.run_id) == 3
    assert [e.sequence_number for e in db.list_events(run.run_id, after_sequence=0)] == [1, 2]


def test_event_update_and_run_update(tmp_path):
    db = Database(tmp_path / "a.db")
    run = _run(db)
    ev = _event(db, run.run_id, 0)
    ev.status = EventStatus.FAILED
    ev.error = "boom"
    ev.outputs = {"ok": False}
    db.save_event(ev)
    got = db.get_event(ev.event_id)
    assert got.status is EventStatus.FAILED and got.error == "boom" and got.outputs == {"ok": False}

    run.status = RunStatus.COMPLETED
    run.completed_at = utcnow()
    db.save_run(run)
    assert db.get_run(run.run_id).status is RunStatus.COMPLETED


def test_persistence_across_reopen(tmp_path):
    path = tmp_path / "a.db"
    db = Database(path)
    run = _run(db)
    ev = _event(db, run.run_id, 0)
    av = ArtifactVersion(
        artifact_version_id=new_id("art"),
        run_id=run.run_id,
        path="x.txt",
        content_hash="0" * 64,
        size_bytes=1,
        media_type="text/plain",
        change_type=ChangeType.CREATED,
        produced_by_event_id=ev.event_id,
        created_at=utcnow(),
    )
    db.insert_artifact_version(av)
    db.insert_edge(
        Edge(
            edge_id=new_id("edge"),
            run_id=run.run_id,
            source_node_id=ev.event_id,
            target_node_id=av.artifact_version_id,
            edge_type=EdgeType.WROTE,
            metadata={"evidence": "workspace_diff"},
            created_at=utcnow(),
        )
    )
    db.close()

    db2 = Database(path)
    assert db2.get_run(run.run_id).task == "t"
    assert db2.get_event(ev.event_id).name == "e0"
    assert db2.get_artifact_version(av.artifact_version_id) == av
    edges = db2.list_edges([run.run_id])
    assert len(edges) == 1 and edges[0].edge_type is EdgeType.WROTE
    assert db2.list_artifact_versions(produced_by_event_id=ev.event_id) == [av]


def test_run_lineage(tmp_path):
    db = Database(tmp_path / "a.db")
    root = _run(db)
    child = _run(db, parent_run_id=root.run_id)
    grandchild = _run(db, parent_run_id=child.run_id)
    assert [r.run_id for r in db.run_lineage(grandchild.run_id)] == [
        grandchild.run_id,
        child.run_id,
        root.run_id,
    ]


# ------------------------------------------------------------ idempotent writes


def _new_run() -> Run:
    return Run(run_id=new_id("run"), project_id="p", task="t", started_at=utcnow(), workspace_path="/w")


def _new_event(run_id: str, seq: int = 0) -> Event:
    return Event(event_id=new_id("evt"), run_id=run_id, agent_id="main", sequence_number=seq,
                 event_type=EventType.TOOL_CALL, name=f"e{seq}", started_at=utcnow())


def test_write_run_and_event_are_upserts(tmp_path):
    db = Database(tmp_path / "a.db")
    run = _new_run()
    db.write_run(run)
    db.write_run(run)  # repeat: no error, still one row
    assert [r.run_id for r in db.list_runs()] == [run.run_id]

    ev = _new_event(run.run_id)
    db.write_event(ev)
    ev.status, ev.outputs = EventStatus.SUCCEEDED, {"ok": True}
    db.write_event(ev)
    got = db.get_event(ev.event_id)
    assert got.status is EventStatus.SUCCEEDED and got.outputs == {"ok": True}


def test_write_never_reverts_finished_to_running(tmp_path):
    db = Database(tmp_path / "a.db")
    run = _new_run()
    started = run.model_copy()
    run.status, run.completed_at = RunStatus.COMPLETED, utcnow()
    db.write_run(run)
    db.write_run(started)  # a stale copy arriving late
    assert db.get_run(run.run_id).status is RunStatus.COMPLETED

    ev = _new_event(run.run_id)
    running = ev.model_copy()
    ev.status = EventStatus.FAILED
    db.write_event(ev)
    db.write_event(running)
    assert db.get_event(ev.event_id).status is EventStatus.FAILED


def test_immutable_writes_ignore_repeats(tmp_path):
    db = Database(tmp_path / "a.db")
    run = _new_run()
    db.write_run(run)
    av = ArtifactVersion(artifact_version_id=new_id("art"), run_id=run.run_id, path="x", content_hash="0" * 64,
                         size_bytes=1, media_type="text/plain", change_type=ChangeType.CREATED, created_at=utcnow())
    edge = Edge(edge_id=new_id("edge"), run_id=run.run_id, source_node_id="a", target_node_id="b",
                edge_type=EdgeType.SEQUENTIAL, created_at=utcnow())
    for _ in range(2):
        db.write_artifact_version(av)
        db.write_edge(edge)
    assert db.list_artifact_versions(run_id=run.run_id) == [av]
    assert len(db.list_edges([run.run_id])) == 1


def test_transaction_rolls_back_everything_on_error(tmp_path):
    db = Database(tmp_path / "a.db")
    run = _new_run()
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction():
            db.write_run(run)
            db.write_event(_new_event("run_missing"))  # violates the runs foreign key
    assert db.get_run(run.run_id) is None

    with db.transaction():
        with db.transaction():  # nested blocks join the outer one
            db.write_run(run)
        db.write_event(_new_event(run.run_id))
    assert len(db.list_events(run.run_id)) == 1


def test_write_event_never_moves_an_event_to_another_run(tmp_path):
    db = Database(tmp_path / "a.db")
    a, b = _new_run(), _new_run()
    db.write_run(a)
    db.write_run(b)
    ev = _new_event(a.run_id)
    db.write_event(ev)
    db.write_event(ev.model_copy(update={"run_id": b.run_id, "name": "moved"}))
    assert db.get_event(ev.event_id) == ev
