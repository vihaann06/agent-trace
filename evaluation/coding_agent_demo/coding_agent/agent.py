"""The coding agent: a tool loop over an OpenRouter model, traced end to end by AgenTrace.

What the dashboard gets from this file:

* every model call is a ``model_call`` event (the new messages it saw; its reply, tool calls,
  reasoning and token usage), and every tool call a ``tool_call`` event with a checkpoint
  before it (``tools.py``);
* steering: before each model call, messages sent from the dashboard are added to the
  conversation (``trace.take_steering``); stopping needs no code;
* forking: ``CodingAgent`` is an ``AgentAdapter`` (its state is the conversation), registered
  as ``coding-agent-demo``, so ``agentrace worker --adapter-module coding_agent.agent`` can
  resume any run from any checkpoint with a new instruction;
* the result is checked by the repository's tests plus hidden acceptance tests, recorded as a
  ``validation`` event.
"""

from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass
from typing import Any

from agentrace import AgenTrace
from agentrace.core.replay import register_adapter
from agentrace.models import EventType

from . import config
from .llm import complete, make_client
from .tasks import check, load_task
from .tools import TOOLS, Toolbox

SYSTEM_PROMPT = """\
You are a careful software engineer working in a Python repository. Use the tools to explore the \
code, make focused changes, and run the tests. Work in small steps:

1. Find and read the relevant code before changing it.
2. Make the smallest change that fully solves the task. Keep the existing style.
3. Run the tests. If something fails, read the failure and fix the cause.
4. When the task is complete and the tests pass, call done with a short summary.

Paths are relative to the repository root. Make one tool call at a time."""


@dataclass
class RunResult:
    status: str  # done | max_steps | no_tool_calls
    steps: int
    summary: str = ""


def assistant_message(msg) -> dict:
    out: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
    if msg.tool_calls:
        out["tool_calls"] = [{"id": c.id, "type": "function",
                              "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"}}
                             for c in msg.tool_calls]
    return out


