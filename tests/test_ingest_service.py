import pytest

from agentrace.core.controls import request_stop, send_message
from agentrace.core.errors import ConflictError, ForbiddenError, InvalidRequestError, NotFoundError
from agentrace.core.keys import create_key
from agentrace.core.queries import TraceQueries
from agentrace.core.replay import check_forkable
from agentrace.demo import run_demo
from agentrace.demo.sales_agent import PROJECT
from agentrace.ingest.protocol import IngestBatch, IngestRecord
from agentrace.ingest.service import apply_batch, missing_blobs, pending_controls, store_blob
from agentrace.models import EventStatus, Run, RunStatus, new_id
from agentrace.storage.blobs import sha256_bytes
from tests.helpers import delivery, record_demo


@pytest.fixture
def key(store):
    return create_key(store, PROJECT).key


def _upload(store, sink):
    for h, data in sink.blobs.items():
        store_blob(store, h, data)


def _run_id(sink) -> str:
    return sink.records[0].data["run_id"]


def test_a_recorded_run_arrives_intact_in_small_batches(store, key, tmp_path):
    sink = record_demo(tmp_path)
    _upload(store, sink)
    for batch in sink.batches(7):
        assert apply_batch(store, key, batch).missing_blobs == []
    run_id = _run_id(sink)
    summary = TraceQueries(store).get_run_summary(run_id)
    assert summary.run.status is RunStatus.COMPLETED
    assert summary.validations[0].status is EventStatus.FAILED  # the demo's planted bug, as recorded
    assert store.db.get_run_source(run_id).key_id == key.key_id

    local = run_demo(store)  # the same agent recorded locally has the same shape
    assert len(store.db.list_events(run_id)) == len(store.db.list_events(local))
    assert len(store.db.list_edges([run_id])) == len(store.db.list_edges([local]))
    assert store.db.get_run_source(local) is None


def test_resending_batches_is_harmless(store, key, tmp_path):
    sink = record_demo(tmp_path)
    _upload(store, sink)
    (batch,) = sink.batches(10_000)
    apply_batch(store, key, batch)
    counts = (len(store.db.list_events(_run_id(sink))), len(store.db.list_edges([_run_id(sink)])))
    apply_batch(store, key, batch)
    assert (len(store.db.list_events(_run_id(sink))), len(store.db.list_edges([_run_id(sink)]))) == counts
    assert store.db.get_run(_run_id(sink)).status is RunStatus.COMPLETED


def test_missing_blobs_are_reported_but_the_batch_is_kept(store, key, tmp_path):
    sink = record_demo(tmp_path)
    (batch,) = sink.batches(10_000)
    result = apply_batch(store, key, batch)
    assert result.missing_blobs and set(result.missing_blobs) <= set(sink.blobs)
    assert store.db.get_run(_run_id(sink)) is not None


def test_key_cannot_write_another_project(store, tmp_path):
    other = create_key(store, "someone-else").key
    sink = record_demo(tmp_path)
    with pytest.raises(ForbiddenError, match="someone-else"):
        apply_batch(store, other, sink.batches(10_000)[0])
    assert store.db.get_run(_run_id(sink)) is None  # nothing stored


def test_key_cannot_touch_local_runs_or_other_projects_runs(store, key, tmp_path):
    local_run = store.db.get_run(run_demo(store))
    hijack = IngestBatch(batch_id="b", records=[IngestRecord.of(local_run)])
    with pytest.raises(ForbiddenError):
        apply_batch(store, key, hijack)

    sink = record_demo(tmp_path)
    apply_batch(store, key, sink.batches(10_000)[0])
    same_project_other_key = create_key(store, PROJECT).key  # e.g. a rotated key: allowed
    apply_batch(store, same_project_other_key, sink.batches(10_000)[0])

    intruder = create_key(store, "intruder").key
    remote_run = Run.model_validate(sink.records[0].data)
    event = next(r for r in sink.records if r.kind.value == "event")
    with pytest.raises(ForbiddenError):  # adding to someone else's run
        apply_batch(store, intruder, IngestBatch(batch_id="b", records=[event]))
    remote_run.project_id = "intruder"
    with pytest.raises(ForbiddenError):
        apply_batch(store, intruder, IngestBatch(batch_id="b", records=[IngestRecord.of(remote_run)]))


def test_failed_batch_stores_nothing(store, key, tmp_path):
    sink = record_demo(tmp_path)
    records = list(sink.records)
    bad = records[5].model_copy(deep=True)
    bad.data["sequence_number"] = "not a number"
    with pytest.raises(InvalidRequestError, match="record 5"):
        apply_batch(store, key, IngestBatch(batch_id="b", records=records[:5] + [bad]))
    assert store.db.get_run(_run_id(sink)) is None


def test_contents_before_run_and_sequence_clashes_are_rejected(store, key, tmp_path):
    sink = record_demo(tmp_path)
    event = next(r for r in sink.records if r.kind.value == "event")
    with pytest.raises(NotFoundError, match="send the run record"):
        apply_batch(store, key, IngestBatch(batch_id="b", records=[event]))

    apply_batch(store, key, sink.batches(10_000)[0])
    clash = event.model_copy(deep=True)
    clash.data["event_id"] = new_id("evt")  # new id, but a sequence number already taken
    with pytest.raises(ConflictError):
        apply_batch(store, key, IngestBatch(batch_id="b", records=[clash]))


