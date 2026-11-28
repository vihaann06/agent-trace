import pytest

from agentrace.sdk.tracer import AgenTrace
from agentrace.storage.home import Store


@pytest.fixture
def store(tmp_path):
    s = Store.open(tmp_path / "home")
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
