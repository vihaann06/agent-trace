"""Wire format between ``HttpSink`` (in a remote agent) and the ingest server.

Shared by both sides so they cannot drift apart. All requests carry
``Authorization: Bearer <API key>``.

======  ===========================  ===============================================
Method  Path                         Body -> response
======  ===========================  ===============================================
GET     /v1/health                   -> {"status": "ok"} (no key needed)
GET     /v1/whoami                   -> ``WhoAmI``
POST    /v1/blobs/check              ``BlobCheckRequest`` -> ``BlobCheckResult``
PUT     /v1/blobs/{sha256}           raw bytes -> ``BlobStored``
POST    /v1/ingest                   ``IngestBatch`` -> ``IngestResult``
GET     /v1/runs/{run_id}/controls   -> list of pending ``RunControl``
GET     /v1/blobs/{sha256}           -> raw bytes (only contents the key's project recorded)
GET     /v1/jobs/next?wait=<s>       -> ``ForkAssignment``, or 204 after ``wait`` s with no job
POST    /v1/jobs/{job_id}/finish     ``JobFinish`` -> ``ForkJob``
======  ===========================  ===============================================

``/v1/jobs/*`` are for ``agentrace worker``, which forks runs on the agent's machine
(see ``agentrace.core.fork_jobs``); polling ``/v1/jobs/next`` also marks the worker online.
Workers identify themselves with an ``X-AgenTrace-Worker`` header.

A batch is an ordered list of records, applied in one transaction: all of it is
stored or none of it is. Because sink writes are idempotent (see
``agentrace.sdk.sinks.base``), resending a batch is always safe.
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentrace.models import ArtifactVersion, Checkpoint, Edge, Event, Run, RunControl

PROTOCOL_VERSION = 1
MAX_RECORDS_PER_BATCH = 2_000
MAX_HASHES_PER_CHECK = 1_000
HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecordKind(str, Enum):
    RUN = "run"
    EVENT = "event"
    ARTIFACT_VERSION = "artifact_version"
    EDGE = "edge"
    CHECKPOINT = "checkpoint"
    CONTROL_DELIVERED = "control_delivered"


class ControlDelivery(_Wire):
    """The agent received a steering message or stop request."""

    control_id: str
    run_id: str
    delivered_at: datetime
    delivered_event_id: str | None = None


RECORD_MODELS: dict[RecordKind, type[BaseModel]] = {
    RecordKind.RUN: Run,
    RecordKind.EVENT: Event,
    RecordKind.ARTIFACT_VERSION: ArtifactVersion,
    RecordKind.EDGE: Edge,
    RecordKind.CHECKPOINT: Checkpoint,
    RecordKind.CONTROL_DELIVERED: ControlDelivery,
}
KIND_OF: dict[type[BaseModel], RecordKind] = {model: kind for kind, model in RECORD_MODELS.items()}


class IngestRecord(_Wire):
    kind: RecordKind
    data: dict[str, Any]

    @classmethod
    def of(cls, record: BaseModel) -> "IngestRecord":
        return cls(kind=KIND_OF[type(record)], data=record.model_dump(mode="json"))

    def parse(self) -> BaseModel:
        return RECORD_MODELS[self.kind].model_validate(self.data)


class IngestBatch(_Wire):
    protocol: int = PROTOCOL_VERSION
    batch_id: str  # chosen by the client; for logs and debugging
    records: list[IngestRecord] = Field(max_length=MAX_RECORDS_PER_BATCH)


class IngestResult(_Wire):
    accepted: int
    # Undelivered controls for every running run the batch touched, so the agent
    # learns about steering and stop requests without a separate poll.
    controls: dict[str, list[RunControl]] = Field(default_factory=dict)
    # Hashes the batch refers to that the server does not have yet. The batch is
    # still accepted; the client should upload them.
    missing_blobs: list[str] = Field(default_factory=list)


class BlobCheckRequest(_Wire):
    hashes: list[str] = Field(max_length=MAX_HASHES_PER_CHECK)


class BlobCheckResult(_Wire):
    missing: list[str]


class BlobStored(_Wire):
    content_hash: str
    size_bytes: int


class JobFinish(_Wire):
    status: str  # "completed" | "failed"
    error: str | None = None


MAX_JOB_WAIT_S = 30
WORKER_HEADER = "X-AgenTrace-Worker"


class WhoAmI(_Wire):
    key_id: str
    project_id: str
    name: str
    protocol: int = PROTOCOL_VERSION
    server_version: str
