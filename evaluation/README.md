# Evaluation (planned, MVP 2+)

The evaluation suite is not implemented in MVP 0. This file records the plan and the hooks that already exist, so experiments can be added without refactoring.

## Hypotheses

- **H1 (diagnosis).** Explicit artifact-level dependencies reduce the cost of correctly identifying root causes in failed executions, compared with conventional trace inspection.
- **H2 (recovery).** Dependency-guided recovery reduces recovery cost by preserving useful work and avoiding unnecessary re-execution.

## Hooks already in place

| Need | Existing mechanism |
|---|---|
| The two H1 conditions | `LLMDebugger(condition="graph")`: AgenTrace's tools (dependency slices, file history, diffs). `LLMDebugger(condition="raw")`: no trace tools; the run's **raw trace** (`agentrace.debugger.raw_trace`: task, status and ordered events with inputs, outputs and errors) goes in the prompt. That's what conventional tracing shows, with no artifact versions, reads/writes, edges, diffs, checkpoints or fork lineage. Both submit the same `Diagnosis` (the raw one without artifact or checkpoint fields), scored on `root_cause_event_id`. CLI: `agentrace diagnose RUN --mode llm --condition raw\|graph`; see what the raw condition sees with `agentrace raw-trace RUN`. |
| Events inspected / fraction of trace | `DebugToolbox.metrics.inspected_event_ids`, `DiagnosisMetrics.fraction_inspected` (1.0 in the raw condition, where the whole trace is shown; `response_chars` is then the trace's size) |
| Tool calls, response size | `DebugToolbox.log`, `DebugToolbox.metrics` |
| Tokens and turns | `DiagnosisMetrics.input_tokens/output_tokens/turns` (LLM mode) |
| Structured, comparable output | `Diagnosis` (root cause, evidence, affected artifacts, checkpoint, confidence) |
| Ground truth for a failure | deterministic validators recorded as `validation` events; known root cause per case |
| Recovery execution | `fork_from_checkpoint` (gated in the toolbox by `allow_fork`) |
| Recovery cost | events / tool calls in the fork vs the original run (`get_run_summary`) |
| Baseline that needs no model | `ScriptedDebugger` |

## Planned harness (not yet written)

`evaluation/run_diagnosis.py`:

1. For each case: load the recorded run and its ground-truth root-cause event.
2. For each condition (raw tools vs graph tools) and model, run `LLMDebugger` with a fresh `DebugToolbox`.
3. Record correctness (exact event match, or within a tolerance window), metrics and cost.

`evaluation/run_recovery.py`:

1. Compare a full restart, a fork from the recommended checkpoint, and (MVP 4) selective recovery.
2. Record validator pass rate, re-executed events and tool calls, and tokens.

Cases: 30 failed executions (10 tuning, 20 held out), mostly from the MVP 1 coding-agent integration.

## Long-horizon suite (silent side effects)

`~/coding-agent-demo/eval/cases-long.jsonl`: 28 failed runs of the demo coding agent (Qwen3.6-35B-A3B)
on two 8-ticket sessions (`warehouse`, `billing`; 41-63 agent steps, 85-129 events per run). In each
run one tool call silently changed a file it was not about: a `run_tests` that rewrote
`warehouse/config.py`, or an `edit_file` of one module that restored `billing/money.py` to its
original content. The tool's result says nothing; only the workspace changed. A case is kept only
when the run passes with that file restored (so the side effect is the sole cause).

    python evaluation/run_diagnosis.py --cases ~/coding-agent-demo/eval/cases-long.jsonl \
        --out evaluation/results/h1-long-2026-12-04 --workers 2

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
    python evaluation/run_diagnosis.py --cases ~/coding-agent-demo/eval/cases-long.jsonl \
        --conditions span_diffs --workers 3 --out evaluation/results/h1-sota/long-t1
    python evaluation/run_diagnosis.py --cases evaluation/results/h1-sota/repeat-order.jsonl \
        --conditions graph,span_diffs --min-credit 0.75 --out evaluation/results/h1-sota/long-t2
    python evaluation/analyze_sota.py      # -> evaluation/results/h1-sota/report.md

Result: accuracy tie (long runs 28/28 each; all 38: 38/38 vs 37/38, p = 1); AgenTrace 0.52x the
cost on long runs (95% CI 0.48-0.57) because its targeted queries read about 11k input tokens per
turn against about 32k for span tools' whole-trace preview, but 1.4x the wall time; no cost
advantage on short runs (boundary condition).
