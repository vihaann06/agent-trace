"""Run agents in background threads so the API can return while they execute.

The caller picks the run id; ``start_in_background`` returns once the agent has
created that run in the database (so the dashboard can open it immediately), or
raises if the agent failed before getting that far.

The thread runs in a copy of the caller's context, so the run is owned by the account that
started it (``storage.ownership``).
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
from typing import Any, Callable

from agentrace.core.errors import AgenTraceError
from agentrace.storage.home import Store

logger = logging.getLogger("agentrace.server")
_threads: dict[str, threading.Thread] = {}


def start_in_background(store: Store, run_id: str, target: Callable[[], Any], wait_s: float = 20.0) -> None:
    errors: list[BaseException] = []

    def body() -> None:
        try:
            target()
        except BaseException as exc:  # the run itself records failures; this covers startup errors
            errors.append(exc)
            logger.exception("background run %s failed", run_id)
        finally:
            _threads.pop(run_id, None)

    context = contextvars.copy_context()
    thread = threading.Thread(target=context.run, args=(body,), name=f"agentrace-{run_id}", daemon=True)
    _threads[run_id] = thread
    thread.start()
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if store.db.get_run(run_id) is not None:
            return
        if not thread.is_alive():
            break
        time.sleep(0.05)
    if store.db.get_run(run_id) is None:
        reason = f"{type(errors[0]).__name__}: {errors[0]}" if errors else f"not started after {wait_s:.0f}s"
        raise AgenTraceError(f"run {run_id} failed to start ({reason})")


def active_run_ids() -> list[str]:
    return [rid for rid, t in _threads.items() if t.is_alive()]
