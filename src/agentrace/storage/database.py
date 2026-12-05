"""SQLite persistence for runs, events, artifact versions, edges and checkpoints.

The SDK (writer) and the API server (reader, plus forks) open the same file.
Every write commits immediately so a concurrently running server sees events
as soon as the SDK records them. WAL mode allows one writer alongside readers.

Two families of write methods exist:

* ``insert_*`` / ``save_*`` are strict: inserting an existing id raises, and
  saving a missing row raises. They catch programming errors in tests.
* ``write_*`` are idempotent and are what trace sinks use. Records can arrive
  more than once (a network client retries a batch it is unsure about), so a
  repeated write is a no-op for immutable records (artifact versions, edges,
  checkpoints) and a replace for mutable ones (runs, events). A replace never
  moves a finished run or event back to ``running``, so a stale copy that
  arrives late cannot undo a newer one, and never moves an event to another run.

``transaction()`` groups writes so they commit (or roll back) together.

Accounts: runs, agents and API keys have an ``owner_id`` (a Supabase Auth user id, or NULL
without accounts). New runs get the owner in context (``storage.ownership``) or their parent's.
Methods that list take ``owner_id``: None means every owner (no accounts), anything else filters.

``PostgresDatabase`` (``storage.postgres``) is the same class over Supabase Postgres: every
statement goes through ``_exec``, which it translates, and the few dialect differences are
the ``_ORDER`` / ``_decode_json`` / ``_with_seq`` hooks.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime
from typing import Any, Iterable, Iterator, TypeVar

from pydantic import BaseModel

from agentrace.storage.ownership import current_owner
from agentrace.models import (
    ApiKey,
    ArtifactVersion,
    Checkpoint,
    ControlKind,
    Edge,
    Event,
    Run,
    RunControl,
    RunSource,
    Agent,
    ForkJob,
    ForkJobStatus,
)

T = TypeVar("T", bound=BaseModel)

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    owner_id TEXT,
    project_id TEXT NOT NULL,
    task TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    parent_run_id TEXT,
    forked_from_checkpoint_id TEXT,
    instruction TEXT,
    workspace_path TEXT NOT NULL,
    adapter_name TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    agent_id TEXT NOT NULL,
    parent_event_id TEXT,
    sequence_number INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    name TEXT NOT NULL,
    inputs TEXT,
    outputs TEXT,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    error TEXT,
    UNIQUE (run_id, sequence_number)
);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, sequence_number);
CREATE TABLE IF NOT EXISTS artifact_versions (
    artifact_version_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    path TEXT NOT NULL,
    content_hash TEXT,
    size_bytes INTEGER NOT NULL,
    media_type TEXT NOT NULL,
    change_type TEXT NOT NULL,
    produced_by_event_id TEXT,
    restored_from_version_id TEXT,
    created_at TEXT NOT NULL,
    seq INTEGER NOT NULL  -- insertion order, for stable history ordering
);
CREATE INDEX IF NOT EXISTS idx_av_run_path ON artifact_versions(run_id, path);
CREATE INDEX IF NOT EXISTS idx_av_producer ON artifact_versions(produced_by_event_id);
CREATE TABLE IF NOT EXISTS edges (
    edge_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    source_node_id TEXT NOT NULL,
    target_node_id TEXT NOT NULL,
    edge_type TEXT NOT NULL,
    metadata TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_edges_run ON edges(run_id);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(source_node_id);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(target_node_id);
CREATE TABLE IF NOT EXISTS checkpoints (
    checkpoint_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    boundary_event_id TEXT NOT NULL,
    position TEXT NOT NULL,
    sequence_number INTEGER NOT NULL,
    agent_state TEXT NOT NULL,
    workspace_manifest TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ckpt_run ON checkpoints(run_id, sequence_number);
CREATE TABLE IF NOT EXISTS run_controls (
    control_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    kind TEXT NOT NULL,
    text TEXT,
    created_at TEXT NOT NULL,
    delivered_at TEXT,
    delivered_event_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_controls_run ON run_controls(run_id, delivered_at);
CREATE TABLE IF NOT EXISTS api_keys (
    key_id TEXT PRIMARY KEY,
    owner_id TEXT,
    project_id TEXT NOT NULL,
    name TEXT NOT NULL,
    secret_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    owner_id TEXT,
    name TEXT NOT NULL,
    project_id TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fork_jobs (
    job_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    checkpoint_id TEXT NOT NULL,
    parent_run_id TEXT NOT NULL,
    run_id TEXT NOT NULL UNIQUE,
    adapter_name TEXT NOT NULL,
    instruction TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    claimed_at TEXT,
    finished_at TEXT,
    worker TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_project ON fork_jobs(project_id, status, created_at);
CREATE TABLE IF NOT EXISTS worker_heartbeats (
    project_id TEXT PRIMARY KEY,
    worker TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_sources (
    run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
    key_id TEXT NOT NULL REFERENCES api_keys(key_id),
    first_received_at TEXT NOT NULL,
    last_received_at TEXT NOT NULL
);
"""

