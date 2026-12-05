import os

import pytest

from agentrace.sdk.tracer import AgenTrace
from agentrace.storage.home import Store

# Run the tests that use the `store` fixture on Postgres instead of SQLite (see tests/postgres_schema.py).
PG_URL = os.environ.get("AGENTRACE_TEST_DATABASE_URL")


_SERVER_SETTINGS = ("AGENTRACE_SUPABASE_URL", "AGENTRACE_SUPABASE_JWT_SECRET", "AGENTRACE_DATABASE_URL",
                    "AGENTRACE_TEST_DATABASE_URL")


@pytest.fixture(autouse=True)
def _isolated_from_local_settings(monkeypatch):
    """Tests (and servers they start) never read the developer's .env or accounts settings."""
    monkeypatch.setenv("AGENTRACE_NO_DOTENV", "1")
    for name in _SERVER_SETTINGS:
        monkeypatch.delenv(name, raising=False)


def pytest_configure(config):
    config.addinivalue_line("markers", "sqlite_only: uses the CLI on a local --home, so not with the Postgres store")


def pytest_collection_modifyitems(config, items):
    if PG_URL:
        skip = pytest.mark.skip(reason="SQLite only (CLI on a local --home)")
        for item in items:
            if "sqlite_only" in item.keywords:
                item.add_marker(skip)


@pytest.fixture(scope="session")
def pg_schema():
    if not PG_URL:
        yield None
        return
    from tests.postgres_schema import create_schema, drop_schema

    schema = create_schema(PG_URL)
    yield schema
    drop_schema(PG_URL, schema)


@pytest.fixture
def store(tmp_path, pg_schema):
    if pg_schema is None:
        s = Store.open(tmp_path / "home")
    else:
        from agentrace.storage.blobs import BlobStore
        from agentrace.storage.postgres import PostgresDatabase
        from tests.postgres_schema import truncate

        truncate(PG_URL, pg_schema)
        home = tmp_path / "home"
        home.mkdir()
        s = Store(home=home, db=PostgresDatabase(PG_URL, schema=pg_schema), blobs=BlobStore(home / "blobs"))
    yield s
    s.close()


@pytest.fixture
def workspace(tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    return ws


@pytest.fixture
def trace(store, workspace):
    return AgenTrace(project="test", workspace=workspace, store=store)


def edges_of(store, run_id, edge_type=None):
    edges = store.db.list_edges([run_id])
    if edge_type is not None:
        edges = [e for e in edges if e.edge_type == edge_type]
    return edges
