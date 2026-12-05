"""Read ``KEY=value`` lines from a ``.env`` file into the environment (never overriding what is set).

``AGENTRACE_NO_DOTENV=1`` turns this off (the test suite sets it, so a developer's own settings,
such as their Supabase database, never leak into tests).
"""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv(path: str | Path) -> None:
    path = Path(path)
    if os.environ.get("AGENTRACE_NO_DOTENV") == "1":
        return
    if path.is_file():
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            key = key.strip().removeprefix("export ").strip()
            if sep and key and not key.startswith("#") and value.strip() and not os.environ.get(key):
                os.environ[key] = value.strip().strip("'\"")
