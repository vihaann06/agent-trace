"""Accounts for the dashboard API: Supabase Auth sessions, checked on every request.

The dashboard signs people in with Supabase (email and password) and sends the session's
access token as ``Authorization: Bearer <token>``. This module verifies it (a JWT signed
by the Supabase project) and puts the user on ``request.state.user``; ``server.access``
then limits every route to that user's own agents and runs.

Configuration (environment, or the server's ``.env``):

* ``AGENTRACE_SUPABASE_URL``: ``https://<project-ref>.supabase.co``. Setting it turns
  accounts on. Tokens are verified against the project's published signing keys
  (``/auth/v1/.well-known/jwks.json``), so no secret is needed.
* ``AGENTRACE_SUPABASE_JWT_SECRET``: only for projects still on the legacy shared secret
  (HS256), and for tests.

Without ``AGENTRACE_SUPABASE_URL`` the API is single-user, as before: no sign-in, and
whoever can reach it sees everything.

Browsers cannot set headers on EventSource streams or on plain links, so the live-run
stream and file downloads (GET only) also accept the token as ``?access_token=``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import jwt
from fastapi import Request
from pydantic import BaseModel

from agentrace.core.errors import AuthenticationError

AUDIENCE = "authenticated"
# GET routes that may carry the token in the query string (see module docstring)
_QUERY_TOKEN_SUFFIXES = ("/stream", "/content")
PUBLIC_PATHS = {"/health"}


@dataclass(frozen=True)
class AuthConfig:
    supabase_url: str
    jwt_secret: str | None = None

    @property
    def issuer(self) -> str:
        return f"{self.supabase_url.rstrip('/')}/auth/v1"

    @property
    def jwks_url(self) -> str:
        return f"{self.issuer}/.well-known/jwks.json"

    @classmethod
    def from_env(cls) -> "AuthConfig | None":
        url = os.environ.get("AGENTRACE_SUPABASE_URL", "").strip()
        if not url:
            return None
        return cls(supabase_url=url, jwt_secret=os.environ.get("AGENTRACE_SUPABASE_JWT_SECRET") or None)


class User(BaseModel):
    id: str
    email: str | None = None
    name: str | None = None


class Authenticator:
    def __init__(self, config: AuthConfig):
        self.config = config
        self._jwks = None if config.jwt_secret else jwt.PyJWKClient(config.jwks_url, cache_keys=True, lifespan=3600)

    def verify(self, token: str) -> User:
        try:
            if self.config.jwt_secret:
                key, algorithms = self.config.jwt_secret, ["HS256"]
            else:
                assert self._jwks is not None
                key, algorithms = self._jwks.get_signing_key_from_jwt(token).key, ["ES256", "RS256"]
            claims = jwt.decode(token, key, algorithms=algorithms, audience=AUDIENCE, issuer=self.config.issuer,
                                options={"require": ["exp", "sub"]})
        except jwt.PyJWKClientConnectionError:
            raise AuthenticationError("cannot verify the session: Supabase Auth is unreachable") from None
        except jwt.PyJWTError:
            raise AuthenticationError("invalid or expired session; sign in again") from None
        if claims.get("role") != AUDIENCE:
            raise AuthenticationError("this token is not a signed-in user's session")
        metadata = claims.get("user_metadata") or {}
        return User(id=str(claims["sub"]), email=claims.get("email") or None,
                    name=metadata.get("display_name") or metadata.get("full_name") or None)


def _token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    if request.method == "GET" and request.url.path.endswith(_QUERY_TOKEN_SUFFIXES):
        return request.query_params.get("access_token") or None
    return None


def authenticate_request(request: Request) -> None:
    """Router dependency: with accounts on, require a valid session and record its user."""
    authenticator: Authenticator | None = request.app.state.auth
    request.state.user = None
    if authenticator is None or request.method == "OPTIONS" or request.url.path in PUBLIC_PATHS:
        return
    token = _token(request)
    if token is None:
        raise AuthenticationError("sign in first (no session token sent)")
    request.state.user = authenticator.verify(token)


def current_user(request: Request) -> User | None:
    """The signed-in user, or None when accounts are off."""
    return getattr(request.state, "user", None)
