"""The trace sink interface: where the SDK sends what it records.

``AgenTrace`` never touches storage directly. Everything it records goes through
one ``TraceSink``, and everything it needs back (queued steering messages and stop
requests) comes from it. Swapping the sink changes where traces go without
changing what is recorded:

* ``LocalSink`` writes to the local SQLite database and blob store.
* ``HttpSink`` sends batches to a remote AgenTrace server with an API key.

Contract for implementations
----------------------------
* **Writes are idempotent.** A record may be written more than once: runs and
  events are written when they start and again when they finish, and a network
  sink may resend a batch it is unsure about. Repeats of immutable records
  (artifact versions, edges, checkpoints) are ignored; repeats of runs and events
  replace the earlier copy, but never move a finished one back to ``running``.
* **Writes keep their order.** A record never depends on one written after it
  (a run is written before its events, an event before the edges that name it).
* **``put_blob`` captures bytes immediately.** The file may change right after
  the call, so the sink must keep the bytes it hashed, not re-read the file later.
* **Control reads are cheap.** ``pending_controls`` is called before every
  top-level step, so it must not block on slow I/O.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from agentrace.models import ArtifactVersion, Checkpoint, ControlKind, Edge, Event, Run, RunControl


class BlobRef(NamedTuple):
    content_hash: str  # sha256 hex
    size_bytes: int


class TraceSink(ABC):
    # ---------------------------------------------------------------- records

    @abstractmethod
    def write_run(self, run: Run) -> None:
        """Create or update a run."""

    @abstractmethod
    def write_event(self, event: Event) -> None:
        """Create or update an event."""

    @abstractmethod
    def write_artifact_version(self, version: ArtifactVersion) -> None: ...

    @abstractmethod
    def write_edge(self, edge: Edge) -> None: ...

    @abstractmethod
    def write_checkpoint(self, checkpoint: Checkpoint) -> None: ...

    @abstractmethod
    def put_blob(self, path: Path) -> BlobRef:
        """Store the file's current bytes. Raises FileNotFoundError / IsADirectoryError
        if there is no regular file at ``path``."""

    # --------------------------------------------------------- live controls

    @abstractmethod
    def pending_controls(self, run_id: str, kind: ControlKind) -> list[RunControl]:
        """Undelivered controls of one kind for a run, oldest first."""

    @abstractmethod
    def mark_control_delivered(self, control_id: str, delivered_at: datetime, event_id: str | None) -> None:
        """Record that the agent received a control (``event_id``: the event that delivered it)."""

    # -------------------------------------------------------------- lifecycle

    def flush(self, timeout: float | None = None) -> bool:
        """Block until everything written so far is stored. Returns False on timeout."""
        return True

    def close(self) -> None:
        """Flush and release resources. The sink must not be used afterwards."""
