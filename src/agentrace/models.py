"""Typed data model shared by the SDK, storage, graph engine, API and LLM tools.

Conventions
-----------
* Every identifier is a prefixed opaque string: ``run_``, ``evt_``, ``art_``,
  ``ckpt_``, ``edge_``. The prefix tells the graph engine which kind of node an
  id refers to.
* Edges always point **producer -> consumer** (data flows along the edge).
* An *artifact version* is an immutable observation of one workspace path at
  one point in one run. Artifact identity (``artifact_version_id``) is distinct
  from content identity (``content_hash``): two versions may share a hash but
  have different provenance.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class _Model(BaseModel):
    model_config = ConfigDict(use_enum_values=False, extra="forbid")


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class RunStatus(str, Enum):
    RUNNING = "running"
    COMPLETED = "completed"  # execution finished without an uncaught exception
    FAILED = "failed"  # execution raised
    STOPPED = "stopped"  # stopped on request (dashboard / API) at a step boundary


class EventType(str, Enum):
    MODEL_CALL = "model_call"
    TOOL_CALL = "tool_call"
    AGENT_START = "agent_start"
    AGENT_END = "agent_end"
    VALIDATION = "validation"
    USER_MESSAGE = "user_message"  # steering message delivered to a running agent


class EventStatus(str, Enum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"  # raised an exception, or a validation that did not pass


class ChangeType(str, Enum):
    BASELINE = "baseline"  # present in the workspace when the run started
    RESTORED = "restored"  # materialized from a checkpoint into a forked workspace
    CREATED = "created"
    MODIFIED = "modified"
    DELETED = "deleted"  # tombstone version: content_hash is None
    REWRITTEN = "rewritten"  # declared write that left content byte-identical
    # CREATED/MODIFIED/DELETED with produced_by_event_id=None means the change was
    # observed between instrumented events and could not be attributed.


class EdgeType(str, Enum):
    # Artifact data flow (observed or declared)
    READ_FROM = "READ_FROM"  # artifact version -> consuming event
    WROTE = "WROTE"  # producing event -> artifact version
    # Agent context / control flow (SDK loop convention or explicit)
    INVOKED = "INVOKED"  # model call -> tool call whose arguments it produced
    TOOL_RESULT = "TOOL_RESULT"  # tool event -> model call that consumed its result
    STEERED = "STEERED"  # user message -> model call it was delivered to
    SPAWNED = "SPAWNED"  # parent event -> child agent start
    RETURNED = "RETURNED"  # child agent end -> consuming parent event
    # Lineage across branches
    RESTORED_FROM = "RESTORED_FROM"  # parent-run artifact version -> restored version in fork
    # Pure temporal order (never a data dependency)
    SEQUENTIAL = "SEQUENTIAL"  # previous event -> next event (same agent)


ARTIFACT_EDGES: frozenset[EdgeType] = frozenset(
    {EdgeType.READ_FROM, EdgeType.WROTE, EdgeType.RESTORED_FROM}
)
CONTEXT_EDGES: frozenset[EdgeType] = frozenset(
    {EdgeType.INVOKED, EdgeType.TOOL_RESULT, EdgeType.STEERED, EdgeType.SPAWNED, EdgeType.RETURNED}
)
# Default slice: explicit artifact flow plus agent-boundary flow. INVOKED /
# TOOL_RESULT are opt-in because in an accumulating-context agent loop every
# model call transitively depends on every earlier tool result, which would
# collapse the slice into the full prefix of the trace.
DEFAULT_SLICE_EDGES: frozenset[EdgeType] = ARTIFACT_EDGES | {
    EdgeType.SPAWNED,
    EdgeType.RETURNED,
}


class Evidence(str, Enum):
    """Why an edge exists. Every edge must be attributable to recorded evidence."""

    WORKSPACE_DIFF = "workspace_diff"  # manifest before/after event differed
    DECLARED_READ = "declared_read"  # trace.record_read() inside the event
    DECLARED_WRITE = "declared_write"  # trace.record_write() inside the event
    LOOP_CONVENTION = "loop_convention"  # SDK agent-loop convention (see sdk docs)
    EXPLICIT = "explicit"  # trace.link() by the integrator
    STEERING = "steering"  # message delivered by trace.take_steering() before the model call
    CHECKPOINT_RESTORE = "checkpoint_restore"
    EVENT_ORDER = "event_order"


class ControlKind(str, Enum):
    MESSAGE = "message"  # steering text for the agent's next model call
    STOP = "stop"  # stop the run at the next traced step


class CheckpointPosition(str, Enum):
    BEFORE = "before"  # state immediately before boundary event started
    AFTER = "after"  # state immediately after boundary event completed


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


class Run(_Model):
    run_id: str
    project_id: str
    task: str
    status: RunStatus = RunStatus.RUNNING
    started_at: datetime
    completed_at: datetime | None = None
    parent_run_id: str | None = None
    forked_from_checkpoint_id: str | None = None
    instruction: str | None = None  # revised instruction a fork was resumed with
    workspace_path: str
    adapter_name: str | None = None  # registered AgentAdapter able to resume this run
    error: str | None = None


class Event(_Model):
    event_id: str
    run_id: str
    agent_id: str
    parent_event_id: str | None = None
    sequence_number: int
    event_type: EventType
    name: str
    inputs: Any = None
    outputs: Any = None
    status: EventStatus = EventStatus.RUNNING
    started_at: datetime
    completed_at: datetime | None = None
    error: str | None = None


class ArtifactVersion(_Model):
    artifact_version_id: str
    run_id: str
    path: str  # workspace-relative POSIX path
    content_hash: str | None  # sha256 hex; None for deletion tombstones
    size_bytes: int
    media_type: str
    change_type: ChangeType
    produced_by_event_id: str | None = None
    restored_from_version_id: str | None = None
    created_at: datetime


class Edge(_Model):
    edge_id: str
    run_id: str
    source_node_id: str
    target_node_id: str
    edge_type: EdgeType
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class RunControl(_Model):
    """A request sent to a running agent (from the dashboard/API), delivered via the SDK."""

    control_id: str
    run_id: str
    kind: ControlKind
    text: str | None = None
    created_at: datetime
    delivered_at: datetime | None = None
    delivered_event_id: str | None = None  # the user_message event that delivered a message


class ManifestEntry(_Model):
    content_hash: str
    size_bytes: int
    mode: int  # permission bits (st_mode & 0o777)
    artifact_version_id: str | None = None  # version observed at manifest time


class WorkspaceManifest(_Model):
    """Workspace-relative path -> stored content. Sufficient to rebuild the workspace."""

    entries: dict[str, ManifestEntry] = Field(default_factory=dict)

    def hashes(self) -> dict[str, str]:
        return {p: e.content_hash for p, e in self.entries.items()}


class Checkpoint(_Model):
    checkpoint_id: str
    run_id: str
    boundary_event_id: str
    position: CheckpointPosition
    sequence_number: int
    agent_state: dict[str, Any]
    workspace_manifest: WorkspaceManifest
    created_at: datetime


# ---------------------------------------------------------------------------
# Server-side records (remote ingest). Not part of a trace.
# ---------------------------------------------------------------------------


class ApiKey(_Model):
    """An API key that lets a remote agent send runs for one project.

    Only a SHA-256 hash of the full key is stored; the key itself is shown once,
    when it is created.
    """

    key_id: str
    project_id: str
    name: str
    secret_hash: str
    owner_id: str | None = None  # the account the key belongs to (None without accounts)
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class RunSource(_Model):
    """Which API key sent a run (runs recorded locally have no source)."""

    run_id: str
    key_id: str
    first_received_at: datetime
    last_received_at: datetime


class Agent(_Model):
    """A user's agent: a named workspace whose runs all belong to one project (and its API key)."""

    agent_id: str
    name: str
    project_id: str
    description: str = ""
    created_at: datetime
    owner_id: str | None = None  # the account the agent belongs to (None without accounts)


class ForkJobStatus(str, Enum):
    QUEUED = "queued"  # waiting for a worker on the agent's machine
    RUNNING = "running"  # a worker claimed it and is running the branch
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ForkJob(_Model):
    """A request to fork a remote run, executed by ``agentrace worker`` on the agent's machine.

    The server never runs a remote agent's code; it queues the fork, and the worker restores
    the checkpoint locally, resumes the agent with the instruction and streams the new branch
    (run ``run_id``, chosen up front) back through the ingest API.
    """

    job_id: str
    project_id: str
    checkpoint_id: str
    parent_run_id: str
    run_id: str
    adapter_name: str
    instruction: str | None = None
    status: ForkJobStatus = ForkJobStatus.QUEUED
    created_at: datetime
    claimed_at: datetime | None = None
    finished_at: datetime | None = None
    worker: str | None = None
    error: str | None = None
