# AgenTrace architecture (MVP 0)

## Components

```text
 user's agent process                       AgenTrace server process            browser
┌─────────────────────────┐               ┌──────────────────────────┐       ┌─────────────────┐
│ agent code              │               │ FastAPI (server/)        │ HTTP  │ Next.js dashboard│
│  @trace.tool/@model ... │               │  routes ── TraceQueries ◄├───────┤ timeline / graph │
│ AgenTrace tracer (sdk/) │               │         └─ replay.fork   │  SSE  │ inspector / fork │
└───────────┬─────────────┘               └───────────┬──────────────┘       └─────────────────┘
            │ writes (commit per row)                 │ reads + fork writes
            ▼                                         ▼
     ┌──────────────────────────── AGENTRACE_HOME ─────────────────────────────┐
     │ agentrace.db (SQLite, WAL)   blobs/ (SHA-256 CAS)   workspaces/<run_id>/ │
     └──────────────────────────────────────────────────────────────────────────┘
                                              ▲
                     LLM debugging agent ─────┘ DebugToolbox → TraceQueries / replay
```

There is one core and several thin interfaces. The REST routes, the dashboard (through REST) and the LLM toolbox all call `core.queries.TraceQueries` and `core.replay.fork_from_checkpoint`. None of them contains debugging logic of its own.

| Module | Responsibility |
|---|---|
| `models.py` | Pydantic records and enums shared by everything |
| `storage/database.py` | SQLite tables `runs`, `events`, `artifact_versions`, `edges`, `checkpoints`; JSON columns; one commit per write; `owner_id` on runs, agents, keys |
| `storage/postgres.py` | The same `Database` API over Supabase Postgres (schema in `supabase/migrations/`), for accounts |
| `storage/ownership.py` | The account new runs belong to, carried as context (`acting_as`) |
| `storage/blobs.py` | Immutable, deduplicated, atomically written blobs keyed by SHA-256 |
| `core/artifacts.py` | Workspace scan (hash every regular file), ignore rules, safe path resolution, manifest diff |
| `sdk/tracer.py` | Event lifecycle, workspace reconciliation, read/write attribution, context edges, subagents, checkpoints |
| `sdk/sinks/` | Where the tracer's records go: `LocalSink` (SQLite + blobs) or `HttpSink` (remote server, with a disk spool) |
| `ingest/` | Remote ingest: the wire protocol shared with `HttpSink`, and the batch service with API-key ownership checks |
| `core/keys.py` | API keys: generation, hashing, constant-time checks, revocation |
| `core/graph.py` | Builds a NetworkX `MultiDiGraph` from persisted rows; BFS slicing with edge filters and bounds |
| `core/queries.py` | Typed query API: summaries, events, search, slices, diffs, file history, artifacts, checkpoints |
| `core/checkpoints.py` | Rebuild a manifest byte-for-byte into an empty directory; verify |
| `core/replay.py` | Adapter registry; fork = restore workspace + restore agent state + new child run + `resume(instruction)` |
| `server/` | Dashboard API (REST + SSE over the above), the separate ingest API, and `serve` (both listeners in one process) |
| `server/auth.py`, `server/access.py` | Accounts: Supabase session verification, and per-route checks that ids belong to the signed-in user ([`accounts.md`](accounts.md)) |
| `debugger/` | Tool specs, size-capped dispatcher with cost logging, scripted and LLM debuggers |

## Data model

