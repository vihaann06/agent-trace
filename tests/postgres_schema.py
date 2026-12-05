"""A throwaway copy of the Supabase schema for running the tests on Postgres.

Set ``AGENTRACE_TEST_DATABASE_URL`` to a Postgres you can create schemas in, and the
``store`` fixture runs every test that uses it against Postgres instead of SQLite. The
schema comes from the real migration with what plain Postgres lacks taken out: Supabase's
``auth`` schema (owner foreign keys, the new-user trigger) and its ``anon`` /
``authenticated`` roles. ``owner_id`` is nullable here so tests written for single-user
mode run unchanged; ownership has its own tests (tests/test_accounts.py).
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import psycopg

MIGRATION = Path(__file__).resolve().parents[1] / "supabase" / "migrations" / "20261205000000_agentrace_accounts.sql"


def schema_sql(schema: str) -> str:
    sql = MIGRATION.read_text()
    sql = re.sub(r"create function agentrace\.handle_new_user\(\).*?execute function agentrace\.handle_new_user\(\);",
                 "", sql, flags=re.S)
    sql = sql.replace(" references auth.users (id) on delete cascade", "")
    sql = sql.replace("owner_id uuid not null", "owner_id uuid")
    sql = "\n".join(line for line in sql.splitlines() if "anon, authenticated" not in line)
    return sql.replace("agentrace.", f"{schema}.").replace("schema if not exists agentrace", f"schema {schema}")


def create_schema(url: str) -> str:
    schema = f"agentrace_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(schema_sql(schema))
    return schema


def truncate(url: str, schema: str) -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = %s", (schema,))]
        conn.execute(f"TRUNCATE {', '.join(f'{schema}.{t}' for t in tables)} RESTART IDENTITY CASCADE")


def drop_schema(url: str, schema: str) -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(f"DROP SCHEMA {schema} CASCADE")
