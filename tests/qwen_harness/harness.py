"""A minimal tool-calling agent harness for an open-source Qwen model, traced by AgenTrace.

Modelled on the CS2680 harness (assignment5/starter_code/src): an OpenAI-compatible
chat-completions client, function tools defined with ``_schema(...)``, a dispatcher that
turns every tool call into ``(result text, is_error)``, and a solver loop that runs until the
model calls ``done``, stops calling tools, or hits the step cap.

The model server is anything that speaks ``/v1/chat/completions`` with ``tools``:
``mlx_lm.server`` on a Mac (the default here), SGLang/vLLM on the course cluster, Ollama, etc.

AgenTrace integration:
* every chat completion is a ``model_call`` event (inputs: the messages added since the last
  call; outputs: content, tool calls, finish reason, token usage);
* every tool call is a ``tool_call`` event with a checkpoint before it; the workspace is diffed
  around it, file reads are declared with ``trace.record_read``;
* the harness is an ``AgentAdapter`` (state = the chat history), registered as ``qwen-harness``,
  so a checkpoint can be forked with a revised instruction;
* a deterministic validator checks the result and is recorded as a ``validation`` event.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from agentrace import AgenTrace
from agentrace.core.launchers import register_launcher
from agentrace.core.replay import register_adapter
from agentrace.models import EventType

ADAPTER_NAME = "qwen-harness"
PROJECT = "qwen-harness-demo"
DEFAULT_BASE_URL = "http://127.0.0.1:8080/v1"
DEFAULT_MODEL = "mlx-community/Qwen3-4B-Instruct-2507-4bit"

MAX_STEPS = 20
MAX_TEXT_ONLY_RESPONSES = 2
MAX_TOOL_OUTPUT_CHARS = 6_000
RUN_PYTHON_TIMEOUT_S = 30
# Qwen3 instruct sampling recommended by Qwen (top_k is not an OpenAI parameter -> extra_body)
SAMPLING = {"temperature": 0.7, "top_p": 0.8}
EXTRA_BODY = {"top_k": 20}

SEED_SALES = Path(__file__).resolve().parents[2] / "src/agentrace/demo/seed/data/sales.csv"
EXPECTED_TOTAL = Decimal("2191.19")

TASK = (
    "The workspace contains data/sales.csv with columns order_id, customer_id, region, product, "
    "quantity, unit_price. Compute the total revenue (sum of quantity * unit_price) and the "
    "revenue per region. Rows that repeat the same order_id are duplicates and must be counted "
    "once. Region names may have stray whitespace or inconsistent capitalization; normalize them. "
    "Create the out/ directory if it does not exist. Write out/summary.json (valid JSON, e.g. via json.dump) with exactly the keys \"total_revenue\" (a number rounded to 2 "
    "decimals) and \"revenue_by_region\" (an object), then write a short human-readable "
    "out/report.md. Do the arithmetic with a Python script (run_python), not in your head. "
    "Call done when finished."
)

SYSTEM_PROMPT = (
    "You are a careful data-analysis agent working in a sandboxed workspace directory. "
    "Use the tools to inspect files, write Python scripts, run them, and write results. "
    "Paths are relative to the workspace. Python scripts run with the workspace as the current "
    "directory and only the standard library. Make one tool call at a time and check results "
    "before moving on. When the task is complete, call done with a one-sentence summary."
)


# ---------------------------------------------------------------------------
# Tools (CS2680-style schemas)
# ---------------------------------------------------------------------------


def _schema(name: str, description: str, properties: dict, required: list) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}


PATH_ARG = {"type": "string", "description": "Path relative to the workspace."}

TOOLS = [
    _schema("list_files", "List the files in the workspace (recursively).", {}, []),
    _schema("read_file", "Read a text file from the workspace.", {"path": PATH_ARG}, ["path"]),
    _schema("write_file", "Create or overwrite a text file in the workspace.",
            {"path": PATH_ARG, "content": {"type": "string", "description": "The full file content."}},
            ["path", "content"]),
    _schema("run_python", f"Run a Python script from the workspace (standard library only, cwd = workspace, "
            f"killed after {RUN_PYTHON_TIMEOUT_S}s). Returns the exit code and stdout/stderr.",
            {"path": PATH_ARG}, ["path"]),
    _schema("done", "Finish the task.",
            {"summary": {"type": "string", "description": "One sentence on what was done."}}, ["summary"]),
]
TOOL_NAMES = [t["function"]["name"] for t in TOOLS]


class ToolError(Exception):
    """A tool failed in a way the model should be told about (not a harness failure)."""


def _unescape_outside_strings(src: str) -> str:
    """Turn backslash-n into a newline where it can only be a mangled line break: in code or in a
    comment, never inside a string literal (where it is a legitimate escape)."""
    out, i, n = [], 0, len(src)
    quote: str | None = None  # the delimiter of the string we are in (' " ''' or \"\"\")
    comment = False
    while i < n:
        ch = src[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                out.append(src[i:i + 2])
                i += 2
                continue
            if src.startswith(quote, i):
                out.append(quote)
                i += len(quote)
                quote = None
                continue
            out.append(ch)
            i += 1
            continue
        if src.startswith("\\n", i):
            out.append("\n")
            comment = False
            i += 2
            continue
        if comment:
            comment = ch != "\n"
        elif ch == "#":
            comment = True
        elif ch in "'\"":
            quote = ch * 3 if src.startswith(ch * 3, i) else ch
            out.append(quote)
            i += len(quote)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def repair_escaped_python(path: str, content: str) -> tuple[str, str | None]:
    """Small models often double-escape newlines inside JSON tool arguments, so a script arrives
    with literal backslash-n sequences and cannot compile. For .py files only, and only when the
    unescaped text compiles and the original does not, use the unescaped text and say so (the
    note goes back to the model and into the trace)."""
    if not path.endswith(".py") or "\\n" not in content:
        return content, None
    try:
        compile(content, path, "exec")
        return content, None
    except SyntaxError:
        pass
    fixed = _unescape_outside_strings(content)
    try:
        compile(fixed, path, "exec")
    except SyntaxError:
        return content, None
    return fixed, ("Note: the content contained escaped newlines (\\n) that made it invalid Python; "
                   "they were converted to real line breaks. Send real newlines in file content.")


def truncate_output(text: str, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} chars elided] ...\n{text[-half:]}"


class Toolbox:
    """Executes tool calls inside the workspace and reports reads/writes to AgenTrace."""

    def __init__(self, trace: AgenTrace):
        self.trace = trace
        self.root = trace.workspace

    def run(self, name: str, raw_args: str | dict | None) -> tuple[str, bool]:
        if name not in TOOL_NAMES:
            return f"Error: unknown tool {name!r}; available tools: {', '.join(TOOL_NAMES)}", True
        try:
            args = json.loads(raw_args or "{}") if isinstance(raw_args, str) else dict(raw_args or {})
        except json.JSONDecodeError as e:
            return f"Error: arguments for {name} are not valid JSON ({e})", True
        try:
            return getattr(self, name)(**args), False
        except TypeError as e:
            return f"Error: bad arguments for {name}: {e}", True
        except (ToolError, ValueError, OSError) as e:  # UnsafePathError is a ValueError
            return f"Error: {e}", True

    def _path(self, path: str) -> Path:
        return self.root / self.trace.ws.resolve(path)

    def list_files(self) -> str:
        files = sorted(self.trace.ws.scan())
        return "\n".join(files) if files else "(empty workspace)"

    def read_file(self, path: str) -> str:
        p = self._path(path)
        if not p.is_file():
            raise ToolError(f"no such file: {path}")
        self.trace.record_read(path)
        return truncate_output(p.read_text(errors="replace"))

    def write_file(self, path: str, content: str) -> str:
        p = self._path(path)
        content, note = repair_escaped_python(path, content)
        self.trace.record_write(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return f"Wrote {len(content)} characters to {path}." + (f" {note}" if note else "")

    def run_python(self, path: str) -> str:
        p = self._path(path)
        if not p.is_file():
            raise ToolError(f"no such file: {path}")
        self.trace.record_read(path)  # the script is an input; files it reads are not seen
        try:
            proc = subprocess.run([sys.executable, "-I", str(p)], cwd=self.root, capture_output=True,
                                  text=True, timeout=RUN_PYTHON_TIMEOUT_S, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise ToolError(f"{path} timed out after {RUN_PYTHON_TIMEOUT_S}s") from None
        out = (proc.stdout + proc.stderr).strip() or "(no output)"
        text = truncate_output(f"exit code {proc.returncode}\n{out}")
        if proc.returncode != 0:
            if "ModuleNotFoundError" in out:
                text += ("\nHint: only the Python standard library is installed. Rewrite the script "
                         "with the csv and json modules instead of third-party packages.")
            raise ToolError(text)
        return text

    def done(self, summary: str) -> str:
        return "Task marked done."


# ---------------------------------------------------------------------------
# Validator (deterministic ground truth)
# ---------------------------------------------------------------------------


def expected_total(sales_csv: str) -> Decimal:
    from agentrace.demo.sales_agent import expected_total_revenue

    return expected_total_revenue(sales_csv)


# ---------------------------------------------------------------------------
# The agent
# ---------------------------------------------------------------------------


@dataclass
class SolveResult:
    status: str  # done | max_steps | no_tool_calls | api_error
    steps: int
    summary: str = ""


def assistant_message(msg) -> dict:
    """The assistant turn to append to the history (CS2680 solver.assistant_message)."""
    out: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
    if msg.tool_calls:
        out["tool_calls"] = [{"id": c.id, "type": "function",
                              "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"}}
                             for c in msg.tool_calls]
    return out


def make_client(base_url: str | None = None):
    import openai

    return openai.OpenAI(base_url=base_url or os.environ.get("QWEN_BASE_URL", DEFAULT_BASE_URL),
                         api_key=os.environ.get("QWEN_API_KEY", "not-needed"), timeout=300, max_retries=2)


class QwenAgent:
    """Tool loop over an OpenAI-compatible Qwen server. Implements the AgentAdapter protocol."""

    def __init__(self, trace: AgenTrace, client=None, model: str | None = None, max_steps: int = MAX_STEPS):
        self.trace = trace
        self.client = client if client is not None else make_client()
        self.model = model or os.environ.get("QWEN_MODEL", DEFAULT_MODEL)
        self.max_steps = max_steps
        self.toolbox = Toolbox(trace)
        self.state: dict[str, Any] = {
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": TASK}],
            "step": 0,
            "sent": 0,  # messages already shown to the model (for compact model-call inputs)
        }

    # ------------------------------------------------------------ AgentAdapter

    def save_state(self) -> dict[str, Any]:
        return copy.deepcopy(self.state)

    def restore_state(self, state: dict[str, Any]) -> None:
        self.state = copy.deepcopy(state)

    def resume(self, instruction: str | None = None) -> SolveResult:
        msgs = self.state["messages"]
        # The checkpoint sits before a tool call: drop the pending assistant turn and any of its
        # tool results so the model re-plans with the instruction instead of replaying the call.
        last_assistant = max((i for i, m in enumerate(msgs) if m["role"] == "assistant"), default=None)
        if last_assistant is not None and msgs[last_assistant].get("tool_calls"):
            answered = {m.get("tool_call_id") for m in msgs[last_assistant + 1:]}
            if any(c["id"] not in answered for c in msgs[last_assistant]["tool_calls"]):
                del msgs[last_assistant:]
        if instruction:
            msgs.append({"role": "user", "content": instruction})
        self.state["sent"] = min(self.state["sent"], len(msgs))
        return self.run()

    # --------------------------------------------------------------- the loop

    def _complete(self):
        msgs = self.state["messages"]
        with self.trace.event(
            EventType.MODEL_CALL, "qwen.chat",
            {"model": self.model, "message_count": len(msgs), "new_messages": msgs[self.state["sent"]:]},
        ) as ev:
            response = self.client.chat.completions.create(
                model=self.model, messages=msgs, tools=TOOLS, extra_body=EXTRA_BODY, max_tokens=4096,
                **SAMPLING)
            choice = response.choices[0]
            usage = getattr(response, "usage", None)
            ev.set_outputs({
                "content": choice.message.content,
                "tool_calls": [{"id": c.id, "name": c.function.name, "arguments": c.function.arguments}
                               for c in (choice.message.tool_calls or [])],
                "finish_reason": choice.finish_reason,
                "usage": {"prompt_tokens": getattr(usage, "prompt_tokens", None),
                          "completion_tokens": getattr(usage, "completion_tokens", None)},
            })
        self.state["sent"] = len(msgs)
        return choice.message

    def _call_tool(self, name: str, raw_args: str) -> tuple[str, bool]:
        try:
            inputs = json.loads(raw_args or "{}")
        except json.JSONDecodeError:
            inputs = {"raw_arguments": raw_args}
        with self.trace.event(EventType.TOOL_CALL, name, inputs, checkpoint=True) as ev:
            text, is_error = self.toolbox.run(name, raw_args)
            ev.set_outputs(text)
            if is_error:
                ev.fail(text.splitlines()[0])
        return text, is_error

    def run(self) -> SolveResult:
        text_only = 0
        msgs = self.state["messages"]
        while self.state["step"] < self.max_steps:
            self.state["step"] += 1
            # steering from the dashboard: delivered as user messages before the next model call
            for text in self.trace.take_steering():
                msgs.append({"role": "user", "content": text})
            msg = self._complete()
            msgs.append(assistant_message(msg))
            if not msg.tool_calls:
                text_only += 1
                if text_only >= MAX_TEXT_ONLY_RESPONSES:
                    return self._finish(SolveResult("no_tool_calls", self.state["step"]))
                msgs.append({"role": "user", "content": "Use the tools to continue, or call done if the task is complete."})
                continue
            text_only = 0
            for call in msg.tool_calls:
                result, _ = self._call_tool(call.function.name, call.function.arguments)
                msgs.append({"role": "tool", "tool_call_id": call.id, "content": result})
                if call.function.name == "done":
                    summary = json.loads(call.function.arguments or "{}").get("summary", "")
                    return self._finish(SolveResult("done", self.state["step"], summary))
        return self._finish(SolveResult("max_steps", self.state["step"]))

    def _finish(self, result: SolveResult) -> SolveResult:
        self.validate()
        return result

    def validate(self) -> dict[str, Any]:
        trace = self.trace

        @trace.validation(name="validate_summary")
        def validate_summary(summary_path: str = "out/summary.json", source: str = "data/sales.csv"):
            root = trace.workspace
            trace.record_read(source)
            expected = expected_total((root / source).read_text())
            p = root / summary_path
            if not p.is_file():
                return {"passed": False, "reason": f"{summary_path} missing", "expected_total": str(expected)}
            trace.record_read(summary_path)
            try:
                reported = Decimal(str(json.loads(p.read_text())["total_revenue"])).quantize(Decimal("0.01"))
            except (ValueError, KeyError, TypeError, InvalidOperation, json.JSONDecodeError) as e:
                return {"passed": False, "reason": f"unreadable total_revenue: {e}", "expected_total": str(expected)}
            return {"passed": reported == expected, "expected_total": str(expected),
                    "reported_total": str(reported), "difference": str(expected - reported)}

        return validate_summary()


def agent_factory(trace: AgenTrace) -> QwenAgent:
    return QwenAgent(trace)


register_adapter(ADAPTER_NAME, agent_factory)


def create_workspace(target: Path) -> Path:
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"workspace not empty: {target}")
    (target / "data").mkdir(parents=True, exist_ok=True)
    (target / "out").mkdir(exist_ok=True)
    shutil.copy(SEED_SALES, target / "data" / "sales.csv")
    return target


def run_task(store, workspace: Path, client=None, model: str | None = None, max_steps: int = MAX_STEPS,
             run_id: str | None = None):
    """Run the demo task once on a fresh workspace. Returns (run_id, SolveResult | None if stopped)."""
    create_workspace(workspace)
    trace = AgenTrace(project=PROJECT, workspace=workspace, store=store)
    agent = QwenAgent(trace, client=client, model=model, max_steps=max_steps)
    result = None
    with trace.run(task=TASK, adapter=agent, adapter_name=ADAPTER_NAME, run_id=run_id) as run:
        result = agent.run()
    return run.run_id, result


def _launch(store, run_id: str) -> None:
    from agentrace.models import new_id

    run_task(store, store.home / "qwen-demo" / new_id("ws"), run_id=run_id)


register_launcher(
    ADAPTER_NAME,
    "Qwen3-4B tool-calling agent on the sales task (needs an OpenAI-compatible server, "
    f"default mlx_lm.server at {DEFAULT_BASE_URL}).",
    _launch,
)
