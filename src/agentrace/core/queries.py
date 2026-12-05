"""Query layer shared by the REST API, the dashboard and the LLM debugging tools.

Every interface calls these functions; none of them implements its own
debugging logic. Results are typed Pydantic models carrying identifiers and
edge types so callers can inspect the evidence behind each relationship.
"""

from __future__ import annotations

import difflib
import json
from collections import Counter
from datetime import datetime
from typing import Any, Iterable, Literal

from pydantic import BaseModel, Field

from agentrace.core.errors import NotFoundError
from agentrace.core.graph import build_graph, dependency_slice, node_kind, parse_edge_types
from agentrace.models import (
    ArtifactVersion,
    Checkpoint,
    Edge,
    EdgeType,
    Event,
    EventStatus,
    EventType,
    Run,
)
from agentrace.storage.home import Store

TEXT_PREVIEW_BYTES = 256_000
MAX_DIFF_LINES = 400

# ---------------------------------------------------------------------------
# Result models
# ---------------------------------------------------------------------------


class NodeRef(BaseModel):
    node_id: str
    node_type: Literal["event", "artifact"]
    run_id: str
    label: str
    depth: int | None = None
    # event fields
    event_type: EventType | None = None
    status: EventStatus | None = None
    sequence_number: int | None = None
    # artifact fields
    path: str | None = None
    change_type: str | None = None
    content_hash: str | None = None
    produced_by_event_id: str | None = None


class DependencySlice(BaseModel):
    root_id: str
    direction: Literal["upstream", "downstream"]
    edge_types: list[EdgeType]
    depth_limit: int | None
    nodes: list[NodeRef]
    edges: list[Edge]
    truncated: bool


class GraphNode(BaseModel):
    node_id: str
    node_type: Literal["event", "artifact"]
    label: str
    event: Event | None = None
    artifact: ArtifactVersion | None = None


class RunGraph(BaseModel):
    run_id: str
    nodes: list[GraphNode]
    edges: list[Edge]


class RemoteSource(BaseModel):
    """How a run sent by a remote agent arrived (``None`` on runs recorded locally)."""

    key_id: str
    key_name: str
    first_received_at: datetime
    last_received_at: datetime


class RunListItem(BaseModel):
    run: Run
    event_count: int
    validation: Literal["passed", "failed"] | None  # failed if any validation failed
    pending_controls: int
    remote: RemoteSource | None = None


class EventSummary(BaseModel):
    event_id: str
    sequence_number: int
    event_type: EventType
    name: str
    status: EventStatus
    agent_id: str
    error: str | None = None

    @classmethod
    def of(cls, ev: Event) -> "EventSummary":
        err = ev.error.strip().splitlines()[-1][:300] if ev.error else None
        return cls(
            event_id=ev.event_id,
            sequence_number=ev.sequence_number,
            event_type=ev.event_type,
            name=ev.name,
            status=ev.status,
            agent_id=ev.agent_id,
            error=err,
        )


class EventDetail(BaseModel):
    event: Event
    reads: list[ArtifactVersion]
    writes: list[ArtifactVersion]
    incoming: list[Edge]  # non-sequential edges into the event
    outgoing: list[Edge]  # non-sequential edges out of the event
    checkpoint_ids: list[str]  # checkpoints whose boundary is this event


class FileChange(BaseModel):
    path: str
    change_type: str
    before_version_id: str | None
    after_version_id: str
    before_hash: str | None
    after_hash: str | None
    is_text: bool
    diff: str | None = None
    diff_truncated: bool = False


class EventDiff(BaseModel):
    event_id: str
    changes: list[FileChange]


class FileHistoryEntry(BaseModel):
    version: ArtifactVersion
    producer_name: str | None = None
    producer_sequence_number: int | None = None


class FileHistory(BaseModel):
    path: str
    run_id: str | None
    versions: list[FileHistoryEntry]


class ArtifactContent(BaseModel):
    version: ArtifactVersion
    is_text: bool
    text: str | None = None
    truncated: bool = False