_JSON_COLUMNS = {"inputs", "outputs", "metadata", "agent_state", "workspace_manifest"}
# Added after the first release: databases created before then get them on open.
_ADDED_COLUMNS = [("runs", "owner_id", "TEXT"), ("api_keys", "owner_id", "TEXT"), ("agents", "owner_id", "TEXT")]
_INDEXES_AFTER_COLUMNS = """
CREATE INDEX IF NOT EXISTS idx_runs_owner ON runs(owner_id, project_id, started_at);
CREATE INDEX IF NOT EXISTS idx_runs_parent ON runs(parent_run_id);
"""


class Database:
    # Column that orders rows by insertion where the table has no sequence of its own.
    _ORDER = "rowid"
    IntegrityError: type[Exception] | tuple[type[Exception], ...] = sqlite3.IntegrityError
    DataError: type[Exception] | tuple[type[Exception], ...] = OverflowError  # e.g. an integer too large

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._tx_depth = 0  # > 0 while inside transaction(); commits are deferred to the outermost
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            for table, column, kind in _ADDED_COLUMNS:
                existing = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
                if column not in existing:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            self._conn.executescript(_INDEXES_AFTER_COLUMNS)
            self._conn.commit()

    @property
    def description(self) -> str:
        return f"SQLite at {self.path}"

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ helpers

    def _exec(self, sql: str, params: Any = ()) -> Any:
        """Run one statement (``?`` or ``:name`` placeholders) and return the cursor. Callers hold the lock."""
        return self._conn.execute(sql, params)

    def _decode_json(self, value: Any) -> Any:
        return json.loads(value) if value is not None else None

    @staticmethod
    def _ts(value: Any) -> datetime | None:
        if value is None or isinstance(value, datetime):
            return value
        return datetime.fromisoformat(value)

    def _with_seq(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        """Give an insertion-ordered row its ``seq`` (Postgres assigns it itself)."""
        row["seq"] = self._exec(f"SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM {table}").fetchone()["n"]
        return row

    @staticmethod
    def _to_row(model: BaseModel) -> dict[str, Any]:
        row = model.model_dump(mode="json")
        for key in _JSON_COLUMNS & row.keys():
            row[key] = json.dumps(row[key])
        return row

    def _from_row(self, cls: type[T], row: Any) -> T | None:
        if row is None:
            return None
        data = {k: row[k] for k in row.keys() if k in cls.model_fields}
        for key in _JSON_COLUMNS & data.keys():
            data[key] = self._decode_json(data[key])
        return cls.model_validate(data)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Commit every write inside the block together, or none of them if it raises.

        Holds the connection lock for the whole block. Nested blocks join the outer one.
        """
        with self._lock:
            self._tx_depth += 1
            try:
                yield
            except BaseException:
                self._tx_depth -= 1
                if self._tx_depth == 0:
                    self._conn.rollback()
                raise
            self._tx_depth -= 1
            if self._tx_depth == 0:
                self._conn.commit()

    def _commit(self) -> None:
        if self._tx_depth == 0:
            self._conn.commit()

    def _write(self, sql: str, params: Any = ()) -> Any:
        """Run one write statement and commit it (unless inside ``transaction()``)."""
        with self._lock:
            cur = self._exec(sql, params)
            self._commit()
        return cur

    def _insert(self, table: str, row: dict[str, Any]) -> None:
        cols = ", ".join(row)
        params = ", ".join(f":{c}" for c in row)
        self._write(f"INSERT INTO {table} ({cols}) VALUES ({params})", row)

    def _insert_if_absent(self, table: str, key: str, row: dict[str, Any]) -> bool:
        """Insert unless a row with the same primary key exists. Returns True if inserted."""
        cols = ", ".join(row)
        params = ", ".join(f":{c}" for c in row)
        cur = self._write(f"INSERT INTO {table} ({cols}) VALUES ({params}) ON CONFLICT({key}) DO NOTHING", row)
        return cur.rowcount == 1

    def _upsert_status_row(self, table: str, key: str, row: dict[str, Any]) -> None:
        """Insert or replace a row that has a ``status`` column, never reverting a finished
        row to ``running`` and never moving a row to another run (see module docstring).
        An owner, once set, is kept."""
        cols = ", ".join(row)
        params = ", ".join(f":{c}" for c in row)
        assignments = ", ".join(
            f"{c} = COALESCE({table}.{c}, excluded.{c})" if c == "owner_id" else f"{c} = excluded.{c}"
            for c in row if c != key
        )
        same_run = f" AND {table}.run_id = excluded.run_id" if key != "run_id" else ""
        self._write(
            f"INSERT INTO {table} ({cols}) VALUES ({params}) "
            f"ON CONFLICT({key}) DO UPDATE SET {assignments} "
            f"WHERE NOT ({table}.status != 'running' AND excluded.status = 'running'){same_run}",
            row,
        )

    def _update(self, table: str, key: str, key_value: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{c} = :{c}" for c in fields)
        cur = self._write(f"UPDATE {table} SET {assignments} WHERE {key} = :__key", {**fields, "__key": key_value})
        if cur.rowcount != 1:
            raise KeyError(f"{table}: no row with {key}={key_value}")

    def _query(self, sql: str, params: Iterable[Any] = ()) -> list[Any]:
        with self._lock:
            return self._exec(sql, tuple(params)).fetchall()

    def _query_models(self, cls: type[T], sql: str, params: Iterable[Any] = ()) -> list[T]:
        return [self._from_row(cls, r) for r in self._query(sql, params)]  # type: ignore[misc]

    @staticmethod
    def _where(clauses: list[tuple[str, Any]]) -> tuple[str, list[Any]]:
        """``WHERE a = ? AND ...`` for the clauses whose value is not None."""
        used = [(sql, v) for sql, v in clauses if v is not None]
        return (f"WHERE {' AND '.join(sql for sql, _ in used)}" if used else ""), [v for _, v in used]

    # --------------------------------------------------------------------- runs

    def _run_row(self, run: Run) -> dict[str, Any]:
        """The row for a new run: the owner in context, or else its parent's."""
        row = self._to_row(run)
        owner = current_owner()
        if owner is None and run.parent_run_id:
            owner = self.run_owner(run.parent_run_id)
        row["owner_id"] = owner
        return row

    def insert_run(self, run: Run) -> None:
        self._insert("runs", self._run_row(run))

    def save_run(self, run: Run) -> None:
        row = self._to_row(run)
        run_id = row.pop("run_id")
        self._update("runs", "run_id", run_id, row)

    def write_run(self, run: Run) -> None:
        """Idempotent insert-or-replace (see module docstring)."""
        self._upsert_status_row("runs", "run_id", self._run_row(run))

    def get_run(self, run_id: str) -> Run | None:
        rows = self._query("SELECT * FROM runs WHERE run_id = ?", (run_id,))
        return self._from_row(Run, rows[0] if rows else None)

    def run_owner(self, run_id: str) -> str | None:
        rows = self._query("SELECT owner_id FROM runs WHERE run_id = ?", (run_id,))
        return str(rows[0]["owner_id"]) if rows and rows[0]["owner_id"] is not None else None

    def child_run_ids(self, run_id: str) -> list[str]:
        rows = self._query("SELECT run_id FROM runs WHERE parent_run_id = ? ORDER BY started_at", (run_id,))
        return [r["run_id"] for r in rows]

    def delete_runs(self, run_ids: list[str]) -> None:
        """Delete runs and everything recorded for them, in one transaction. The caller makes sure no
        remaining run depends on them (forks reference their parent's checkpoints and files)."""
        if not run_ids:
            return
        marks = ", ".join("?" for _ in run_ids)
        with self.transaction():
            for table in ("edges", "run_controls", "checkpoints", "events", "artifact_versions", "run_sources"):
                self._exec(f"DELETE FROM {table} WHERE run_id IN ({marks})", run_ids)
            self._exec(f"DELETE FROM fork_jobs WHERE run_id IN ({marks}) OR parent_run_id IN ({marks})",
                       run_ids + run_ids)
            self._exec(f"DELETE FROM runs WHERE run_id IN ({marks})", run_ids)

    def referenced_content_hashes(self) -> set[str]:
        """Every blob hash still in use: file versions and checkpoint manifests."""
        rows = self._query("SELECT DISTINCT content_hash FROM artifact_versions WHERE content_hash IS NOT NULL")
        hashes = {r["content_hash"] for r in rows}
        for r in self._query("SELECT workspace_manifest FROM checkpoints"):
            for entry in (self._decode_json(r["workspace_manifest"]) or {}).get("entries", {}).values():
                if entry.get("content_hash"):
                    hashes.add(entry["content_hash"])
        return hashes

    def list_runs(self, project_id: str | None = None, owner_id: str | None = None) -> list[Run]:
        where, params = self._where([("project_id = ?", project_id), ("owner_id = ?", owner_id)])
        return self._query_models(Run, f"SELECT * FROM runs {where} ORDER BY started_at", params)

    def run_stats(self, owner_id: str | None = None) -> dict[str, dict[str, int]]:
        """Per run: event count, validation count, failed validation count (one query)."""
        scope, params = ("", []) if owner_id is None else (
            "WHERE run_id IN (SELECT run_id FROM runs WHERE owner_id = ?)", [owner_id])
        rows = self._query(
            "SELECT run_id, COUNT(*) AS events,"
            " SUM(CASE WHEN event_type = 'validation' THEN 1 ELSE 0 END) AS validations,"
            " SUM(CASE WHEN event_type = 'validation' AND status = 'failed' THEN 1 ELSE 0 END) AS failed_validations"
            f" FROM events {scope} GROUP BY run_id",
            params,
        )
        return {
            r["run_id"]: {
                "events": int(r["events"]),
                "validations": int(r["validations"] or 0),
                "failed_validations": int(r["failed_validations"] or 0),
            }
            for r in rows
        }

    def run_lineage(self, run_id: str) -> list[Run]:
        """The run followed by its ancestors (parent, grandparent, ...)."""
        lineage: list[Run] = []
        current = self.get_run(run_id)
        while current is not None and current.run_id not in {r.run_id for r in lineage}:
            lineage.append(current)
            current = self.get_run(current.parent_run_id) if current.parent_run_id else None
        return lineage

    # ------------------------------------------------------------------- events

    def next_sequence_number(self, run_id: str) -> int:
        rows = self._query(
            "SELECT COALESCE(MAX(sequence_number), -1) + 1 AS n FROM events WHERE run_id = ?",
            (run_id,),
        )
        return int(rows[0]["n"])

    def insert_event(self, event: Event) -> None:
        self._insert("events", self._to_row(event))

    def save_event(self, event: Event) -> None:
        row = self._to_row(event)
        event_id = row.pop("event_id")
        self._update("events", "event_id", event_id, row)

    def write_event(self, event: Event) -> None:
        """Idempotent insert-or-replace (see module docstring)."""
        self._upsert_status_row("events", "event_id", self._to_row(event))

    def get_event(self, event_id: str) -> Event | None:
        rows = self._query("SELECT * FROM events WHERE event_id = ?", (event_id,))
        return self._from_row(Event, rows[0] if rows else None)

    def list_events(self, run_id: str, after_sequence: int | None = None) -> list[Event]:
        if after_sequence is None:
            return self._query_models(
                Event, "SELECT * FROM events WHERE run_id = ? ORDER BY sequence_number", (run_id,)
            )
        return self._query_models(
            Event,
            "SELECT * FROM events WHERE run_id = ? AND sequence_number > ? ORDER BY sequence_number",
            (run_id, after_sequence),
        )

    # -------------------------------------------------------- artifact versions

    def insert_artifact_version(self, version: ArtifactVersion) -> None:
        with self._lock:
            self._insert("artifact_versions", self._with_seq("artifact_versions", self._to_row(version)))

    def write_artifact_version(self, version: ArtifactVersion) -> None:
        """Idempotent: versions are immutable, so a repeat is ignored (and keeps its order)."""
        with self._lock:
            self._insert_if_absent("artifact_versions", "artifact_version_id",
                                   self._with_seq("artifact_versions", self._to_row(version)))

    def get_artifact_version(self, version_id: str) -> ArtifactVersion | None:
        rows = self._query(
            "SELECT * FROM artifact_versions WHERE artifact_version_id = ?", (version_id,)
        )
        return self._from_row(ArtifactVersion, rows[0] if rows else None)

    def list_artifact_versions(
        self,
        run_id: str | None = None,
        path: str | None = None,
        produced_by_event_id: str | None = None,
    ) -> list[ArtifactVersion]:
        where, params = self._where(
            [("run_id = ?", run_id), ("path = ?", path), ("produced_by_event_id = ?", produced_by_event_id)])
        return self._query_models(
            ArtifactVersion, f"SELECT * FROM artifact_versions {where} ORDER BY seq", params
        )

    # -------------------------------------------------------------------- edges

    def insert_edge(self, edge: Edge) -> None:
        self._insert("edges", self._to_row(edge))

    def write_edge(self, edge: Edge) -> None:
        """Idempotent: edges are immutable, so a repeat is ignored."""
        self._insert_if_absent("edges", "edge_id", self._to_row(edge))

    def list_edges(self, run_ids: Iterable[str]) -> list[Edge]:
        ids = list(run_ids)
        if not ids:
            return []
        marks = ", ".join("?" for _ in ids)
        return self._query_models(
            Edge, f"SELECT * FROM edges WHERE run_id IN ({marks}) ORDER BY {self._ORDER}", ids
        )

    # -------------------------------------------------------------- checkpoints

    def insert_checkpoint(self, checkpoint: Checkpoint) -> None:
        self._insert("checkpoints", self._to_row(checkpoint))

    def write_checkpoint(self, checkpoint: Checkpoint) -> None:
        """Idempotent: checkpoints are immutable, so a repeat is ignored."""
        self._insert_if_absent("checkpoints", "checkpoint_id", self._to_row(checkpoint))

    def get_checkpoint(self, checkpoint_id: str) -> Checkpoint | None:
        rows = self._query("SELECT * FROM checkpoints WHERE checkpoint_id = ?", (checkpoint_id,))
        return self._from_row(Checkpoint, rows[0] if rows else None)

    def list_checkpoints(self, run_id: str) -> list[Checkpoint]:
        return self._query_models(
            Checkpoint,
            "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY sequence_number",
            (run_id,),
        )

    # ------------------------------------------------------------- run controls

    def insert_control(self, control: RunControl) -> None:
        self._insert("run_controls", self._to_row(control))

    def get_control(self, control_id: str) -> RunControl | None:
        rows = self._query("SELECT * FROM run_controls WHERE control_id = ?", (control_id,))
        return self._from_row(RunControl, rows[0] if rows else None)

    def list_controls(
        self, run_id: str, pending_only: bool = False, kind: ControlKind | None = None
    ) -> list[RunControl]:
        sql = "SELECT * FROM run_controls WHERE run_id = ?"
        params: list[Any] = [run_id]
        if pending_only:
            sql += " AND delivered_at IS NULL"
        if kind is not None:
            sql += " AND kind = ?"
            params.append(kind.value)
        return self._query_models(RunControl, sql + f" ORDER BY created_at, {self._ORDER}", params)

    def mark_control_delivered(self, control_id: str, delivered_at: str, event_id: str | None) -> None:
        self._update(
            "run_controls", "control_id", control_id,
            {"delivered_at": delivered_at, "delivered_event_id": event_id},
        )

    def checkpoints_for_event(self, event_id: str) -> list[Checkpoint]:
        return self._query_models(
            Checkpoint, "SELECT * FROM checkpoints WHERE boundary_event_id = ?", (event_id,)
        )

    # ----------------------------------------------------------------- api keys

    def insert_api_key(self, key: ApiKey) -> None:
        self._insert("api_keys", self._to_row(key))

    def get_api_key(self, key_id: str) -> ApiKey | None:
        rows = self._query("SELECT * FROM api_keys WHERE key_id = ?", (key_id,))
        return self._from_row(ApiKey, rows[0] if rows else None)

    def list_api_keys(self, include_revoked: bool = False, owner_id: str | None = None,
                      project_id: str | None = None) -> list[ApiKey]:
        where, params = self._where([("owner_id = ?", owner_id), ("project_id = ?", project_id)])
        if not include_revoked:
            where = f"{where} AND revoked_at IS NULL" if where else "WHERE revoked_at IS NULL"
        return self._query_models(ApiKey, f"SELECT * FROM api_keys {where} ORDER BY created_at", params)

    def set_api_key_used(self, key_id: str, used_at: str) -> None:
        self._update("api_keys", "key_id", key_id, {"last_used_at": used_at})

    def revoke_api_key(self, key_id: str, revoked_at: str) -> None:
        self._update("api_keys", "key_id", key_id, {"revoked_at": revoked_at})

    # -------------------------------------------------------------- run sources

    def get_run_source(self, run_id: str) -> RunSource | None:
        rows = self._query("SELECT * FROM run_sources WHERE run_id = ?", (run_id,))
        return self._from_row(RunSource, rows[0] if rows else None)

    def list_run_sources(self, owner_id: str | None = None) -> dict[str, RunSource]:
        scope, params = ("", []) if owner_id is None else (
            "WHERE run_id IN (SELECT run_id FROM runs WHERE owner_id = ?)", [owner_id])
        return {s.run_id: s for s in self._query_models(RunSource, f"SELECT * FROM run_sources {scope}", params)}

    def touch_run_source(self, run_id: str, key_id: str, received_at: str) -> None:
        """Record that ``key_id`` sent data for ``run_id`` (the first key to do so is kept)."""
        self._write(
            "INSERT INTO run_sources (run_id, key_id, first_received_at, last_received_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET last_received_at = excluded.last_received_at",
            (run_id, key_id, received_at, received_at),
        )

    # ------------------------------------------------------------------- agents

    def insert_agent(self, agent: Agent) -> None:
        self._insert("agents", self._to_row(agent))

    def get_agent(self, agent_id: str) -> Agent | None:
        rows = self._query("SELECT * FROM agents WHERE agent_id = ?", (agent_id,))
        return self._from_row(Agent, rows[0] if rows else None)

    def get_agent_by_project(self, project_id: str) -> Agent | None:
        rows = self._query("SELECT * FROM agents WHERE project_id = ?", (project_id,))
        return self._from_row(Agent, rows[0] if rows else None)

    def list_agents(self, owner_id: str | None = None) -> list[Agent]:
        where, params = self._where([("owner_id = ?", owner_id)])
        return self._query_models(Agent, f"SELECT * FROM agents {where} ORDER BY created_at", params)

    def delete_project_records(self, project_id: str) -> None:
        """Delete a project's agent, API keys, fork jobs and worker heartbeat (not its runs: see
        ``delete_runs``, which must run first since run_sources reference the keys)."""
        with self.transaction():
            for table in ("fork_jobs", "worker_heartbeats", "api_keys", "agents"):
                self._exec(f"DELETE FROM {table} WHERE project_id = ?", (project_id,))

    def project_exists(self, project_id: str) -> bool:
        """True if any agent, run or API key already uses this project id."""
        return bool(self._query(
            "SELECT 1 FROM agents WHERE project_id = ? UNION SELECT 1 FROM runs WHERE project_id = ? "
            "UNION SELECT 1 FROM api_keys WHERE project_id = ? LIMIT 1", (project_id, project_id, project_id)))

    def blob_visible_to_project(self, content_hash: str, project_id: str) -> bool:
        """True if a run sent with a key of ``project_id`` recorded a file version with these contents."""
        return bool(self._query(
            "SELECT 1 FROM artifact_versions av JOIN run_sources rs ON av.run_id = rs.run_id "
            "JOIN api_keys k ON rs.key_id = k.key_id WHERE av.content_hash = ? AND k.project_id = ? LIMIT 1",
            (content_hash, project_id)))

    # ------------------------------------------------------------------ accounts

    def get_profile(self, user_id: str) -> dict[str, Any] | None:
        """The account's profile (``email``, ``display_name``), where accounts are stored (Postgres)."""
        return None

    # ---------------------------------------------------------------- fork jobs

    def insert_fork_job(self, job: ForkJob) -> None:
        self._insert("fork_jobs", self._to_row(job))

    def get_fork_job(self, job_id: str) -> ForkJob | None:
        rows = self._query("SELECT * FROM fork_jobs WHERE job_id = ?", (job_id,))
        return self._from_row(ForkJob, rows[0] if rows else None)

    def list_fork_jobs(self, project_id: str | None = None) -> list[ForkJob]:
        where, params = self._where([("project_id = ?", project_id)])
        return self._query_models(ForkJob, f"SELECT * FROM fork_jobs {where} ORDER BY created_at", params)

    def claim_fork_job(self, project_id: str, worker: str, claimed_at: str) -> ForkJob | None:
        """Atomically take the oldest queued job of a project for ``worker``."""
        with self.transaction():
            rows = self._query(
                "SELECT job_id FROM fork_jobs WHERE project_id = ? AND status = ? ORDER BY created_at LIMIT 1",
                (project_id, ForkJobStatus.QUEUED.value))
            if not rows:
                return None
            job_id = rows[0]["job_id"]
            self._update("fork_jobs", "job_id", job_id, {"status": ForkJobStatus.RUNNING.value,
                                                         "claimed_at": claimed_at, "worker": worker})
        return self.get_fork_job(job_id)

    def finish_fork_job(self, job_id: str, status: ForkJobStatus, finished_at: str, error: str | None) -> None:
        self._update("fork_jobs", "job_id", job_id,
                     {"status": status.value, "finished_at": finished_at, "error": error})

    # ---------------------------------------------------------- worker liveness

    def touch_worker(self, project_id: str, worker: str, seen_at: str) -> None:
        self._write(
            "INSERT INTO worker_heartbeats (project_id, worker, last_seen_at) VALUES (?, ?, ?) "
            "ON CONFLICT(project_id) DO UPDATE SET worker = excluded.worker, last_seen_at = excluded.last_seen_at",
            (project_id, worker, seen_at))

    def worker_heartbeat(self, project_id: str) -> tuple[str, datetime] | None:
        rows = self._query("SELECT worker, last_seen_at FROM worker_heartbeats WHERE project_id = ?", (project_id,))
        return (rows[0]["worker"], self._ts(rows[0]["last_seen_at"])) if rows else None
