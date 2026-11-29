"""Queue steering messages and stop requests for a running agent.

Controls are rows in ``run_controls``. The agent's own process delivers them through
the SDK (``AgenTrace.take_steering`` / the stop check at each traced step), so this
works whether the agent runs inside the API server or in a separate process.
Delivery happens at the agent's next step boundary, never mid-call.
"""

from __future__ import annotations

from agentrace.core.errors import ConflictError, InvalidRequestError, NotFoundError
from agentrace.models import ControlKind, RunControl, RunStatus, new_id, utcnow
from agentrace.storage.home import Store

MAX_MESSAGE_CHARS = 8_000


def _running(store: Store, run_id: str) -> None:
    run = store.db.get_run(run_id)
    if run is None:
        raise NotFoundError(f"run not found: {run_id}")
    if run.status is not RunStatus.RUNNING:
        raise ConflictError(f"run {run_id} is {run.status.value}; only running runs accept controls")


def send_message(store: Store, run_id: str, text: str) -> RunControl:
    text = (text or "").strip()
    if not text:
        raise InvalidRequestError("message text is empty")
    if len(text) > MAX_MESSAGE_CHARS:
        raise InvalidRequestError(f"message longer than {MAX_MESSAGE_CHARS} characters")
    _running(store, run_id)
    control = RunControl(control_id=new_id("ctl"), run_id=run_id, kind=ControlKind.MESSAGE, text=text,
                         created_at=utcnow())
    store.db.insert_control(control)
    return control


def request_stop(store: Store, run_id: str) -> RunControl:
    """Idempotent: returns the already-pending stop request if there is one."""
    _running(store, run_id)
    pending = store.db.list_controls(run_id, pending_only=True, kind=ControlKind.STOP)
    if pending:
        return pending[0]
    control = RunControl(control_id=new_id("ctl"), run_id=run_id, kind=ControlKind.STOP, created_at=utcnow())
    store.db.insert_control(control)
    return control


def list_controls(store: Store, run_id: str) -> list[RunControl]:
    if store.db.get_run(run_id) is None:
        raise NotFoundError(f"run not found: {run_id}")
    return store.db.list_controls(run_id)
