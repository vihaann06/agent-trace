"""Local content-addressed blob storage (SHA-256).

Blobs are immutable and deduplicated: storing the same bytes twice is a no-op.
Layout: ``<root>/<hash[:2]>/<hash[2:]>``. Writes are atomic (temp file + rename).
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


class BlobStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, content_hash: str) -> Path:
        if not _HASH_RE.match(content_hash):
            raise ValueError(f"invalid content hash: {content_hash!r}")
        return self.root / content_hash[:2] / content_hash[2:]

    def exists(self, content_hash: str) -> bool:
        return self._path(content_hash).exists()

    def put(self, data: bytes) -> str:
        content_hash = sha256_bytes(data)
        target = self._path(content_hash)
        if target.exists():
            return content_hash
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return content_hash

    def put_file(self, path: Path) -> tuple[str, int]:
        """Store a file's current bytes. Returns (hash, size) of what was stored."""
        data = Path(path).read_bytes()
        return self.put(data), len(data)

    def get(self, content_hash: str) -> bytes:
        path = self._path(content_hash)
        if not path.exists():
            raise KeyError(f"blob not found: {content_hash}")
        return path.read_bytes()

    def all_hashes(self) -> list[str]:
        return [p.parent.name + p.name for p in self.root.glob("??/*") if p.is_file() and not p.name.startswith(".")]

    def delete(self, content_hash: str) -> int:
        """Remove a blob; returns the bytes freed (0 if it was not there)."""
        path = self._path(content_hash)
        try:
            size = path.stat().st_size
            path.unlink()
            return size
        except FileNotFoundError:
            return 0
