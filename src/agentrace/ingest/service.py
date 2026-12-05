"""Applying what remote agents send. No HTTP here; ``server.ingest_app`` wraps it.

Ownership rules (every request is made with one API key, and a key belongs to
one project):

* A key may create a run only in its own project.
* A key may add to a run only if that run was created through a key of the same
  project. Runs recorded locally, or sent with another project's key, are off
  limits, even if their ids are known.
* Every record names its run, and is checked against these rules before anything
  in the batch is stored. An event id that already belongs to another run is
  refused, so a known id cannot be used to overwrite someone else's event.
  (Artifact versions, edges and checkpoints are immutable: a repeated id is ignored.)

With accounts, runs created through a key belong to the key's owner.
"""

from __future__ import annotations

from pydantic import BaseModel, ValidationError

from agentrace.core.errors import ConflictError, ForbiddenError, InvalidRequestError, NotFoundError
from agentrace.ingest.protocol import (
    HASH_RE,
    PROTOCOL_VERSION,
    BlobStored,
    ControlDelivery,
    IngestBatch,
    IngestResult,
)
from agentrace.models import (
    ApiKey,
    ArtifactVersion,
    Checkpoint,
    Edge,
    Event,
    Run,
    RunControl,
    RunStatus,
    utcnow,
)
from agentrace.storage.blobs import sha256_bytes
from agentrace.storage.home import Store
from agentrace.storage.ownership import acting_as


class _Ownership:
    """Decides, and remembers for one request, which runs a key may write to."""

    def __init__(self, store: Store, key: ApiKey):
        self.store = store
        self.key = key
        self.allowed: set[str] = set()

    def _project_of_source(self, run_id: str) -> str | None:
        source = self.store.db.get_run_source(run_id)
        if source is None:
            return None
        source_key = self.store.db.get_api_key(source.key_id)
        return source_key.project_id if source_key else None

    def claim(self, run: Run) -> None:
        """The key is creating or updating ``run``."""
        if run.project_id != self.key.project_id:
            raise ForbiddenError(
                f"this API key can only send runs for project {self.key.project_id!r}, not {run.project_id!r}"
            )
        if run.run_id in self.allowed:
            return
        if self.store.db.get_run(run.run_id) is not None:
            self.require(run.run_id)  # it exists: it must already be ours
        self.allowed.add(run.run_id)

    def require(self, run_id: str) -> None:
        """The key is adding to ``run_id``, which must exist and belong to its project."""
        if run_id in self.allowed:
            return
        if self.store.db.get_run(run_id) is None:
            raise NotFoundError(f"run {run_id} does not exist; send the run record before its contents")
        if self._project_of_source(run_id) != self.key.project_id:
            raise ForbiddenError(f"run {run_id} does not belong to project {self.key.project_id!r}")
        self.allowed.add(run_id)


def _parse(batch: IngestBatch) -> list[BaseModel]:
    if batch.protocol != PROTOCOL_VERSION:
        raise InvalidRequestError(
            f"unsupported protocol version {batch.protocol}; this server speaks {PROTOCOL_VERSION}"
        )
    parsed = []
    for i, record in enumerate(batch.records):
        try:
            parsed.append(record.parse())
        except ValidationError as exc:
            raise InvalidRequestError(f"record {i} ({record.kind.value}) is invalid: {exc.errors()}") from None
    return parsed


def _referenced_hashes(record: BaseModel) -> set[str]:
    if isinstance(record, ArtifactVersion) and record.content_hash:
        return {record.content_hash}
    if isinstance(record, Checkpoint):
        return set(record.workspace_manifest.hashes().values())
    return set()


def _deliver(store: Store, delivery: ControlDelivery) -> None:
    control = store.db.get_control(delivery.control_id)
    if control is None or control.run_id != delivery.run_id:
        raise NotFoundError(f"control {delivery.control_id} not found for run {delivery.run_id}")
    if control.delivered_at is None:  # a repeat of an earlier delivery is a no-op
        store.db.mark_control_delivered(
            control.control_id, delivery.delivered_at.isoformat(), delivery.delivered_event_id
        )


def _pending_controls(store: Store, run_ids: list[str]) -> dict[str, list[RunControl]]:
    result = {}
    for run_id in run_ids:
        run = store.db.get_run(run_id)
        if run is not None and run.status is RunStatus.RUNNING:
            result[run_id] = store.db.list_controls(run_id, pending_only=True)
    return result


def apply_batch(store: Store, key: ApiKey, batch: IngestBatch) -> IngestResult:
    """Validate and store a batch in one transaction (all records or none)."""
    records = _parse(batch)
    ownership = _Ownership(store, key)
    touched: dict[str, None] = {}  # run ids in first-seen order
    hashes: set[str] = set()
    db = store.db
    try:
        with acting_as(key.owner_id), db.transaction():
            for record in records:
                if isinstance(record, Run):
                    ownership.claim(record)
                    db.write_run(record)
                else:
                    ownership.require(record.run_id)  # type: ignore[attr-defined]
                    if isinstance(record, Event):
                        existing = db.get_event(record.event_id)
                        if existing is not None and existing.run_id != record.run_id:
                            raise ForbiddenError(f"event {record.event_id} belongs to another run")
                        db.write_event(record)
                    elif isinstance(record, ArtifactVersion):
                        db.write_artifact_version(record)
                    elif isinstance(record, Edge):
                        db.write_edge(record)
                    elif isinstance(record, Checkpoint):
                        db.write_checkpoint(record)
                    elif isinstance(record, ControlDelivery):
                        _deliver(store, record)
                touched[record.run_id] = None  # type: ignore[attr-defined]
                hashes |= _referenced_hashes(record)
            received_at = utcnow().isoformat()
            for run_id in touched:
                db.touch_run_source(run_id, key.key_id, received_at)
    except db.IntegrityError as exc:
        raise ConflictError(f"batch {batch.batch_id} conflicts with stored data: {exc}") from None
    except db.DataError as exc:  # e.g. an integer too large for the database
        raise InvalidRequestError(f"batch {batch.batch_id} has a value out of range: {exc}") from None

    return IngestResult(
        accepted=len(records),
        controls=_pending_controls(store, list(touched)),
        missing_blobs=sorted(h for h in hashes if not store.blobs.exists(h)),
    )


def pending_controls(store: Store, key: ApiKey, run_id: str) -> list[RunControl]:
    """Undelivered controls for one of the key's runs."""
    _Ownership(store, key).require(run_id)
    return store.db.list_controls(run_id, pending_only=True)


def missing_blobs(store: Store, hashes: list[str]) -> list[str]:
    bad = [h for h in hashes if not HASH_RE.match(h)]
    if bad:
        raise InvalidRequestError(f"not sha256 hex digests: {bad[:5]}")
    return sorted({h for h in hashes if not store.blobs.exists(h)})


def store_blob(store: Store, content_hash: str, data: bytes) -> BlobStored:
    """Store uploaded bytes, which must hash to ``content_hash``."""
    if not HASH_RE.match(content_hash):
        raise InvalidRequestError(f"not a sha256 hex digest: {content_hash!r}")
    actual = sha256_bytes(data)
    if actual != content_hash:
        raise InvalidRequestError(f"uploaded bytes hash to {actual}, not {content_hash}")
    store.blobs.put(data)
    return BlobStored(content_hash=content_hash, size_bytes=len(data))
