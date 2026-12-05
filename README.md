# AgenTrace

A dependency-aware, artifact-aware time-travel debugger for AI agents. This is a research prototype for Harvard CS2680 (Modern AI Systems).

AgenTrace records what an agent does: model calls, tool calls, subagents and validations. It also records every version of every workspace file those actions produce. It connects the two with typed, evidence-labelled dependency edges. From a failing output you can walk upstream to a likely root cause. You can then restore the agent state and the workspace from the checkpoint before that event into an isolated branch, give a revised instruction, and resume. The original branch is preserved, and both stay inspectable.

The research question is whether explicit artifact-level dependencies reduce the cost of diagnosis (H1) and recovery (H2), compared with conventional trace inspection and full restarts. See [`docs/roadmap.md`](docs/roadmap.md) and [`evaluation/README.md`](evaluation/README.md).

![Dashboard: upstream slice from the failed validation, root cause selected](docs/img/dashboard-root-cause.png)

## Results so far

On 38 failed runs of a real coding agent (Qwen3.6-35B-A3B), Claude Opus 5.5 found the exact
root-cause step in **38/38** with AgenTrace, **37/38** with the strongest existing approach
(OpenTelemetry spans plus per-step file diffs behind Alyx/Phoenix-style query tools), **35/38**
from a trace with per-step file diffs pasted in, and **9/38** from a conventional trace. Accuracy
against the strongest baseline is a tie (p = 1). On long runs (41-63 steps) AgenTrace costs
**0.52x** as much as it (95% CI 0.48-0.57), at 1.4x the wall time; on short runs it has no cost
advantage. See [`evaluation/results/h1-sota/report.md`](evaluation/results/h1-sota/report.md),
its pre-registered [protocol](evaluation/protocol-sota.md), and [`evaluation/README.md`](evaluation/README.md)
(including the H2 recovery pilot).

**Reproducing the results:** [`evaluation/REPRODUCE.md`](evaluation/REPRODUCE.md). The agent, its
tasks, the 83 recorded runs, the harnesses and every raw result are in `evaluation/`. The reports
rebuild exactly with no API key; rerunning the diagnoses on the same runs costs about $37.

## Status: MVP 0

| Capability | Where |
|---|---|
| Instrumentation SDK (`@trace.tool`, `@trace.model`, `@trace.validation`, `trace.run`, `record_read/record_write`, nested `trace.agent`) | `src/agentrace/sdk/` |
| Content-addressed artifact store (SHA-256) and SQLite metadata | `src/agentrace/storage/` |
| Workspace versioning (create / modify / delete / identical rewrite, unattributed changes) | `core/artifacts.py`, `sdk/tracer.py` |
| Typed dependency graph and bounded upstream/downstream slicing | `core/graph.py`, `core/queries.py` |
| Checkpoints before every tool call; isolated byte-exact restore; branching with revised instructions | `core/checkpoints.py`, `core/replay.py` |
| FastAPI backend with SSE live updates | `src/agentrace/server/` |
| Next.js dashboard (timeline, React Flow graph, inspector, slices, fork) | `frontend/` |
| LLM debugging tools and debugging agents (scripted baseline + Claude) | `src/agentrace/debugger/` |
| Deterministic faulty demo agent | `src/agentrace/demo/`, `examples/demo_agent.py` |
| Remote agents: trace sinks, `HttpSink`, ingest API with API keys, over Tailscale | `sdk/sinks/`, `ingest/`, `server/ingest_app.py` |
| Agents in the dashboard: create an agent, its API key and setup guide, per-agent workspaces; forks of remote runs run on the agent's machine (`agentrace worker`) | `server/agent_routes.py`, `sdk/worker.py`, `frontend/` |
| Accounts: Supabase Auth sign-in, per-user isolation, metadata in Supabase Postgres | `server/auth.py`, `server/access.py`, `storage/postgres.py`, `supabase/migrations/` |
| Diagnose from the dashboard: Claude finds a failed run's root cause through AgenTrace (read-only) and offers a prefilled fork from the checkpoint before it | `core/diagnoses.py`, `frontend/components/RunInsights.tsx` |
| Fork vs original: outcomes, files that ended differently, steps on each side | `core/compare.py` |
| Credential redaction before trace data leaves the agent (on by default) | `sdk/redact.py` |
| Deleting runs (with their forks) and reclaiming unused snapshots: `agentrace delete-run`, `agentrace gc` | `core/retention.py` |
| Evaluation: raw / raw + diffs / span tools + diffs (strongest existing approach) / AgenTrace debugging conditions, H1 suites, H2 recovery pilot | `debugger/raw_trace.py`, `debugger/span_tools.py`, `evaluation/` |