- **Run.** One execution. A fork has `parent_run_id`, `forked_from_checkpoint_id` and `instruction`. `adapter_name` names the registered `AgentAdapter` able to resume it.
- **Event.** `model_call | tool_call | agent_start | agent_end | validation`, with a per-run `sequence_number`, `agent_id` and `parent_event_id` (the enclosing event, or the agent's start marker). It also records inputs, outputs, status (`running | succeeded | failed`), timestamps and error. A validation that does not pass is `failed` without raising.
- **ArtifactVersion.** An immutable observation of one workspace path in one run. `change_type` is one of the following:
  - `baseline`: present when the run started.
  - `restored`: materialized from a checkpoint into a fork, and linked to the original version.
  - `created`, `modified` or `deleted`. A deletion is a tombstone with `content_hash = null`.
  - `rewritten`: a declared write that left the bytes identical.

  A version with no `produced_by_event_id` and a change type of created, modified or deleted is an *unattributed* change, observed between instrumented events. Artifact identity (`artifact_version_id`) is separate from content identity (`content_hash`).
- **Edge.** Typed, directed producer → consumer, with `metadata.evidence`:

| Edge | Direction | Evidence |
|---|---|---|
| `WROTE` | event → artifact version | `workspace_diff` (manifest differed around the event); `declared_write` for identical rewrites |
| `READ_FROM` | artifact version → event | `declared_read` (`trace.record_read`, matched to the exact version by hash at read time) |
| `INVOKED` | model call → tool call | `loop_convention`: the agent's latest model call requested this top-level tool call |
| `TOOL_RESULT` | tool call → model call | `loop_convention`: the agent's next model call consumed the result |
| `SPAWNED` / `RETURNED` | parent event ↔ child agent start/end | `explicit` (enclosing event) or `loop_convention` |
| `RESTORED_FROM` | parent-run version → fork's restored version | `checkpoint_restore` |
| `SEQUENTIAL` | previous event → next event (per run) | `event_order`; temporal only |

`INVOKED` and `RESTORED_FROM` go beyond the initially proposed edge set. `INVOKED` exposes which model decision produced a tool's arguments. `RESTORED_FROM` lets slices cross from a fork back into the work it preserved.

- **Checkpoint.** Position `before` a boundary event. It holds the adapter's JSON state and a `WorkspaceManifest` mapping path → hash, size, mode and the version id observed at that point. Every manifest hash is guaranteed to have a stored blob.

## Recording semantics

1. **Writes are observed.** The tracer keeps a *tracked state* (path → current version). Before each tool or validation event it reconciles the workspace scan against the tracked state. Differences found at that point are attributed to the enclosing tracked event if one is running, or recorded as unattributed. After the event, differences are attributed to the event, and `WROTE` edges are added. Because diffs are always taken against the tracked state, nested events attribute their own writes, and outer events only receive the remainder.
2. **Reads are declared.** Scans cannot reveal reads. `record_read` hashes and stores the file at read time. When the event finishes, the read is linked to the version that existed when the event started, or to another known version with that hash. If the event read back its own write, no edge is created. A version AgenTrace never saw is recorded as unattributed.
3. **Context edges** are labelled conventions. In an accumulating-context loop, every model call transitively depends on every earlier tool result. Following them therefore collapses a slice into "everything before". For that reason they are opt-in (`edge_types=with_context`).
4. **Failures.** A tool exception marks the event `failed` with a traceback and is re-raised unchanged. A run that exits by exception is marked `failed`. Infrastructure errors during failure recording are logged, never allowed to mask the original exception.
5. **Safety.** Default ignores cover VCS, venvs, `node_modules`, caches and secret-like files (`.env*`, `*.pem`, `*.key`, `.ssh`, …), and ignored paths are never stored. Symlinks are never followed. Tool paths are normalized and rejected if they escape the workspace or traverse a symlink.

## Slicing

`get_dependencies` (upstream) and `get_dependents` (downstream) build the graph for the node's run, its ancestors and its descendants, then run a BFS over the allowed edge types. Results include hop depth, the traversed edges with their evidence, and a `truncated` flag (bounded by `depth` and `max_nodes`). The edge presets are:

- `default`: READ_FROM, WROTE, RESTORED_FROM, SPAWNED, RETURNED
- `artifact`: READ_FROM, WROTE, RESTORED_FROM
- `with_context`: default + INVOKED, TOOL_RESULT
- `all`: adds SEQUENTIAL

A slice is evidence of possible data flow, not proof of causation. Diagnoses built on slices are hypotheses that a fork can test counterfactually.

## Checkpoint and fork

`fork_from_checkpoint(store, checkpoint_id, instruction)` runs these steps:

1. Rebuild the manifest into the new, empty directory `workspaces/<new_run_id>`. Blobs are hash-verified and file modes restored.
2. Build a fresh agent through the registered adapter factory, bound to a tracer on the new workspace.
3. Call `restore_state(checkpoint.agent_state)`.
4. Start a child run. Its baseline versions become `restored` versions linked by `RESTORED_FROM`.
5. Call `adapter.resume(instruction)`. Because the checkpoint sits *before* a tool call whose arguments were already chosen, adapters must drop the pending call and re-plan, so the instruction can change it. The demo agent also removes the dangling assistant tool-call message from its history.

The original run, workspace, versions and blobs are never modified. Arbitrary process memory and external side effects are not restored.

## Live runs and control

Controls flow the opposite way from traces: dashboard → API → `run_controls` table → the agent's own process.

- **Steering.** `POST /runs/{id}/messages` queues a `message` control. `trace.take_steering()`, called by the agent before a model call, delivers pending messages. Each one is recorded as a `user_message` event, marked delivered (`delivered_event_id`), and linked to the next model call with a `STEERED` edge (evidence `steering`). The agent must add the text to its context, and both bundled agents do.
- **Stop.** `POST /runs/{id}/stop` queues a `stop` control. Before every top-level model, tool or validation step, the tracer checks for one. If it finds one, it marks the stop delivered and raises `RunStopped`, a `BaseException` so that agent code catching `Exception` doesn't swallow it. `trace.run` absorbs it, records `AGENT_END` and sets the run to `stopped`.
- **Where agents run.** Because controls go through SQLite, the same mechanism reaches an agent in another process (an SDK-instrumented script) or one the server started. `POST /launchers/{name}/runs` and background forks (`background: true`) run the agent in a thread. The request returns once the run row exists, so the dashboard can open it immediately.
- **Discovery.** `GET /runs/overview` lists every run with its event count, validation outcome and queued controls, using one aggregate query. The runs panel polls it every 2 s.

## Sinks and remote ingest

The tracer never touches storage. Every record goes through one `TraceSink` (`sdk/sinks/base.py`), and queued controls come back through it too. The contract:

- **Writes are idempotent.** Repeats of immutable records (artifact versions, edges, checkpoints) are ignored. Runs and events are replaced, but never moved from finished back to `running`. The database implements this with `write_*` methods (`INSERT … ON CONFLICT`).
- **Writes keep their order.**
- **`put_blob` captures bytes immediately.**
- **Control reads are cheap.**

`LocalSink` writes to the local store. `HttpSink` queues records in memory and sends them from a background thread:

- Batches are ordered and applied all-or-nothing by the server. File contents the server lacks are uploaded first.
- When the server is unreachable, the thread retries with backoff, and whatever is undelivered at exit goes to a disk spool.
- Rejected batches are split in half until the bad record is isolated.
- The steer/stop requests the agent sees are a local copy, refreshed from batch responses and idle polls.

`AgenTrace(...)` picks `HttpSink` when `AGENTRACE_API_URL`/`AGENTRACE_API_KEY` are set.

On the server, the **ingest API** (`server/ingest_app.py`) is a separate FastAPI app, served on its own address by `agentrace serve --ingest-host …`. It has only the `/v1` routes, all of them behind API keys. The dashboard API stays on loopback, so remote clients cannot reach its read, steer, fork or launch routes at all. `ingest/service.py` enforces ownership: a key creates runs only in its own project and adds only to runs that came from a key of that project. It records each run's source key in `run_sources`, which the dashboard shows as **remote**. `check_forkable` refuses remote runs, so the server never runs a remote agent's adapter. The security model and protocol are in [`remote-agents.md`](remote-agents.md).

## Live updates

`GET /runs/{id}/stream` is SSE. Because the SDK writes from another process, the server polls SQLite every 0.5 s and emits `update` when the event count, the last event status, the run status or the number of queued controls changes, and `done` when the run finishes. The dashboard subscribes only while a run is `running` and refetches on each update.

## Performance notes

- Each tracked event costs two full workspace scans (O(total bytes)). The planned optimization is a stat-based hash cache (size + mtime + inode) or filesystem events.
- The graph is rebuilt from SQLite on every slice query. That is fine for traces with hundreds of nodes. Larger traces need per-run caching.
- Blobs are deduplicated, so repeated scans of unchanged files cost CPU but not storage.
