"""Who new runs belong to.

With accounts on, every run has an owner (a Supabase Auth user id). Runs are written deep
inside the tracer and the sinks, which know nothing about users, so the owner travels as
context instead: whoever starts the work (a dashboard request, an API key's batch) wraps it
in ``acting_as(user_id)``, and ``Database.write_run`` stamps the owner on runs it creates.

A fork with no owner in context inherits its parent run's owner. Without accounts the owner
is None everywhere, and nothing is filtered.

Background threads do not inherit context by themselves: start them through
``server.runner.start_in_background``, which copies it.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

_owner: ContextVar[str | None] = ContextVar("agentrace_owner", default=None)


def current_owner() -> str | None:
    return _owner.get()


@contextmanager
def acting_as(owner_id: str | None) -> Iterator[None]:
    token = _owner.set(owner_id)
    try:
        yield
    finally:
        _owner.reset(token)
