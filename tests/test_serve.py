import signal
import socket
import subprocess
import sys
import time

import httpx
import pytest

from agentrace.server import serve as serve_mod
from agentrace.server.serve import Listener, ServeError, is_loopback, resolve_host, warnings_for


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_loopback_detection():
    assert all(map(is_loopback, ["127.0.0.1", "localhost", "::1", "127.0.0.2"]))
    assert not any(map(is_loopback, ["0.0.0.0", "100.101.102.103", "192.168.1.4", "example.com"]))


def test_warnings():
    local = Listener("127.0.0.1", 8000)
    assert warnings_for(local, None) == []
    assert warnings_for(local, Listener("100.64.0.1", 8001)) == []
    assert "no authentication" in warnings_for(Listener("0.0.0.0", 8000), None)[0]
    assert "every network interface" in warnings_for(local, Listener("0.0.0.0", 8001))[0]
    with pytest.raises(ServeError):
        warnings_for(local, Listener("127.0.0.1", 8000))


def test_resolve_host_tailscale(monkeypatch):
    assert resolve_host("127.0.0.1") == "127.0.0.1"
    monkeypatch.setattr(serve_mod, "_tailscale_cli", lambda: None)
    with pytest.raises(ServeError, match="not installed"):
        resolve_host("tailscale")

    monkeypatch.setattr(serve_mod, "_tailscale_cli", lambda: "/fake/tailscale")
    monkeypatch.setattr(serve_mod.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="100.101.102.103\n"))
    assert resolve_host("Tailscale") == "100.101.102.103"
    monkeypatch.setattr(serve_mod.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=""))
    with pytest.raises(ServeError, match="no IPv4"):
        resolve_host("tailscale")


def _wait_up(url: str, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            httpx.get(url, timeout=1)
            return
        except httpx.TransportError:
            time.sleep(0.1)
    raise AssertionError(f"{url} did not come up")


def test_serve_runs_both_apps_and_stops_on_one_ctrl_c(tmp_path):
    dash, ingest = free_port(), free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "agentrace.cli", "--home", str(tmp_path / "home"), "serve",
         "--port", str(dash), "--ingest-host", "127.0.0.1", "--ingest-port", str(ingest)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        _wait_up(f"http://127.0.0.1:{dash}/health")
        _wait_up(f"http://127.0.0.1:{ingest}/v1/health")
        assert httpx.get(f"http://127.0.0.1:{dash}/runs").status_code == 200
        assert httpx.get(f"http://127.0.0.1:{ingest}/runs").status_code == 404  # dashboard routes not exposed
        assert httpx.get(f"http://127.0.0.1:{ingest}/v1/whoami").status_code == 401
        assert httpx.get(f"http://127.0.0.1:{dash}/v1/health").status_code == 404
        proc.send_signal(signal.SIGINT)
        out, _ = proc.communicate(timeout=15)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, out
    assert f"Ingest API:    http://127.0.0.1:{ingest}" in out
