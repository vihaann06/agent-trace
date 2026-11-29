"""Agents the API server can start on request (dashboard "New run").

A launcher runs one agent synchronously under a run id chosen by the caller, so the
server can start it in a background thread and hand the id to the dashboard at once.
Agents started any other way (e.g. a script in another terminal) appear in the
dashboard too; launchers only add a start button.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel

from agentrace.core.errors import InvalidRequestError
from agentrace.storage.home import Store

LaunchFn = Callable[[Store, str], object]  # (store, run_id) -> anything; runs to completion


class LauncherInfo(BaseModel):
    name: str
    description: str


@dataclass
class Launcher:
    name: str
    description: str
    start: LaunchFn


_LAUNCHERS: dict[str, Launcher] = {}


def register_launcher(name: str, description: str, start: LaunchFn) -> None:
    _LAUNCHERS[name] = Launcher(name, description, start)


def list_launchers() -> list[LauncherInfo]:
    return [LauncherInfo(name=l.name, description=l.description) for l in _LAUNCHERS.values()]


def get_launcher(name: str) -> Launcher:
    try:
        return _LAUNCHERS[name]
    except KeyError:
        raise InvalidRequestError(f"no launcher named {name!r}; available: {sorted(_LAUNCHERS)}") from None
