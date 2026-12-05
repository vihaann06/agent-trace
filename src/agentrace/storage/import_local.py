"""Copy a local SQLite database into Postgres, owned by one account (``agentrace import-local``).

Everything is copied: agents, API keys (only their hashes exist, so they keep working),
runs with their events, file versions, edges, checkpoints, controls and sources, and
fork jobs. Every run, agent and key becomes the account's. Rows already in Postgres
are left alone, so running it again copies only what is new.

File contents stay where they are: point the server's ``AGENTRACE_HOME`` at the same
directory (the default, ``~/.agentrace``, already is).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from agentrace.storage.database import _JSON_COLUMNS, Database
from agentrace.storage.postgres import PostgresDatabase, _strip_nul, translate

# (table, primary key, SQLite order, has owner_id), parents before children
TABLES: list[tuple[str, str, str, bool]] = [
    ("agents", "agent_id", "created_at", True),
    ("api_keys", "key_id", "created_at", True),
    ("runs", "run_id", "started_at", True),
    ("events", "event_id", "run_id, sequence_number", False),
    ("artifact_versions", "artifact_version_id", "seq", False),
    ("edges", "edge_id", "rowid", False),
    ("checkpoints", "checkpoint_id", "run_id, sequence_number", False),
    ("run_controls", "control_id", "created_at, rowid", False),
    ("run_sources", "run_id", "first_received_at", False),
    ("fork_jobs", "job_id", "created_at", False),
]
BATCH = 500


class ImportConflict(Exception):
    pass


@dataclass
class ImportReport:
    user_id: str
    copied: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)  # already in Postgres


def _clean(table: str, row: dict[str, Any], owner_id: str, owned: bool) -> dict[str, Any]:
    row = {k: v for k, v in row.items() if k != "seq"}  # Postgres numbers rows in insertion order itself
    for key in _JSON_COLUMNS & row.keys():
        if row[key] is not None:
            row[key] = json.dumps(_strip_nul(json.loads(row[key])))
    row = {k: _strip_nul(v) for k, v in row.items()}
    if owned:
        row["owner_id"] = owner_id
    return row


def _conflicting_projects(src: Database, dst: PostgresDatabase, owner_id: str) -> list[str]:
    projects = sorted({r["project_id"] for t in ("agents", "api_keys", "runs")
                       for r in src._query(f"SELECT DISTINCT project_id FROM {t}")})
    taken = []
    for project in projects:
        rows = dst._query(
            "SELECT 1 FROM agents WHERE project_id = ? AND owner_id <> ? "
            "UNION SELECT 1 FROM api_keys WHERE project_id = ? AND owner_id <> ? LIMIT 1",
            (project, owner_id, project, owner_id))
        if rows:
            taken.append(project)
    return taken


def import_local(src: Database, dst: PostgresDatabase, owner_id: str) -> ImportReport:
    taken = _conflicting_projects(src, dst, owner_id)
    if taken:
        raise ImportConflict(f"these projects already belong to another account: {', '.join(taken)}")
    report = ImportReport(user_id=owner_id)
    with dst.transaction():
        for table, key, order, owned in TABLES:
            rows = [_clean(table, dict(r), owner_id, owned) for r in src._query(f"SELECT * FROM {table} ORDER BY {order}")]
            copied = 0
            if rows:
                cols = list(rows[0])
                sql = translate(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)}) "
                                f"ON CONFLICT ({key}) DO NOTHING")
                with dst._conn.cursor() as cur:
                    for start in range(0, len(rows), BATCH):  # executemany pipelines the batch
                        cur.executemany(sql, rows[start:start + BATCH])
                        copied += max(cur.rowcount, 0)
            report.copied[table] = copied
            report.skipped[table] = len(rows) - copied
    return report
