"""Trace sinks: where the SDK sends what it records (see ``base`` for the contract)."""

from __future__ import annotations

from pathlib import Path

from agentrace.sdk.sinks.base import BlobRef, TraceSink
from agentrace.sdk.sinks.local import LocalSink


def default_sink(home: str | Path | None = None) -> TraceSink:
    """The sink an ``AgenTrace`` uses when none is given: the local store in ``home``."""
    return LocalSink.open(home)


__all__ = ["BlobRef", "LocalSink", "TraceSink", "default_sink"]
