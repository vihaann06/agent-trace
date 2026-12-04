"""The AgenTrace instrumentation SDK.

Typical integration::

    trace = AgenTrace(project="my-agent", workspace="./workspace")

    @trace.tool
    def read_file(path):
        trace.record_read(path)
        return (trace.workspace / path).read_text()

    @trace.model
    def call_model(messages): ...

    with trace.run(task="Generate a report", adapter=my_agent):
        my_agent.run()

Recording semantics
-------------------
* **Writes** are *observed*: the workspace is scanned before and after each
  tool / validation event; differences become new artifact versions linked by
  ``WROTE`` edges (evidence ``workspace_diff``). ``record_write`` additionally
  *declares* a write, which also captures byte-identical rewrites.
* **Reads** are *declared only*: ``record_read`` inside an event creates a
  ``READ_FROM`` edge from the exact artifact version that was read (matched by
  content hash at read time). Scans cannot reveal reads.
* **Context edges** follow an *agent-loop convention* and are labelled as such:
  a top-level tool call is ``INVOKED`` by the most recent model call of the same
  agent, and a tool's result is consumed (``TOOL_RESULT``) by the next model call
  of the same agent. Integrators can add precise edges with ``link``.
* Changes found between events are recorded as versions with no producing
  event (unattributed).
* A **checkpoint** (position ``before``) is captured immediately before every
  top-level tool call of the root agent: adapter state + workspace manifest.
* **Live control.** While a run is in progress, the dashboard/API can queue
  steering messages and stop requests (``run_controls`` table). The agent
  collects messages with ``trace.take_steering()`` at a safe point (before a
  model call) and must add them to its context; each becomes a ``user_message``
  event with a ``STEERED`` edge to the next model call. A stop request raises
  ``RunStopped`` at the next top-level traced step; ``trace.run`` absorbs it and
  marks the run ``stopped``.

* **Sinks.** Every record goes through one ``TraceSink`` (``agentrace.sdk.sinks``):
  ``LocalSink`` writes to the local store, ``HttpSink`` sends to a remote server.
  The tracer itself never touches storage.

Only synchronous, single-threaded execution with one active run per tracer is
supported in MVP 0.
"""

from __future__ import annotations

import functools
import inspect
import json
import logging
import traceback
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

from agentrace.core.artifacts import FileState, ManifestDiff, Workspace, diff_hashes, guess_media_type
from agentrace.models import (
    ArtifactVersion,
    ChangeType,
    Checkpoint,
    ControlKind,
    CheckpointPosition,
    Edge,
    EdgeType,
    Event,
    EventStatus,
    EventType,
    Evidence,
    ManifestEntry,
    Run,
    RunStatus,
    WorkspaceManifest,
    new_id,
    utcnow,
)
from agentrace.sdk.adapters import AgentAdapter
from agentrace.sdk.redact import Redactor, make_redactor
from agentrace.sdk.serialize import to_jsonable
from agentrace.sdk.sinks import BlobRef, LocalSink, TraceSink, default_sink
from agentrace.storage.home import Store

logger = logging.getLogger("agentrace")

F = TypeVar("F", bound=Callable[..., Any])
_UNSET: Any = object()


class RunStopped(BaseException):
    """Raised at the next traced step after a stop was requested for the run.

    A BaseException (like KeyboardInterrupt) so that agent code catching ``Exception``
    does not swallow it. ``AgenTrace.run`` absorbs it and records the run as stopped.
    """


@dataclass
class _AgentFrame:
    agent_id: str
    start_event_id: str
    event_base: int  # depth of the global event stack when this agent began
    last_model_event_id: str | None = None
    pending_results: list[tuple[str, EdgeType]] = field(default_factory=list)


@dataclass
class _EventFrame:
    event: Event
    track_workspace: bool
    start_state: dict[str, ArtifactVersion]
    pending_reads: list[tuple[str, BlobRef]] = field(default_factory=list)  # (path, bytes read)
    declared_writes: set[str] = field(default_factory=set)


