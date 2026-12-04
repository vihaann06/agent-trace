"""``LocalSink``: record straight into the local SQLite database and blob store.

This is the default, and how AgenTrace has always worked: the agent's process
writes to ``$AGENTRACE_HOME`` and a server reading the same directory sees each
record as soon as it is committed.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from agentrace.models import ArtifactVersion, Checkpoint, ControlKind, Edge, Event, Run, RunControl
from agentrace.sdk.sinks.base import BlobRef, TraceSink
from agentrace.storage.home import Store


class LocalSink(TraceSink):
    def __init__(self, store: Store):
        self.store = store

    @classmethod
    def open(cls, home: str | Path | None = None) -> "LocalSink":
        return cls(Store.open(home))

    def write_run(self, run: Run) -> None:
        self.store.db.write_run(run)

    def write_event(self, event: Event) -> None:
        self.store.db.write_event(event)

    def write_artifact_version(self, version: ArtifactVersion) -> None:
        self.store.db.write_artifact_version(version)

    def write_edge(self, edge: Edge) -> None:
        self.store.db.write_edge(edge)

    def write_checkpoint(self, checkpoint: Checkpoint) -> None:
        self.store.db.write_checkpoint(checkpoint)

    def put_blob(self, path: Path) -> BlobRef:
        return BlobRef(*self.store.blobs.put_file(path))

    def pending_controls(self, run_id: str, kind: ControlKind) -> list[RunControl]:
        return self.store.db.list_controls(run_id, pending_only=True, kind=kind)

    def mark_control_delivered(self, control_id: str, delivered_at: datetime, event_id: str | None) -> None:
        self.store.db.mark_control_delivered(control_id, delivered_at.isoformat(), event_id)
