"""``agentrace worker``: runs forks of your agent's runs on your machine, for the dashboard.

When someone clicks "Restore & fork" on a run your agent sent, the server queues a fork job
(it never runs your code). This worker, started next to your agent with the same
``AGENTRACE_API_URL`` / ``AGENTRACE_API_KEY``, picks the job up and:

1. restores the checkpoint's workspace files into a fresh directory
   (``$AGENTRACE_HOME/workspaces/<new run id>``), downloading and hash-checking each file;
2. builds your agent with the adapter factory your module registered
   (``agentrace.core.replay.register_adapter(name, factory)``) and restores its saved state;
3. starts the new branch as a run whose id the dashboard is already waiting for, linked
   to the parent run and checkpoint, and calls ``adapter.resume(instruction)``;
4. reports the outcome. The branch streams to the dashboard live and can be steered.

Usage::

    agentrace worker --adapter-module my_agent      # my_agent calls register_adapter(...)
"""

from __future__ import annotations

import logging
import os
import socket
import threading
from pathlib import Path

from agentrace.core.checkpoints import restore_files
from agentrace.core.fork_jobs import ForkAssignment
from agentrace.core.replay import get_adapter_factory, load_adapter_modules
from agentrace.sdk.sinks.http import ENV_KEY, ENV_URL, HttpSink, HttpSinkError
from agentrace.sdk.sinks.transport import IngestClient, KeyRejectedError, RejectedError, RetryableError
from agentrace.sdk.tracer import AgenTrace
from agentrace.storage.blobs import sha256_bytes
from agentrace.storage.home import resolve_home

logger = logging.getLogger("agentrace.worker")
POLL_WAIT_S = 25


class ForkWorker:
    def __init__(self, url: str, api_key: str, *, home: str | Path | None = None, name: str | None = None,
                 sink: HttpSink | None = None, poll_wait: float = POLL_WAIT_S):
        self.url = url.rstrip("/")
        self.name = name or f"{socket.gethostname()}:{os.getpid()}"
        self.home = resolve_home(home)
        self.poll_wait = poll_wait
        self.client = IngestClient(self.url, api_key)
        self.sink = sink or HttpSink(self.url, api_key, home=home)  # raises if the key is rejected
        self._stop = threading.Event()

    @classmethod
    def from_env(cls, home: str | Path | None = None, **kwargs) -> "ForkWorker":
        url, key = os.environ.get(ENV_URL, "").strip(), os.environ.get(ENV_KEY, "").strip()
        if not url or not key:
            raise HttpSinkError(f"set both {ENV_URL} and {ENV_KEY} (the same values your agent uses)")
        return cls(url, key, home=home, **kwargs)

    def stop(self) -> None:
        self._stop.set()

    def run_forever(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                assignment = self.client.next_job(self.poll_wait, self.name)
                backoff = 1.0
            except KeyRejectedError as exc:
                raise HttpSinkError(f"the server rejected the API key: {exc.message}") from None
            except (RetryableError, RejectedError) as exc:
                logger.warning("AgenTrace worker: %s; retrying in %.0fs", exc, backoff)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 30)
                continue
            if assignment is not None:
                self.run_job(assignment)

    def run_job(self, assignment: ForkAssignment) -> bool:
        """Run one fork job. Returns True if the branch ran to the end (whatever its outcome)."""
        job, checkpoint = assignment.job, assignment.checkpoint
        logger.info("AgenTrace worker: forking run %s from %s as %s", job.parent_run_id, job.checkpoint_id, job.run_id)
        error = None
        try:
            factory = get_adapter_factory(job.adapter_name)
            workspace = restore_files(checkpoint.workspace_manifest, self.home / "workspaces" / job.run_id,
                                      self._verified_blob)
            trace = AgenTrace(project=job.project_id, workspace=workspace, sink=self.sink)
            adapter = factory(trace)
            adapter.restore_state(checkpoint.agent_state)
            with trace.run(task=assignment.task, adapter=adapter, adapter_name=job.adapter_name, run_id=job.run_id,
                           parent_run_id=job.parent_run_id, forked_from_checkpoint_id=job.checkpoint_id,
                           instruction=job.instruction, restored_manifest=checkpoint.workspace_manifest):
                adapter.resume(job.instruction)
        except Exception as exc:  # recorded on the job (and, if the run started, on the run itself)
            error = f"{type(exc).__name__}: {exc}"
            logger.exception("AgenTrace worker: fork job %s failed", job.job_id)
        try:
            self.client.finish_job(job.job_id, "failed" if error else "completed", error)
        except (RetryableError, RejectedError) as exc:
            logger.warning("AgenTrace worker: could not report job %s: %s", job.job_id, exc)
        return error is None

    def _verified_blob(self, content_hash: str) -> bytes:
        data = self.client.get_blob(content_hash)
        if sha256_bytes(data) != content_hash:
            raise RuntimeError(f"downloaded contents do not match {content_hash}")
        return data


def main(adapter_modules: list[str], home: str | Path | None = None) -> int:
    """Entry point for ``agentrace worker``."""
    names = load_adapter_modules(",".join(adapter_modules)) if adapter_modules else load_adapter_modules()
    from agentrace.core.replay import registered_adapters

    try:
        worker = ForkWorker.from_env(home)
    except HttpSinkError as exc:
        print(f"error: {exc}")
        return 1
    adapters = registered_adapters()
    print(f"AgenTrace worker {worker.name} for project {worker.sink.project!r} at {worker.url}")
    print(f"adapters: {', '.join(adapters) or 'none'}" + (f" (from {', '.join(names)})" if names else ""))
    if not adapters:
        print("warning: no adapters registered; pass --adapter-module <module that calls register_adapter>")
    print("waiting for fork jobs from the dashboard (Ctrl+C to stop)")
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        pass
    except HttpSinkError as exc:
        print(f"error: {exc}")
        return 1
    finally:
        worker.sink.close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main([]))
