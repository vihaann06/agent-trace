"""Shared test helpers."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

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


def free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def running_ingest_server(store, port: int | None = None) -> Iterator[str]:
    """Serve the ingest API for ``store`` on localhost in a background thread. Yields its URL."""
    import uvicorn

    from agentrace.server.ingest_app import create_ingest_app

    port = port or free_port()
    server = uvicorn.Server(uvicorn.Config(create_ingest_app(store=store), host="127.0.0.1", port=port,
                                           log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "ingest server did not start"
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)


def wait_for(predicate, timeout: float = 10.0, interval: float = 0.02):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(interval)
