"""Workspace scanning, safe path resolution and manifest diffing.

MVP 0 detects writes by comparing full workspace scans before and after each
instrumented event. Cost is O(total bytes in tracked files) per scan because
every file is re-hashed; this is fine for small agent workspaces and is the
main thing to optimize (stat-based caching, fs events) for larger ones.

Scans can only reveal *writes* (created / modified / deleted files). They say
nothing about which files were *read*; reads must be reported explicitly via
``AgenTrace.record_read``.

Symlinks are never followed: symlinked files and directories are skipped
during scans and rejected as tool paths.
"""

from __future__ import annotations

import fnmatch
import mimetypes
import os
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from agentrace.storage.blobs import sha256_file

DEFAULT_IGNORES: tuple[str, ...] = (
    # VCS and tool state
    ".git", ".hg", ".svn", ".agentrace", ".DS_Store",
    # environments / dependencies / caches
    ".venv", "venv", "env", "node_modules", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".next",
    # secrets
    ".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", ".ssh", ".aws",
    ".netrc", "secrets", "*.secret",
)

_EXTRA_TYPES = {
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
    ".jsonl": "application/jsonl",
    ".py": "text/x-python",
    ".ts": "text/x-typescript",
    ".tsx": "text/x-typescript",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".toml": "application/toml",
}


class UnsafePathError(ValueError):
    """Path escapes the workspace, traverses a symlink, or is otherwise unsafe."""


@dataclass(frozen=True)
class FileState:
    content_hash: str
    size_bytes: int
    mode: int


def guess_media_type(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in _EXTRA_TYPES:
        return _EXTRA_TYPES[suffix]
    guessed, _ = mimetypes.guess_type(path)
    return guessed or "application/octet-stream"


class Workspace:
    def __init__(self, root: str | Path, ignore: tuple[str, ...] | list[str] = ()):
        root_path = Path(root).expanduser()
        root_path.mkdir(parents=True, exist_ok=True)
        self.root = root_path.resolve()
        self._root_aliases = (self.root, Path(os.path.abspath(root_path)))
        self.ignore_patterns: tuple[str, ...] = DEFAULT_IGNORES + tuple(ignore)

    # ------------------------------------------------------------------ paths

    def is_ignored(self, rel_path: str) -> bool:
        parts = PurePosixPath(rel_path).parts
        return any(
            fnmatch.fnmatch(part, pattern) for part in parts for pattern in self.ignore_patterns
        )

    def resolve(self, path: str | os.PathLike[str]) -> str:
        """Validate ``path`` and return it as a normalized workspace-relative POSIX path.

        Accepts relative paths (interpreted against the workspace root) and absolute
        paths inside the workspace. Rejects traversal outside the root and any path
        whose components include a symlink.
        """
        raw = os.fspath(path)
        if not raw or "\x00" in raw:
            raise UnsafePathError(f"invalid path: {raw!r}")
        p = Path(raw)
        if p.is_absolute():
            normalized = Path(os.path.normpath(p))
            for alias in self._root_aliases:
                if normalized.is_relative_to(alias):
                    p = normalized.relative_to(alias)
                    break
            else:
                raise UnsafePathError(f"path outside workspace: {raw}")
        norm = os.path.normpath(p)
        if norm == "." or norm.startswith("..") or os.path.isabs(norm):
            raise UnsafePathError(f"path escapes workspace: {raw}")
        current = self.root
        for part in Path(norm).parts:
            current = current / part
            if current.is_symlink():
                raise UnsafePathError(f"symlinks are not followed: {raw}")
        resolved = (self.root / norm).resolve()
        if not resolved.is_relative_to(self.root):
            raise UnsafePathError(f"path escapes workspace: {raw}")
        return PurePosixPath(Path(norm)).as_posix()

    def abspath(self, rel_path: str) -> Path:
        return self.root / self.resolve(rel_path)

    # ---------------------------------------------------------------- scanning

    def stat_file(self, rel_path: str) -> FileState | None:
        path = self.root / rel_path
        try:
            st = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(st.st_mode):
            return None
        return FileState(sha256_file(path), st.st_size, stat.S_IMODE(st.st_mode))

    def scan(self) -> dict[str, FileState]:
        result: dict[str, FileState] = {}
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            base = Path(dirpath)
            rel_dir = base.relative_to(self.root)
            dirnames[:] = sorted(
                d
                for d in dirnames
                if not (base / d).is_symlink()
                and not self.is_ignored((rel_dir / d).as_posix())
            )
            for name in sorted(filenames):
                rel = (rel_dir / name).as_posix()
                if self.is_ignored(rel):
                    continue
                state = self.stat_file(rel)  # lstat: skips symlinks and specials
                if state is not None:
                    result[rel] = state
        return result


@dataclass
class ManifestDiff:
    created: list[str]
    modified: list[str]
    deleted: list[str]

    @property
    def changed(self) -> bool:
        return bool(self.created or self.modified or self.deleted)


def diff_hashes(before: dict[str, str], after: dict[str, str]) -> ManifestDiff:
    created = sorted(p for p in after if p not in before)
    deleted = sorted(p for p in before if p not in after)
    modified = sorted(p for p in after if p in before and before[p] != after[p])
    return ManifestDiff(created, modified, deleted)
