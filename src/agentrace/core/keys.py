"""API keys for remote agents.

A key looks like ``at_live_<16 hex key id>_<43 url-safe chars>``. The key id part
is public (it is shown in ``agentrace keys list`` and used to revoke the key); the
rest is a 256-bit secret. Only ``sha256(full key)`` is stored, and checking a key
compares hashes in constant time. A plain hash (not bcrypt) is right here because
the secret is random and long, not a password a person chose.

Each key belongs to exactly one project: it can create runs in that project and
add to them, and nothing else.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from pydantic import BaseModel

from agentrace.core.errors import AuthenticationError, InvalidRequestError, NotFoundError
from agentrace.models import ApiKey, new_id, utcnow
from agentrace.storage.home import Store

KEY_PREFIX = "at_live_"
_KEY_RE = re.compile(r"^at_live_([0-9a-f]{16})_([A-Za-z0-9_-]{43})$")
_PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
# last_used_at is informational; writing it on every request would add a write per batch.
LAST_USED_RESOLUTION = timedelta(minutes=1)


class CreatedKey(BaseModel):
    key: ApiKey
    secret: str  # the full key; shown once and never stored


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_key(store: Store, project_id: str, name: str = "", owner_id: str | None = None) -> CreatedKey:
    """``owner_id``: the account the key belongs to; its runs are that account's (None without accounts)."""
    if not _PROJECT_RE.match(project_id):
        raise InvalidRequestError(
            "project must be 1-100 characters: letters, digits, '.', '_' or '-', starting with a letter or digit"
        )
    key_id = new_id("key")
    token = f"{KEY_PREFIX}{key_id.removeprefix('key_')}_{secrets.token_urlsafe(32)}"
    key = ApiKey(
        key_id=key_id,
        project_id=project_id,
        name=name.strip() or project_id,
        secret_hash=_hash(token),
        created_at=utcnow(),
        owner_id=owner_id,
    )
    store.db.insert_api_key(key)
    return CreatedKey(key=key, secret=token)


def authenticate(store: Store, token: str | None) -> ApiKey:
    """The active key for ``token``, or AuthenticationError. Never says which part was wrong."""
    match = _KEY_RE.match(token or "")
    key = store.db.get_api_key(f"key_{match.group(1)}") if match else None
    # compare even when the key is unknown, so timing does not reveal which ids exist
    expected = key.secret_hash if key else _hash("")
    if not hmac.compare_digest(expected, _hash(token or "")) or key is None or key.revoked_at is not None:
        raise AuthenticationError("invalid or revoked API key")
    now = utcnow()
    if key.last_used_at is None or now - key.last_used_at >= LAST_USED_RESOLUTION:
        store.db.set_api_key_used(key.key_id, now.isoformat())
        key.last_used_at = now
    return key


def list_keys(store: Store, include_revoked: bool = False) -> list[ApiKey]:
    return store.db.list_api_keys(include_revoked)


def revoke_key(store: Store, key_id: str) -> ApiKey:
    """Revoke a key by id (``key_…``) or by its full secret. Idempotent."""
    match = _KEY_RE.match(key_id)
    if match:
        key_id = f"key_{match.group(1)}"
    key = store.db.get_api_key(key_id)
    if key is None:
        raise NotFoundError(f"no API key with id {key_id}")
    if key.revoked_at is None:
        key.revoked_at = utcnow()
        store.db.revoke_api_key(key_id, key.revoked_at.isoformat())
    return key
