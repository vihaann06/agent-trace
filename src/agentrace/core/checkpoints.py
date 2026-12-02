"""Workspace reconstruction from checkpoint manifests.

Restoration always targets a *new, empty* directory; the original workspace is
never modified. Files are rebuilt byte-for-byte from the blob store (hashes are
re-verified) with their recorded permission bits. Files created after the
checkpoint are absent by construction; files deleted after it are present.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from agentrace.core.artifacts import Workspace
from agentrace.core.errors import InvalidRequestError
from agentrace.models import Checkpoint, WorkspaceManifest
from agentrace.storage.blobs import sha256_bytes
from agentrace.storage.home import Store


def restore_workspace(store: Store, manifest: WorkspaceManifest, target: str | Path) -> Path:
    return restore_files(manifest, target, store.blobs.get)


def restore_files(manifest: WorkspaceManifest, target: str | Path, get_blob: Callable[[str], bytes]) -> Path:
    """Rebuild ``manifest`` in the empty directory ``target``, reading contents with ``get_blob``
    (the local blob store, or a remote server's for ``agentrace worker``)."""
    target = Path(target)
    if target.exists() and any(target.iterdir()):
        raise InvalidRequestError(f"restore target must be empty or absent: {target}")
    ws = Workspace(target)  # creates the directory
    for path, entry in sorted(manifest.entries.items()):
        rel = ws.resolve(path)  # rejects traversal even if a manifest was tampered with
        data = get_blob(entry.content_hash)
        if sha256_bytes(data) != entry.content_hash:
            raise RuntimeError(f"blob corrupted for {path}: {entry.content_hash}")
        dest = ws.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        os.chmod(dest, entry.mode)
    return ws.root


def restore_checkpoint_workspace(store: Store, checkpoint: Checkpoint, target: str | Path) -> Path:
    return restore_workspace(store, checkpoint.workspace_manifest, target)


def verify_workspace(root: str | Path, manifest: WorkspaceManifest) -> list[str]:
    """Return human-readable mismatches between a directory and a manifest (empty = exact)."""
    scan = Workspace(root).scan()
    problems = []
    for path, entry in manifest.entries.items():
        state = scan.get(path)
        if state is None:
            problems.append(f"missing: {path}")
        elif state.content_hash != entry.content_hash:
            problems.append(f"content differs: {path}")
        elif state.mode != entry.mode:
            problems.append(f"mode differs: {path}")
    for path in scan.keys() - manifest.entries.keys():
        problems.append(f"unexpected: {path}")
    return sorted(problems)