class CodingAgent:
    """Implements the AgenTrace AgentAdapter protocol: save_state, restore_state, resume."""

    def __init__(self, trace: AgenTrace, client=None, model: str | None = None, task_name: str | None = None,
                 prompt: str | None = None, max_steps: int = config.MAX_STEPS, step_delay: float = 0.0,
                 verbose: bool = False, fault=None, tickets: list[str] | tuple[str, ...] = ()):
        self.trace = trace
        self.verbose = verbose
        self.last_check: dict | None = None
        # evaluation bookkeeping, outside the trace: every tool call with the model call that issued
        # it, and the content of the file it wrote (for labelling a failure's root cause)
        self.tool_log: list[dict] = []
        self._model_event_id: str | None = None
        self.client = client if client is not None else make_client()
        self.model = model or config.MODEL
        self.max_steps = max_steps
        self.step_delay = step_delay
        self.toolbox = Toolbox(trace, fault)
        self.state: dict[str, Any] = {
            "task": task_name,  # for the acceptance check (also after a fork)
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": (prompt or "") + (f"\n\n{tickets[0]}" if tickets else "")}],
            "tickets": list(tickets[1:]),  # still to hand out, one each time the agent calls done
            "step": 0,
            "sent": 0,  # messages already shown to the model (for compact model-call inputs)
        }

    # ------------------------------------------------------------------ AgentAdapter

    def save_state(self) -> dict[str, Any]:
        return copy.deepcopy(self.state)

    def restore_state(self, state: dict[str, Any]) -> None:
        self.state = copy.deepcopy(state)
        if self.state.get("task"):  # a fork keeps its task's step limit (counted from the run's start)
            self.max_steps = load_task(self.state["task"]).meta.get("max_steps", self.max_steps)

    def resume(self, instruction: str | None = None) -> RunResult:
        """Continue from a checkpoint (taken just before a tool call). The pending tool call is
        dropped so the model re-plans with the instruction instead of replaying it."""
        msgs = self.state["messages"]
        last = max((i for i, m in enumerate(msgs) if m["role"] == "assistant"), default=None)
        if last is not None and msgs[last].get("tool_calls"):
            answered = {m.get("tool_call_id") for m in msgs[last + 1:]}
            if any(c["id"] not in answered for c in msgs[last]["tool_calls"]):
                del msgs[last:]
        if instruction:
            msgs.append({"role": "user", "content": instruction})
        self.state["sent"] = min(self.state["sent"], len(msgs))
        return self.run()

    # ---------------------------------------------------------------------- the loop

    def _model_call(self):
        msgs = self.state["messages"]
        with self.trace.event(EventType.MODEL_CALL, "llm",
                              {"model": self.model, "messages": len(msgs), "new_messages": msgs[self.state["sent"]:]}) as ev:
            self._model_event_id = ev.event_id
            response = complete(self.client, self.model, msgs, TOOLS)
            choice = response.choices[0]
            msg = choice.message
            if config.ONE_TOOL_CALL_PER_STEP and msg.tool_calls and len(msg.tool_calls) > 1:
                msg.tool_calls = msg.tool_calls[:1]
            usage = getattr(response, "usage", None)
            reasoning = getattr(msg, "reasoning", None) or getattr(msg, "reasoning_content", None)
            ev.set_outputs({
                "content": msg.content,
                "reasoning": reasoning[-4000:] if isinstance(reasoning, str) else None,
                "tool_calls": [{"name": c.function.name, "arguments": c.function.arguments}
                               for c in (msg.tool_calls or [])],
                "finish_reason": choice.finish_reason,
                "usage": {"prompt_tokens": getattr(usage, "prompt_tokens", None),
                          "completion_tokens": getattr(usage, "completion_tokens", None)},
            })
        self.state["sent"] = len(msgs)
        return msg

    def _say(self, text: str) -> None:
        if self.verbose:
            print(text, flush=True)

    def _tool_call(self, name: str, raw_args: str) -> tuple[str, bool]:
        try:
            inputs = json.loads(raw_args or "{}")
        except json.JSONDecodeError:
            inputs = {"raw_arguments": raw_args}
        shown = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in inputs.items() if k not in ("content", "new_string", "old_string"))
        self._say(f"  #{self.state['step']:<2} {name}({shown})")
        self.toolbox.step = self.state["step"]
        with self.trace.event(EventType.TOOL_CALL, name, inputs, checkpoint=True) as ev:
            text, is_error = self.toolbox.run(name, raw_args)
            ev.set_outputs(text)
            if is_error:
                ev.fail(text.splitlines()[0][:300])
        entry = {"event_id": ev.event_id, "model_event_id": self._model_event_id, "name": name,
                 "path": inputs.get("path") if isinstance(inputs, dict) else None, "is_error": is_error}
        if name in ("write_file", "edit_file") and not is_error and entry["path"]:
            try:
                entry["content_after"] = (self.trace.workspace / self.trace.ws.resolve(entry["path"])).read_text()
            except (OSError, ValueError):
                pass
        self.tool_log.append(entry)
        return text, is_error

    def run(self) -> RunResult:
        msgs = self.state["messages"]
        text_only = 0
        while self.state["step"] < self.max_steps:
            self.state["step"] += 1
            if self.step_delay:
                time.sleep(self.step_delay)  # time to watch and steer from the dashboard
            for text in self.trace.take_steering():  # messages sent from the dashboard
                msgs.append({"role": "user", "content": text})
                self._say(f"  >> steering from the dashboard: {text}")
            msg = self._model_call()
            msgs.append(assistant_message(msg))
            if not msg.tool_calls:
                text_only += 1
                if text_only >= config.MAX_TEXT_ONLY_REPLIES:
                    return self._finish(RunResult("no_tool_calls", self.state["step"]))
                msgs.append({"role": "user", "content": "Continue with the tools, or call done if the task is complete."})
                continue
            text_only = 0
            for call in msg.tool_calls:
                result, is_error = self._tool_call(call.function.name, call.function.arguments)
                msgs.append({"role": "tool", "tool_call_id": call.id, "content": result})
                if call.function.name == "done" and not is_error:
                    if self.state.get("tickets"):  # the next ticket in the queue
                        msgs.append({"role": "user", "content": self.state["tickets"].pop(0)})
                        self._say("  >> next ticket")
                        break
                    summary = json.loads(call.function.arguments or "{}").get("summary", "")
                    return self._finish(RunResult("done", self.state["step"], summary))
        return self._finish(RunResult("max_steps", self.state["step"]))

    def _finish(self, result: RunResult) -> RunResult:
        self.check()
        return result

    def check(self) -> dict:
        """Repository tests + hidden acceptance tests, recorded as a validation event."""
        task = load_task(self.state["task"]) if self.state.get("task") else None
        trace = self.trace

        @trace.validation(name="acceptance_tests" if task and task.acceptance else "tests")
        def run_checks():
            for f in sorted(trace.workspace.rglob("*.py")):  # the code that was checked
                rel = f.relative_to(trace.workspace)
                if not any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                    trace.record_read(str(rel))
            return check(task, trace.workspace)

        self.last_check = run_checks()
        self._say(f"  check: {'passed' if self.last_check.get('passed') else 'FAILED'}")
        return self.last_check


def agent_factory(trace: AgenTrace) -> CodingAgent:
    """Used by forks (agentrace worker): the state, including the task, is restored afterwards."""
    return CodingAgent(trace)


register_adapter(config.ADAPTER_NAME, agent_factory)
