"""Resolution of the local AgenTrace data directory and the shared Store handle.

Layout of ``AGENTRACE_HOME`` (default ``~/.agentrace``)::

    agentrace.db     SQLite metadata (runs, events, artifacts, edges, checkpoints), unless the
                     metadata is in Postgres (``database_url``: accounts, on Supabase)
    blobs/           content-addressed artifact bytes
    workspaces/      isolated workspaces materialized for forked runs
    demo/            workspaces created by the bundled demo
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from agentrace.storage.blobs import BlobStore
from agentrace.storage.database import Database


def resolve_home(home: str | Path | None = None) -> Path:
    if home is not None:
        return Path(home).expanduser().resolve()
    env = os.environ.get("AGENTRACE_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".agentrace").resolve()


@dataclass
class Store:
    home: Path
    db: Database
    blobs: BlobStore

    @classmethod
    def open(cls, home: str | Path | None = None, database_url: str | None = None) -> "Store":
        """``database_url``: a ``postgresql://`` URL to keep metadata in Postgres instead of SQLite.
        File contents (blobs) and forked workspaces stay under ``home`` either way."""
        root = resolve_home(home)
        root.mkdir(parents=True, exist_ok=True)
        if database_url:
            from agentrace.storage.postgres import PostgresDatabase

            db: Database = PostgresDatabase(database_url)
        else:
            db = Database(root / "agentrace.db")
        return cls(home=root, db=db, blobs=BlobStore(root / "blobs"))

    @property
    def workspaces_dir(self) -> Path:
        return self.home / "workspaces"

    def close(self) -> None:
        self.db.close()
