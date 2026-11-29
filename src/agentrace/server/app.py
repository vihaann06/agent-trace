"""FastAPI application factory.

Run with ``agentrace serve`` (binds 127.0.0.1:8000 by default). The server
opens the same SQLite database and blob store as the SDK; it holds no state of
its own beyond the Store handle.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import agentrace.demo  # noqa: F401  (registers the demo agent adapter for forks)
from agentrace import __version__
from agentrace.core.artifacts import UnsafePathError
from agentrace.core.errors import AgenTraceError, ConflictError, InvalidRequestError, NotFoundError
from agentrace.core.queries import TraceQueries
from agentrace.server.routes import router
from agentrace.storage.home import Store

DEFAULT_CORS = "http://localhost:3000,http://127.0.0.1:3000"


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def load_adapter_modules(spec: str | None = None) -> list[str]:
    """Import the modules named in AGENTRACE_ADAPTER_MODULES (comma-separated) so that the agent
    adapters they register with ``register_adapter`` can resume forks in this server. Modules are
    resolved from the current working directory too (as with ``python -m``)."""
    spec = os.environ.get("AGENTRACE_ADAPTER_MODULES", "") if spec is None else spec
    names = [m.strip() for m in spec.split(",") if m.strip()]
    if names and os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())
    for name in names:
        importlib.import_module(name)
    return names


def create_app(home: str | Path | None = None, store: Store | None = None) -> FastAPI:
    load_adapter_modules()
    app = FastAPI(title="AgenTrace", version=__version__)
    app.state.store = store or Store.open(home)
    app.state.queries = TraceQueries(app.state.store)

    origins = os.environ.get("AGENTRACE_CORS_ORIGINS", DEFAULT_CORS).split(",")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in origins if o.strip()],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @app.exception_handler(NotFoundError)
    async def _not_found(_: Request, exc: NotFoundError):
        return _error(404, exc.code, str(exc))

    @app.exception_handler(InvalidRequestError)
    async def _invalid(_: Request, exc: InvalidRequestError):
        return _error(400, exc.code, str(exc))

    @app.exception_handler(ConflictError)
    async def _conflict(_: Request, exc: ConflictError):
        return _error(409, exc.code, str(exc))

    @app.exception_handler(UnsafePathError)
    async def _unsafe(_: Request, exc: UnsafePathError):
        return _error(400, "unsafe_path", str(exc))

    @app.exception_handler(AgenTraceError)
    async def _generic(_: Request, exc: AgenTraceError):
        return _error(500, exc.code, str(exc))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return _error(422, "validation_error", str(exc.errors()))

    app.include_router(router)
    return app
