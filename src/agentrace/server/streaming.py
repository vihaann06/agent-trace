"""Live run updates over Server-Sent Events.

The SDK writes to SQLite from another process, so the server polls the
database (every 0.5 s) and pushes a small ``update`` message whenever the
run's event count, last event status or run status changes. Clients refetch
what they need. Sends a ``done`` message once the run has finished.
"""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from fastapi import Request

from agentrace.models import RunStatus
from agentrace.storage.home import Store

POLL_SECONDS = 0.5
HEARTBEAT_SECONDS = 15.0


def _snapshot(store: Store, run_id: str) -> dict:
    run = store.db.get_run(run_id)
    events = store.db.list_events(run_id)
    last = events[-1] if events else None
    pending = len(store.db.list_controls(run_id, pending_only=True))
    return {
        "run_id": run_id,
        "run_status": run.status.value if run else None,
        "event_count": len(events),
        "last_sequence_number": last.sequence_number if last else None,
        "last_event_status": last.status.value if last else None,
        "running_events": sum(1 for e in events if e.status.value == "running"),
        "pending_controls": pending,
    }


async def run_updates(request: Request, store: Store, run_id: str) -> AsyncIterator[str]:
    previous = None
    idle = 0.0
    while True:
        if await request.is_disconnected():
            return
        snap = await asyncio.to_thread(_snapshot, store, run_id)
        if snap != previous:
            previous = snap
            idle = 0.0
            yield f"event: update\ndata: {json.dumps(snap)}\n\n"
            if snap["run_status"] != RunStatus.RUNNING.value:
                yield f"event: done\ndata: {json.dumps(snap)}\n\n"
                return
        else:
            idle += POLL_SECONDS
            if idle >= HEARTBEAT_SECONDS:
                idle = 0.0
                yield ": heartbeat\n\n"
        await asyncio.sleep(POLL_SECONDS)
