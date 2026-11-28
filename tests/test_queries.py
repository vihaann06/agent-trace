import pytest

from agentrace.core.errors import InvalidRequestError, NotFoundError
from agentrace.core.queries import TraceQueries
from agentrace.models import EdgeType, EventStatus


@pytest.fixture
def pipeline(trace, store, workspace):
    """source -> transform -> mid -> analyze -> out -> validate, plus an unrelated branch."""
    (workspace / "source.csv").write_text("a\n1\n2\n3\n")
    (workspace / "other.txt").write_text("unrelated input\n")

    def rw(src, dst, fn):
        trace.record_read(src)
        text = (workspace / src).read_text()
        trace.record_write(dst)
        (workspace / dst).write_text(fn(text))

    @trace.tool
    def transform():
        rw("source.csv", "mid.csv", lambda t: "a\n1\n")  # drops rows (the bug)

    @trace.tool
    def unrelated():
        rw("other.txt", "side.txt", str.upper)

    @trace.tool
    def analyze():
        rw("mid.csv", "out.json", lambda t: '{"total": 1}\n')

    @trace.validation
    def validate():
        trace.record_read("out.json")
        return {"passed": False, "expected": 6, "actual": 1}

    with trace.run(task="pipeline") as run:
        transform()
        unrelated()
        analyze()
        validate()

    q = TraceQueries(store)
    events = {e.name: e for e in store.db.list_events(run.run_id)}
    return q, run, events


def _names(q, slice_):
    out = set()
    for n in slice_.nodes:
        out.add(n.path if n.node_type == "artifact" else n.label.split(" ", 1)[1])
    return out


def test_backward_slice_excludes_unrelated_work(pipeline):
    q, run, ev = pipeline
    s = q.get_dependencies(ev["validate"].event_id)
    assert _names(q, s) == {"validate", "out.json", "analyze", "mid.csv", "transform", "source.csv"}
    assert not s.truncated
    assert EdgeType.SEQUENTIAL not in s.edge_types


def test_forward_slice_from_root_cause(pipeline):
    q, run, ev = pipeline
    s = q.get_dependents(ev["transform"].event_id)
    assert _names(q, s) == {"transform", "mid.csv", "analyze", "out.json", "validate"}


def test_slice_edges_point_producer_to_consumer(pipeline):
    q, run, ev = pipeline
    s = q.get_dependencies(ev["validate"].event_id)
    for e in s.edges:
        if e.edge_type == EdgeType.READ_FROM:
            assert e.source_node_id.startswith("art_") and e.target_node_id.startswith("evt_")
        if e.edge_type == EdgeType.WROTE:
            assert e.source_node_id.startswith("evt_") and e.target_node_id.startswith("art_")
        assert "evidence" in e.metadata


def test_depth_and_size_bounds(pipeline):
    q, run, ev = pipeline
    s = q.get_dependencies(ev["validate"].event_id, depth=1)
    assert _names(q, s) == {"validate", "out.json"}
    s = q.get_dependencies(ev["validate"].event_id, max_nodes=3)
    assert len(s.nodes) == 3 and s.truncated


def test_sequential_edges_only_when_requested(pipeline):
    q, run, ev = pipeline
    s = q.get_dependencies(ev["validate"].event_id, edge_types="all")
    assert "unrelated" in _names(q, s)
    s = q.get_dependencies(ev["validate"].event_id, edge_types=["READ_FROM"])
    assert _names(q, s) == {"validate", "out.json"}


def test_get_event_diff_history_and_graph(pipeline):
    q, run, ev = pipeline
    detail = q.get_event(ev["transform"].event_id)
    assert [r.path for r in detail.reads] == ["source.csv"]
    assert [w.path for w in detail.writes] == ["mid.csv"]
    assert detail.checkpoint_ids  # checkpoint before every tool call

    diff = q.get_diff(ev["transform"].event_id)
    (change,) = diff.changes
    assert change.path == "mid.csv" and change.change_type == "created" and change.is_text
    assert "+a" in change.diff

    hist = q.get_file_history("mid.csv", run_id=run.run_id)
    assert [h.producer_name for h in hist.versions] == ["transform"]

    graph = q.get_run_graph(run.run_id)
    kinds = [n.node_type for n in graph.nodes]
    assert kinds.count("artifact") == 5  # 2 baselines + mid, side, out
    assert all(
        e.source_node_id in {n.node_id for n in graph.nodes} for e in graph.edges
    )


def test_summary_search_and_content(pipeline):
    q, run, ev = pipeline
    summary = q.get_run_summary(run.run_id)
    assert [v.status for v in summary.validations] == [EventStatus.FAILED]
    assert summary.checkpoint_count == 3
    assert {a.path for a in summary.final_artifacts} == {
        "source.csv", "other.txt", "mid.csv", "side.txt", "out.json",
    }
    hits = q.search_events(run.run_id, query="expected")
    assert [h.name for h in hits] == ["validate"]
    out = next(a for a in summary.final_artifacts if a.path == "out.json")
    content = q.get_artifact_content(out.artifact_version_id)
    assert content.is_text and content.text == '{"total": 1}\n'


def test_errors(pipeline):
    q, run, ev = pipeline
    with pytest.raises(InvalidRequestError):
        q.get_dependencies(ev["validate"].event_id, edge_types="NOT_A_TYPE")
    with pytest.raises(NotFoundError):
        q.get_dependencies("evt_missing")
    with pytest.raises(InvalidRequestError):
        q.get_dependencies("bogus")
