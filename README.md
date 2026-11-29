# AgenTrace

A dependency-aware, artifact-aware time-travel debugger for AI agents. This is a research prototype for Harvard CS2680 (Modern AI Systems).

AgenTrace records what an agent does: model calls, tool calls, subagents and validations. It also records every version of every workspace file those actions produce. It connects the two with typed, evidence-labelled dependency edges. From a failing output you can walk upstream to a likely root cause. You can then restore the agent state and the workspace from the checkpoint before that event into an isolated branch, give a revised instruction, and resume. The original branch is preserved, and both stay inspectable.

The research question is whether explicit artifact-level dependencies reduce the cost of diagnosis (H1) and recovery (H2), compared with conventional trace inspection and full restarts. See [`docs/roadmap.md`](docs/roadmap.md) and [`evaluation/README.md`](evaluation/README.md).

![Dashboard: upstream slice from the failed validation, root cause selected](docs/img/dashboard-root-cause.png)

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
- **Steering and stopping from the dashboard.** Before each model call, add queued messages to your agent's context:

  ```python
  for text in trace.take_steering():
      messages.append({"role": "user", "content": text})
  ```

  Stop requests need no code: the next traced step raises `RunStopped`, which `trace.run` absorbs. It's a `BaseException`, so `except Exception` won't swallow it. To start your agent from the dashboard, register a launcher with `agentrace.core.launchers.register_launcher(name, description, fn(store, run_id))` in a module listed in `AGENTRACE_ADAPTER_MODULES`.

## Tests and build

```bash
pytest                                  # 73 tests (+1 opt-in live Qwen test), no network needed
cd frontend && npm run build            # type-checks and builds the dashboard
```

## Repository layout

```text
src/agentrace/
  models.py            Pydantic data model (Run, Event, ArtifactVersion, Edge, Checkpoint, Manifest)
  sdk/                 tracer, adapter protocol, bounded JSON serialization
  storage/             SQLite database, blob store, AGENTRACE_HOME layout
  core/                workspace scanning, graph + slicing, queries, checkpoints, replay/fork
  server/              FastAPI app, routes, SSE streaming
  debugger/            LLM tool specs + toolbox, scripted and LLM debugging agents
  demo/                deterministic faulty sales-report agent + seed workspace
  cli.py               `agentrace` command
frontend/              Next.js dashboard
examples/demo_agent.py headless end-to-end demo
tests/                 pytest suite (unit, API, end-to-end)
evaluation/            evaluation plan (MVP 2+)
docs/                  architecture, roadmap, progress log
```

## Documentation

- [`docs/architecture.md`](docs/architecture.md): components, data model, semantics, design decisions
- [`docs/roadmap.md`](docs/roadmap.md): MVP 1–5
- [`docs/progress.md`](docs/progress.md): commit-by-commit progress, decisions, limitations
- [`evaluation/README.md`](evaluation/README.md): planned H1/H2 experiments and the hooks already in place

## Known limitations (MVP 0)

- Only synchronous, single-threaded agents with one active run per tracer. Subagents are recorded but are not checkpointed or resumed independently.
- Writes are detected by re-hashing the whole workspace around every tool call (O(total bytes)). Reads are visible only when declared. Shell commands and subprocesses are not traced.
- `INVOKED` and `TOOL_RESULT` edges follow an agent-loop convention rather than observed data flow, and are excluded from default slices.
- Only adapter-managed agent state and regular workspace files are restored. Empty directories are not versioned. External side effects (APIs, databases, processes) are not. Symlinks are skipped.
- A fork resumes the whole remaining plan. It does not do selective recovery that preserves independent downstream work (MVP 4).
- The demo's planner and the scripted debugger are deterministic stand-ins. Only `--mode llm` exercises a real model.
- Live updates poll SQLite every 0.5 s through SSE, and the runs panel polls every 2 s.
- Steering and stop take effect only at the agent's next step boundary. A long model call finishes first.
- If an agent's process dies without closing its run, the run stays `running`. Stop requests to it are queued but never delivered.
- Runs launched from the dashboard, and dashboard forks, run in background threads inside the API server. They don't survive a server restart.
- There is no authentication. The server binds to localhost and is meant for local development only.
