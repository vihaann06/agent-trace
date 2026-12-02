"""Forking runs that came from remote agents, by way of a worker on the agent's machine.

This server never executes a remote agent's code (or trusts its saved state enough to).
Instead, forking a remote run queues a ``ForkJob``. ``agentrace worker``, running next to
the agent with its adapter registered, long-polls the ingest API, claims the job, restores
the checkpoint into a fresh local workspace, resumes the agent with the instruction, and
sends the new branch back as an ordinary remote run whose id (``job.run_id``) was chosen
here, so the dashboard can wait for it and open it as soon as it starts.

Lifecycle: queued -> running (claimed by a worker) -> completed | failed;
queued -> cancelled.
"""

from __future__ import annotations

from pydantic import BaseModel

from agentrace.core.errors import ConflictError, ForbiddenError, InvalidRequestError, NotFoundError
from agentrace.models import ApiKey, Checkpoint, ForkJob, ForkJobStatus, new_id, utcnow
from agentrace.storage.home import Store


class ForkAssignment(BaseModel):
    """What a worker receives: the job, plus everything needed to run it."""

    job: ForkJob
    task: str
    checkpoint: Checkpoint


def remote_project(store: Store, run_id: str) -> str | None:
    """The project of the key that sent ``run_id``, or None for runs recorded locally."""
    source = store.db.get_run_source(run_id)
    if source is None:
        return None
    key = store.db.get_api_key(source.key_id)
    return key.project_id if key else None


def enqueue(store: Store, checkpoint_id: str, instruction: str | None, adapter_name: str | None = None) -> ForkJob:
    checkpoint = store.db.get_checkpoint(checkpoint_id)
    if checkpoint is None:
        raise NotFoundError(f"checkpoint not found: {checkpoint_id}")
    parent = store.db.get_run(checkpoint.run_id)
    project = remote_project(store, checkpoint.run_id)
    if parent is None or project is None:
        raise InvalidRequestError(f"run {checkpoint.run_id} was recorded locally; fork it directly")
    name = adapter_name or parent.adapter_name
    if not name:
        raise InvalidRequestError(
            f"run {parent.run_id} was recorded without an adapter_name, so the agent cannot be resumed; "
            "pass adapter=..., adapter_name=... to trace.run() in the agent"
        )
    job = ForkJob(job_id=new_id("job"), project_id=project, checkpoint_id=checkpoint_id, parent_run_id=parent.run_id,
                  run_id=new_id("run"), adapter_name=name, instruction=(instruction or "").strip() or None,
                  created_at=utcnow())
    store.db.insert_fork_job(job)
    return job


def get_job(store: Store, job_id: str) -> ForkJob:
    job = store.db.get_fork_job(job_id)
    if job is None:
        raise NotFoundError(f"fork job not found: {job_id}")
    return job


def cancel(store: Store, job_id: str) -> ForkJob:
    job = get_job(store, job_id)
    if job.status is not ForkJobStatus.QUEUED:
        raise ConflictError(f"fork job {job_id} is {job.status.value}; only queued jobs can be cancelled")
    store.db.finish_fork_job(job_id, ForkJobStatus.CANCELLED, utcnow().isoformat(), None)
    return get_job(store, job_id)


# ------------------------------------------------------------- worker side (ingest API)


def heartbeat(store: Store, key: ApiKey, worker: str) -> None:
    store.db.touch_worker(key.project_id, worker[:100] or "worker", utcnow().isoformat())


def claim_next(store: Store, key: ApiKey, worker: str) -> ForkAssignment | None:
    heartbeat(store, key, worker)
    job = store.db.claim_fork_job(key.project_id, worker[:100] or "worker", utcnow().isoformat())
    if job is None:
        return None
    parent = store.db.get_run(job.parent_run_id)
    checkpoint = store.db.get_checkpoint(job.checkpoint_id)
    if parent is None or checkpoint is None:  # pragma: no cover - deleted underneath us
        store.db.finish_fork_job(job.job_id, ForkJobStatus.FAILED, utcnow().isoformat(), "parent run is gone")
        return None
    return ForkAssignment(job=job, task=parent.task, checkpoint=checkpoint)


def finish(store: Store, key: ApiKey, job_id: str, status: ForkJobStatus, error: str | None) -> ForkJob:
    job = get_job(store, job_id)
    if job.project_id != key.project_id:
        raise ForbiddenError(f"fork job {job_id} does not belong to project {key.project_id!r}")
    if status not in (ForkJobStatus.COMPLETED, ForkJobStatus.FAILED):
        raise InvalidRequestError("a worker can only report completed or failed")
    if job.status is ForkJobStatus.RUNNING:
        store.db.finish_fork_job(job_id, status, utcnow().isoformat(), (error or "")[:4000] or None)
    return get_job(store, job_id)