def test_unsupported_protocol_is_rejected(store, key):
    with pytest.raises(InvalidRequestError, match="protocol"):
        apply_batch(store, key, IngestBatch(protocol=99, batch_id="b", records=[]))


def test_controls_flow_back_and_deliveries_are_recorded(store, key, tmp_path):
    sink = record_demo(tmp_path)
    run = Run.model_validate(sink.records[0].data)  # as first sent: still running
    first = IngestBatch(batch_id="b1", records=[IngestRecord.of(run)])
    apply_batch(store, key, first)
    message = send_message(store, run.run_id, "use order_id")
    stop = request_stop(store, run.run_id)

    result = apply_batch(store, key, first)
    assert [c.control_id for c in result.controls[run.run_id]] == [message.control_id, stop.control_id]
    assert [c.control_id for c in pending_controls(store, key, run.run_id)] == [message.control_id, stop.control_id]

    result = apply_batch(store, key, IngestBatch(batch_id="b2", records=[delivery(message), delivery(message)]))
    assert [c.control_id for c in result.controls[run.run_id]] == [stop.control_id]
    assert store.db.get_control(message.control_id).delivered_at is not None

    with pytest.raises(ForbiddenError):
        pending_controls(store, create_key(store, "other").key, run.run_id)


def test_remote_runs_cannot_be_forked_here(store, key, tmp_path):
    sink = record_demo(tmp_path)
    _upload(store, sink)
    apply_batch(store, key, sink.batches(10_000)[0])
    checkpoint = store.db.list_checkpoints(_run_id(sink))[0]
    with pytest.raises(InvalidRequestError, match="remote agent"):
        check_forkable(store, checkpoint.checkpoint_id)


def test_blob_upload_is_verified(store):
    data = b"hello"
    h = sha256_bytes(data)
    assert missing_blobs(store, [h]) == [h]
    with pytest.raises(InvalidRequestError, match="hash to"):
        store_blob(store, h, b"tampered")
    assert store_blob(store, h, data).size_bytes == 5
    assert missing_blobs(store, [h, h]) == []
    with pytest.raises(InvalidRequestError):
        missing_blobs(store, ["../../etc/passwd"])
    with pytest.raises(InvalidRequestError):
        store_blob(store, "nothex", data)


def test_dashboard_api_marks_remote_runs_and_queues_their_forks(store, tmp_path):
    from fastapi.testclient import TestClient

    from agentrace.server.app import create_app

    created = create_key(store, PROJECT, "carol's laptop")
    sink = record_demo(tmp_path)
    apply_batch(store, created.key, sink.batches(10_000)[0])  # records only: file contents not uploaded yet
    remote = _run_id(sink)

    with TestClient(create_app(store=store)) as client:
        version = next(v for v in store.db.list_artifact_versions(run_id=remote) if v.content_hash)
        r = client.get(f"/artifacts/{version.artifact_version_id}/preview")
        assert r.status_code == 404 and "not been uploaded" in r.json()["error"]["message"]

        local = run_demo(store)  # (stores the same seed files, so do this after the check above)
        items = {i["run"]["run_id"]: i for i in client.get("/runs/overview").json()}
        assert items[local]["remote"] is None
        assert items[remote]["remote"]["key_name"] == "carol's laptop"
        assert client.get(f"/runs/{remote}/summary").json()["remote"]["key_id"] == created.key.key_id

        checkpoint = store.db.list_checkpoints(remote)[0]
        r = client.post(f"/checkpoints/{checkpoint.checkpoint_id}/fork", json={"instruction": "x"})
        assert r.status_code == 200 and r.json()["mode"] == "worker"  # queued for the agent's worker
        job = store.db.get_fork_job(r.json()["job_id"])
        assert job.status.value == "queued" and job.project_id == PROJECT
        assert store.db.get_run(r.json()["run_id"]) is None  # nothing ran on this server


def test_remote_checkpoints_are_forked_by_a_worker(store, key, tmp_path):
    sink = record_demo(tmp_path)
    apply_batch(store, key, sink.batches(10_000)[0])
    q = TraceQueries(store)
    (first, *_) = q.list_checkpoints(_run_id(sink))
    assert (first.resumable, first.fork_mode, first.worker_online) == (True, "worker", False)
    local = q.list_checkpoints(run_demo(store))[0]
    assert (local.resumable, local.fork_mode, local.worker_online) == (True, "local", None)


def test_a_key_cannot_take_over_another_runs_event_by_reusing_its_id(store, tmp_path):
    local = run_demo(store)
    victim = store.db.list_events(local)[3]
    attacker = create_key(store, "intruder").key
    run = Run(run_id=new_id("run"), project_id="intruder", task="t", started_at=victim.started_at, workspace_path="/x")
    stolen = victim.model_copy(update={"run_id": run.run_id, "name": "pwned"})
    with pytest.raises(ForbiddenError):
        apply_batch(store, attacker, IngestBatch(batch_id="b", records=[IngestRecord.of(run), IngestRecord.of(stolen)]))
    assert store.db.get_event(victim.event_id) == victim
    assert store.db.get_run(run.run_id) is None  # the whole batch was rolled back


def test_out_of_range_values_are_a_client_error(store, key, tmp_path):
    sink = record_demo(tmp_path)
    run, event = sink.records[0], next(r for r in sink.records if r.kind.value == "event").model_copy(deep=True)
    event.data["sequence_number"] = 2**70
    with pytest.raises(InvalidRequestError, match="out of range"):
        apply_batch(store, key, IngestBatch(batch_id="b", records=[run, event]))
