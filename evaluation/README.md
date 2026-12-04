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
