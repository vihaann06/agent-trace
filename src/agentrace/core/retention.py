"""Deleting runs and reclaiming file snapshots.

``delete_run`` removes a run and everything recorded for it (events, edges, file versions,
checkpoints, controls, fork jobs, a saved diagnosis, and a fork's restored workspace under
``$AGENTRACE_HOME/workspaces``). Forks depend on their parent's checkpoints and files, so a run
with forks is only deleted with ``cascade=True``, which deletes its forks (recursively) too.
A run that is still running is never deleted here (deleting a whole agent, which first revokes its
keys, does: ``core.agents.delete_agent``). Agents' own workspaces are never touched.

File contents are shared between runs (content-addressed), so deleting a run frees nothing by
itself; ``gc_blobs`` then removes the snapshots no remaining file version or checkpoint uses.
Snapshots younger than ``min_age_s`` are kept: a remote agent may have uploaded a file whose
version record has not arrived yet.
"""

from __future__ import annotations

import shutil
import time

from pydantic import BaseModel

from agentrace.core.errors import ConflictError, NotFoundError
from agentrace.models import RunStatus
from agentrace.storage.home import Store


class Deleted(BaseModel):
    run_ids: list[str]


class Reclaimed(BaseModel):
    blobs: int
    bytes: int


def delete_run(store: Store, run_id: str, cascade: bool = False) -> Deleted:
    run = store.db.get_run(run_id)
    if run is None:
        raise NotFoundError(f"run not found: {run_id}")
    doomed, todo = [], [run_id]
    while todo:
        current = todo.pop()
        doomed.append(current)
        todo += store.db.child_run_ids(current)
    if len(doomed) > 1 and not cascade:
        raise ConflictError(f"run {run_id} has {len(doomed) - 1} fork(s); delete them too with cascade=true")
    running = [r for r in doomed if (x := store.db.get_run(r)) is not None and x.status is RunStatus.RUNNING]
    if running:
        raise ConflictError(f"cannot delete a run that is still running: {', '.join(running)}")
    store.db.delete_runs(doomed)
    delete_run_files(store, doomed)
    return Deleted(run_ids=doomed)


def delete_run_files(store: Store, run_ids: list[str]) -> None:
    """The files this server keeps per run, outside the database: saved diagnoses, restored forks."""
    for r in run_ids:
        (store.home / "diagnoses" / f"{r}.json").unlink(missing_ok=True)
        workspace = store.workspaces_dir / r  # only forks restored by this server live here
        if workspace.is_dir():
            shutil.rmtree(workspace, ignore_errors=True)


def gc_blobs(store: Store, min_age_s: float = 3600, also_used: set[str] | None = None) -> Reclaimed:
    """``also_used``: hashes other databases that share this blob store still need (the server's
    Postgres database, when the blobs are also used by runs recorded locally)."""
    used = store.db.referenced_content_hashes() | (also_used or set())
    cutoff = time.time() - min_age_s
    count = freed = 0
    for h in store.blobs.all_hashes():
        if h in used:
            continue
        path = store.blobs.root / h[:2] / h[2:]
        try:
            if path.stat().st_mtime > cutoff:
                continue
        except FileNotFoundError:
            continue
        freed += store.blobs.delete(h)
        count += 1
    return Reclaimed(blobs=count, bytes=freed)
