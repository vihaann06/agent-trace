"""Settings: from the environment, and from a git-ignored .env file in the project root."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASKS_DIR = ROOT / "tasks"
RUNS_DIR = ROOT / "runs"  # one fresh workspace per run


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Set KEY=value lines from ``path`` that are not already set (no dependency needed)."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip().removeprefix("export ").strip(), value.strip().strip("'\"")
        if key and value and not os.environ.get(key):
            os.environ[key] = value


load_dotenv()

# --- model (OpenRouter, OpenAI-compatible) -------------------------------------------------
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MODEL = os.environ.get("OPENROUTER_MODEL") or "qwen/qwen3.6-35b-a3b"  # Qwen3.6-35B-A3B, as in CS2680
SAMPLING = {"temperature": 0.6, "top_p": 0.95}  # Qwen3 recommended sampling for thinking mode
MAX_TOKENS = 8192
# only route to providers that support every parameter we send (tools in particular)
EXTRA_BODY = {"provider": {"require_parameters": True}}
API_TIMEOUT_S = 180

# --- agent loop -------------------------------------------------------------------------------
MAX_STEPS = 30  # model calls per run
ONE_TOOL_CALL_PER_STEP = True  # extra tool calls in a reply are dropped (the system prompt asks for one)
MAX_TEXT_ONLY_REPLIES = 2  # replies without a tool call in a row that end the run
TOOL_OUTPUT_CHARS = 8_000  # per tool result (head and tail kept)
TEST_TIMEOUT_S = 90

# --- tracing ------------------------------------------------------------------------------------
# AGENTRACE_API_URL / AGENTRACE_API_KEY (in .env) send every run to the AgenTrace dashboard; the
# project comes from the key. Without them, runs are recorded locally in $AGENTRACE_HOME.
ADAPTER_NAME = "coding-agent-demo"
LOCAL_PROJECT = "coding-agent-demo"
