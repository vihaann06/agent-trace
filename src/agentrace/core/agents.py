"""Agents: what a user creates in the dashboard to connect one of their AI agents.

An agent is a name plus one project id. Its API key (``core.keys``) lets the agent's
own process send runs for that project, and every run of the project shows up in the
agent's workspace. Creating an agent creates its first key; the full key is returned
once. Regenerating a key revokes the old one.

Status, as shown in the dashboard:

* **waiting**: no run yet (the setup instructions are shown);
* **connected**: at least one run has arrived;
* **live**: a run is in progress right now.

A **worker** (``agentrace worker``, on the agent's machine) runs forks of remote runs.
It counts as online if it has polled for jobs in the last ``WORKER_ONLINE_S`` seconds.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta

from pydantic import BaseModel

from agentrace.core.errors import InvalidRequestError, NotFoundError
from agentrace.core.keys import CreatedKey, create_key, revoke_key
from agentrace.models import Agent, ApiKey, RunStatus, new_id, utcnow
from agentrace.storage.home import Store

MAX_NAME_CHARS = 80
MAX_DESCRIPTION_CHARS = 500
WORKER_ONLINE_S = 45  # workers long-poll every ~25 s


class WorkerStatus(BaseModel):
    online: bool
    worker: str | None = None
    last_seen_at: datetime | None = None


class AgentSummary(BaseModel):
    agent: Agent
    status: str  # waiting | connected | live
    run_count: int
    live_runs: int
    last_run_at: datetime | None
    active_key: ApiKey | None  # without the secret (only its hash is stored)
    worker: WorkerStatus


class CreatedAgent(BaseModel):
    summary: AgentSummary
    api_key: str  # the full key, shown once


def slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()  # é -> e
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:60].strip("-")
    return slug or "agent"


def _unique_project(store: Store, base: str) -> str:
    candidate, n = base, 1
    while store.db.project_exists(candidate):
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def _active_key(store: Store, project_id: str) -> ApiKey | None:
    keys = store.db.list_api_keys(project_id=project_id)
    return keys[-1] if keys else None


def worker_status(store: Store, project_id: str) -> WorkerStatus:
    beat = store.db.worker_heartbeat(project_id)
    if beat is None:
        return WorkerStatus(online=False)
    worker, seen = beat
    return WorkerStatus(online=utcnow() - seen <= timedelta(seconds=WORKER_ONLINE_S), worker=worker, last_seen_at=seen)


def summarize(store: Store, agent: Agent) -> AgentSummary:
    runs = store.db.list_runs(agent.project_id, owner_id=agent.owner_id)
    live = sum(1 for r in runs if r.status is RunStatus.RUNNING)
    return AgentSummary(
        agent=agent,
        status="live" if live else "connected" if runs else "waiting",
        run_count=len(runs),
        live_runs=live,
        last_run_at=max((r.started_at for r in runs), default=None),
        active_key=_active_key(store, agent.project_id),
        worker=worker_status(store, agent.project_id),
    )


def create_agent(store: Store, name: str, description: str = "", owner_id: str | None = None) -> CreatedAgent:
    """``owner_id``: the account creating it (None without accounts)."""
    name, description = name.strip(), description.strip()
    if not name:
        raise InvalidRequestError("give the agent a name")
    if len(name) > MAX_NAME_CHARS or len(description) > MAX_DESCRIPTION_CHARS:
        raise InvalidRequestError(f"name is limited to {MAX_NAME_CHARS} characters, "
                                  f"description to {MAX_DESCRIPTION_CHARS}")
    agent = Agent(agent_id=new_id("agt"), name=name, project_id=_unique_project(store, slugify(name)),
                  description=description, created_at=utcnow(), owner_id=owner_id)
    with store.db.transaction():
        store.db.insert_agent(agent)
        key: CreatedKey = create_key(store, agent.project_id, name, owner_id=owner_id)
    return CreatedAgent(summary=summarize(store, agent), api_key=key.secret)


def get_agent(store: Store, agent_id: str) -> Agent:
    agent = store.db.get_agent(agent_id)
    if agent is None:
        raise NotFoundError(f"agent not found: {agent_id}")
    return agent


def list_agents(store: Store, owner_id: str | None = None) -> list[AgentSummary]:
    """The account's agents (every agent if ``owner_id`` is None: no accounts)."""
    return [summarize(store, a) for a in store.db.list_agents(owner_id)]


def regenerate_key(store: Store, agent_id: str) -> CreatedAgent:
    """Revoke the agent's keys and issue a new one (shown once)."""
    agent = get_agent(store, agent_id)
    with store.db.transaction():
        for key in store.db.list_api_keys(project_id=agent.project_id):
            revoke_key(store, key.key_id)
        created = create_key(store, agent.project_id, agent.name, owner_id=agent.owner_id)
    return CreatedAgent(summary=summarize(store, agent), api_key=created.secret)


class DeletedAgent(BaseModel):
    agent_id: str
    project_id: str
    run_ids: list[str]


def delete_agent(store: Store, agent_id: str) -> DeletedAgent:
    """Delete an agent and everything it sent: its runs (with their forks), fork jobs, API keys and
    worker status. Its keys are revoked first, so a process still using one is refused from then
    on (which also makes deleting runs that are still in progress safe). Nothing on the agent's own
    machine is touched. Not undoable; file snapshots are reclaimed by ``agentrace gc``."""
    from agentrace.core.retention import delete_run_files

    agent = get_agent(store, agent_id)
    project = agent.project_id
    for key in store.db.list_api_keys(project_id=project):
        revoke_key(store, key.key_id)
    doomed, todo = [], [r.run_id for r in store.db.list_runs(project, owner_id=agent.owner_id)]
    while todo:  # the project's runs, and forks of them (wherever they were recorded)
        run_id = todo.pop()
        if run_id not in doomed:
            doomed.append(run_id)
            todo += store.db.child_run_ids(run_id)
    store.db.delete_runs(doomed)
    store.db.delete_project_records(project)
    delete_run_files(store, doomed)
    return DeletedAgent(agent_id=agent_id, project_id=project, run_ids=doomed)
