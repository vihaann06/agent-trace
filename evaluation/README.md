# Evaluation

Does AgenTrace's artifact-level dependency graph make debugging and recovering a failed agent
cheaper? This folder holds the whole evaluation: the agent that produced the failures, the
recorded runs, the harnesses, the raw results and the reports. To rerun any of it, see
[`REPRODUCE.md`](REPRODUCE.md). None of it is part of the AgenTrace app: the app's code is in
`src/` and `frontend/`, and its tests in `tests/`.

## Hypotheses

- **H1 (diagnosis).** Explicit artifact-level dependencies reduce the cost of correctly identifying root causes in failed executions, compared with conventional trace inspection.
- **H2 (recovery).** Dependency-guided recovery reduces recovery cost by preserving useful work and avoiding unnecessary re-execution.

## What is where

| Path | What |
|---|---|
| [`coding_agent_demo/`](coding_agent_demo/) | The agent under test (Qwen3.6-35B-A3B via OpenRouter, tools confined to a workspace), its 7 tasks with hidden acceptance tests, fault injection, the case collector and the H2 recovery runner |
| `coding_agent_demo/eval/cases.jsonl`, `cases-long.jsonl` | The 10 short and 28 long failed runs, each with its ground-truth root cause (computed by the harness, outside the trace) |
| [`data/eval-runs.tar.gz`](data/README.md) | The 83 recorded runs the results refer to (the 38 failures and the H2 recoveries) |
| `run_diagnosis.py` | H1 harness: one diagnosis per case and condition, scored on the root-cause event |
| `analyze.py`, `analyze_sota.py`, `analyze_h2.py` | Paired statistics (exact McNemar, Wilson and bootstrap intervals), the blind mechanism judge, the reports |
| `export_runs.py` | Builds `data/` from an AgenTrace data directory, and checks the debugger sees identical inputs in both |
| [`protocol-sota.md`](protocol-sota.md) | Pre-registered protocol for the comparison with the strongest existing approach |
| `results/` | Raw results, judgments and reports (`h1-sota/report.md` is the headline) |
| `plot_results.py`, [`figures/`](figures/results_summary.md) | Figures for H1 and H2 (PNG and SVG) and `results_summary.md` with every number behind them, from the recorded results |

## Conditions (what the debugger is given)

The debugger is Claude Opus 5.5 (`LLMDebugger`, `src/agentrace/debugger/agent.py`). It submits a
structured `Diagnosis`, scored on `root_cause_event_id` against the case's accepted events.

| Condition | Input | Code |
|---|---|---|
| `raw` | The run's raw trace in the prompt: task, status and ordered events with inputs, outputs and errors. This is what conventional tracing shows. | `debugger/raw_trace.py` |
| `raw_diffs` | The raw trace plus each event's workspace file diffs, like a git commit after every step | `debugger/raw_trace.py` |
| `span_diffs` | The same data as OpenInference spans with file-change span events, through Alyx/Phoenix-style query tools | `debugger/span_tools.py` |
| `graph` | AgenTrace's tools: dependency slices, file history, diffs, artifacts, checkpoints | `debugger/tools.py` |

Metrics per diagnosis: correctness, turns, input and output tokens, OpenRouter-billed cost, wall
time, and the fraction of events inspected.

## Short suite

`coding_agent_demo/eval/cases.jsonl`: 10 failed runs on four small tasks. Some are natural agent
mistakes: an unstated requirement the agent missed (`sales-summary`, `cart-discount`). The others
are injected tool faults visible in the trace: a corrupted write (`fx-rates`) and a stale read
(`shipping-fee`). Results: `results/h1-2026-12-03/summary.md`.

## Long-horizon suite (silent side effects)

`coding_agent_demo/eval/cases-long.jsonl`: 28 failed runs of the demo coding agent (Qwen3.6-35B-A3B)
on two 8-ticket sessions (`warehouse`, `billing`; 41-63 agent steps, 85-129 events per run). In each
run one tool call silently changed a file it was not about: a `run_tests` that rewrote
`warehouse/config.py`, or an `edit_file` of one module that restored `billing/money.py` to its
original content. The tool's result says nothing; only the workspace changed. A case is kept only
when the run passes with that file restored (so the side effect is the sole cause).

    python evaluation/run_diagnosis.py --cases evaluation/coding_agent_demo/eval/cases-long.jsonl \
        --home $EVAL_HOME --out evaluation/results/h1-long-2026-12-04 --workers 2

These cases are built to exercise what AgenTrace records and a conventional trace does not (which
event changed which file), so they measure that capability, not general debugging ability.
Results: `evaluation/results/h1-long-2026-12-04/summary.md`.

## Final comparison (three conditions)

`raw_diffs` adds each event's workspace file diffs to the raw trace (a git commit after every
step): the same file changes AgenTrace records, without the graph. It is the fair baseline for
the long suite. `evaluation/analyze.py` pools both suites, runs a blind mechanism judge (Claude
Sonnet 5.5, condition hidden), and reports Wilson intervals and exact McNemar tests:
`evaluation/results/h1-final/report.md`.

## Against the strongest existing approach (four conditions)

`evaluation/protocol-sota.md` fixes the question, conditions, hypotheses, tests and stopping rule
before the runs. The new condition, `span_diffs` (`src/agentrace/debugger/span_tools.py`), gives the
debugger the run as OpenInference spans with a `workspace.file_changed` span event per changed file,
through Alyx/Phoenix-style tools (`get_trace_preview`, `grep_json`, `jq`, `get_span`). The four
conditions form an ablation ladder: raw → + file diffs → + query tools → + AgenTrace's graph.

    pip install -e '.[eval]'
    python evaluation/run_diagnosis.py --cases evaluation/coding_agent_demo/eval/cases-long.jsonl \
        --home $EVAL_HOME --conditions span_diffs --workers 3 --out evaluation/results/h1-sota/long-t1
    python evaluation/run_diagnosis.py --cases evaluation/results/h1-sota/repeat-order.jsonl \
        --home $EVAL_HOME --conditions graph,span_diffs --min-credit 0.75 --out evaluation/results/h1-sota/long-t2
    python evaluation/analyze_sota.py      # -> evaluation/results/h1-sota/report.md

Result: accuracy tie (long runs 28/28 each; all 38: 38/38 vs 37/38, p = 1); AgenTrace 0.52x the
cost on long runs (95% CI 0.48-0.57) because its targeted queries read about 11k input tokens per
turn against about 32k for span tools' whole-trace preview, but 1.4x the wall time; no cost
advantage on short runs (boundary condition).

These are the commands as they were run. `$EVAL_HOME` is the extracted `data/eval-runs.tar.gz`
(see [`REPRODUCE.md`](REPRODUCE.md)). Rerunning them with the recorded `--out` folders would
overwrite the recorded results, so use new folders.

## H2 pilot (recovery)

`coding_agent_demo/coding_agent/recover.py` recovers 10 of the failed runs (8 long, 2 short),
twice per arm, with the same instruction written from AgenTrace's correct diagnosis of each run:

- an informed restart: the agent from scratch on a fresh repository;
- an AgenTrace fork: from the checkpoint just before the diagnosed root cause, resumed by the agent's worker.

`analyze_h2.py` writes `results/h2-pilot/report.md`. On long runs, the fork recovered 14 of 14
and the restart 14 of 15, at 0.66x the estimated cost (95% CI 0.56-0.79) and 0.55x the model
calls. This is a pilot (10 runs). Selective recovery wasn't tested.