## Setup

Requirements: Python ≥ 3.11 (developed on 3.14) and Node ≥ 20 (developed on 22).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"            # SDK, server, test deps
pip install -e ".[llm]"            # optional: Anthropic SDK for the LLM debugger

cd frontend && npm install && cd ..
```

All runtime data (SQLite DB, blobs, forked workspaces, demo workspaces) is stored in `$AGENTRACE_HOME`, which defaults to `~/.agentrace`. Nothing is uploaded anywhere.

## Run

```bash
# Terminal 1: API on http://127.0.0.1:8000 (localhost only)
agentrace serve

# Terminal 2: dashboard on http://localhost:3000
cd frontend && npm run dev          # or: npm run build && npm start
```

If the API is not on the default URL, set `NEXT_PUBLIC_AGENTRACE_API`.

## Reproduce the failure-and-recovery demo

The demo agent is **deterministic and scripted, not an LLM**. Its planner deduplicates sales rows on `customer_id` instead of `order_id`. Customers legitimately place several orders, so 7 of 15 rows are dropped. Revenue is reported as $1481.80 instead of $2191.19, and a deterministic validator flags the report. A `summarize_catalog` step reads and writes unrelated files, which shows that slices exclude irrelevant work.

**In the dashboard**

1. Run `agentrace demo run` in a shell, or use **+ New run → sales-report-demo** in the runs panel on the left. The launched version is slowed to 1.5 s per step so you can watch it, and see the live section below.
2. The whole run fits on screen, and the inspector stays hidden until you click something. Click **validation failed →** in the top bar, or the hint at the bottom of the graph, to open the failed `validate_report` check.
3. Under **Trace dependencies**, click **↑ What led here**. The artifact slice `report.md ← write_report ← analysis.json ← compute_metrics ← deduped.csv ← deduplicate ← cleaned.csv ← clean_dataset ← sales.csv` is highlighted in the graph and the timeline. `summarize_catalog` is dimmed.
4. Click `#6 deduplicate` in the slice list. Expand **Inputs** to see `key: customer_id`, **Outputs** to see `rows_in 15 → rows_out 8`, and **File changes** to see the dropped rows. Sections start collapsed with a one-line preview.
5. Under **Fix from here** (the checkpoint captured immediately *before* #6), click **Restore & fork from here…**. Enter, for example, *"Deduplicate on order_id, not customer_id: customers can place multiple orders."* Then click **Fork & resume**.
6. The dashboard switches to the new branch, which shows *validation passed* ($2191.19). It re-ran only `deduplicate` onwards, and the earlier `cleaned.csv` was restored, not recomputed. The branch indicator links back to the original run, which still fails and is unchanged.

![Forked branch passing validation](docs/img/dashboard-forked.png)

The run's task, validations, final files and checkpoints are under **Run info**. **View** toggles model calls and context/sequential edges, and **Legend** explains the colours.

Layout:
- **Panels.** The right panel shows the timeline; opening a node swaps in the inspector. **←** next to the title, or **Esc**, goes back.
- **Resizing.** Drag either side panel's inner edge to resize it. Double-click the edge to reset its width.
- **Moving nodes.** Drag any node to move it. Moves are remembered per run, and **View → Reset layout** puts everything back.

**Headless (CLI)**

```bash
agentrace demo run                         # prints run_id and the failing validation
agentrace diagnose <run_id>                # scripted diagnosis via the LLM tool interface
agentrace fork <checkpoint_id> --instruction "Deduplicate on order_id, not customer_id."
agentrace runs                             # original + fork
python examples/demo_agent.py              # whole flow in one script
```

`agentrace demo recover <run_id>` is a *scripted* shortcut. It forks before `deduplicate` because the root cause is known by construction.

**With a real LLM debugger** (optional): run `pip install -e ".[llm]"`, set up credentials (`ANTHROPIC_API_KEY` or `ant auth login`), then:

```bash
agentrace diagnose <run_id> --mode llm                 # Claude (claude-opus-5-5) drives the same tools
agentrace diagnose <run_id> --mode llm --allow-fork    # also authorizes fork_checkpoint
```

The LLM debugger requests server-side refusal fallbacks (`fallbacks="default"`). Diagnoses are hypotheses with cited evidence, not verified causal conclusions.

## Live runs: watch, steer, stop

![Live run: steering message delivered before the deduplicate step](docs/img/dashboard-live-steer.png)

The **runs panel** on the left lists every run, grouped by project, with forks nested under their parent. Runs in progress are pinned under **Live now**. It refreshes every 2 s, so a run started anywhere appears, including an agent script in another terminal. **+ New run** starts one of the server's registered agents.

While a run is live:

- **The graph builds as events arrive.** New nodes fade in, and the view keeps the whole run in frame until you pan or zoom yourself. Click **Follow live** to resume. The timeline on the right follows the newest event.
- **Steer.** Type into the live bar. The message is queued and delivered to the agent **before its next model call**. It then appears as an indigo **YOU** node above that model call, linked by a `STEERED` edge.
  - Try it on the demo: launch it and send *"deduplicate on order_id, not customer_id"* before step #6. The run then passes validation without a fork.
- **Stop.** The agent stops at its next traced step, after the current call finishes. The run ends as `stopped`, with every checkpoint kept, so you can still fork from it.

Forking from a checkpoint in the dashboard also runs the new branch live.

## Real model: Qwen tool-calling harness

`tests/qwen_harness/` is a minimal CS2680-style tool-calling harness for an open-source Qwen model, served locally by `mlx_lm.server`, with every step traced by the SDK. It includes a real-model fork. See [`tests/qwen_harness/README.md`](tests/qwen_harness/README.md).

```bash
pip install -e ".[dev,harness]"
mlx_lm.server --model mlx-community/Qwen3-4B-Instruct-2507-4bit --port 8080
python -m tests.qwen_harness.run_demo
AGENTRACE_ADAPTER_MODULES=tests.qwen_harness.harness agentrace serve   # dashboard can fork Qwen runs
```

## Instrumenting your own agent

```python
from agentrace import AgenTrace

trace = AgenTrace(project="my-agent", workspace="./workspace")

@trace.tool
def read_file(path):
    trace.record_read(path)               # reads must be declared
    return (trace.workspace / path).read_text()

@trace.tool
def write_file(path, content):
    trace.record_write(path)              # optional: also captures identical rewrites
    (trace.workspace / path).write_text(content)

@trace.model
def call_model(messages): ...

with trace.run(task="Generate a report", adapter=agent, adapter_name="my-agent"):
    agent.run()
```

- Writes are observed by diffing the workspace around each tool call. Reads are recorded only when declared.
- To make runs forkable, implement `AgentAdapter` (`save_state`, `restore_state`, `resume(instruction)`). Then register a factory with `agentrace.core.replay.register_adapter(name, factory)` in the process that performs forks. The API server registers the demo adapter, and it also imports any modules listed in `AGENTRACE_ADAPTER_MODULES`.
- For anything a decorator doesn't fit, use direct instrumentation: `with trace.event(EventType.TOOL_CALL, "name", inputs) as ev: ...`.
- **Where traces go.** Everything the tracer records goes through one *sink*. By default that is the local store in `$AGENTRACE_HOME` (`LocalSink`). With `AGENTRACE_API_URL` and `AGENTRACE_API_KEY` set, it is a remote server instead (`HttpSink`; see "Remote agents" below). You can also pass one explicitly: `AgenTrace(..., sink=...)`. To send traces somewhere new, implement the small `agentrace.TraceSink` interface.
- **Steering and stopping from the dashboard.** Before each model call, add queued messages to your agent's context:

  ```python
  for text in trace.take_steering():
      messages.append({"role": "user", "content": text})
  ```

  Stop requests need no code: the next traced step raises `RunStopped`, which `trace.run` absorbs. It's a `BaseException`, so `except Exception` won't swallow it. To start your agent from the dashboard, register a launcher with `agentrace.core.launchers.register_launcher(name, description, fn(store, run_id))` in a module listed in `AGENTRACE_ADAPTER_MODULES`.

## Accounts: sign in, each user's own agents and runs

With `AGENTRACE_SUPABASE_URL` and `AGENTRACE_DATABASE_URL` set for the server, and the Supabase keys in `frontend/.env.local`, people create an account and sign in to the dashboard. Each user sees only their own agents, runs and logs, which are stored in Supabase Postgres. `agentrace import-local --user <email>` copies existing local data into an account. See [`docs/accounts.md`](docs/accounts.md).

## Remote agents: API keys over Tailscale

Other people's agents can send their runs to your server. Their agent runs on their machine, and you watch, steer and stop it in your dashboard. See [`docs/remote-agents.md`](docs/remote-agents.md) for the full guide.

```bash
# you
agentrace serve --ingest-host tailscale              # ingest API on your Tailscale IP:8001
# then in the dashboard: New agent -> API key (shown once) + a setup guide for that agent

# the agent owner: no code change beyond the usual instrumentation
export AGENTRACE_API_URL=http://<your-tailscale-ip>:8001
export AGENTRACE_API_KEY=at_live_…
python my_agent.py                                   # or: python examples/remote_agent.py --project <project>
agentrace worker --adapter-module my_agent           # optional: runs forks you start from the dashboard
```

- **Agents in the dashboard.** The home page lists your agents. Each has its own API key and setup guide, and a workspace that fills with its runs once the first one arrives.

- The dashboard API stays on `127.0.0.1`. Only the key-protected ingest API is exposed, and only to your tailnet.
- Each key belongs to one project and cannot touch other projects' runs or your local runs.
- The SDK sends in the background. It buffers to disk when your server is unreachable, so the agent is never held up, and `agentrace sync` sends what was saved.
- Remote runs can be inspected, steered and stopped like local ones. **Forks** of them run on the agent's machine: the dashboard queues a job, and the agent's `agentrace worker` runs it with the agent's own code.

## Tests and build

```bash
pytest                                  # 207 tests (+ opt-in: live Qwen, Postgres via AGENTRACE_TEST_DATABASE_URL); remote-agent tests use a localhost server
cd frontend && npm run build            # type-checks and builds the dashboard
```

## Repository layout

```text
src/agentrace/
  models.py            Pydantic data model (Run, Event, ArtifactVersion, Edge, Checkpoint, Manifest)
  sdk/                 tracer, adapter protocol, bounded JSON serialization
  sdk/sinks/           where traces go: LocalSink (SQLite) or HttpSink (remote server, with spool)
  ingest/              remote ingest wire protocol + batch service (API-key ownership checks)
  storage/             SQLite database, blob store, AGENTRACE_HOME layout
  core/                workspace scanning, graph + slicing, queries, checkpoints, replay/fork
  server/              dashboard API (routes, SSE), ingest API, `serve` (both listeners)
  debugger/            LLM tool specs + toolbox, scripted and LLM debugging agents
  demo/                deterministic faulty sales-report agent + seed workspace
  cli.py               `agentrace` command
frontend/              Next.js dashboard
examples/demo_agent.py headless end-to-end demo
examples/remote_agent.py the agent owner's side of a remote run
tests/                 pytest suite (unit, API, end-to-end)
evaluation/            H1/H2 evaluation: agent under test, recorded runs, harnesses, results (separate from the app)
docs/                  architecture, roadmap, progress log
```

## Documentation

- [`docs/architecture.md`](docs/architecture.md): components, data model, semantics, design decisions
- [`docs/roadmap.md`](docs/roadmap.md): MVP 1–5
- [`docs/progress.md`](docs/progress.md): commit-by-commit progress, decisions, limitations
- [`docs/remote-agents.md`](docs/remote-agents.md): API keys, Tailscale setup, security model, protocol
- [`docs/accounts.md`](docs/accounts.md): sign-in with Supabase Auth, per-user data in Supabase Postgres, schema, setup, importing local data
- [`evaluation/README.md`](evaluation/README.md): the H1 and H2 experiments and results; [`evaluation/REPRODUCE.md`](evaluation/REPRODUCE.md): how to reproduce them

## Known limitations (MVP 0)

- Only synchronous, single-threaded agents with one active run per tracer. Subagents are recorded but are not checkpointed or resumed independently.
- Writes are detected by re-hashing the whole workspace around every tool call (O(total bytes)). Reads are visible only when declared. Shell commands and subprocesses are not traced.
- `INVOKED` and `TOOL_RESULT` edges follow an agent-loop convention rather than observed data flow, and are excluded from default slices.
- Only adapter-managed agent state and regular workspace files are restored. Empty directories are not versioned. External side effects (APIs, databases, processes) are not. Symlinks are skipped.
- A fork resumes the whole remaining plan. It does not do selective recovery that preserves independent downstream work (MVP 4). Testing a diagnosis by forking (MVP 3) is a manual step: the dashboard prefills the fork, the user starts it and compares.
- The demo's planner and the scripted debugger are deterministic stand-ins. Only `--mode llm` exercises a real model.
- Live updates poll SQLite every 0.5 s through SSE, and the runs panel polls every 2 s.
- Steering and stop take effect only at the agent's next step boundary. A long model call finishes first.
- If an agent's process dies without closing its run, the run stays `running`. Stop requests to it are queued but never delivered.
- Runs launched from the dashboard, and dashboard forks, run in background threads inside the API server. They don't survive a server restart.
- The dashboard API has no authentication. It binds to localhost and is meant for one person, on their own machine. Remote agents use the separate, key-protected ingest API (see [`docs/remote-agents.md`](docs/remote-agents.md) for its limits: no rate limiting, single-user dashboard).
