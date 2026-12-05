"""``agentrace serve``: the dashboard API, and optionally the ingest API, in one process.

* The **dashboard API** (``server.app``) can read runs, steer, stop, fork and launch
  agents. Without accounts it has no authentication, binds to 127.0.0.1 by default
  and should stay there. With accounts (``AGENTRACE_SUPABASE_URL``) every request
  needs a signed-in user and sees only that user's data.
* The **ingest API** (``server.ingest_app``) is what remote agents talk to, with
  API keys. It is off unless ``--ingest-host`` is given. ``--ingest-host
  tailscale`` binds to this machine's Tailscale address, so only devices on your
  tailnet can reach it.

Both share one ``Store``. Ctrl+C stops both.
"""

from __future__ import annotations

import asyncio
import ipaddress
import shutil
import signal
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import uvicorn

from agentrace.storage.home import Store

TAILSCALE_APP_CLI = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


class ServeError(Exception):
    pass


@dataclass(frozen=True)
class Listener:
    host: str
    port: int


class _Server(uvicorn.Server):
    """A uvicorn server that leaves signal handling to ``serve_all``, so that one
    Ctrl+C stops every server in the process (each would otherwise replace the
    other's handler)."""

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def _tailscale_cli() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    return TAILSCALE_APP_CLI if Path(TAILSCALE_APP_CLI).exists() else None


def tailscale_ipv4() -> str:
    cli = _tailscale_cli()
    if cli is None:
        raise ServeError("Tailscale is not installed (no `tailscale` command found); see https://tailscale.com/download")
    try:
        out = subprocess.run([cli, "ip", "-4"], capture_output=True, text=True, timeout=10, check=True).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ServeError(f"could not get this machine's Tailscale address (is Tailscale running and logged in?): {exc}")
    address = out.strip().splitlines()[0] if out.strip() else ""
    if not address:
        raise ServeError("Tailscale reported no IPv4 address; is this machine connected to your tailnet?")
    return address


def resolve_host(value: str) -> str:
    """``tailscale`` -> this machine's Tailscale IPv4 address; anything else is used as is."""
    return tailscale_ipv4() if value.strip().lower() == "tailscale" else value


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def warnings_for(dashboard: Listener, ingest: Listener | None, accounts: bool = False) -> list[str]:
    warnings = []
    if not is_loopback(dashboard.host) and not accounts:
        warnings.append(
            f"the dashboard API on {dashboard.host} has no authentication: anyone who can reach it can read "
            "every run and steer, stop or fork agents. Keep it on 127.0.0.1 unless you know why not."
        )
    if ingest is not None and ingest.host in ("0.0.0.0", "::"):
        warnings.append(
            "the ingest API is listening on every network interface. Prefer `--ingest-host tailscale` so only "
            "your tailnet can reach it."
        )
    if ingest is not None and (ingest.host, ingest.port) == (dashboard.host, dashboard.port):
        raise ServeError("the dashboard and ingest APIs need different addresses or ports")
    return warnings


async def _serve_all(servers: list[_Server]) -> None:
    loop = asyncio.get_running_loop()

    def stop(*_: object) -> None:
        for s in servers:
            if s.should_exit:
                s.force_exit = True  # second Ctrl+C: stop without waiting for connections
            s.should_exit = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop)
    await asyncio.gather(*(s.serve() for s in servers))


def serve(
    dashboard: Listener,
    ingest: Listener | None = None,
    home: str | Path | None = None,
    log_level: str = "info",
    database_url: str | None = None,
) -> None:
    """``database_url``: keep metadata in Postgres (Supabase) instead of SQLite; needs accounts."""
    from agentrace.server.app import create_app
    from agentrace.server.auth import AuthConfig
    from agentrace.server.ingest_app import create_ingest_app

    auth = AuthConfig.from_env()
    if database_url and auth is None:
        raise ServeError("AGENTRACE_DATABASE_URL is set but accounts are off: set AGENTRACE_SUPABASE_URL too")
    for warning in warnings_for(dashboard, ingest, accounts=auth is not None):
        print(f"WARNING: {warning}")
    try:
        store = Store.open(home, database_url=database_url)
    except Exception as exc:  # unreachable database, wrong password, schema not migrated
        raise ServeError(f"cannot open the database: {exc}") from None
    ingest_url = f"http://{ingest.host}:{ingest.port}" if ingest is not None else None
    servers = [_Server(uvicorn.Config(create_app(store=store, ingest_url=ingest_url, auth=auth), host=dashboard.host,
                                      port=dashboard.port, log_level=log_level))]
    print(f"Dashboard API: http://{dashboard.host}:{dashboard.port}")
    if ingest is not None:
        servers.append(_Server(uvicorn.Config(create_ingest_app(store=store), host=ingest.host, port=ingest.port,
                                              log_level=log_level)))
        print(f"Ingest API:    http://{ingest.host}:{ingest.port}  (remote agents: AGENTRACE_API_URL)")
    print(f"Accounts:      {'on (' + auth.supabase_url + ')' if auth else 'off (single user)'}")
    print(f"Database:      {store.db.description}")
    print(f"Files:         {store.home}")
    asyncio.run(_serve_all(servers))
