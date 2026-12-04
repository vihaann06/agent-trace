"""Secret redaction: credentials are removed from trace data before it leaves the agent.

Applied by the tracer to every event's inputs, outputs and error, to the run's task and
instruction, and (patterns only) to the agent state saved in checkpoints:

* values that look like credentials, by pattern: OpenAI / OpenRouter / Anthropic / AgenTrace keys,
  AWS access key ids, GitHub, Slack and Google tokens, bearer tokens, private key blocks, and
  ``SOMETHING_API_KEY=value`` style assignments (the name is kept, the value replaced);
* in event data, the values of fields named like credentials (``api_key``, ``password``,
  ``secret``, ``token``, ``authorization``, ...).

File contents are not rewritten (they are snapshots of the workspace); keep secret files out of
the trace with the workspace ignore globs (``.env`` and friends are ignored by default).

    AgenTrace(project, workspace)                                  # redaction on (default)
    AgenTrace(project, workspace, redact=Redactor(extra_patterns=[r"corp-[0-9a-f]{32}"]))
    AgenTrace(project, workspace, redact=False)                    # off
"""

from __future__ import annotations

import re
from typing import Any, Iterable

MASK = "[REDACTED]"

PATTERNS: list[tuple[str, str]] = [
    ("private_key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ("anthropic_key", r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    ("openrouter_key", r"sk-or-v1-[A-Za-z0-9]{20,}"),
    ("openai_key", r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,}"),
    ("agentrace_key", r"at_live_[0-9a-f]{16}_[A-Za-z0-9_\-]{20,}"),
    ("aws_access_key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("github_token", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    ("slack_token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ("google_api_key", r"\bAIza[0-9A-Za-z_\-]{35}\b"),
]
# keep the prefix (the header or variable name), replace the value
PREFIXED: list[tuple[str, str]] = [
    ("bearer", r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/\-]{16,}=*"),
    ("assignment", r"(?im)^(\s*(?:export\s+)?[A-Z0-9_]*(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD)[A-Z0-9_]*\s*[=:]\s*)"
                   r"[\"']?[^\s\"']{6,}[\"']?"),
]
SECRET_FIELDS = {"api_key", "apikey", "password", "passwd", "secret", "token", "access_token", "refresh_token",
                 "id_token", "authorization", "client_secret", "private_key", "secret_key", "session_token"}
SECRET_SUFFIXES = ("_api_key", "_secret", "_password", "_access_token", "_secret_key", "_private_key")


def _is_secret_field(name: str) -> bool:
    n = name.lower().replace("-", "_")
    return n in SECRET_FIELDS or n.endswith(SECRET_SUFFIXES)


class Redactor:
    def __init__(self, extra_patterns: Iterable[str] = (), fields: bool = True):
        self._patterns = [(name, re.compile(p)) for name, p in PATTERNS]
        self._patterns += [("custom", re.compile(p)) for p in extra_patterns]
        self._prefixed = [(name, re.compile(p)) for name, p in PREFIXED]
        self.fields = fields

    def text(self, s: str) -> str:
        for name, rx in self._patterns:
            s = rx.sub(f"[REDACTED:{name}]", s)
        for name, rx in self._prefixed:
            s = rx.sub(lambda m: m.group(1) + f"[REDACTED:{name}]", s)
        return s

    def value(self, v: Any, *, fields: bool | None = None) -> Any:
        """Redact a JSON-like value (str, list, dict); other values are returned as they are."""
        use_fields = self.fields if fields is None else fields
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, list):
            return [self.value(x, fields=use_fields) for x in v]
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                if use_fields and isinstance(k, str) and _is_secret_field(k) and isinstance(x, str) and x:
                    out[k] = MASK
                else:
                    out[k] = self.value(x, fields=use_fields)
            return out
        return v


def make_redactor(option: bool | Redactor | None) -> Redactor | None:
    if option is None or option is True:
        return Redactor()
    if option is False:
        return None
    return option