class EventHandle:
    """Handle yielded by ``AgenTrace.event`` for direct instrumentation."""

    def __init__(self, frame: _EventFrame):
        self._frame = frame
        self.outputs: Any = _UNSET
        self.status: EventStatus = EventStatus.SUCCEEDED
        self.error: str | None = None

    @property
    def event_id(self) -> str:
        return self._frame.event.event_id

    def set_outputs(self, outputs: Any) -> None:
        self.outputs = outputs

    def fail(self, error: str, outputs: Any = _UNSET) -> None:
        """Mark the event failed without raising (e.g. a validation that did not pass)."""
        self.status = EventStatus.FAILED
        self.error = error
        if outputs is not _UNSET:
            self.outputs = outputs


def _format_exc(exc: BaseException) -> str:
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__, limit=6))
    return text[-4000:]


def _bind_inputs(sig: inspect.Signature, args: tuple, kwargs: dict) -> dict[str, Any]:
    try:
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        return {k: v for k, v in bound.arguments.items() if k not in ("self", "cls")}
    except TypeError:
        return {"args": list(args), "kwargs": kwargs}


class AgenTrace:
    def __init__(
        self,
        project: str,
        workspace: str | Path,
        *,
        home: str | Path | None = None,
        store: Store | None = None,
        sink: TraceSink | None = None,
        ignore: tuple[str, ...] | list[str] = (),
        checkpoints: bool = True,
        redact: bool | Redactor = True,
    ):
        """Records go to ``sink`` if given, else to the local ``store``, else to the
        default sink for ``home`` (see ``agentrace.sdk.sinks.default_sink``). Credentials in event data,
        the task and checkpoint state are redacted unless ``redact=False`` (``agentrace.sdk.redact``)."""
        if sink is not None and (store is not None or home is not None):
            raise ValueError("pass either sink, or store/home, not both")
        self.project = project
        self.ws = Workspace(workspace, ignore)
        self.sink: TraceSink = sink or (LocalSink(store) if store is not None else default_sink(home))
        self.checkpoints_enabled = checkpoints
        self._redactor = make_redactor(redact)
        self._reset()

    def _r(self, value: Any, fields: bool = True) -> Any:
        """``value`` with credentials redacted (see agentrace.sdk.redact)."""
        return self._redactor.value(value, fields=fields) if self._redactor is not None else value

    # ------------------------------------------------------------------ state

    def _reset(self) -> None:
        self._run: Run | None = None
        self._adapter: AgentAdapter | None = None
        self._agents: list[_AgentFrame] = []
        self._events: list[_EventFrame] = []
        self._state: dict[str, ArtifactVersion] = {}  # current version per existing path
        self._versions_by_path: dict[str, list[ArtifactVersion]] = defaultdict(list)
        self._seq = 0
        self._last_event_id: str | None = None
        self._subagent_count = 0

    @property
    def workspace(self) -> Path:
        return self.ws.root

    @property
    def store(self) -> Store:
        """The local store behind this tracer. Only exists when recording locally."""
        if isinstance(self.sink, LocalSink):
            return self.sink.store
        raise RuntimeError(f"trace.store is only available with a LocalSink, not {type(self.sink).__name__}")

    @property
    def db(self):
        return self.store.db

    @property
    def run_id(self) -> str | None:
        return self._run.run_id if self._run else None

    @property
    def current_event_id(self) -> str | None:
        return self._events[-1].event.event_id if self._events else None

    def _require_run(self) -> Run:
        if self._run is None:
            raise RuntimeError("no active AgenTrace run; use `with trace.run(...)`")
        return self._run

    # -------------------------------------------------------------------- run

    @contextmanager
    def run(
        self,
        task: str,
        *,
        adapter: AgentAdapter | None = None,
        adapter_name: str | None = None,
        run_id: str | None = None,
        parent_run_id: str | None = None,
        forked_from_checkpoint_id: str | None = None,
        instruction: str | None = None,
        restored_manifest: WorkspaceManifest | None = None,
    ) -> Iterator[Run]:
        if self._run is not None:
            raise RuntimeError("a run is already active on this tracer")
        run = Run(
            run_id=run_id or new_id("run"),
            project_id=self.project,
            task=self._r(task),
            started_at=utcnow(),
            parent_run_id=parent_run_id,
            forked_from_checkpoint_id=forked_from_checkpoint_id,
            instruction=self._r(instruction),
            workspace_path=str(self.workspace),
            adapter_name=adapter_name,
        )
        self.sink.write_run(run)
        self._run = run
        self._adapter = adapter
        try:
            self._record_baseline(restored_manifest, forked_from_checkpoint_id)
            start = self._start_event(
                EventType.AGENT_START,
                "main",
                {
                    "task": task,
                    "instruction": instruction,
                    "forked_from_checkpoint_id": forked_from_checkpoint_id,
                },
                track_workspace=False,
                agent_id="main",
            )
            self._agents.append(_AgentFrame("main", start.event.event_id, event_base=0))
            self._finish_event(start)
        except BaseException:
            self._reset()
            raise

        error: BaseException | None = None
        stopped = False
        try:
            yield run
        except RunStopped:
            stopped = True  # requested stop: end the run cleanly, do not propagate
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._close_run(error, stopped)

    def _close_run(self, error: BaseException | None, stopped: bool = False) -> None:
        run = self._run
        assert run is not None
        try:
            while self._events:  # unwind direct-instrumentation frames left open
                self._finish_event(
                    self._events[-1], status=EventStatus.FAILED, error="run ended before event"
                )
            producer = None
            self._reconcile(producer)  # record trailing unattributed changes
            end = self._start_event(
                EventType.AGENT_END, "main", None, track_workspace=False, agent_id="main"
            )
            self._finish_event(
                end,
                outputs={"run_status": "failed" if error else "stopped" if stopped else "completed"},
                status=EventStatus.FAILED if error else EventStatus.SUCCEEDED,
                error=self._r(_format_exc(error)) if error else None,
            )
            run.status = (
                RunStatus.FAILED if error else RunStatus.STOPPED if stopped else RunStatus.COMPLETED
            )
            run.error = f"{type(error).__name__}: {error}" if error else None
            run.completed_at = utcnow()
            self.sink.write_run(run)
            if not self.sink.flush():
                logger.warning("AgenTrace: run %s was not fully delivered before timeout", run.run_id)
        except Exception:
            if error is None:
                raise
            logger.exception("AgenTrace failed to finalize run %s", run.run_id)
        finally:
            self._reset()

    # -------------------------------------------------------------- artifacts

    def _new_version(
        self,
        path: str,
        change_type: ChangeType,
        producer_event_id: str | None,
        content_hash: str | None,
        size_bytes: int,
        restored_from_version_id: str | None = None,
    ) -> ArtifactVersion:
        run = self._require_run()
        version = ArtifactVersion(
            artifact_version_id=new_id("art"),
            run_id=run.run_id,
            path=path,
            content_hash=content_hash,
            size_bytes=size_bytes,
            media_type=guess_media_type(path),
            change_type=change_type,
            produced_by_event_id=producer_event_id,
            restored_from_version_id=restored_from_version_id,
            created_at=utcnow(),
        )
        self.sink.write_artifact_version(version)
        self._versions_by_path[path].append(version)
        if content_hash is None:
            self._state.pop(path, None)
        else:
            self._state[path] = version
        return version

    def _store_file(self, path: str) -> BlobRef | None:
        try:
            return self.sink.put_blob(self.workspace / path)
        except (FileNotFoundError, IsADirectoryError):
            return None

    def _edge(
        self, source: str, target: str, edge_type: EdgeType, evidence: Evidence, **metadata: Any
    ) -> Edge:
        run = self._require_run()
        edge = Edge(
            edge_id=new_id("edge"),
            run_id=run.run_id,
            source_node_id=source,
            target_node_id=target,
            edge_type=edge_type,
            metadata={"evidence": evidence.value, **metadata},
            created_at=utcnow(),
        )
        self.sink.write_edge(edge)
        return edge

    def _record_baseline(
        self, restored: WorkspaceManifest | None, checkpoint_id: str | None
    ) -> None:
        for path, fs in self.ws.scan().items():
            stored = self._store_file(path)
            if stored is None:
                continue
            content_hash, size = stored
            entry = restored.entries.get(path) if restored else None
            if entry is not None and entry.content_hash == content_hash:
                version = self._new_version(
                    path, ChangeType.RESTORED, None, content_hash, size,
                    restored_from_version_id=entry.artifact_version_id,
                )
                if entry.artifact_version_id:
                    self._edge(
                        entry.artifact_version_id,
                        version.artifact_version_id,
                        EdgeType.RESTORED_FROM,
                        Evidence.CHECKPOINT_RESTORE,
                        checkpoint_id=checkpoint_id,
                    )
            else:
                self._new_version(path, ChangeType.BASELINE, None, content_hash, size)

    def _reconcile(
        self, producer_event_id: str | None, declared: set[str] | None = None
    ) -> tuple[dict[str, FileState], ManifestDiff]:
        """Bring tracked state in line with the workspace, attributing changes to producer."""
        scan = self.ws.scan()
        before = {p: v.content_hash for p, v in self._state.items() if v.content_hash}
        diff = diff_hashes(before, {p: f.content_hash for p, f in scan.items()})
        declared = declared or set()
        for path, change in (
            [(p, ChangeType.CREATED) for p in diff.created]
            + [(p, ChangeType.MODIFIED) for p in diff.modified]
            + [(p, ChangeType.DELETED) for p in diff.deleted]
        ):
            stored = None if change is ChangeType.DELETED else self._store_file(path)
            if stored is None:
                change, content_hash, size = ChangeType.DELETED, None, 0
                if path not in self._state:
                    continue  # created and removed again before we could store it
            else:
                content_hash, size = stored
            version = self._new_version(path, change, producer_event_id, content_hash, size)
            if producer_event_id:
                self._edge(
                    producer_event_id,
                    version.artifact_version_id,
                    EdgeType.WROTE,
                    Evidence.WORKSPACE_DIFF,
                    change_type=change.value,
                    declared=path in declared,
                )
        return scan, diff

    # ----------------------------------------------------------------- events

    def _current_agent(self) -> _AgentFrame | None:
        return self._agents[-1] if self._agents else None

    def _enclosing_in_agent(self, agent: _AgentFrame | None) -> _EventFrame | None:
        if not self._events:
            return None
        if agent is not None and len(self._events) <= agent.event_base:
            return None
        return self._events[-1]

    def _start_event(
        self,
        event_type: EventType,
        name: str,
        inputs: Any,
        *,
        track_workspace: bool,
        checkpoint: bool = False,
        agent_id: str | None = None,
    ) -> _EventFrame:
        run = self._require_run()
        agent = self._current_agent()
        enclosing = self._enclosing_in_agent(agent)
        if (
            agent is not None
            and enclosing is None
            and event_type in (EventType.MODEL_CALL, EventType.TOOL_CALL, EventType.VALIDATION)
        ):
            self._raise_if_stop_requested()
        pre_scan: dict[str, FileState] | None = None
        if track_workspace:
            producer = next(
                (f.event.event_id for f in reversed(self._events) if f.track_workspace), None
            )
            pre_scan, _ = self._reconcile(producer)

        if enclosing is not None:
            parent_event_id = enclosing.event.event_id
        elif agent is not None:
            parent_event_id = agent.start_event_id
        elif self._events:
            parent_event_id = self._events[-1].event.event_id
        else:
            parent_event_id = None

        event = Event(
            event_id=new_id("evt"),
            run_id=run.run_id,
            agent_id=agent_id or (agent.agent_id if agent else "main"),
            parent_event_id=parent_event_id,
            sequence_number=self._seq,
            event_type=event_type,
            name=name,
            inputs=self._r(to_jsonable(inputs)),
            status=EventStatus.RUNNING,
            started_at=utcnow(),
        )
        self._seq += 1
        self.sink.write_event(event)

        if self._last_event_id is not None:
            self._edge(self._last_event_id, event.event_id, EdgeType.SEQUENTIAL, Evidence.EVENT_ORDER)
        self._last_event_id = event.event_id

        if agent is not None and enclosing is None:
            if event_type is EventType.TOOL_CALL and agent.last_model_event_id:
                self._edge(
                    agent.last_model_event_id, event.event_id, EdgeType.INVOKED,
                    Evidence.LOOP_CONVENTION,
                )
            if event_type is EventType.MODEL_CALL and agent.pending_results:
                for source_id, edge_type in agent.pending_results:
                    evidence = Evidence.STEERING if edge_type is EdgeType.STEERED else Evidence.LOOP_CONVENTION
                    self._edge(source_id, event.event_id, edge_type, evidence)
                agent.pending_results.clear()

        frame = _EventFrame(event, track_workspace, start_state=dict(self._state))
        self._events.append(frame)

        if (
            checkpoint
            and self.checkpoints_enabled
            and pre_scan is not None
            and enclosing is None
            and len(self._agents) == 1
        ):
            self._create_checkpoint(event, pre_scan)
        return frame

    def _finish_event(
        self,
        frame: _EventFrame,
        *,
        outputs: Any = _UNSET,
        status: EventStatus = EventStatus.SUCCEEDED,
        error: str | None = None,
    ) -> None:
        if not self._events or self._events[-1] is not frame:
            raise RuntimeError("AgenTrace events must finish in LIFO order")
        event = frame.event
        try:
            if frame.track_workspace:
                _, diff = self._reconcile(event.event_id, frame.declared_writes)
                touched = set(diff.created) | set(diff.modified) | set(diff.deleted)
                for path in sorted(frame.declared_writes - touched):
                    current = self._state.get(path)
                    if current is None or current.content_hash is None:
                        continue
                    version = self._new_version(
                        path, ChangeType.REWRITTEN, event.event_id,
                        current.content_hash, current.size_bytes,
                    )
                    self._edge(
                        event.event_id, version.artifact_version_id, EdgeType.WROTE,
                        Evidence.DECLARED_WRITE, change_type=ChangeType.REWRITTEN.value,
                        declared=True,
                    )
            self._resolve_reads(frame)
        finally:
            if outputs is not _UNSET:
                event.outputs = self._r(to_jsonable(outputs))
            event.status = status
            event.error = self._r(error)
            event.completed_at = utcnow()
            self.sink.write_event(event)
            self._events.pop()

        agent = self._current_agent()
        if agent is not None and self._enclosing_in_agent(agent) is None and event.agent_id == agent.agent_id:
            if event.event_type is EventType.TOOL_CALL:
                agent.pending_results.append((event.event_id, EdgeType.TOOL_RESULT))
            elif event.event_type is EventType.MODEL_CALL:
                agent.last_model_event_id = event.event_id

    def _resolve_reads(self, frame: _EventFrame) -> None:
        event_id = frame.event.event_id
        linked: set[str] = set()
        for path, (content_hash, size) in frame.pending_reads:
            source: ArtifactVersion | None = None
            start = frame.start_state.get(path)
            if start is not None and start.content_hash == content_hash:
                source = start
            else:
                matches = [
                    v for v in reversed(self._versions_by_path[path])
                    if v.content_hash == content_hash
                ]
                external = [v for v in matches if v.produced_by_event_id != event_id]
                if external:
                    source = external[0]
                elif matches:
                    continue  # the event read back its own write: not an upstream dependency
                else:
                    # Content we never saw as a version (changed mid-event by something
                    # untracked). The blob was stored at read time; record it unattributed.
                    current = self._state.get(path)
                    source = self._new_version(path, ChangeType.MODIFIED, None, content_hash, size)
                    if current is None:  # keep tracked state == actual workspace
                        self._state.pop(path, None)
                    else:
                        self._state[path] = current
            if source.artifact_version_id in linked:
                continue
            linked.add(source.artifact_version_id)
            self._edge(
                source.artifact_version_id, event_id, EdgeType.READ_FROM, Evidence.DECLARED_READ,
                path=path,
            )

    def _create_checkpoint(self, event: Event, scan: dict[str, FileState]) -> Checkpoint:
        run = self._require_run()
        state: dict[str, Any] = {}
        if self._adapter is not None:
            raw = self._adapter.save_state()
            try:
                state = self._r(json.loads(json.dumps(raw)), fields=False)  # patterns only: keep its shape
            except (TypeError, ValueError) as exc:
                raise TypeError("AgentAdapter.save_state() must return JSON-serializable data") from exc
        entries: dict[str, ManifestEntry] = {}
        for path, fs in scan.items():
            version = self._state.get(path)
            if version is None or version.content_hash is None:
                continue
            entries[path] = ManifestEntry(
                content_hash=version.content_hash,
                size_bytes=version.size_bytes,
                mode=fs.mode,
                artifact_version_id=version.artifact_version_id,
            )
        checkpoint = Checkpoint(
            checkpoint_id=new_id("ckpt"),
            run_id=run.run_id,
            boundary_event_id=event.event_id,
            position=CheckpointPosition.BEFORE,
            sequence_number=event.sequence_number,
            agent_state=state,
            workspace_manifest=WorkspaceManifest(entries=entries),
            created_at=utcnow(),
        )
        self.sink.write_checkpoint(checkpoint)
        return checkpoint

    # ----------------------------------------------------------- public API

    @contextmanager
    def event(
        self,
        event_type: EventType,
        name: str,
        inputs: Any = None,
        *,
        track_workspace: bool | None = None,
        checkpoint: bool = False,
    ) -> Iterator[EventHandle]:
        """Direct instrumentation of one event. Exceptions are recorded and re-raised."""
        if track_workspace is None:
            track_workspace = event_type in (EventType.TOOL_CALL, EventType.VALIDATION)
        frame = self._start_event(
            event_type, name, inputs, track_workspace=track_workspace, checkpoint=checkpoint
        )
        handle = EventHandle(frame)
        try:
            yield handle
        except BaseException as exc:
            try:
                self._finish_event(frame, outputs=handle.outputs, status=EventStatus.FAILED, error=_format_exc(exc))
            except Exception:
                logger.exception("AgenTrace failed to record failure of event %s", handle.event_id)
            raise
        self._finish_event(frame, outputs=handle.outputs, status=handle.status, error=handle.error)

    def _decorate(
        self,
        fn: Callable[..., Any] | None,
        event_type: EventType,
        name: str | None,
        checkpoint: bool,
        post: Callable[[EventHandle, Any], None] | None = None,
    ) -> Any:
        def decorator(f: F) -> F:
            sig = inspect.signature(f)
            event_name = name or f.__name__

            @functools.wraps(f)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                if self._run is None:  # untraced passthrough outside a run
                    return f(*args, **kwargs)
                with self.event(
                    event_type, event_name, _bind_inputs(sig, args, kwargs), checkpoint=checkpoint
                ) as handle:
                    result = f(*args, **kwargs)
                    handle.set_outputs(result)
                    if post is not None:
                        post(handle, result)
                    return result

            return wrapper  # type: ignore[return-value]

        return decorator(fn) if fn is not None else decorator

    def tool(self, fn: F | None = None, *, name: str | None = None, checkpoint: bool = True) -> Any:
        """Instrument a tool. Captures a checkpoint before it and diffs the workspace around it."""
        return self._decorate(fn, EventType.TOOL_CALL, name, checkpoint)

    def model(self, fn: F | None = None, *, name: str | None = None) -> Any:
        """Instrument a model call (no workspace diff, no checkpoint)."""
        return self._decorate(fn, EventType.MODEL_CALL, name, checkpoint=False)

    def validation(self, fn: F | None = None, *, name: str | None = None) -> Any:
        """Instrument a deterministic validator.

        The function returns a bool or a dict with a boolean ``passed`` key. A result
        that did not pass marks the event FAILED (without raising).
        """

        def post(handle: EventHandle, result: Any) -> None:
            passed = result.get("passed") if isinstance(result, dict) else result
            if passed is False:
                handle.fail("validation failed", outputs=result)

        return self._decorate(fn, EventType.VALIDATION, name, checkpoint=False, post=post)

    @contextmanager
    def agent(self, name: str, inputs: Any = None) -> Iterator[str]:
        """Run a nested (sub)agent. Yields its agent_id.

        Edges: ``SPAWNED`` from the enclosing event (or the parent's latest model call,
        or the parent's start) to the child's start; ``RETURNED`` from the child's end to
        the enclosing event, or to the parent's next model call.
        """
        parent = self._current_agent()
        if parent is None:
            raise RuntimeError("no active AgenTrace run")
        enclosing = self._enclosing_in_agent(parent)
        self._subagent_count += 1
        agent_id = f"{name}#{self._subagent_count}"
        if enclosing is not None:
            spawner, evidence = enclosing.event.event_id, Evidence.EXPLICIT
        elif parent.last_model_event_id:
            spawner, evidence = parent.last_model_event_id, Evidence.LOOP_CONVENTION
        else:
            spawner, evidence = parent.start_event_id, Evidence.EXPLICIT

        start = self._start_event(
            EventType.AGENT_START, name, inputs, track_workspace=False, agent_id=agent_id
        )
        self._finish_event(start)
        self._edge(spawner, start.event.event_id, EdgeType.SPAWNED, evidence)
        frame = _AgentFrame(agent_id, start.event.event_id, event_base=len(self._events))
        self._agents.append(frame)
        error: BaseException | None = None
        try:
            yield agent_id
        except BaseException as exc:
            error = exc
            raise
        finally:
            end = self._start_event(  # child frame still current: END belongs to the child
                EventType.AGENT_END, name, None, track_workspace=False, agent_id=agent_id
            )
            self._agents.pop()
            self._finish_event(
                end,
                status=EventStatus.FAILED if error else EventStatus.SUCCEEDED,
                error=self._r(_format_exc(error)) if error else None,
            )
            if enclosing is not None:
                self._edge(end.event.event_id, enclosing.event.event_id, EdgeType.RETURNED, Evidence.EXPLICIT)
            else:
                parent.pending_results.append((end.event.event_id, EdgeType.RETURNED))

    def record_read(self, path: str | Path) -> str | None:
        """Declare that the current event read ``path``. Returns the normalized path.

        The bytes are stored at read time so the exact version read is recoverable.
        Ignored paths (secrets, VCS, deps) are never recorded.
        """
        rel = self.ws.resolve(path)
        if self.ws.is_ignored(rel) or not self._events:
            if not self._events:
                logger.warning("record_read(%s) outside an event; ignored", rel)
            return None
        stored = self._store_file(rel)
        if stored is None:
            return None
        self._events[-1].pending_reads.append((rel, stored))
        return rel

    def record_write(self, path: str | Path) -> str | None:
        """Declare that the current event wrote ``path`` (captures identical rewrites)."""
        rel = self.ws.resolve(path)
        if self.ws.is_ignored(rel) or not self._events:
            return None
        self._events[-1].declared_writes.add(rel)
        return rel

    # ------------------------------------------------------------ live control

    def _raise_if_stop_requested(self) -> None:
        run = self._require_run()
        stops = self.sink.pending_controls(run.run_id, ControlKind.STOP)
        if stops:
            for control in stops:
                self.sink.mark_control_delivered(control.control_id, utcnow(), None)
            raise RunStopped(f"stop requested for run {run.run_id}")

    def stop_requested(self) -> bool:
        """True if a stop is pending (for agents that want to wind down on their own)."""
        if self._run is None:
            return False
        return bool(self.sink.pending_controls(self._run.run_id, ControlKind.STOP))

    def take_steering(self) -> list[str]:
        """Collect steering messages queued for this run (oldest first).

        Call it between steps, before a model call, and add the returned texts to the
        agent's context (e.g. as user messages). Each message is recorded as a
        ``user_message`` event linked by ``STEERED`` to the agent's next model call.
        """
        if self._run is None or not self._agents:
            return []
        texts: list[str] = []
        for control in self.sink.pending_controls(self._run.run_id, ControlKind.MESSAGE):
            frame = self._start_event(
                EventType.USER_MESSAGE, "user",
                {"text": control.text, "control_id": control.control_id, "queued_at": control.created_at},
                track_workspace=False,
            )
            self._finish_event(frame, outputs={"delivered": True})
            self.sink.mark_control_delivered(control.control_id, utcnow(), frame.event.event_id)
            self._agents[-1].pending_results.append((frame.event.event_id, EdgeType.STEERED))
            texts.append(control.text or "")
        return texts

    def link(self, source_node_id: str, target_node_id: str, edge_type: EdgeType, **metadata: Any) -> Edge:
        """Record an explicit edge known to the integrator (evidence ``explicit``)."""
        return self._edge(source_node_id, target_node_id, edge_type, Evidence.EXPLICIT, **metadata)
