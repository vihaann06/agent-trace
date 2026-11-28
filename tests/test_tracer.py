import pytest

from agentrace.core.artifacts import UnsafePathError
from agentrace.models import (
    ChangeType,
    EdgeType,
    EventStatus,
    EventType,
    RunStatus,
)
from tests.conftest import edges_of


def _tools(trace):
    @trace.tool
    def write_file(path, content):
        trace.record_write(path)
        p = trace.workspace / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return {"bytes": len(content)}

    @trace.tool
    def read_file(path):
        trace.record_read(path)
        return (trace.workspace / path).read_text()

    @trace.tool
    def delete_file(path):
        (trace.workspace / path).unlink()

    @trace.model
    def call_model(messages):
        return {"content": f"saw {len(messages)} messages"}

    return write_file, read_file, delete_file, call_model


def test_events_recorded_in_order_with_inputs_and_outputs(trace, store):
    write_file, read_file, _, call_model = _tools(trace)
    with trace.run(task="demo") as run:
        call_model([{"role": "user", "content": "hi"}])
        write_file("a.txt", "hello")
    events = store.db.list_events(run.run_id)
    assert [(e.sequence_number, e.event_type, e.name) for e in events] == [
        (0, EventType.AGENT_START, "main"),
        (1, EventType.MODEL_CALL, "call_model"),
        (2, EventType.TOOL_CALL, "write_file"),
        (3, EventType.AGENT_END, "main"),
    ]
    tool = events[2]
    assert tool.inputs == {"path": "a.txt", "content": "hello"}
    assert tool.outputs == {"bytes": 5}
    assert tool.status is EventStatus.SUCCEEDED and tool.completed_at is not None
    assert tool.parent_event_id == events[0].event_id
    assert store.db.get_run(run.run_id).status is RunStatus.COMPLETED


def test_failed_tool_is_recorded_and_exception_propagates(trace, store):
    @trace.tool
    def explode(x):
        raise ValueError("bad input")

    with pytest.raises(ValueError, match="bad input"):
        with trace.run(task="t") as run:
            explode(1)
    ev = [e for e in store.db.list_events(run.run_id) if e.name == "explode"][0]
    assert ev.status is EventStatus.FAILED
    assert "ValueError: bad input" in ev.error
    stored = store.db.get_run(run.run_id)
    assert stored.status is RunStatus.FAILED and "bad input" in stored.error


def test_caught_tool_failure_does_not_fail_run(trace, store):
    @trace.tool
    def explode():
        raise RuntimeError("x")

    with trace.run(task="t") as run:
        try:
            explode()
        except RuntimeError:
            pass
    assert store.db.get_run(run.run_id).status is RunStatus.COMPLETED


def test_artifact_create_modify_delete_linked_to_producer(trace, store):
    write_file, _, delete_file, _ = _tools(trace)
    with trace.run(task="t") as run:
        write_file("out/r.txt", "v1")
        write_file("out/r.txt", "v2")
        delete_file("out/r.txt")
    versions = store.db.list_artifact_versions(run_id=run.run_id, path="out/r.txt")
    assert [v.change_type for v in versions] == [
        ChangeType.CREATED, ChangeType.MODIFIED, ChangeType.DELETED,
    ]
    events = {e.name + str(e.sequence_number): e for e in store.db.list_events(run.run_id)}
    producers = [v.produced_by_event_id for v in versions]
    assert producers == [events["write_file1"].event_id, events["write_file2"].event_id, events["delete_file3"].event_id]
    assert store.blobs.get(versions[0].content_hash) == b"v1"
    assert store.blobs.get(versions[1].content_hash) == b"v2"
    assert versions[2].content_hash is None
    wrote = edges_of(store, run.run_id, EdgeType.WROTE)
    assert {(e.source_node_id, e.target_node_id) for e in wrote} == {
        (v.produced_by_event_id, v.artifact_version_id) for v in versions
    }


def test_baseline_and_explicit_read_dependency(trace, store, workspace):
    (workspace / "src.csv").write_text("a,b\n1,2\n")
    write_file, read_file, _, _ = _tools(trace)
    with trace.run(task="t") as run:
        read_file("src.csv")
        write_file("src.csv", "changed")
        read_file("src.csv")
    versions = store.db.list_artifact_versions(run_id=run.run_id, path="src.csv")
    assert [v.change_type for v in versions] == [ChangeType.BASELINE, ChangeType.MODIFIED]
    reads = edges_of(store, run.run_id, EdgeType.READ_FROM)
    events = store.db.list_events(run.run_id)
    first_read, second_read = [e for e in events if e.name == "read_file"]
    # each read links to the exact version it saw; direction artifact -> event
    assert [(r.source_node_id, r.target_node_id) for r in reads] == [
        (versions[0].artifact_version_id, first_read.event_id),
        (versions[1].artifact_version_id, second_read.event_id),
    ]
    assert reads[0].metadata["evidence"] == "declared_read"


def test_scans_do_not_invent_reads(trace, store, workspace):
    (workspace / "src.csv").write_text("x")

    @trace.tool
    def sneaky_read():
        return (trace.workspace / "src.csv").read_text()  # no record_read

    with trace.run(task="t") as run:
        sneaky_read()
    assert edges_of(store, run.run_id, EdgeType.READ_FROM) == []


