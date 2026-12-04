"""Run the Claude debugger through OpenRouter (for when there is an OpenRouter key but no Anthropic key).

``OpenRouterAnthropic`` has the one method ``LLMDebugger`` calls, ``client.beta.messages.create``,
with Anthropic Messages arguments and response shape, and sends each request to OpenRouter's
OpenAI-compatible chat completions instead:

* system prompt, user/assistant turns, tool_use / tool_result blocks and tool specs are translated;
* Claude's extended thinking is kept across tool calls (OpenRouter's ``reasoning_details`` are passed
  back on the assistant turn, which Anthropic requires when thinking and tools are combined);
* the cost OpenRouter reports for each request is added to ``total_cost_usd``.

Model names follow the debugger's: ``claude-opus-5-5`` is sent as ``anthropic/claude-opus-5.5``.
"""

from __future__ import annotations

import json
import os
import re
import time
from types import SimpleNamespace
from typing import Any

BASE_URL = "https://openrouter.ai/api/v1"
RATE_LIMIT_WAITS_S = (10, 20, 40, 60, 60, 90, 120, 120)  # 429s wait (Retry-After if given), then retry


def openrouter_model(model: str) -> str:
    if "/" in model:
        return model
    return "anthropic/" + re.sub(r"-(\d+)-(\d+)$", r"-\1.\2", model)


def _get(obj: Any, name: str) -> Any:
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _to_openai(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for m in messages:
        content = m["content"]
        if m["role"] == "user":
            if isinstance(content, str):
                out.append({"role": "user", "content": content})
                continue
            for block in content:
                if _get(block, "type") == "tool_result":
                    text = _get(block, "content")
                    if _get(block, "is_error"):
                        text = f"[tool error] {text}"
                    out.append({"role": "tool", "tool_call_id": _get(block, "tool_use_id"), "content": text})
                elif _get(block, "type") == "text":
                    out.append({"role": "user", "content": _get(block, "text")})
        else:  # assistant: our own response blocks, appended back by the debugger
            blocks = content if isinstance(content, list) else [SimpleNamespace(type="text", text=content)]
            msg: dict[str, Any] = {"role": "assistant",
                                   "content": "".join(_get(b, "text") or "" for b in blocks if _get(b, "type") == "text")}
            calls = [{"id": _get(b, "id"), "type": "function",
                      "function": {"name": _get(b, "name"), "arguments": json.dumps(_get(b, "input") or {})}}
                     for b in blocks if _get(b, "type") == "tool_use"]
            if calls:
                msg["tool_calls"] = calls
            details = [d for b in blocks if _get(b, "type") == "openrouter_reasoning" for d in _get(b, "details")]
            if details:
                msg["reasoning_details"] = details
            out.append(msg)
    return out


def _in_flight_budget(exc: Any) -> bool:
    """A 402 that OpenRouter raises while credit is reserved for in-flight requests (not an empty balance)."""
    if getattr(exc, "status_code", None) != 402:
        return False
    body = getattr(exc, "body", None)
    err = body.get("error", body) if isinstance(body, dict) else {}
    reason = ((err or {}).get("metadata") or {}).get("reason") if isinstance(err, dict) else None
    return reason == "in_flight_budget_exhausted" or "in-flight" in str(exc)


class OpenRouterAnthropic:
    def __init__(self, api_key: str | None = None, reasoning_effort: str | None = "high", timeout: float = 600,
                 prompt_cache: bool = True):
        import openai

        key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("set OPENROUTER_API_KEY (or ANTHROPIC_API_KEY to use Anthropic directly)")
        self._client = openai.OpenAI(base_url=BASE_URL, api_key=key, timeout=timeout, max_retries=3)
        self.reasoning_effort = reasoning_effort
        self.prompt_cache = prompt_cache
        self.total_cost_usd = 0.0
        self.requests = 0
        self.cached_tokens = 0  # input tokens read from the prompt cache (billed at a tenth)
        self.rate_limited_s = 0.0  # time spent waiting out 429s (not the model's time)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))
        self.messages = self.beta.messages

    def create(self, *, model: str, max_tokens: int, system: str, tools: list[dict], messages: list[dict],
               **_anthropic_only: Any) -> SimpleNamespace:
        extra: dict[str, Any] = {"usage": {"include": True}}
        if self.reasoning_effort:
            extra["reasoning"] = {"effort": self.reasoning_effort}
        if self.prompt_cache and any(m["role"] == "assistant" for m in messages):
            # from the second turn on, cache the conversation so far (the next turn re-reads it at
            # a tenth of the price); a first turn is often the only one, and writing costs 25% more
            extra["cache_control"] = {"type": "ephemeral"}
        request = dict(
            model=openrouter_model(model), max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, *_to_openai(messages)],
            tools=[{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                     "parameters": t["input_schema"]}} for t in tools],
            extra_body=extra,
        )
        response = self._with_rate_limit_retries(request)
        self.requests += 1
        usage = response.usage
        self.cached_tokens += getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", None) or 0
        self.total_cost_usd += float(getattr(usage, "cost", None) or (usage.model_extra or {}).get("cost") or 0.0)
        choice = response.choices[0]
        msg = choice.message
        blocks: list[SimpleNamespace] = []
        details = getattr(msg, "reasoning_details", None) or (msg.model_extra or {}).get("reasoning_details")
        if details:
            blocks.append(SimpleNamespace(type="openrouter_reasoning", details=details))
        if msg.content:
            blocks.append(SimpleNamespace(type="text", text=msg.content))
        for call in msg.tool_calls or []:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"_unparsable_arguments": call.function.arguments}
            blocks.append(SimpleNamespace(type="tool_use", id=call.id, name=call.function.name, input=args))
        stop = ("tool_use" if msg.tool_calls else "max_tokens" if choice.finish_reason == "length"
                else "refusal" if choice.finish_reason == "content_filter" else "end_turn")
        return SimpleNamespace(content=blocks, stop_reason=stop,
                               usage=SimpleNamespace(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens))

    def _with_rate_limit_retries(self, request: dict):
        """Wait out 429s, and 402s that only mean credit is held by requests that have not settled yet."""
        import openai

        for wait in (*RATE_LIMIT_WAITS_S, None):
            try:
                return self._client.chat.completions.create(**request)
            except (openai.RateLimitError, openai.APIStatusError) as exc:
                if wait is None or not (isinstance(exc, openai.RateLimitError) or _in_flight_budget(exc)):
                    raise
                retry_after = exc.response.headers.get("retry-after") if exc.response is not None else None
                self.rate_limited_s += float(retry_after) if retry_after and retry_after.isdigit() else wait
                time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else wait)
