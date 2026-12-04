# AgenTrace — Implementation Progress

This file lets a fresh session resume development without prior conversation history. Read `README.md` and `docs/architecture.md` first.

## Status

**MVP 0 is complete.** It also has a real-model harness: `tests/qwen_harness/` runs Qwen3-4B-Instruct (4-bit MLX, served by `mlx_lm.server`) through a CS2680-style tool loop, traced end to end. That includes a real-model fork that fixed a failing run (see its README). Every item in the definition of done is met (see the checklist below). The next milestone is **MVP 1: real agent integration** (`docs/roadmap.md`).

## Completed milestones

| # | Milestone | Commit |
|---|-----------|--------|
| 1 | Project structure and dev configuration | 0e6a616 |
| 2 | Core data models (`models.py`) | be09f53 |
| 3 | SQLite persistence (`storage/database.py`) | c775d79 |
| 4 | Content-addressed blob store + `Store` home layout | feeff08 |
| 5 | Workspace scanning, safe paths, manifest diff (`core/artifacts.py`) | 5e11932 |
| 6 | SDK tracer: events, workspace diffs, reads/writes, context edges, subagents, checkpoints | 2308f91 |
| 7 | Dependency graph + query layer (`core/graph.py`, `core/queries.py`) | 5b89ea9 |
| 8 | Isolated checkpoint restoration + branching (`core/checkpoints.py`, `core/replay.py`) | 5795141 |
| 9 | Deterministic demo agent, CLI, example script | 6503fa3 |
| 10 | FastAPI backend + SSE | 16c5880 |
| 11a | Dashboard scaffold, timeline, inspector | f102cc8 |
| 11b | React Flow dependency graph | eaa5fc2 |
| 11c | Slice highlighting + checkpoint fork UI | 62015cc |
| 12 | LLM debugging tools + scripted/LLM debuggers | 039deba |
| 13 | End-to-end integration tests | 45110da |
| 14 | Documentation (README, architecture, roadmap, evaluation plan) | 1cae2cb |
| 15 | Server loads extra adapters from `AGENTRACE_ADAPTER_MODULES` | 9219082 |
| 16 | Qwen tool-calling harness under `tests/qwen_harness` (real open-source model, traced) | 39914ff |
| 17 | Dashboard: graph fits the screen (row-wrapped steps) | 9208f29 |
| 18 | Dashboard: progressive disclosure (hidden inspector, collapsible sections, hints) | 779fe1c |
| 19 | SDK: run controls (steering messages, stop requests) | 9940eeb |
| 20 | Agents consume steering; server launchers; forks with preset run id | 844726c |
| 21 | API: background launches/forks, controls endpoints, runs overview | c85bc60 |
| 22 | Dashboard: runs panel, live graph, steer/stop bar, timeline on the right | f3e3c83 |
| 23 | Dashboard: inspector replaces timeline (back arrow), resizable panels, draggable nodes | c495eb2 |

Note: the body of commit 6503fa3 lost two backtick-quoted words (`deduplicate`, `agentrace`) to shell expansion. History was not rewritten.

## Definition of done (MVP 0)

- [x] Installable local SDK (`pip install -e ".[dev]"`, `from agentrace import AgenTrace`)
- [x] Example agent persists a complete trace (`agentrace demo run`)
- [x] Artifact versions and explicit dependencies recorded
- [x] Dashboard with timeline, dependency graph and inspector
- [x] Upstream/downstream traversal (API, dashboard, LLM tools)
- [x] LLM tool schemas over the same core query operations
- [x] Checkpoint restores workspace artifacts and agent state
- [x] Fork from checkpoint with revised instructions (UI, API, CLI)
- [x] Corrected branch passes validation; original branch intact
- [x] Automated core tests pass (68)
- [x] Frontend builds (`npm run build`)
- [x] README has reproducible setup and demo instructions

## Architectural decisions

