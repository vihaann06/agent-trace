"""``PostgresDatabase``: the ``Database`` API over Postgres (Supabase), for accounts.

The schema is a Supabase migration (``supabase/migrations``), not created here: the tables
live in the ``agentrace`` schema, with an ``owner_id`` on runs, agents and API keys. This
class translates the SQLite-flavoured SQL of ``Database`` (``?`` and ``:name``
placeholders) and covers the few differences:

* insertion order comes from identity columns (``seq``) instead of SQLite's ``rowid``;
* JSON columns are ``jsonb`` and come back already decoded, timestamps are ``timestamptz``;
* Postgres text cannot hold NUL characters, so they are replaced (with U+FFFD) on the way in.

One connection, used under the same lock as SQLite, in autocommit mode: ``transaction()``
issues BEGIN/COMMIT itself. A dropped connection is reopened on the next statement outside
a transaction. Use a direct connection or Supabase's *session* pooler (port 5432); the
transaction pooler cannot keep the connection's ``search_path``.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from contextlib import contextmanager
from functools import lru_cache
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg.types.string import TextLoader
from pydantic import BaseModel

from agentrace.storage.database import _JSON_COLUMNS, Database

logger = logging.getLogger("agentrace.storage")

DEFAULT_SCHEMA = "agentrace"
_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


@lru_cache(maxsize=1024)
def translate(sql: str) -> str:
    """SQLite placeholders to psycopg's: ``?`` -> ``%s``, ``:name`` -> ``%(name)s``; ``%`` is escaped.

    The SQL in ``Database`` never has ``?`` or ``:`` inside string literals, and no ``::`` casts."""
    sql = sql.replace("%", "%%")
    sql = re.sub(r"(?<![:\w]):([A-Za-z_]\w*)", r"%(\1)s", sql)
    return sql.replace("?", "%s")


def _strip_nul(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "�") if "\x00" in value else value
    if isinstance(value, dict):
        return {_strip_nul(k): _strip_nul(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_strip_nul(v) for v in value]
    return value


class PostgresDatabase(Database):
    _ORDER = "seq"
    IntegrityError = psycopg.errors.IntegrityError
    DataError = (psycopg.errors.DataError, OverflowError)

    def __init__(self, url: str, schema: str = DEFAULT_SCHEMA):
        if not _SCHEMA_RE.match(schema):
            raise ValueError(f"invalid schema name: {schema!r}")
        self.url = url
        self.schema = schema
        self.path = None  # type: ignore[assignment]
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._conn = self._connect()
        missing = self._exec("SELECT to_regclass(?) AS t", (f"{schema}.runs",)).fetchone()["t"] is None
        if missing:
            raise RuntimeError(
                f"the Postgres database has no {schema}.runs table: apply the migrations in supabase/migrations first"
            )

    def _connect(self) -> psycopg.Connection:
        # prepare_threshold=None: no server-side prepared statements, which poolers do not support
        conn = psycopg.connect(self.url, autocommit=True, row_factory=dict_row, prepare_threshold=None,
                               connect_timeout=15)
        conn.adapters.register_loader("uuid", TextLoader)  # owner ids are plain strings in the models
        conn.execute(f"SET search_path TO {self.schema}, public")
        conn.execute("SET TIME ZONE 'UTC'")
        return conn

    @property
    def description(self) -> str:
        info = self._conn.info
        return f"Postgres {info.host}:{info.port}/{info.dbname} (schema {self.schema})"

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ dialect

    def _exec(self, sql: str, params: Any = ()) -> Any:
        if isinstance(params, dict):
            params = {k: _strip_nul(v) for k, v in params.items()}
        else:
            params = [_strip_nul(v) for v in params]
        statement = translate(sql)
        try:
            return self._conn.execute(statement, params)
        except psycopg.OperationalError:
            if self._tx_depth > 0 or not self._conn.closed:
                raise
            logger.warning("Postgres connection lost; reconnecting")
            self._conn = self._connect()
            return self._conn.execute(statement, params)

    def _decode_json(self, value: Any) -> Any:
        return value  # jsonb arrives decoded

    def _with_seq(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        return row  # identity column

    def _to_row(self, model: BaseModel) -> dict[str, Any]:  # type: ignore[override]
        # NULs are removed before JSON encoding: jsonb rejects the escape "\u0000" as well
        row = _strip_nul(model.model_dump(mode="json"))
        for key in _JSON_COLUMNS & row.keys():
            row[key] = json.dumps(row[key])
        return row

    def _commit(self) -> None:
        pass  # autocommit, or COMMIT at the end of transaction()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            if self._tx_depth == 0:
                if self._conn.closed:
                    self._conn = self._connect()
                self._conn.execute("BEGIN")
            self._tx_depth += 1
            try:
                yield
            except BaseException:
                self._tx_depth -= 1
                if self._tx_depth == 0 and not self._conn.closed:
                    self._conn.execute("ROLLBACK")
                raise
            self._tx_depth -= 1
            if self._tx_depth == 0:
                self._conn.execute("COMMIT")

    # ----------------------------------------------------------------- accounts

    def get_profile(self, user_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT email, display_name FROM profiles WHERE user_id = ?", (user_id,))
        return dict(rows[0]) if rows else None

    def user_id_for_email(self, email: str) -> str | None:
        """The Supabase Auth user with this email (needs a role that can read ``auth.users``)."""
        rows = self._query("SELECT id FROM auth.users WHERE lower(email) = lower(?)", (email,))
        return str(rows[0]["id"]) if rows else None
