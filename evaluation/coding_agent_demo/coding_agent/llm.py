"""The model: OpenRouter's OpenAI-compatible chat completions, with tool calling."""

from __future__ import annotations

import os

import openai

from . import config


class ConfigError(RuntimeError):
    pass


def make_client() -> openai.OpenAI:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise ConfigError("OPENROUTER_API_KEY is not set (put it in .env; see .env.example)")
    return openai.OpenAI(base_url=config.OPENROUTER_BASE_URL, api_key=key, timeout=config.API_TIMEOUT_S, max_retries=3)


def complete(client, model: str, messages: list, tools: list):
    response = client.chat.completions.create(model=model, messages=messages, tools=tools,
                                              max_tokens=config.MAX_TOKENS, extra_body=config.EXTRA_BODY,
                                              **config.SAMPLING)
    if not getattr(response, "choices", None):
        raise RuntimeError(f"the model returned no choices: {getattr(response, 'error', None) or response}")
    return response