- **One core, thin interfaces.** REST, dashboard and LLM tools all go through `TraceQueries` and `fork_from_checkpoint`.
- **IDs are prefixed** (`run_`, `evt_`, `art_`, `ckpt_`, `edge_`) so the graph engine can tell node kinds apart.
- **Edges point producer → consumer** and carry `metadata.evidence` (`workspace_diff`, `declared_read`, `declared_write`, `loop_convention`, `explicit`, `checkpoint_restore`, `event_order`).
- **Writes are observed, reads are declared.** Full workspace scans happen around each tool or validation event. Diffs are always taken against the tracer's tracked state, which makes nested events attribute correctly. Changes found between events are unattributed (`produced_by_event_id = None`).
- `record_read` stores the blob at read time and links the exact version read by content hash. `record_write` on unchanged bytes creates a `REWRITTEN` version, which has the same hash but different provenance.
- **Context edges** (`INVOKED`, `TOOL_RESULT`) are an agent-loop convention. They are excluded from default slices because they would make every event depend on every earlier one.
- **Added edge types:** `INVOKED` (model → tool it requested) and `RESTORED_FROM` (parent version → fork's restored version, so slices cross into preserved work).
- **Checkpoints** are taken `before` every top-level tool call of the root agent. They hold JSON adapter state and a manifest (hash, size, mode, version id).
- **Forks** restore into `AGENTRACE_HOME/workspaces/<run_id>` (which must be empty) through a registered adapter factory. Adapters must re-plan the pending call on `resume(instruction)`. The server registers the demo adapter by importing `agentrace.demo`.
- **Graph** is derived on demand from SQLite (NetworkX `MultiDiGraph`). It spans the run's lineage and its descendants.
- **Live updates** use SSE with server-side polling of SQLite every 0.5 s, because the SDK writes from another process.
- **Frontend** is Next.js 15.5 (backport line) + React 19 + Tailwind 4 + `@xyflow/react` 12, with exact pinned versions and no ESLint. The graph layout is custom: a time axis with artifacts under their producers, so no dagre dependency is needed.
- **LLM debugger** uses the Anthropic SDK manual tool loop (`client.beta.messages.create`), model `claude-opus-5-5`, effort `high`, and server-side refusal fallbacks (`fallbacks="default"`). Structured output comes from a `submit_diagnosis` tool validated with Pydantic, because forced `tool_choice` is unavailable on this model. `anthropic` is an optional extra.
- `fork_checkpoint` in the LLM toolbox requires `allow_fork=True` (`--allow-fork`).
- **Live control goes through the database** (`run_controls`): it reaches agents in any process.
  - The stop check costs one indexed query per top-level step. `RunStopped` is a BaseException.
  - New edge `STEERED` (user message → model call it reached) and event type `user_message`.
  - New run status `stopped`, and `ConflictError` (409) for controls sent to finished runs.
- **Dashboard layout:** runs panel (left, polled every 2 s) | graph | right panel. The right panel shows the timeline, or the inspector when a node or Run info is open, with a back arrow.
  - Both side panels resize; widths are stored in localStorage (`agentrace.width.*`).
  - Dragged nodes are stored per run as offsets from the automatic layout (`agentrace.offsets.<run>`). Offsets survive re-flows.
  - Live runs refetch on SSE updates and auto-fit until the user pans or zooms.
  - Forks from the UI start in the background (`background: true`); the API default stays synchronous.
- **Qwen harness** (`tests/qwen_harness`) mirrors `cs2680/assignment5/starter_code/src`: OpenAI-compatible client, `_schema` tools, `(text, is_error)` dispatcher, `assistant_message`, a step-capped loop ending on `done`.
  - The course model, Qwen3.6-35B-A3B, is about 20 GB at 4-bit, too big for a 16 GB M2. Locally it uses `mlx-community/Qwen3-4B-Instruct-2507-4bit`.
  - Model-call events record only the new messages since the last call, to avoid O(n²) trace storage.
  - Small-model aids are visible in tool outputs: a string-literal-aware repair of double-escaped newlines in `.py` files (only if that makes the file compile), and a stdlib hint on `ModuleNotFoundError`.
- The **server imports `AGENTRACE_ADAPTER_MODULES`** (resolved from the cwd) so external adapters can serve dashboard forks.

## Known limitations and open issues

- **Live control** acts only at step boundaries. A stop request or steering message waits for the current model or tool call to finish. Agents must call `trace.take_steering()` themselves; stopping needs no cooperation.
- If an agent's process dies without closing its run, the run stays `running` forever, and its stop request is never delivered. There is no liveness heartbeat yet.
- Dashboard-launched runs and background forks are threads in the API server. They are lost on server restart and are not limited in number.

- Synchronous, single-threaded, one active run per tracer. Subagents are recorded but not checkpointed.
- O(total bytes) workspace re-hash per tracked event. There is no shell or subprocess provenance.
- **Empty directories are not versioned or restored.** Manifests hold files only. This was found by the Qwen harness fork test, and the task now asks the agent to create `out/`.
- `run_python` in the Qwen harness runs model-written code on the host (timeout plus workspace cwd only); it is not a sandbox.
- Custom ignore globs are not persisted with the run, so forks use only the default ignores.
- Forks run synchronously inside the HTTP request, serialized by a process-wide lock.
- The demo planner and `ScriptedDebugger` are deterministic stand-ins. The scripted heuristic (largest same-format line loss) is demo-specific.
- `--mode llm` has been tested only against a fake client in the test suite. It has not been run against the live API in this session, to avoid spending without approval. The SDK signature (`fallbacks`, `output_config`, `betas`) was checked against `anthropic` 2.14.0.
- The Starlette `TestClient` emits a deprecation warning about `httpx` vs `httpx2`. It is harmless.

## Test results

- `pytest`: **86 passed, 1 skipped**. That includes background launch, steer and stop over the API, and steering the demo agent so it passes validation. Before live control: 74 passed.
- Browser check (headless Chrome):
  1. launched the demo from **+ New run** and watched it build;
  2. sent "deduplicate on order_id…" before step #6, and the run passed validation;
  3. launched again and stopped it midway, and it showed `stopped`;
  4. launched the Qwen harness and steered it. The message was delivered as YOU #7; the model still did arithmetic in its head and failed validation.
- Earlier: The skipped test is the opt-in live Qwen test (`QWEN_LIVE=1`), which passed against a local `mlx_lm.server` (Qwen3-4B, done in 10 steps). Before the harness was added: 68 passed (models, database, blobs, workspace, tracer, queries, replay, demo, API, debugger, end-to-end).
- `cd frontend && npm run build`: compiled successfully (static `/` route, ~110 kB first load).
- Manual browser check (headless Chrome via puppeteer-core in a scratch directory): Run demo → inspect failed validation → upstream slice → select `deduplicate` → fork with corrective instruction → branch shows *validation passed*.

## Remote agents: trace sinks, API keys, ingest API (branch `productionize`)

Phase 1 and 2 of letting other people's agents send runs to this server. The tag `pre-productionize` marks `main` before this work, and `productionize-phase-1` marks the end of phase 1.

- **Phase 1, trace sinks.** The tracer records only through a `TraceSink`. `LocalSink` keeps the previous behaviour. The database gained idempotent `write_*` methods and `transaction()`. Declared reads carry the size captured at read time, which removes a blob re-read.
- **Phase 2, remote ingest.**
  - API keys (`agentrace keys create|list|revoke`). Each key is tied to one project and stored only as a hash.
  - The ingest wire protocol and batch service, with ownership checks and all-or-nothing batches.
  - A separate ingest API app, served by `agentrace serve --ingest-host tailscale`. The dashboard API stays on loopback.
  - `HttpSink`: background batching, a disk spool, retry with backoff, isolation of rejected records, and a local copy of steer/stop requests.
  - `agentrace sync`.
  - Remote runs are marked in the API and the dashboard, and cannot be forked.
- **Decisions.**
  - Only the server owner views the dashboard; accounts (Supabase) come later.
  - Remote agents reach the server over Tailscale.
  - The spool is kept per server URL, not per key, so a replacement key can deliver what a revoked one left behind.
  - The end-of-run flush gives up immediately when the server is unreachable, so the agent is never held up.
- **Independent review** found 4 real bugs, now fixed, each with a regression test:
  - **Security:** a key could take over another run's event by reusing its id.
  - **Ordering on close:** on close, records could be replayed before the run they belong to, and were then silently dropped.
  - **Cross-project replay:** another project's key on the same machine replayed, and so dropped, saved runs.
  - **Flush after a blip:** `flush` gave up after a single network blip.
  Accepted and documented rather than fixed: cross-project ids in a key's own records (for example misleading lineage), no rate limiting, and spool file order relying on the wall clock.
- **Tests:** 155 passed, 1 skipped (146 before the review fixes). The remote tests run the demo agent against a live localhost ingest server: full runs, steering and stop from the dashboard side, an outage followed by later delivery, key revocation, project mismatch, rejected-record isolation, and `agentrace serve` starting both listeners and stopping them with one Ctrl+C.
- **Manual check:** a remote agent ran as a separate process with its own data directory. It was steered through the dashboard API and passed validation ($2191.19). The run was marked remote, forking was refused, and the agent's machine was left with an empty spool.
- **Open:**
  - forking and launching remote runs (phase 3: a worker on the agent's machine);
  - rate limiting;
  - accounts;
  - hosting.

## Agents UI and forking remote runs (branch `productionize`)

- **Agents.** In the dashboard, an agent is a name plus one project and its API key.
  - **New agent** shows the key once (it is handed to the page through `sessionStorage`, never the URL), plus a setup guide filled in with this server's ingest URL and the agent's project.
  - The page waits live for the first run, then switches to the agent's workspace: the run view scoped to its project. **Setup & key** reopens the guide and can regenerate the key.
  - The home page lists agents (waiting, connected or live; run count; worker online) and local projects. Single-user header with `/me`.
- **Fork jobs (phase 3).** Forking a remote run queues a job instead of failing.
  - `agentrace worker --adapter-module …`, on the agent's machine, long-polls `GET /v1/jobs/next` (which doubles as its heartbeat).
  - It restores the checkpoint from `GET /v1/blobs/{sha256}` (only the key's own project's contents) and resumes the agent through its adapter, under the run id the dashboard is waiting for.
  - It reports back with `POST /v1/jobs/{id}/finish`.
  - The fork panel shows whether the worker is online, follows the job, and opens the branch when it starts.
- **Verified:** 165 tests, including a worker end-to-end test (remote demo run, fork from the dashboard API, worker resumes it, the branch passes). I also clicked through in headless Chrome against a scratch server: create agent → copy key → demo agent connects → page switches to the workspace live → worker started → fork from `deduplicate` → branch passes. That click-through found and fixed a bug: the one-time key was lost when React ran the mount effect twice.
- **Open:**
  - leases and timeouts for workers that die mid-fork;
  - "+ New run" for remote agents;
  - accounts.

## Evaluation (H1, H2 pilot) and the gaps after it (branch `productionize`)

- **Demo coding agent** (`~/coding-agent-demo`, Qwen3.6-35B-A3B over OpenRouter, traced with the SDK). Tasks with hidden acceptance tests; fault injection (`corrupt_write`, `stale_read`, and the side effects `corrupt_on_tests` and `revert`); 8-ticket sessions handed out one ticket at a time; a collector that labels root causes outside the trace and keeps side-effect cases only if the run passes with the file restored.
- **Debugger conditions.** `raw` (a conventional trace in the prompt), `raw_diffs` (plus each step's file diffs, as a git commit per step would give) and `graph` (AgenTrace's tools). OpenRouter shim with retries for 429s and in-flight credit 402s, and prompt caching from the second turn.
- **H1 results** (`evaluation/results/h1-final/report.md`). 38 failed runs, Claude Opus 5.5, one diagnosis per run and condition: AgenTrace 38/38, raw + diffs 35/38 (p = 0.25 vs AgenTrace), raw 9/38. On the 28 long runs AgenTrace and raw + diffs were both 28/28, and AgenTrace cost 2.6x less ($0.14 vs $0.37). A blind judge (Sonnet 5.5) scored mechanisms; exact McNemar tests and Wilson intervals throughout.
- **H2 pilot** (`evaluation/results/h2-pilot/report.md`). Informed restart vs AgenTrace fork, same instruction from AgenTrace's diagnosis, 10 failed runs x 2 trials (`python -m coding_agent.recover`, forks through the dashboard API and the agent's worker).
- **Filled gaps.**
  - Diagnose from the dashboard (`core/diagnoses.py`, `POST/GET /runs/{id}/diagnosis`): read-only, kept on disk, with the checkpoint before the root cause and a fork prefilled with the diagnosis.
  - Fork vs original (`core/compare.py`, `GET /runs/{id}/compare`): outcomes, files that ended differently, steps on both sides.
  - Credential redaction in the SDK (`sdk/redact.py`), on by default.
  - Deleting runs with their forks and reclaiming snapshots (`core/retention.py`, `DELETE /runs/{id}`, `agentrace delete-run`, `agentrace gc`).
- **Open:** selective recovery (MVP 4); automatic diagnosis testing by fork (MVP 3 is manual: prefilled fork plus comparison); accounts and hosting; rate limiting; integrations beyond the Python SDK.

## Against the strongest existing approach (branch `productionize`)

- `span_diffs` evaluation condition: the run as OpenInference spans with per-step file diffs as
  span events, behind a reproduction of Arize Alyx's published trace tools (`get_trace_preview`,
  `grep_json`, `jq`, `get_span`; 100-character preview strings, 10,000-character output cap).
- Pre-registered protocol (`evaluation/protocol-sota.md`), budget stopping rule for repeat trials
  (`run_diagnosis.py --min-credit`), per-tool call counts for every condition, and
  `evaluation/analyze_sota.py` (paired McNemar, bootstrap ratios, token decomposition, trace length).
- Result: accuracy tie with the strongest baseline; AgenTrace 0.52x its cost on long runs, 1.4x its
  time; no cost advantage on short runs. `evaluation/results/h1-sota/report.md`.
