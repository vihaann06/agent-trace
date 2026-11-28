"""Best-effort conversion of arbitrary Python values into bounded JSON."""

from __future__ import annotations

import dataclasses
from pathlib import PurePath
from typing import Any

MAX_STR = 20_000
MAX_ITEMS = 500
MAX_DEPTH = 12


def to_jsonable(value: Any, _depth: int = 0) -> Any:
    if _depth > MAX_DEPTH:
        return "<max depth>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > MAX_STR:
            return value[:MAX_STR] + f"... <truncated {len(value) - MAX_STR} chars>"
        return value
    if isinstance(value, bytes):
        return f"<bytes len={len(value)}>"
    if isinstance(value, PurePath):
        return value.as_posix()
    if hasattr(value, "model_dump"):
        try:
            return to_jsonable(value.model_dump(mode="json"), _depth + 1)
        except Exception:  # pragma: no cover - defensive
            pass
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return to_jsonable(dataclasses.asdict(value), _depth + 1)
    if isinstance(value, dict):
        items = list(value.items())
        out = {str(k): to_jsonable(v, _depth + 1) for k, v in items[:MAX_ITEMS]}
        if len(items) > MAX_ITEMS:
            out["<truncated>"] = f"{len(items) - MAX_ITEMS} more keys"
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        seq = list(value)
        out_list = [to_jsonable(v, _depth + 1) for v in seq[:MAX_ITEMS]]
        if len(seq) > MAX_ITEMS:
            out_list.append(f"<truncated {len(seq) - MAX_ITEMS} items>")
        return out_list
    text = repr(value)
    return text if len(text) <= MAX_STR else text[:MAX_STR] + "... <truncated>"
