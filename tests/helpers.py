"""Shared test helpers."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from agentrace import AgenTrace
from agentrace.demo.sales_agent import ADAPTER_NAME, PROJECT, TASK, SalesReportAgent, create_demo_workspace
from agentrace.ingest.protocol import ControlDelivery, IngestBatch, IngestRecord
from agentrace.models import ArtifactVersion, Checkpoint, ControlKind, Edge, Event, Run, RunControl, new_id
from agentrace.sdk.sinks import BlobRef, TraceSink
from agentrace.storage.blobs import sha256_bytes


class CollectingSink(TraceSink):
    """Turns everything the tracer records into ordered wire records (no I/O)."""

    def __init__(self) -> None:
        self.records: list[IngestRecord] = []
        self.blobs: dict[str, bytes] = {}

    def _add(self, record) -> None:
        self.records.append(IngestRecord.of(record))

    def write_run(self, run: Run) -> None:
        self._add(run)

    def write_event(self, event: Event) -> None:
        self._add(event)

    def write_artifact_version(self, version: ArtifactVersion) -> None:
        self._add(version)

    def write_edge(self, edge: Edge) -> None:
        self._add(edge)

    def write_checkpoint(self, checkpoint: Checkpoint) -> None:
        self._add(checkpoint)

    def put_blob(self, path: Path) -> BlobRef:
        data = Path(path).read_bytes()
        self.blobs[sha256_bytes(data)] = data
        return BlobRef(sha256_bytes(data), len(data))

    def pending_controls(self, run_id: str, kind: ControlKind) -> list[RunControl]:
        return []

    def mark_control_delivered(self, control_id: str, delivered_at: datetime, event_id: str | None) -> None:
        raise AssertionError("not used")

    def batches(self, size: int) -> list[IngestBatch]:
        return [IngestBatch(batch_id=new_id("batch"), records=self.records[i:i + size])
                for i in range(0, len(self.records), size)]


def record_demo(tmp_path: Path, project: str = PROJECT) -> CollectingSink:
    """Run the deterministic demo agent into a CollectingSink."""
    sink = CollectingSink()
    ws = create_demo_workspace(tmp_path / new_id("ws"))
    trace = AgenTrace(project=project, workspace=ws, sink=sink)
    agent = SalesReportAgent(trace)
    with trace.run(task=TASK, adapter=agent, adapter_name=ADAPTER_NAME):
        agent.run()
    return sink


def delivery(control: RunControl, event_id: str | None = None) -> IngestRecord:
    return IngestRecord.of(ControlDelivery(control_id=control.control_id, run_id=control.run_id,
                                           delivered_at=control.created_at, delivered_event_id=event_id))
