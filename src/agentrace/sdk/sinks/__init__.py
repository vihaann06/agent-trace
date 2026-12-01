"""Trace sinks: where the SDK sends what it records (see ``base`` for the contract)."""

from __future__ import annotations

import os
from pathlib import Path

from agentrace.sdk.sinks.base import BlobRef, TraceSink
from agentrace.sdk.sinks.http import ENV_KEY, ENV_URL, HttpSink, HttpSinkError
from agentrace.sdk.sinks.local import LocalSink


def default_sink(home: str | Path | None = None) -> TraceSink:
    """The sink an ``AgenTrace`` uses when none is given.

    With ``AGENTRACE_API_URL`` and ``AGENTRACE_API_KEY`` set, runs go to that remote
    server (``HttpSink``); otherwise they are recorded in the local store in ``home``.
    """
    if os.environ.get(ENV_URL, "").strip() or os.environ.get(ENV_KEY, "").strip():
        return HttpSink.from_env(home)
    return LocalSink.open(home)


__all__ = ["BlobRef", "HttpSink", "HttpSinkError", "LocalSink", "TraceSink", "default_sink"]
