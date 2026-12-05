"""FastAPI application factory.

Run with ``agentrace serve`` (binds 127.0.0.1:8000 by default). The server
opens the same SQLite database and blob store as the SDK; it holds no state of
its own beyond the Store handle.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import agentrace.demo  # noqa: F401  (registers the demo agent adapter for forks)
from agentrace import __version__
from agentrace.core.queries import TraceQueries
from agentrace.core.replay import load_adapter_modules  # noqa: F401  (re-exported)
from agentrace.server.errors import install_error_handlers
from agentrace.server.agent_routes import router as agent_router
from agentrace.server.routes import router
from agentrace.storage.home import Store

DEFAULT_CORS = "http://localhost:3000,http://127.0.0.1:3000"


def create_app(home: str | Path | None = None, store: Store | None = None, ingest_url: str | None = None) -> FastAPI:
    """``ingest_url``: where remote agents reach this server's ingest API (shown in setup instructions;
    also settable with AGENTRACE_PUBLIC_INGEST_URL). None if ingest is off."""
    load_adapter_modules()
    app = FastAPI(title="AgenTrace", version=__version__)
    app.state.store = store or Store.open(home)
    app.state.queries = TraceQueries(app.state.store)
    app.state.ingest_url = os.environ.get("AGENTRACE_PUBLIC_INGEST_URL") or ingest_url

    origins = os.environ.get("AGENTRACE_CORS_ORIGINS", DEFAULT_CORS).split(",")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in origins if o.strip()],
        allow_methods=["GET", "POST", "DELETE"],  # DELETE: runs and agents, from the dashboard
        allow_headers=["*"],
    )

    install_error_handlers(app)
    app.include_router(router)
    app.include_router(agent_router)
    return app
