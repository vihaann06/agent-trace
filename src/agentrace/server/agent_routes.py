"""Dashboard API for the agents UI: the signed-in user, agents, their keys and setup info, fork jobs.

Single-user for now: whoever can reach the dashboard API (loopback only) is the owner.
Accounts are planned (see docs/remote-agents.md).
"""

from __future__ import annotations

import functools
import getpass
import os
import subprocess
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel

import agentrace
from agentrace.core import agents, fork_jobs
from agentrace.core.agents import AgentSummary, CreatedAgent, DeletedAgent
from agentrace.models import ForkJob

router = APIRouter()


def _store(request: Request):
    return request.app.state.store


# ----------------------------------------------------------------------- user


class Me(BaseModel):
    name: str
    mode: str = "single-user"


@router.get("/me")
def me() -> Me:
    name = os.environ.get("AGENTRACE_USER_NAME") or getpass.getuser() or "you"
    return Me(name=name)


# --------------------------------------------------------------------- agents


class CreateAgentRequest(BaseModel):
    name: str
    description: str = ""


class InstallOption(BaseModel):
    label: str
    command: str


class SetupInfo(BaseModel):
    """What an agent's owner needs to connect it (shown until its first run, and on request)."""

    project_id: str
    ingest_url: str | None  # None: this server was started without the ingest API
    install: list[InstallOption]
    worker_command: str


def _git(root: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=5, check=True)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


@functools.cache
def install_options() -> tuple[InstallOption, ...]:
    """How to install this SDK: from this checkout, and from its git remote (best effort)."""
    root = Path(agentrace.__file__).resolve().parents[2]
    options = []
    remote = _git(root, "remote", "get-url", "origin") if (root / ".git").exists() else None
    if remote:
        if remote.startswith("git@") and ":" in remote:  # git@github.com:user/repo.git -> https://...
            host, path = remote[4:].split(":", 1)
            remote = f"https://{host}/{path}"
        branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        ref = f"@{branch}" if branch and branch != "HEAD" else ""
        options.append(InstallOption(label="From GitHub", command=f'pip install "git+{remote.removesuffix(".git")}{ref}"'))
    if (root / "pyproject.toml").exists():
        options.append(InstallOption(label="From this machine's checkout", command=f'pip install "{root}"'))
    return tuple(options)


def _setup(request: Request, project_id: str) -> SetupInfo:
    return SetupInfo(project_id=project_id, ingest_url=request.app.state.ingest_url, install=list(install_options()),
                     worker_command="agentrace worker --adapter-module your_agent_module")


class AgentDetail(BaseModel):
    summary: AgentSummary
    setup: SetupInfo


@router.get("/agents")
def list_agents(request: Request) -> list[AgentSummary]:
    return agents.list_agents(_store(request))


@router.post("/agents")
def create_agent(request: Request, body: CreateAgentRequest) -> CreatedAgent:
    """Create an agent and its first API key. The key is in the response once and never again."""
    return agents.create_agent(_store(request), body.name, body.description)


@router.get("/agents/{agent_id}")
def get_agent(request: Request, agent_id: str) -> AgentDetail:
    store = _store(request)
    agent = agents.get_agent(store, agent_id)
    return AgentDetail(summary=agents.summarize(store, agent), setup=_setup(request, agent.project_id))


@router.delete("/agents/{agent_id}")
def delete_agent(request: Request, agent_id: str) -> DeletedAgent:
    """Delete the agent, its runs (and their forks), fork jobs and API keys. Not undoable."""
    return agents.delete_agent(_store(request), agent_id)


@router.post("/agents/{agent_id}/keys")
def regenerate_key(request: Request, agent_id: str) -> CreatedAgent:
    """Revoke the agent's key and issue a new one (shown once). Agents using the old key stop."""
    return agents.regenerate_key(_store(request), agent_id)


# ------------------------------------------------------------------ fork jobs


class ForkJobView(BaseModel):
    job: ForkJob
    worker_online: bool
    run_started: bool  # the worker has started the new branch (job.run_id exists)


def _job_view(store, job: ForkJob) -> ForkJobView:
    return ForkJobView(job=job, worker_online=agents.worker_status(store, job.project_id).online,
                       run_started=store.db.get_run(job.run_id) is not None)


@router.get("/fork-jobs/{job_id}")
def get_fork_job(request: Request, job_id: str) -> ForkJobView:
    store = _store(request)
    return _job_view(store, fork_jobs.get_job(store, job_id))


@router.post("/fork-jobs/{job_id}/cancel")
def cancel_fork_job(request: Request, job_id: str) -> ForkJobView:
    store = _store(request)
    return _job_view(store, fork_jobs.cancel(store, job_id))
