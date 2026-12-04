"""``HttpSink``: send runs to a remote AgenTrace server with an API key.

Use it by setting two environment variables before the agent starts (no code
change), or by passing it explicitly::

    AGENTRACE_API_URL=http://100.101.102.103:8001
    AGENTRACE_API_KEY=at_live_...

    trace = AgenTrace(project="my-agent", workspace="./workspace")   # picks it up
    trace = AgenTrace(project="my-agent", workspace="./workspace",
                      sink=HttpSink(url, api_key))                    # or explicitly

How it works
------------
* The tracer's writes go into an in-memory queue and return at once. A
  background thread sends them in ordered batches (``POST /v1/ingest``), after
  uploading any file contents the server does not have yet.
* File bytes are copied into a local spool directory the moment they are hashed,
  because the agent may change the file right afterwards.
* If the server is unreachable, the thread retries with backoff (up to 30 s
  apart). Nothing is lost: when the process exits, whatever was not delivered is
  written to the spool and sent first the next time an ``HttpSink`` for the same
  server and key starts (or by ``agentrace sync``).
* If the server rejects a batch (4xx), the batch is split in half and retried, so
  one bad record is dropped (and logged) instead of everything around it.
* If the server rejects the key (401), sending stops and everything is kept in the
  spool for ``agentrace sync`` once the key is fixed.
* Steering messages and stop requests arrive with every batch response, and are
  polled for once a second while a run is idle. ``pending_controls`` reads this
  local copy, so the agent never waits on the network between steps. A control
  can therefore reach the agent up to about a second later than it would locally.
* When a run ends, the tracer flushes the sink (up to ``flush_timeout`` seconds),
  so a script that exits right after its run has still delivered it. Once the
  server is clearly unreachable (two failed attempts in a row, or one that timed
  out) the flush gives up instead of stalling the agent; the run is saved to the
  spool when the process exits. A single network blip is retried.
* Saved runs are kept per project and replayed only by a sink whose key belongs
  to that project.
"""

from __future__ import annotations

import atexit
import logging
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from agentrace.ingest.protocol import MAX_HASHES_PER_CHECK, ControlDelivery, IngestBatch, IngestRecord
from agentrace.models import (
    ArtifactVersion,
    Checkpoint,
    ControlKind,
    Edge,
    Event,
    Run,
    RunControl,
    RunStatus,
    new_id,
)
from agentrace.sdk.sinks.base import BlobRef, TraceSink
from agentrace.sdk.sinks.spool import Spool, spool_dir_for
from agentrace.sdk.sinks.transport import IngestClient, KeyRejectedError, RejectedError, RetryableError
from agentrace.storage.blobs import sha256_bytes
from agentrace.storage.home import resolve_home

logger = logging.getLogger("agentrace.sink")

ENV_URL = "AGENTRACE_API_URL"
ENV_KEY = "AGENTRACE_API_KEY"


class HttpSinkError(Exception):
    pass


@dataclass
class _Batch:
    records: list[IngestRecord]
    source_file: Path | None = None  # set when replayed from a spool file
    last_of_file: bool = False  # the file can be deleted once this batch is done


@dataclass(frozen=True)
class SinkStats:
    queued: int
    in_flight: int
    spooled_files: int
    blobs_to_upload: int
    dropped: int
    key_rejected: str | None


