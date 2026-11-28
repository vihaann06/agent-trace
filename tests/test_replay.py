import os

import pytest

from agentrace.core.checkpoints import restore_workspace, verify_workspace
from agentrace.core.errors import InvalidRequestError
from agentrace.core.queries import TraceQueries
from agentrace.core.replay import fork_from_checkpoint, register_adapter
from agentrace.models import ChangeType, EdgeType, EventType, RunStatus
from agentrace.sdk.tracer import AgenTrace
from tests.conftest import edges_of

BINARY = bytes(range(256)) * 4


class TinyAgent:
    """Three-step agent: write a.txt, delete base.bin, write b.txt.

    The (fake) model chooses the content's case; an instruction mentioning
    "upper" changes its decision. A pending action is re-planned on resume.
    """

    def __init__(self, trace: AgenTrace):
        self.trace = trace
        self.state = {"step": 0, "instructions": [], "pending": None}

        @trace.model
        def plan(step, instructions):
            upper = any("upper" in i.lower() for i in instructions)
            return {"step": step, "case": "upper" if upper else "lower"}

        @trace.tool
        def write(path, content):
            trace.record_write(path)
            (trace.workspace / path).write_text(content)

        @trace.tool
        def delete(path):
            (trace.workspace / path).unlink()

        self.plan, self.write, self.delete = plan, write, delete

    def save_state(self):
        return dict(self.state, instructions=list(self.state["instructions"]))

    def restore_state(self, state):
        self.state = dict(state, instructions=list(state["instructions"]))

    def resume(self, instruction=None):
        if instruction:
            self.state["instructions"].append(instruction)
        self.state["pending"] = None  # re-plan instead of replaying the pending call
        self.loop()

    def loop(self):
        while self.state["step"] < 3:
            decision = self.plan(self.state["step"], self.state["instructions"])
            text = "content" if decision["case"] == "lower" else "CONTENT"
            action = [
                ("write", {"path": "a.txt", "content": f"a {text}"}),
                ("delete", {"path": "base.bin"}),
                ("write", {"path": "b.txt", "content": f"b {text}"}),
            ][self.state["step"]]
            self.state["pending"] = action
            getattr(self, action[0])(**action[1])
            self.state["pending"] = None
            self.state["step"] += 1


register_adapter("tiny-test-agent", TinyAgent)


@pytest.fixture
def original(trace, store, workspace):
    (workspace / "base.bin").write_bytes(BINARY)
    os.chmod(workspace / "base.bin", 0o600)
    (workspace / "keep.txt").write_text("keep")
    agent = TinyAgent(trace)
    with trace.run(task="tiny", adapter=agent, adapter_name="tiny-test-agent") as run:
        agent.loop()
    ckpts = store.db.list_checkpoints(run.run_id)
    assert len(ckpts) == 3
    return run, ckpts


def test_restore_is_byte_exact_and_respects_time(original, store, tmp_path):
    run, ckpts = original
    before_delete = ckpts[1]
    target = restore_workspace(store, before_delete.workspace_manifest, tmp_path / "r1")
    # deleted-after-checkpoint file comes back, byte-for-byte, with its mode
    assert (target / "base.bin").read_bytes() == BINARY
    assert (os.stat(target / "base.bin").st_mode & 0o777) == 0o600
    # file created before checkpoint is present; file created after is not
    assert (target / "a.txt").read_text() == "a content"
    assert not (target / "b.txt").exists()
    assert verify_workspace(target, before_delete.workspace_manifest) == []


def test_restore_refuses_nonempty_target(original, store, tmp_path):
    run, ckpts = original
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "x").write_text("x")
    with pytest.raises(InvalidRequestError):
        restore_workspace(store, ckpts[0].workspace_manifest, tmp_path / "busy")


def test_fork_restores_state_and_instruction_changes_next_action(original, store, workspace):
    run, ckpts = original
    original_files = {p.name: p.read_bytes() for p in workspace.iterdir()}
    original_versions = store.db.list_artifact_versions(run_id=run.run_id)

    result = fork_from_checkpoint(store, ckpts[2].checkpoint_id, "Use UPPER case from now on")
    assert result.status is RunStatus.COMPLETED and result.error is None
    fork = store.db.get_run(result.run_id)
    assert fork.parent_run_id == run.run_id
    assert fork.forked_from_checkpoint_id == ckpts[2].checkpoint_id
    assert fork.instruction == "Use UPPER case from now on"

    # agent state restored at step 2: only the third step re-executes, re-planned
    events = store.db.list_events(result.run_id)
    assert [e.event_type for e in events] == [
        EventType.AGENT_START, EventType.MODEL_CALL, EventType.TOOL_CALL, EventType.AGENT_END,
    ]
    assert events[1].inputs["step"] == 2
    assert events[1].outputs == {"step": 2, "case": "upper"}

    fork_ws = store.workspaces_dir / result.run_id
    assert (fork_ws / "b.txt").read_text() == "b CONTENT"
    assert (fork_ws / "a.txt").read_text() == "a content"  # preserved work from before checkpoint
    assert not (fork_ws / "base.bin").exists()  # deleted before the checkpoint

    # branch isolation: original workspace and records untouched
    assert {p.name: p.read_bytes() for p in workspace.iterdir()} == original_files
    assert (workspace / "b.txt").read_text() == "b content"
    assert store.db.list_artifact_versions(run_id=run.run_id) == original_versions
    for v in original_versions:
        if v.content_hash:
            assert store.blobs.exists(v.content_hash)


def test_fork_baseline_links_to_original_versions(original, store):
    run, ckpts = original
    result = fork_from_checkpoint(store, ckpts[1].checkpoint_id)
    restored = [
        v for v in store.db.list_artifact_versions(run_id=result.run_id)
        if v.change_type is ChangeType.RESTORED
    ]
    assert {v.path for v in restored} == {"base.bin", "keep.txt", "a.txt"}
    manifest = ckpts[1].workspace_manifest.entries
    for v in restored:
        assert v.restored_from_version_id == manifest[v.path].artifact_version_id
    links = edges_of(store, result.run_id, EdgeType.RESTORED_FROM)
    assert {(e.source_node_id, e.target_node_id) for e in links} == {
        (v.restored_from_version_id, v.artifact_version_id) for v in restored
    }
    # the forked a.txt traces back into the original run's producing event
    q = TraceQueries(store)
    a_fork = next(v for v in restored if v.path == "a.txt")
    s = q.get_dependencies(a_fork.artifact_version_id)
    assert {n.run_id for n in s.nodes} == {run.run_id, result.run_id}


def test_fork_without_instruction_replays_same_plan(original, store):
    run, ckpts = original
    result = fork_from_checkpoint(store, ckpts[0].checkpoint_id)
    fork_ws = store.workspaces_dir / result.run_id
    assert (fork_ws / "a.txt").read_text() == "a content"
    assert (fork_ws / "b.txt").read_text() == "b content"


def test_fork_requires_registered_adapter(trace, store, workspace):
    @trace.tool
    def noop():
        pass

    with trace.run(task="no adapter") as run:
        noop()
    (ckpt,) = store.db.list_checkpoints(run.run_id)
    with pytest.raises(InvalidRequestError):
        fork_from_checkpoint(store, ckpt.checkpoint_id)
    with pytest.raises(InvalidRequestError):
        fork_from_checkpoint(store, ckpt.checkpoint_id, adapter_name="nope")
