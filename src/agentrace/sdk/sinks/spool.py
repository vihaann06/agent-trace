"""On-disk buffer for ``HttpSink``, so a server outage or a crash does not lose a run.

Layout (one directory per server URL)::

    blobs/<sha256>                  file contents captured by put_blob, not yet confirmed uploaded
    pending/<project>/<n>.jsonl     records that could not be sent yet, one IngestRecord per line,
                                    replayed oldest first (file names sort in write order)

Records are kept per project because an API key can only write to its own project:
a sink replays only its key's project, so another project's key never touches
(and never has the server refuse, and so drop) someone else's saved runs. File
contents are shared: the server accepts any key's upload of a hash it lacks.

Blob files are removed once the server confirms it has the content; a pending file
is removed once every record in it has been accepted (or rejected) by the server.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import time
from pathlib import Path

from agentrace.ingest.protocol import HASH_RE, IngestRecord
from agentrace.storage.blobs import sha256_bytes


def spool_dir_for(home: Path, base_url: str) -> Path:
    """A directory per server, so records are never replayed to the wrong one. Not per key:
    after a key is replaced, the new key must still find what the old one left behind."""
    digest = hashlib.sha256(base_url.rstrip("/").encode()).hexdigest()[:16]
    return home / "spool" / digest


def _atomic_write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Spool:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.blobs_dir = self.root / "blobs"
        self.pending_root = self.root / "pending"
        self.blobs_dir.mkdir(parents=True, exist_ok=True)
        self.pending_root.mkdir(parents=True, exist_ok=True)
        self._counter = 0

    def pending_dir(self, project: str) -> Path:
        # hashed: project names come from agent code and must not become arbitrary paths
        return self.pending_root / hashlib.sha256(project.encode()).hexdigest()[:16]

    # ------------------------------------------------------------------ blobs

    def put_blob(self, data: bytes) -> str:
        content_hash = sha256_bytes(data)
        target = self.blobs_dir / content_hash
        if not target.exists():
            _atomic_write(target, data)
        return content_hash

    def read_blob(self, content_hash: str) -> bytes | None:
        try:
            return (self.blobs_dir / content_hash).read_bytes()
        except FileNotFoundError:
            return None

    def discard_blob(self, content_hash: str) -> None:
        (self.blobs_dir / content_hash).unlink(missing_ok=True)

    def blob_hashes(self) -> set[str]:
        return {p.name for p in self.blobs_dir.iterdir() if HASH_RE.match(p.name)}

    # ---------------------------------------------------------------- records

    def save_records(self, project: str, records: list[IngestRecord]) -> Path | None:
        if not records:
            return None
        self._counter += 1
        # nanosecond time + per-process counter: later writes sort after earlier ones
        name = f"{time.time_ns():020d}-{os.getpid()}-{self._counter:06d}.jsonl"
        target = self.pending_dir(project) / name
        _atomic_write(target, "".join(r.model_dump_json() + "\n" for r in records).encode())
        return target

    def pending_files(self, project: str) -> list[Path]:
        return sorted(self.pending_dir(project).glob("*.jsonl"))

    @staticmethod
    def load(path: Path) -> list[IngestRecord]:
        lines = path.read_text().splitlines()
        return [IngestRecord.model_validate_json(line) for line in lines if line.strip()]

    @staticmethod
    def remove(path: Path) -> None:
        path.unlink(missing_ok=True)

    def is_empty(self) -> bool:
        return not any(self.pending_root.glob("*/*.jsonl")) and not self.blob_hashes()
