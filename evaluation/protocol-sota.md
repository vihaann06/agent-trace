# Protocol: AgenTrace vs the strongest existing trace-debugging approach (H1-SOTA)

Fixed and committed before the main runs (2026-12-04). Anything below that changes after the runs
start is listed under "Deviations" at the end, with the reason.

## Question

Does AgenTrace help an LLM diagnose a failed agent run better or more cheaply than the strongest
existing way of giving an LLM a trace: OpenTelemetry spans behind trace-query tools, as in Arize's
Alyx / Phoenix, with the workspace's file diffs added to the trace?

## Conditions (an ablation ladder)

Same model, same task set, same scoring. Each step adds one thing.

| Condition | Data the debugger can see | Access | Adds |
|---|---|---|---|
| `raw` | events: inputs, outputs, status | whole trace in the prompt | (conventional tracing; the unmodified system) |
| `raw_diffs` | + each event's file diffs | whole trace in the prompt | the file-change data |
| `span_diffs` | the same data as `raw_diffs`, as OpenInference spans with a `workspace.file_changed` span event per changed file | query tools: `get_trace_preview`, `grep_json`, `jq`, `get_span` | query tools (the strongest existing system) |
| `graph` (AgenTrace) | + dependency edges, artifact versions, which file version each step read, checkpoints | AgenTrace's query tools | the dependency graph |

`raw_diffs` → `span_diffs` isolates query access to the same data; `span_diffs` → `graph` isolates
AgenTrace's graph. `span_diffs` reproduces Alyx's published toolset (tool names, the 100-character
string preview, the 10,000-character output cap with a "narrow your query" error) and Phoenix's
span access; see `src/agentrace/debugger/span_tools.py`. Alyx's planning tools (todo lists) are
left out: no condition has them.

## Fixed setup

- Debugger model: `claude-opus-5-5` (OpenRouter `anthropic/claude-opus-5.5`), reasoning effort
  high, max_tokens 16,000 per turn, at most 30 turns, read-only (no forking). Prompt caching from
  the second turn, as for the other tool-using condition.
- Prompts and tools: as in `src/agentrace/debugger/agent.py`, `tools.py`, `span_tools.py` at the
  commit that adds this file.
- Task set: the existing 38 failed runs, unchanged: suite A (10 short runs: natural agent mistakes
  and tool faults visible in the trace; `coding-agent-demo/eval/cases.jsonl`) and suite B (28 long
  runs, 41-63 agent steps: silent side effects; `cases-long.jsonl`). No case is added or removed.
- Scoring: a diagnosis is correct when its root-cause event is one of the case's accepted events
  (ground truth from the harness, outside the trace). Mechanism: the same blind judge as before
  (Claude Sonnet 5.5, temperature 0, same prompt), shown one diagnosis at a time without its
  condition.
- The `raw`, `raw_diffs` and `graph` diagnoses are the ones already recorded (2026-12-03/04, same
  model and prompts; the graph prompt and tools are unchanged since 2026-11-27). Only `span_diffs`
  is new in stage 1.

## Hypotheses and tests

- **H-cost (primary, suite B):** AgenTrace's diagnoses cost less than `span_diffs`'. Test: paired
  bootstrap (10,000 resamples over cases) of the ratio of mean cost, AgenTrace / span_diffs; the
  claim holds if the 95% interval is entirely below 1. Reported also for input tokens (independent
  of provider pricing and caching), output tokens and wall time.
- **H-accuracy (suite B):** AgenTrace's step accuracy is at least that of `span_diffs`. Exact
  McNemar test (two-sided) on the paired cases. Superiority is claimed only if p < 0.05. A tie is
  the expected result, because `raw_diffs` already reached 28/28 with the same data.
- **Boundary condition (suite A):** short runs whose cause is visible in the agent's own steps.
  No AgenTrace advantage is predicted there; whatever happens is reported.
- Secondary, reported for all four conditions: mechanism verdicts, high-confidence precision,
  cost per correct diagnosis, turns, tool calls (by tool), events inspected, time.

## Measuring one level deeper

Each diagnosis records input tokens, cached input tokens, output tokens, turns, tool calls by tool
name, events inspected and seconds (minus rate-limit waits). Cost is decomposed into uncached input,
cached input and output; tokens per turn are reported to separate "how much is read per step" from
"how many steps".

## Repeated trials (stage 2)

After stage 1, the long-suite cases are put in `random.Random(2026)` shuffled order and a second
trial of both `graph` and `span_diffs` is run for each case in turn, both conditions per case,
until the OpenRouter balance falls below $0.75. Reported: how often each condition names the same
step in both trials, accuracy in each trial, and the run-to-run spread of cost. The stopping rule
depends only on budget, not on results.

## Exclusions

A diagnosis that fails because of the provider (OpenRouter 402/429/5xx) is retried; one that still
cannot run is listed as lost, not scored. A diagnosis that runs and returns no answer is scored
wrong.

## Tuning disclosure

The AgenTrace prompt and tools were fixed on 2026-11-27, before any suite task existed
(2026-12-03). The `span_diffs` prompt and tools were written before running them on any suite case.
One smoke test ran on a failed run outside the suite (`run_6f4cd747001b4061`, a failed H2 restart
of billing-01), only to check the plumbing (3 tool calls, $0.24); nothing was changed after it.

## Kept for reproduction

`evaluation/results/h1-sota/`: config (model, commit, date), cases, one row per diagnosis
(prediction, explanation, tokens, cost, tool counts, time), judge verdicts, the report, and this
protocol. The runs themselves are in the AgenTrace store the cases point to.

## Deviations

- Stage 1 cost more than estimated ($8.54 for 38 diagnoses, against about $7.50), so stage 2 stopped
  under the stopping rule after the first 2 cases of the pre-drawn order (4 diagnoses).
- After the first report, two labelling bugs in `analyze_sota.py` were fixed (the trace-length
  table counted short-suite cases in its "Cases" column; the short-suite section listed tool counts
  from long-suite repeats). No diagnosis, score or statistic changed.
- The "Reading the results" and "Limits" sections of the report were written after the runs.