class CheckpointSummary(BaseModel):
    checkpoint_id: str
    run_id: str
    position: str
    boundary_event_id: str
    boundary_event_name: str | None
    sequence_number: int
    file_count: int
    agent_state_keys: list[str]
    resumable: bool
    not_resumable_reason: str | None = None  # why resumable is False, for display
    # local: this server runs the fork; worker: a remote run, forked by `agentrace worker` on the
    # agent's machine (worker_online says whether one is polling right now)
    fork_mode: Literal["local", "worker"] = "local"
    worker_online: bool | None = None


class ValidationSummary(BaseModel):
    event_id: str
    name: str
    status: EventStatus
    outputs: Any = None


class RunSummary(BaseModel):
    run: Run
    event_count: int
    events_by_type: dict[str, int]
    failed_events: list[EventSummary]
    validations: list[ValidationSummary]
    artifact_version_count: int
    final_artifacts: list[ArtifactVersion] = Field(
        description="Latest version of each path at the end of the run (excluding deletions)"
    )
    checkpoint_count: int
    child_run_ids: list[str]
    remote: RemoteSource | None = None


# ---------------------------------------------------------------------------
# Query service
# ---------------------------------------------------------------------------


def _decode_text(data: bytes) -> str | None:
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


class TraceQueries:
    def __init__(self, store: Store):
        self.store = store
        self.db = store.db

    # ----------------------------------------------------------------- lookups

    def get_run(self, run_id: str) -> Run:
        run = self.db.get_run(run_id)
        if run is None:
            raise NotFoundError(f"run not found: {run_id}")
        return run

    def list_runs(self, project_id: str | None = None, owner_id: str | None = None) -> list[Run]:
        """Runs (all, or one project's), of one account if ``owner_id`` is given."""
        return self.db.list_runs(project_id, owner_id=owner_id)

    def _remote_sources(self, owner_id: str | None = None) -> dict[str, RemoteSource]:
        names = {k.key_id: k.name for k in self.db.list_api_keys(include_revoked=True, owner_id=owner_id)}
        return {
            run_id: RemoteSource(key_id=s.key_id, key_name=names.get(s.key_id, s.key_id),
                                 first_received_at=s.first_received_at, last_received_at=s.last_received_at)
            for run_id, s in self.db.list_run_sources(owner_id).items()
        }

    def get_remote_source(self, run_id: str) -> RemoteSource | None:
        source = self.db.get_run_source(run_id)
        if source is None:
            return None
        key = self.db.get_api_key(source.key_id)
        return RemoteSource(key_id=source.key_id, key_name=key.name if key else source.key_id,
                            first_received_at=source.first_received_at, last_received_at=source.last_received_at)

    def list_run_items(self, project_id: str | None = None, owner_id: str | None = None) -> list[RunListItem]:
        """Runs (all, or one project's; of one account if ``owner_id`` is given) with their event count,
        validation outcome, queued controls and remote source."""
        stats = self.db.run_stats(owner_id)
        sources = self._remote_sources(owner_id)
        items = []
        for run in self.db.list_runs(project_id, owner_id=owner_id):
            s = stats.get(run.run_id, {"events": 0, "validations": 0, "failed_validations": 0})
            validation = None
            if s["validations"]:
                validation = "failed" if s["failed_validations"] else "passed"
            pending = len(self.db.list_controls(run.run_id, pending_only=True)) if run.status.value == "running" else 0
            items.append(RunListItem(run=run, event_count=s["events"], validation=validation, pending_controls=pending,
                                     remote=sources.get(run.run_id)))
        return items

    def get_event_record(self, event_id: str) -> Event:
        ev = self.db.get_event(event_id)
        if ev is None:
            raise NotFoundError(f"event not found: {event_id}")
        return ev

    def get_artifact(self, artifact_version_id: str) -> ArtifactVersion:
        av = self.db.get_artifact_version(artifact_version_id)
        if av is None:
            raise NotFoundError(f"artifact version not found: {artifact_version_id}")
        return av

    def get_checkpoint(self, checkpoint_id: str) -> Checkpoint:
        ckpt = self.db.get_checkpoint(checkpoint_id)
        if ckpt is None:
            raise NotFoundError(f"checkpoint not found: {checkpoint_id}")
        return ckpt

    def _node_run_id(self, node_id: str) -> str:
        if node_kind(node_id) == "event":
            return self.get_event_record(node_id).run_id
        return self.get_artifact(node_id).run_id

    def _related_run_ids(self, run_id: str) -> list[str]:
        """The run, its ancestors (forks restore from them) and its descendants (forks of it)."""
        ids = [r.run_id for r in self.db.run_lineage(run_id)]
        stack = [run_id]
        while stack:
            for child in self.db.child_run_ids(stack.pop()):
                if child not in ids:
                    ids.append(child)
                    stack.append(child)
        return ids

    # ------------------------------------------------------------------ events

    def list_events(
        self,
        run_id: str,
        event_type: EventType | str | None = None,
        status: EventStatus | str | None = None,
        offset: int = 0,
        limit: int | None = None,
    ) -> list[Event]:
        self.get_run(run_id)
        events = self.db.list_events(run_id)
        if event_type:
            events = [e for e in events if e.event_type == EventType(event_type)]
        if status:
            events = [e for e in events if e.status == EventStatus(status)]
        events = events[offset:]
        return events[:limit] if limit is not None else events

    def search_events(
        self,
        run_id: str,
        query: str | None = None,
        event_type: EventType | str | None = None,
        status: EventStatus | str | None = None,
        limit: int = 50,
    ) -> list[EventSummary]:
        """Case-insensitive substring search over name, inputs, outputs and error."""
        needle = (query or "").lower()
        hits = []
        for ev in self.list_events(run_id, event_type=event_type, status=status):
            haystack = " ".join(
                [ev.name, json.dumps(ev.inputs), json.dumps(ev.outputs), ev.error or ""]
            ).lower()
            if needle in haystack:
                hits.append(EventSummary.of(ev))
                if len(hits) >= limit:
                    break
        return hits

    def get_event(self, event_id: str) -> EventDetail:
        ev = self.get_event_record(event_id)
        edges = [e for e in self.db.list_edges([ev.run_id]) if e.edge_type != EdgeType.SEQUENTIAL]
        incoming = [e for e in edges if e.target_node_id == event_id]
        outgoing = [e for e in edges if e.source_node_id == event_id]
        reads = [
            self.get_artifact(e.source_node_id)
            for e in incoming
            if e.edge_type == EdgeType.READ_FROM
        ]
        writes = self.db.list_artifact_versions(produced_by_event_id=event_id)
        checkpoint_ids = [c.checkpoint_id for c in self.db.checkpoints_for_event(event_id)]
        return EventDetail(
            event=ev,
            reads=reads,
            writes=writes,
            incoming=incoming,
            outgoing=outgoing,
            checkpoint_ids=checkpoint_ids,
        )

    # ---------------------------------------------------------------- artifacts

    def get_artifact_bytes(self, artifact_version_id: str) -> tuple[ArtifactVersion, bytes]:
        av = self.get_artifact(artifact_version_id)
        if av.content_hash is None:
            return av, b""
        return av, self._blob(av.content_hash)

    def _blob(self, content_hash: str) -> bytes:
        try:
            return self.store.blobs.get(content_hash)
        except KeyError:  # a remote agent sent the record but not (yet) the file's contents
            raise NotFoundError(f"file contents {content_hash[:12]}… have not been uploaded yet") from None

    def get_artifact_content(
        self, artifact_version_id: str, max_bytes: int = TEXT_PREVIEW_BYTES
    ) -> ArtifactContent:
        av, data = self.get_artifact_bytes(artifact_version_id)
        text = _decode_text(data)
        if text is None:
            return ArtifactContent(version=av, is_text=False)
        truncated = len(text) > max_bytes
        return ArtifactContent(
            version=av, is_text=True, text=text[:max_bytes], truncated=truncated
        )

    def get_file_history(self, path: str, run_id: str | None = None) -> FileHistory:
        """Versions of ``path``. With ``run_id``: that run's lineage, ancestors first."""
        if run_id is not None:
            self.get_run(run_id)
            versions: list[ArtifactVersion] = []
            for ancestor in reversed(self.db.run_lineage(run_id)):
                versions += self.db.list_artifact_versions(run_id=ancestor.run_id, path=path)
        else:
            versions = self.db.list_artifact_versions(path=path)
        entries = []
        for v in versions:
            producer = self.db.get_event(v.produced_by_event_id) if v.produced_by_event_id else None
            entries.append(
                FileHistoryEntry(
                    version=v,
                    producer_name=producer.name if producer else None,
                    producer_sequence_number=producer.sequence_number if producer else None,
                )
            )
        return FileHistory(path=path, run_id=run_id, versions=entries)

    def _previous_version(self, version: ArtifactVersion) -> ArtifactVersion | None:
        history = self.db.list_artifact_versions(run_id=version.run_id, path=version.path)
        prev = None
        for v in history:
            if v.artifact_version_id == version.artifact_version_id:
                return prev
            prev = v
        return prev

    def get_diff(self, event_id: str) -> EventDiff:
        """File changes produced by an event, with unified text diffs where possible."""
        self.get_event_record(event_id)
        changes = []
        for after in self.db.list_artifact_versions(produced_by_event_id=event_id):
            before = self._previous_version(after)
            before_bytes = (
                self._blob(before.content_hash)
                if before is not None and before.content_hash
                else b""
            )
            after_bytes = self._blob(after.content_hash) if after.content_hash else b""
            before_text, after_text = _decode_text(before_bytes), _decode_text(after_bytes)
            is_text = (
                before_text is not None
                and after_text is not None
                and max(len(before_bytes), len(after_bytes)) <= TEXT_PREVIEW_BYTES
            )
            diff_text, truncated = None, False
            if is_text:
                lines = list(
                    difflib.unified_diff(
                        before_text.splitlines(keepends=True),
                        after_text.splitlines(keepends=True),
                        fromfile=f"a/{after.path}",
                        tofile=f"b/{after.path}",
                    )
                )
                truncated = len(lines) > MAX_DIFF_LINES
                diff_text = "".join(lines[:MAX_DIFF_LINES])
            changes.append(
                FileChange(
                    path=after.path,
                    change_type=after.change_type.value,
                    before_version_id=before.artifact_version_id if before else None,
                    after_version_id=after.artifact_version_id,
                    before_hash=before.content_hash if before else None,
                    after_hash=after.content_hash,
                    is_text=is_text,
                    diff=diff_text,
                    diff_truncated=truncated,
                )
            )
        return EventDiff(event_id=event_id, changes=changes)

    # -------------------------------------------------------------------- graph

    def _node_ref(self, g, node_id: str, depth: int | None = None) -> NodeRef:
        data = g.nodes[node_id]
        rec = data["record"]
        if data["kind"] == "event":
            return NodeRef(
                node_id=node_id, node_type="event", run_id=rec.run_id,
                label=f"#{rec.sequence_number} {rec.name}", depth=depth,
                event_type=rec.event_type, status=rec.status,
                sequence_number=rec.sequence_number,
            )
        return NodeRef(
            node_id=node_id, node_type="artifact", run_id=rec.run_id, label=rec.path,
            depth=depth, path=rec.path, change_type=rec.change_type.value,
            content_hash=rec.content_hash, produced_by_event_id=rec.produced_by_event_id,
        )

    def _slice(
        self,
        node_id: str,
        direction: Literal["upstream", "downstream"],
        depth: int | None,
        edge_types: str | Iterable[str | EdgeType] | None,
        max_nodes: int,
    ) -> DependencySlice:
        types = parse_edge_types(edge_types)
        run_id = self._node_run_id(node_id)
        g = build_graph(self.db, self._related_run_ids(run_id))
        result = dependency_slice(g, node_id, direction, types, depth=depth, max_nodes=max_nodes)
        nodes = sorted(
            (self._node_ref(g, n, d) for n, d in result.depths.items()),
            key=lambda r: (r.depth or 0, r.node_id),
        )
        return DependencySlice(
            root_id=node_id,
            direction=direction,
            edge_types=sorted(types, key=lambda t: t.value),
            depth_limit=depth,
            nodes=nodes,
            edges=result.edges,
            truncated=result.truncated,
        )

    def get_dependencies(
        self,
        node_id: str,
        depth: int | None = None,
        edge_types: str | Iterable[str | EdgeType] | None = None,
        max_nodes: int = 200,
    ) -> DependencySlice:
        """Backward slice: everything ``node_id`` (transitively) depends on."""
        return self._slice(node_id, "upstream", depth, edge_types, max_nodes)

    def get_dependents(
        self,
        node_id: str,
        depth: int | None = None,
        edge_types: str | Iterable[str | EdgeType] | None = None,
        max_nodes: int = 200,
    ) -> DependencySlice:
        """Forward slice: everything that (transitively) depends on ``node_id``."""
        return self._slice(node_id, "downstream", depth, edge_types, max_nodes)

    def get_run_graph(self, run_id: str) -> RunGraph:
        self.get_run(run_id)
        g = build_graph(self.db, [run_id])
        nodes = []
        for node_id, data in g.nodes(data=True):
            rec = data["record"]
            if data["kind"] == "event":
                nodes.append(GraphNode(node_id=node_id, node_type="event", label=rec.name, event=rec))
            else:
                nodes.append(
                    GraphNode(node_id=node_id, node_type="artifact", label=rec.path, artifact=rec)
                )
        edges = [rec for _, _, rec in g.edges(data="record")]
        return RunGraph(run_id=run_id, nodes=nodes, edges=edges)

    # -------------------------------------------------------------- checkpoints

    def list_checkpoints(self, run_id: str) -> list[CheckpointSummary]:
        from agentrace.core.agents import worker_status
        from agentrace.core.fork_jobs import remote_project

        run = self.get_run(run_id)
        project = remote_project(self.store, run_id)
        mode = "worker" if project is not None else "local"
        if run.adapter_name is None:
            reason = ("The agent did not pass adapter=/adapter_name= to trace.run(), so it cannot be resumed."
                      if mode == "worker" else "Run has no registered agent adapter, so it is not resumable.")
        else:
            reason = None
        online = worker_status(self.store, project).online if project is not None else None
        out = []
        for c in self.db.list_checkpoints(run_id):
            ev = self.db.get_event(c.boundary_event_id)
            out.append(
                CheckpointSummary(
                    checkpoint_id=c.checkpoint_id,
                    run_id=c.run_id,
                    position=c.position.value,
                    boundary_event_id=c.boundary_event_id,
                    boundary_event_name=ev.name if ev else None,
                    sequence_number=c.sequence_number,
                    file_count=len(c.workspace_manifest.entries),
                    agent_state_keys=sorted(c.agent_state),
                    resumable=reason is None,
                    not_resumable_reason=reason,
                    fork_mode=mode,
                    worker_online=online,
                )
            )
        return out

    # ------------------------------------------------------------------ summary

    def get_run_summary(self, run_id: str) -> RunSummary:
        run = self.get_run(run_id)
        events = self.db.list_events(run_id)
        versions = self.db.list_artifact_versions(run_id=run_id)
        latest: dict[str, ArtifactVersion] = {}
        for v in versions:
            latest[v.path] = v
        return RunSummary(
            run=run,
            event_count=len(events),
            events_by_type=dict(Counter(e.event_type.value for e in events)),
            failed_events=[EventSummary.of(e) for e in events if e.status == EventStatus.FAILED],
            validations=[
                ValidationSummary(event_id=e.event_id, name=e.name, status=e.status, outputs=e.outputs)
                for e in events
                if e.event_type == EventType.VALIDATION
            ],
            artifact_version_count=len(versions),
            final_artifacts=[v for v in latest.values() if v.content_hash is not None],
            checkpoint_count=len(self.db.list_checkpoints(run_id)),
            child_run_ids=self.db.child_run_ids(run_id),
            remote=self.get_remote_source(run_id),
        )