class HttpSink(TraceSink):
    def __init__(
        self,
        url: str,
        api_key: str,
        *,
        home: str | Path | None = None,
        client: IngestClient | None = None,
        verify: bool = True,
        batch_size: int = 500,
        linger: float = 0.2,
        control_poll_interval: float = 1.0,
        max_queue: int = 50_000,
        flush_timeout: float = 30.0,
        max_backoff: float = 30.0,
    ):
        self.url = url.rstrip("/")
        self._client = client or IngestClient(self.url, api_key)
        self._spool = Spool(spool_dir_for(resolve_home(home), self.url))
        self._batch_size = batch_size
        self._linger = linger
        self._poll_interval = control_poll_interval
        self._max_queue = max_queue
        self._flush_timeout = flush_timeout
        self._max_backoff = max_backoff

        self._cv = threading.Condition()
        # Everything below is guarded by _cv.
        self._queue: deque[IngestRecord] = deque()  # written, not yet taken for sending
        self._in_flight: deque[_Batch] = deque()  # taken for sending, oldest first
        self._spooled: deque[Path] = deque()  # saved files to replay before the queue (oldest first)
        self._session_spills: list[Path] = []  # files this sink spilled itself (see close)
        self._to_upload: set[str] = self._spool.blob_hashes()
        self._uploaded: set[str] = set()
        self._controls: dict[str, list[RunControl]] = {}
        self._control_runs: dict[str, str] = {}
        self._delivered: set[str] = set()
        self._active_runs: set[str] = set()
        self._controls_checked_at = 0.0
        self._controls_version = 0  # bumped by batch responses, so an older poll cannot overwrite them
        self._flush_requested = False
        self._stopping = False
        self._closed = False
        self._key_rejected: str | None = None
        self._failures = 0  # consecutive retryable failures
        self._offline = False  # clearly unreachable: two failures in a row, or one slow one
        self._dropped = 0

        self.project: str | None = None  # the key's project, once the server has said
        self._writer_project: str | None = None  # the tracer's project, from its first run
        if verify:
            self._verify()
        self._thread = threading.Thread(target=self._run, name="agentrace-http-sink", daemon=True)
        self._thread.start()
        atexit.register(self.close)

    @classmethod
    def from_env(cls, home: str | Path | None = None, **kwargs) -> "HttpSink":
        url, key = os.environ.get(ENV_URL, "").strip(), os.environ.get(ENV_KEY, "").strip()
        if not url or not key:
            raise HttpSinkError(f"set both {ENV_URL} and {ENV_KEY} to send runs to a remote AgenTrace server")
        return cls(url, key, home=home, **kwargs)

    @property
    def spool_dir(self) -> Path:
        return self._spool.root

    def _verify(self) -> None:
        """Check the key once, up front, so a typo fails at startup rather than silently."""
        try:
            me = self._client.whoami()
        except KeyRejectedError as exc:
            raise HttpSinkError(f"the AgenTrace server at {self.url} rejected the API key: {exc.message}") from None
        except RejectedError as exc:
            raise HttpSinkError(f"unexpected answer from {self.url}: {exc}") from None
        except RetryableError as exc:
            logger.warning("AgenTrace: %s; runs will be buffered and sent when it is reachable", exc)
            return
        self._set_project(me.project_id)

    def _set_project(self, project: str) -> None:
        """Learn the key's project, and queue that project's saved files for replay."""
        with self._cv:
            self.project = project
            saved = self._spool.pending_files(project)
            self._spooled = deque(sorted(set(self._spooled) | set(saved)))
        if saved:
            logger.info("AgenTrace: resending %d saved batch file(s) to %s", len(saved), self.url)

    def _spool_project(self) -> str:
        """Caller holds _cv. Records always follow a run record, so one of these is known."""
        return self.project or self._writer_project or "unknown"

    # ----------------------------------------------------------- TraceSink API

    def _enqueue(self, record) -> None:
        with self._cv:
            if self._closed:
                raise RuntimeError("this HttpSink is closed")
            self._queue.append(IngestRecord.of(record))
            if len(self._queue) > self._max_queue:  # server unreachable for long: move the oldest to disk
                spill = [self._queue.popleft() for _ in range(self._max_queue // 2)]
                path = self._spool.save_records(self._spool_project(), spill)
                if path is not None:
                    self._spooled.append(path)
                    self._session_spills.append(path)
            self._cv.notify_all()

    def write_run(self, run: Run) -> None:
        if self.project is not None and run.project_id != self.project:
            raise HttpSinkError(
                f"this API key sends runs for project {self.project!r}, but the tracer's project is "
                f"{run.project_id!r}; use AgenTrace(project={self.project!r}, ...) or a key for {run.project_id!r}"
            )
        with self._cv:
            self._writer_project = self._writer_project or run.project_id
            if run.status is RunStatus.RUNNING:
                self._active_runs.add(run.run_id)
            else:
                self._active_runs.discard(run.run_id)
        self._enqueue(run)

    def write_event(self, event: Event) -> None:
        self._enqueue(event)

    def write_artifact_version(self, version: ArtifactVersion) -> None:
        self._enqueue(version)

    def write_edge(self, edge: Edge) -> None:
        self._enqueue(edge)

    def write_checkpoint(self, checkpoint: Checkpoint) -> None:
        self._enqueue(checkpoint)

    def put_blob(self, path: Path) -> BlobRef:
        data = Path(path).read_bytes()
        content_hash = sha256_bytes(data)
        with self._cv:
            if content_hash not in self._uploaded and content_hash not in self._to_upload:
                self._spool.put_blob(data)
                self._to_upload.add(content_hash)
                self._cv.notify_all()
        return BlobRef(content_hash, len(data))

    def pending_controls(self, run_id: str, kind: ControlKind) -> list[RunControl]:
        with self._cv:
            return [c for c in self._controls.get(run_id, [])
                    if c.kind is kind and c.control_id not in self._delivered]

    def mark_control_delivered(self, control_id: str, delivered_at: datetime, event_id: str | None) -> None:
        with self._cv:
            run_id = self._control_runs.get(control_id)
            self._delivered.add(control_id)
        if run_id is None:
            logger.warning("AgenTrace: delivered unknown control %s", control_id)
            return
        self._enqueue(ControlDelivery(control_id=control_id, run_id=run_id, delivered_at=delivered_at,
                                      delivered_event_id=event_id))

    def flush(self, timeout: float | None = None, *, give_up_offline: bool = True) -> bool:
        """Wait until everything written so far is delivered. Returns False if it was not.

        With ``give_up_offline`` (the default, used when a run ends and at exit) this returns
        as soon as the server is clearly unreachable, so the agent is not held up; the data
        stays queued and is saved to the spool on exit. ``agentrace sync`` passes False to
        keep trying for the whole ``timeout``.
        """
        timeout = self._flush_timeout if timeout is None else timeout
        with self._cv:
            self._flush_requested = True
            self._cv.notify_all()
            self._cv.wait_for(lambda: self._key_rejected is not None or (give_up_offline and self._offline)
                              or self._drained(), timeout)
            return self._drained() and self._key_rejected is None

    def close(self, timeout: float | None = None) -> None:
        """Deliver what is pending (up to ``timeout``), then save anything left to the spool."""
        with self._cv:
            if self._closed:
                return
        delivered = self.flush(timeout)
        with self._cv:
            self._closed = True
            self._stopping = True
            self._cv.notify_all()
        self._thread.join(self._client.timeout + 2)
        with self._cv:
            # Save what is left in write order. Records taken from the queue for sending are older
            # than anything this sink spilled since, which is older than what is still queued; files
            # left by earlier sessions are older still, keep their (earlier) names and are untouched.
            # Re-saving a record that was in fact delivered is harmless: writes are idempotent.
            leftovers = [r for b in self._in_flight if b.source_file is None for r in b.records]
            spills = [path for path in self._session_spills if path.exists()]
            for path in spills:
                leftovers += Spool.load(path)
            leftovers += list(self._queue)
            self._in_flight.clear()
            self._queue.clear()
            self._spool.save_records(self._spool_project(), leftovers)
            for path in spills:
                Spool.remove(path)
        atexit.unregister(self.close)
        if not delivered:
            reason = f"the server rejected the API key ({self._key_rejected})" if self._key_rejected else \
                f"{self.url} could not be reached"
            logger.warning("AgenTrace: not everything was delivered because %s. It is saved in %s and will be "
                           "sent by the next run or by `agentrace sync`.", reason, self.spool_dir)

    def stats(self) -> SinkStats:
        with self._cv:
            return SinkStats(
                queued=len(self._queue),
                in_flight=sum(len(b.records) for b in self._in_flight),
                spooled_files=len(self._spooled),
                blobs_to_upload=len(self._to_upload),
                dropped=self._dropped,
                key_rejected=self._key_rejected,
            )

    # ------------------------------------------------------- sender thread

    def _drained(self) -> bool:
        return not (self._queue or self._in_flight or self._spooled or self._to_upload)

    def _has_work(self) -> bool:
        return not self._drained() or self._controls_due()

    def _controls_due(self) -> bool:
        return bool(self._active_runs) and time.monotonic() - self._controls_checked_at >= self._poll_interval

    def _run(self) -> None:
        backoff = 0.0
        while True:
            with self._cv:
                if not self._has_work() and not self._stopping:
                    self._cv.wait(self._poll_interval)
                if self._stopping:
                    return
                if self._key_rejected is not None:
                    self._cv.wait_for(lambda: self._stopping)
                    return
                if self._queue and not self._in_flight and not self._spooled:
                    # let a few more records arrive to share one request
                    self._cv.wait_for(lambda: self._stopping or self._flush_requested
                                      or len(self._queue) >= self._batch_size, self._linger)
            started = time.monotonic()
            try:
                self._ensure_identity()
                with self._cv:
                    batch = self._next_batch()
                self._upload_blobs()
                if batch is not None:
                    self._send(batch)
                self._poll_controls()
                if self._failures:
                    logger.info("AgenTrace: reconnected to %s", self.url)
                with self._cv:
                    self._failures, self._offline = 0, False
                backoff = 0.0
            except KeyRejectedError as exc:
                with self._cv:
                    self._key_rejected = exc.message
                    self._cv.notify_all()
                logger.error("AgenTrace: the server at %s rejected the API key (%s). Sending has stopped; "
                             "runs are kept in %s for `agentrace sync`.", self.url, exc.message, self.spool_dir)
            except RetryableError as exc:
                slow = time.monotonic() - started > 2.0  # e.g. a connect timeout: no point waiting for another
                with self._cv:
                    self._failures += 1
                    if self._failures == 1:
                        logger.warning("AgenTrace: %s; retrying in the background", exc)
                    self._offline = self._offline or slow or self._failures >= 2
                    self._cv.notify_all()
                backoff = min(max(backoff * 2, 0.5), self._max_backoff)
                with self._cv:
                    self._cv.wait_for(lambda: self._stopping, backoff)
            except Exception:  # never let the thread die: the agent would silently stop being traced
                logger.exception("AgenTrace: unexpected error in the HTTP sink; retrying")
                with self._cv:
                    self._cv.wait_for(lambda: self._stopping, 1.0)

    def _ensure_identity(self) -> None:
        """Learn the key's project (if the server was unreachable at startup) before sending
        anything, so the project's saved files are replayed before newer records."""
        if self.project is None:
            self._set_project(self._client.whoami().project_id)

    def _next_batch(self) -> _Batch | None:
        """The batch to send next, in write order: in-flight, then spooled files, then the queue."""
        if self._in_flight:
            return self._in_flight[0]
        while self._spooled:
            path = self._spooled.popleft()
            try:
                records = Spool.load(path)
            except (OSError, ValueError):
                logger.exception("AgenTrace: unreadable spool file %s; skipping it", path)
                continue
            if not records:
                Spool.remove(path)
                continue
            chunks = [records[i:i + self._batch_size] for i in range(0, len(records), self._batch_size)]
            for i, chunk in enumerate(chunks):
                self._in_flight.append(_Batch(chunk, path, last_of_file=i == len(chunks) - 1))
            return self._in_flight[0]
        if self._queue:
            take = min(len(self._queue), self._batch_size)
            self._in_flight.append(_Batch([self._queue.popleft() for _ in range(take)]))
            return self._in_flight[0]
        if self._drained():
            self._flush_requested = False
        return None

    def _finish(self, batch: _Batch) -> None:
        """Remove a batch that is done (accepted or dropped). Caller holds _cv."""
        if self._in_flight and self._in_flight[0] is batch:  # close() may have taken it already
            self._in_flight.popleft()
        if batch.last_of_file and batch.source_file is not None:
            Spool.remove(batch.source_file)
        self._cv.notify_all()

    def _send(self, batch: _Batch) -> None:
        try:
            result = self._client.ingest(IngestBatch(batch_id=new_id("batch"), records=batch.records))
        except KeyRejectedError:
            raise
        except RejectedError as exc:
            with self._cv:
                if not (self._in_flight and self._in_flight[0] is batch):
                    return  # close() has saved it to the spool meanwhile
                if len(batch.records) > 1:  # isolate the bad record(s): retry each half
                    half = len(batch.records) // 2
                    self._in_flight.popleft()
                    self._in_flight.appendleft(_Batch(batch.records[half:], batch.source_file, batch.last_of_file))
                    self._in_flight.appendleft(_Batch(batch.records[:half], batch.source_file))
                    return
                self._dropped += 1
                dropped = self._dropped
                self._finish(batch)
            if dropped <= 10 or dropped % 100 == 0:  # one bad batch must not flood the agent's log
                logger.error("AgenTrace: the server refused a %s record (%s); it was dropped (%d so far)",
                             batch.records[0].kind.value, exc, dropped)
            return
        with self._cv:
            self._finish(batch)
            self._controls_version += 1
            self._update_controls(result.controls)
            for content_hash in result.missing_blobs:
                if content_hash not in self._uploaded and self._spool.read_blob(content_hash) is not None:
                    self._to_upload.add(content_hash)

    def _upload_blobs(self) -> None:
        with self._cv:
            pending = sorted(self._to_upload)
        for i in range(0, len(pending), MAX_HASHES_PER_CHECK):
            chunk = pending[i:i + MAX_HASHES_PER_CHECK]
            missing = set(self._client.missing_blobs(chunk))
            for content_hash in chunk:
                if content_hash in missing:
                    data = self._spool.read_blob(content_hash)
                    if data is None:
                        logger.error("AgenTrace: file contents %s vanished from the spool before upload", content_hash)
                    else:
                        try:
                            self._client.put_blob(content_hash, data)
                        except KeyRejectedError:
                            raise
                        except RejectedError as exc:
                            logger.error("AgenTrace: the server refused file contents %s (%s); the dashboard will "
                                         "show them as missing", content_hash, exc)
                with self._cv:
                    self._uploaded.add(content_hash)
                    self._to_upload.discard(content_hash)
                    self._spool.discard_blob(content_hash)
                    self._cv.notify_all()

    def _update_controls(self, controls: dict[str, list[RunControl]]) -> None:
        """Caller holds _cv."""
        for run_id, pending in controls.items():
            self._controls[run_id] = pending
            for control in pending:
                self._control_runs[control.control_id] = run_id
        self._controls_checked_at = time.monotonic()

    def _poll_controls(self) -> None:
        with self._cv:
            if not self._controls_due():
                return
            runs = sorted(self._active_runs)
            version = self._controls_version
        fresh: dict[str, list[RunControl]] = {}
        for run_id in runs:
            try:
                fresh[run_id] = self._client.pending_controls(run_id)
            except KeyRejectedError:
                raise
            except RejectedError:
                pass  # e.g. the run's first batch has not arrived yet
        with self._cv:
            if version == self._controls_version:  # no fresher answer arrived with a batch meanwhile
                self._update_controls(fresh)
