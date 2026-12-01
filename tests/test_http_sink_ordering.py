"""HttpSink edge cases found in review, made deterministic with an in-process "server".

The fake client applies batches through the real ingest service, maps service errors to
the same exceptions the HTTP client raises, and can be switched off to simulate an outage.
"""

from __future__ import annotations

import pytest

from agentrace import AgenTrace, HttpSink
from agentrace import __version__
from agentrace.core.errors import AgenTraceError, NotFoundError
from agentrace.core.keys import create_key
from agentrace.ingest import service
from agentrace.ingest.protocol import BlobStored, IngestBatch, IngestResult, WhoAmI
from agentrace.models import ApiKey, EventType, RunStatus
from agentrace.sdk.sinks.transport import RejectedError, RetryableError
from agentrace.server.errors import _STATUS
from agentrace.storage.home import Store
from tests.helpers import wait_for

URL = "http://agentrace.test:8001"


class InProcessClient:
    """Stands in for IngestClient: same methods, same exceptions, no network."""

    timeout = 1.0

    def __init__(self, store: Store, key: ApiKey, failures: int = 0):
        self.store, self.key = store, key
        self.down = False
        self.failures = failures  # fail this many calls, then work
        self.calls = 0

    def _call(self, fn, *args):
        self.calls += 1
        if self.down or self.failures > 0:
            self.failures = max(0, self.failures - 1)
            raise RetryableError("server unreachable (simulated)")
        try:
            return fn(*args)
        except AgenTraceError as exc:
            status = next((s for cls, s in _STATUS if isinstance(exc, cls)), 500)
            raise RejectedError(status, exc.code, str(exc)) from None

    def whoami(self) -> WhoAmI:
        return self._call(lambda: WhoAmI(key_id=self.key.key_id, project_id=self.key.project_id,
                                         name=self.key.name, server_version=__version__))

    def missing_blobs(self, hashes: list[str]) -> list[str]:
        return self._call(service.missing_blobs, self.store, hashes)

    def put_blob(self, content_hash: str, data: bytes) -> BlobStored:
        return self._call(service.store_blob, self.store, content_hash, data)

    def ingest(self, batch: IngestBatch) -> IngestResult:
        return self._call(service.apply_batch, self.store, self.key, batch)

    def pending_controls(self, run_id: str):
        return self._call(service.pending_controls, self.store, self.key, run_id)


def _sink(client, tmp_path, **kw) -> HttpSink:
    kw.setdefault("linger", 0.01)
    kw.setdefault("control_poll_interval", 0.05)
    kw.setdefault("max_backoff", 0.05)
    return HttpSink(URL, "unused", home=tmp_path / "agent-home", client=client, **kw)


def _record_steps(sink: HttpSink, tmp_path, project: str, steps: int, after_first=None) -> str:
    trace = AgenTrace(project=project, workspace=tmp_path / f"ws-{project}", sink=sink, checkpoints=False)

    @trace.model
    def step(i):
        return i

    with trace.run(task="t") as run:
        step(0)
        if after_first:
            after_first()
        for i in range(1, steps):
            step(i)
    return run.run_id


def test_close_keeps_write_order_across_spills(store, tmp_path):
    """The in-flight batch (with the run record) must be replayed before later spill files."""
    key = create_key(store, "proj").key
    client = InProcessClient(store, key)
    sink = _sink(client, tmp_path, batch_size=5, max_queue=10)
    client.down = True  # the server goes away after the sink has connected
    # while the first records are stuck in flight, write enough to spill several times
    run_id = _record_steps(sink, tmp_path, "proj", steps=40,
                           after_first=lambda: wait_for(lambda: sink.stats().in_flight > 0))
    assert list((sink.spool_dir / "pending").glob("*/*.jsonl")), "expected spill files"
    sink.close(timeout=0)

    client.down = False
    later = _sink(client, tmp_path)
    assert later.flush(timeout=10)
    later.close()
    assert later.stats().dropped == 0
    events = [e for e in store.db.list_events(run_id) if e.event_type is EventType.MODEL_CALL]
    assert len(events) == 40
    assert store.db.get_run(run_id).status is RunStatus.COMPLETED


def test_another_projects_key_leaves_saved_runs_alone(store, tmp_path):
    a_key, b_key = create_key(store, "proj-a").key, create_key(store, "proj-b").key
    a_client = InProcessClient(store, a_key)
    a_client.down = True
    a = _sink(a_client, tmp_path)
    run_a = _record_steps(a, tmp_path, "proj-a", steps=3)
    a.close(timeout=0)

    b = _sink(InProcessClient(store, b_key), tmp_path)  # same server URL, different project
    run_b = _record_steps(b, tmp_path, "proj-b", steps=2)
    assert b.flush(timeout=10)
    b.close()
    assert b.stats().dropped == 0 and store.db.get_run(run_b) is not None
    assert store.db.get_run(run_a) is None

    a_client.down = False
    a_again = _sink(a_client, tmp_path)
    assert a_again.flush(timeout=10)
    a_again.close()
    assert store.db.get_run(run_a).status is RunStatus.COMPLETED


def test_a_single_blip_is_retried_not_given_up_on(store, tmp_path):
    key = create_key(store, "proj").key
    client = InProcessClient(store, key)
    sink = _sink(client, tmp_path)
    client.failures = 1
    run_id = _record_steps(sink, tmp_path, "proj", steps=3)  # the run-end flush rides out the blip
    assert store.db.get_run(run_id).status is RunStatus.COMPLETED
    sink.close()


def test_sync_style_flush_waits_through_an_outage(store, tmp_path):
    key = create_key(store, "proj").key
    client = InProcessClient(store, key)
    sink = _sink(client, tmp_path)
    client.failures = 6  # several failed attempts: "offline", but the server comes back
    trace = AgenTrace(project="proj", workspace=tmp_path / "ws", sink=sink, checkpoints=False)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sink, "flush", lambda timeout=None, **kw: True)  # skip the tracer's own end-of-run flush
        with trace.run(task="t") as run:
            pass
    assert HttpSink.flush(sink, timeout=10, give_up_offline=False)
    assert store.db.get_run(run.run_id).status is RunStatus.COMPLETED
    sink.close()


def test_default_flush_gives_up_quickly_when_clearly_offline(store, tmp_path):
    key = create_key(store, "proj").key
    client = InProcessClient(store, key)
    sink = _sink(client, tmp_path, flush_timeout=30)
    client.down = True
    import time

    started = time.monotonic()
    _record_steps(sink, tmp_path, "proj", steps=2)  # includes the end-of-run flush
    assert time.monotonic() - started < 5
    sink.close(timeout=0)


def test_not_found_maps_like_http(store):
    # sanity check of the fake: service errors become RejectedError with the HTTP status
    client = InProcessClient(store, create_key(store, "proj").key)
    with pytest.raises(RejectedError) as info:
        client.pending_controls("run_missing")
    assert info.value.status == 404 and isinstance(NotFoundError("x"), AgenTraceError)
