"""Error responses shared by the dashboard API and the ingest API.

Every error is ``{"error": {"code": ..., "message": ...}}`` with a matching status.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from agentrace.core.artifacts import UnsafePathError
from agentrace.core.errors import (
    AgenTraceError,
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    InvalidRequestError,
    NotFoundError,
    PayloadTooLargeError,
)

_STATUS: list[tuple[type[AgenTraceError], int]] = [  # most specific first
    (NotFoundError, 404),
    (InvalidRequestError, 400),
    (ConflictError, 409),
    (AuthenticationError, 401),
    (ForbiddenError, 403),
    (PayloadTooLargeError, 413),
]


def error_response(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}}, headers=headers)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AgenTraceError)
    async def _agentrace(_: Request, exc: AgenTraceError):
        status = next((s for cls, s in _STATUS if isinstance(exc, cls)), 500)
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
        return error_response(status, exc.code, str(exc), headers)

    @app.exception_handler(UnsafePathError)
    async def _unsafe(_: Request, exc: UnsafePathError):
        return error_response(400, "unsafe_path", str(exc))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return error_response(422, "validation_error", str(exc.errors()))