def test_identical_rewrite_creates_new_version_same_hash(trace, store):
    write_file, _, _, _ = _tools(trace)
    with trace.run(task="t") as run:
        write_file("a.txt", "same")
        write_file("a.txt", "same")
    v1, v2 = store.db.list_artifact_versions(run_id=run.run_id, path="a.txt")
    assert v1.content_hash == v2.content_hash
    assert v1.artifact_version_id != v2.artifact_version_id
    assert v2.change_type is ChangeType.REWRITTEN
    assert v1.produced_by_event_id != v2.produced_by_event_id


def test_unattributed_change_between_events(trace, store, workspace):
    write_file, read_file, _, _ = _tools(trace)
    with trace.run(task="t") as run:
        write_file("a.txt", "1")
        (workspace / "a.txt").write_text("edited by hand")
        read_file("a.txt")
    versions = store.db.list_artifact_versions(run_id=run.run_id, path="a.txt")
    assert versions[-1].change_type is ChangeType.MODIFIED
    assert versions[-1].produced_by_event_id is None
    read = edges_of(store, run.run_id, EdgeType.READ_FROM)[0]
    assert read.source_node_id == versions[-1].artifact_version_id


def test_context_edges_follow_loop_convention(trace, store):
    write_file, _, _, call_model = _tools(trace)
    with trace.run(task="t") as run:
        call_model([])
        write_file("a.txt", "x")
        call_model([])
    events = store.db.list_events(run.run_id)
    m1, tool, m2 = events[1], events[2], events[3]
    invoked = edges_of(store, run.run_id, EdgeType.INVOKED)
    result = edges_of(store, run.run_id, EdgeType.TOOL_RESULT)
    assert [(e.source_node_id, e.target_node_id) for e in invoked] == [(m1.event_id, tool.event_id)]
    assert [(e.source_node_id, e.target_node_id) for e in result] == [(tool.event_id, m2.event_id)]
    assert invoked[0].metadata["evidence"] == "loop_convention"
    seq = edges_of(store, run.run_id, EdgeType.SEQUENTIAL)
    assert len(seq) == len(events) - 1


class CounterAgent:
    def __init__(self):
        self.state = {"step": 0}

    def save_state(self):
        return dict(self.state)

    def restore_state(self, state):
        self.state = dict(state)

    def resume(self, instruction=None):
        pass


def test_checkpoint_before_each_tool_call(trace, store, workspace):
    (workspace / "base.txt").write_text("base")
    write_file, _, _, call_model = _tools(trace)
    agent = CounterAgent()
    with trace.run(task="t", adapter=agent) as run:
        for i in range(3):
            agent.state["step"] = i
            call_model([])
            write_file(f"f{i}.txt", str(i))
    ckpts = store.db.list_checkpoints(run.run_id)
    assert len(ckpts) == 3
    tool_events = [e for e in store.db.list_events(run.run_id) if e.event_type is EventType.TOOL_CALL]
    for i, (ck, ev) in enumerate(zip(ckpts, tool_events)):
        assert ck.boundary_event_id == ev.event_id
        assert ck.position.value == "before"
        assert ck.sequence_number == ev.sequence_number
        assert ck.agent_state == {"step": i}
        # manifest reflects workspace *before* the tool wrote f{i}.txt
        assert set(ck.workspace_manifest.entries) == {"base.txt"} | {f"f{j}.txt" for j in range(i)}


def test_ignored_and_unsafe_paths(trace, store, workspace):
    (workspace / ".env").write_text("SECRET=1")

    @trace.tool
    def read_secret():
        trace.record_read(".env")

    @trace.tool
    def escape():
        trace.record_read("../outside.txt")

    with trace.run(task="t") as run:
        read_secret()
        with pytest.raises(UnsafePathError):
            escape()
    assert edges_of(store, run.run_id, EdgeType.READ_FROM) == []
    assert store.db.list_artifact_versions(run_id=run.run_id, path=".env") == []


def test_subagent_spawned_and_returned(trace, store):
    write_file, _, _, call_model = _tools(trace)

    @trace.tool
    def delegate():
        with trace.agent("researcher"):
            call_model([])
            write_file("notes.txt", "n")
        return "done"

    with trace.run(task="t") as run:
        call_model([])
        delegate()
    events = store.db.list_events(run.run_id)
    by_name = {}
    for e in events:
        by_name.setdefault((e.event_type, e.name), []).append(e)
    deleg = by_name[(EventType.TOOL_CALL, "delegate")][0]
    child_start = by_name[(EventType.AGENT_START, "researcher")][0]
    child_end = by_name[(EventType.AGENT_END, "researcher")][0]
    child_write = by_name[(EventType.TOOL_CALL, "write_file")][0]
    assert child_start.agent_id == child_write.agent_id == "researcher#1"
    spawned = edges_of(store, run.run_id, EdgeType.SPAWNED)
    returned = edges_of(store, run.run_id, EdgeType.RETURNED)
    assert [(e.source_node_id, e.target_node_id) for e in spawned] == [(deleg.event_id, child_start.event_id)]
    assert [(e.source_node_id, e.target_node_id) for e in returned] == [(child_end.event_id, deleg.event_id)]
    # the child's write is attributed to the child's tool event, not to delegate
    v = store.db.list_artifact_versions(run_id=run.run_id, path="notes.txt")[0]
    assert v.produced_by_event_id == child_write.event_id


def test_untraced_passthrough(trace):
    write_file, _, _, _ = _tools(trace)
    assert write_file("x.txt", "abc") == {"bytes": 3}
