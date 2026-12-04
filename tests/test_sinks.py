"""The tracer records only through its TraceSink, and LocalSink matches the old behaviour."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from agentrace import AgenTrace
from agentrace.demo.sales_agent import ADAPTER_NAME, PROJECT, TASK, SalesReportAgent, create_demo_workspace
from agentrace.models import (
    ArtifactVersion,
    Checkpoint,
    ControlKind,
    Edge,
    Event,
    EventStatus,
    EventType,
    Run,
    RunControl,
    RunStatus,
    new_id,
    utcnow,
)
from agentrace.sdk.sinks import BlobRef, LocalSink, TraceSink
from agentrace.storage.blobs import sha256_bytes


class MemorySink(TraceSink):
    """A sink with no database behind it: proves the interface is all the tracer needs."""

    def __init__(self) -> None:
        self.runs: dict[str, Run] = {}
        self.events: dict[str, Event] = {}
        self.versions: list[ArtifactVersion] = []
        self.edges: list[Edge] = []
        self.checkpoints: list[Checkpoint] = []
        self.blobs: dict[str, bytes] = {}
        self.controls: list[RunControl] = []
        self.flushes = 0

    def write_run(self, run: Run) -> None:
        self.runs[run.run_id] = run.model_copy()

    def write_event(self, event: Event) -> None:
        self.events[event.event_id] = event.model_copy()

    def write_artifact_version(self, version: ArtifactVersion) -> None:
        self.versions.append(version)

    def write_edge(self, edge: Edge) -> None:
        self.edges.append(edge)

    def write_checkpoint(self, checkpoint: Checkpoint) -> None:
        self.checkpoints.append(checkpoint)

    def put_blob(self, path: Path) -> BlobRef:
        data = Path(path).read_bytes()
        content_hash = sha256_bytes(data)
        self.blobs[content_hash] = data
        return BlobRef(content_hash, len(data))

    def pending_controls(self, run_id: str, kind: ControlKind) -> list[RunControl]:
        return [c for c in self.controls if c.run_id == run_id and c.kind is kind and c.delivered_at is None]

    def mark_control_delivered(self, control_id: str, delivered_at: datetime, event_id: str | None) -> None:
        for c in self.controls:
            if c.control_id == control_id:
                c.delivered_at, c.delivered_event_id = delivered_at, event_id

    def flush(self, timeout: float | None = None) -> bool:
        self.flushes += 1
        return True

    def queue(self, run_id: str, kind: ControlKind, text: str | None = None) -> None:
        self.controls.append(RunControl(control_id=new_id("ctl"), run_id=run_id, kind=kind, text=text,
                                        created_at=utcnow()))


def _demo(tmp_path: Path, sink: TraceSink, steer: str | None = None) -> str:
    ws = create_demo_workspace(tmp_path / "ws")
    trace = AgenTrace(project=PROJECT, workspace=ws, sink=sink)
    agent = SalesReportAgent(trace)
    with trace.run(task=TASK, adapter=agent, adapter_name=ADAPTER_NAME) as run:
        if steer and isinstance(sink, MemorySink):
            sink.queue(run.run_id, ControlKind.MESSAGE, steer)
        agent.run()
    return run.run_id


def test_full_demo_run_records_through_any_sink(tmp_path):
    sink = MemorySink()
    run_id = _demo(tmp_path, sink)
    assert sink.runs[run_id].status is RunStatus.COMPLETED
    assert sink.flushes == 1  # once, when the run closes
    validation = next(e for e in sink.events.values() if e.event_type is EventType.VALIDATION)
    assert validation.status is EventStatus.FAILED  # the demo's planted bug
    assert sink.checkpoints and all(
        e.content_hash in sink.blobs for c in sink.checkpoints for e in c.workspace_manifest.entries.values()
    )
    assert all(v.content_hash is None or v.content_hash in sink.blobs for v in sink.versions)


def test_memory_sink_matches_local_sink(tmp_path, store):
    """Same agent, same records, whichever sink receives them."""
    mem = MemorySink()
    _demo(tmp_path / "a", mem)
    local_run = _demo(tmp_path / "b", LocalSink(store))

    def shape(events, edges):
        return (sorted((e.sequence_number, e.event_type.value, e.name, e.status.value) for e in events),
                sorted(e.edge_type.value for e in edges))

    assert shape(mem.events.values(), mem.edges) == shape(
        store.db.list_events(local_run), store.db.list_edges([local_run])
    )
    assert len(mem.versions) == len(store.db.list_artifact_versions(run_id=local_run))
    assert len(mem.checkpoints) == len(store.db.list_checkpoints(local_run))


def test_steering_and_stop_go_through_the_sink(tmp_path):
    sink = MemorySink()
    run_id = _demo(tmp_path, sink, steer="Deduplicate on order_id, not customer_id.")
    (control,) = sink.controls
    assert control.delivered_event_id and sink.events[control.delivered_event_id].event_type is EventType.USER_MESSAGE
    dedupe = next(e for e in sink.events.values() if e.name == "deduplicate")
    assert dedupe.inputs["key"] == "order_id"

    stop_sink = MemorySink()
    trace = AgenTrace(project="p", workspace=tmp_path / "ws2", sink=stop_sink)

    @trace.tool
    def step():
        return 1

    with trace.run(task="t") as run:
        step()
        stop_sink.queue(run.run_id, ControlKind.STOP)
        step()  # raises RunStopped before running; trace.run absorbs it
        pytest.fail("unreachable")
    assert stop_sink.runs[run.run_id].status is RunStatus.STOPPED
    assert stop_sink.controls[0].delivered_at is not None


def test_sink_and_store_are_exclusive(tmp_path, store):
    with pytest.raises(ValueError):
        AgenTrace(project="p", workspace=tmp_path, store=store, sink=MemorySink())


def test_store_property_only_for_local_sink(tmp_path, store):
    assert AgenTrace(project="p", workspace=tmp_path, store=store).store is store
    with pytest.raises(RuntimeError, match="LocalSink"):
        AgenTrace(project="p", workspace=tmp_path, sink=MemorySink()).store
