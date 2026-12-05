"""What the signed-in user may see: their own agents and runs, and everything recorded in them.

Every dashboard route that takes an id checks it here before doing anything. An id that
belongs to someone else gets the same 404 as one that does not exist, so ids cannot be
probed. Forks have their parent's owner, so a run's lineage and forks (which slices
traverse) are all the same user's.

Without accounts (``owner`` is None) every check passes, as before.
"""

from __future__ import annotations

from fastapi import Request

from agentrace.core.errors import NotFoundError
from agentrace.core.graph import node_kind
from agentrace.models import Agent
from agentrace.server.auth import current_user
from agentrace.storage.home import Store


class Access:
    def __init__(self, store: Store, owner: str | None):
        self.store = store
        self.owner = owner

    @classmethod
    def of(cls, request: Request) -> "Access":
        user = current_user(request)
        return cls(request.app.state.store, user.id if user else None)

    def _require_run_owner(self, run_id: str | None, what: str, ident: str) -> None:
        if run_id is None or self.store.db.run_owner(run_id) != self.owner:
            raise NotFoundError(f"{what} not found: {ident}")

    def run(self, run_id: str) -> None:
        if self.owner is not None:
            self._require_run_owner(run_id, "run", run_id)

    def event(self, event_id: str) -> None:
        if self.owner is not None:
            event = self.store.db.get_event(event_id)
            self._require_run_owner(event.run_id if event else None, "event", event_id)

    def artifact(self, artifact_version_id: str) -> None:
        if self.owner is not None:
            version = self.store.db.get_artifact_version(artifact_version_id)
            self._require_run_owner(version.run_id if version else None, "artifact version", artifact_version_id)

    def checkpoint(self, checkpoint_id: str) -> None:
        if self.owner is not None:
            checkpoint = self.store.db.get_checkpoint(checkpoint_id)
            self._require_run_owner(checkpoint.run_id if checkpoint else None, "checkpoint", checkpoint_id)

    def node(self, node_id: str) -> None:
        if node_kind(node_id) == "event":
            self.event(node_id)
        else:
            self.artifact(node_id)

    def agent(self, agent_id: str) -> Agent:
        agent = self.store.db.get_agent(agent_id)
        if agent is None or (self.owner is not None and agent.owner_id != self.owner):
            raise NotFoundError(f"agent not found: {agent_id}")
        return agent

    def fork_job(self, job_id: str) -> None:
        if self.owner is not None:
            job = self.store.db.get_fork_job(job_id)
            self._require_run_owner(job.parent_run_id if job else None, "fork job", job_id)
