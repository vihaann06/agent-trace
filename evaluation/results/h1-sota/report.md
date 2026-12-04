# H1-SOTA: AgenTrace vs the strongest existing trace-debugging approach

Protocol: `evaluation/protocol-sota.md` (fixed before the runs). Debugger: Claude Opus 5.5, reasoning effort high, read-only. Agent under test: a coding agent on Qwen3.6-35B-A3B. Ground truth comes from the harness, outside the trace. Intervals: 95% Wilson (accuracy), 95% paired bootstrap (ratios). p-values: exact McNemar on paired cases.

Conditions, each adding one thing: **Raw trace** (conventional tracing, in the prompt) → **+ diffs** (each step's file changes, in the prompt) → **Span tools + diffs** (the same data as OpenTelemetry spans, through Alyx/Phoenix-style query tools: the strongest existing system) → **AgenTrace** (its dependency graph: which file version each step read and wrote, artifact versions, checkpoints).


## Suite B: long runs, silent side effects (28 runs, 41-63 agent steps) — primary

| Condition | Correct step | Mechanism right (judge) | Correct when high-confidence | Avg cost | Cost per correct | Avg time | Avg turns | Avg trace queries |
|---|---|---|---|---|---|---|---|---|
| Raw trace | 0/28 (0%, CI 0-12) | 1/28 yes, 27 partial | 0/1 | $0.374 | n/a | 23s | 1.1 | 0.0 |
| Raw trace + diffs | 28/28 (100%, CI 88-100) | 28/28 yes, 0 partial | 28/28 | $0.371 | $0.371 | 14s | 1.1 | 0.0 |
| Span tools + diffs (SOTA) | 28/28 (100%, CI 88-100) | 28/28 yes, 0 partial | 28/28 | $0.272 | $0.272 | 17s | 3.6 | 3.5 |
| AgenTrace | 28/28 (100%, CI 88-100) | 28/28 yes, 0 partial | 27/27 | $0.142 | $0.142 | 24s | 7.1 | 8.1 |

### Paired accuracy

| Comparison | Both right | Only first | Only second | Both wrong | Exact McNemar p |
|---|---|---|---|---|---|
| AgenTrace vs Span tools + diffs (SOTA) | 28 | 0 | 0 | 0 | 1 |
| Span tools + diffs (SOTA) vs Raw trace + diffs | 28 | 0 | 0 | 0 | 1 |
| AgenTrace vs Raw trace + diffs | 28 | 0 | 0 | 0 | 1 |
| AgenTrace vs Raw trace | 0 | 28 | 0 | 0 | 7.5e-09 |
| Span tools + diffs (SOTA) vs Raw trace | 0 | 28 | 0 | 0 | 7.5e-09 |

### Cost and effort, paired

- AgenTrace / Span tools + diffs (SOTA), cost: **0.52x** (95% CI 0.48-0.57, 28 paired cases)
- AgenTrace / Span tools + diffs (SOTA), input tokens: **0.64x** (95% CI 0.55-0.75, 28 paired cases)
- AgenTrace / Span tools + diffs (SOTA), output tokens: **1.69x** (95% CI 1.53-1.86, 28 paired cases)
- AgenTrace / Span tools + diffs (SOTA), time: **1.43x** (95% CI 1.27-1.62, 28 paired cases)
- AgenTrace / Span tools + diffs (SOTA), turns: **1.96x** (95% CI 1.78-2.15, 28 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, cost: **0.73x** (95% CI 0.64-0.83, 28 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, input tokens: **1.41x** (95% CI 1.22-1.61, 28 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, output tokens: **0.96x** (95% CI 0.86-1.08, 28 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, time: **1.20x** (95% CI 1.08-1.33, 28 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, turns: **3.29x** (95% CI 2.88-3.69, 28 paired cases)

### One level deeper: where the tokens go

| Condition | Input tokens (all turns) | of which cached | Output tokens | Input tokens per turn | Est. cost: uncached input / cached input / output | Billed |
|---|---|---|---|---|---|---|
| Raw trace | 81,600 | 0 | 1,967 | 72,931 | $0.326 / $0.000 / $0.039 | $0.374 |
| Raw trace + diffs | 85,086 | 0 | 1,139 | 76,812 | $0.340 / $0.000 / $0.023 | $0.371 |
| Span tools + diffs (SOTA) | 120,160 | 72,749 | 1,094 | 32,393 | $0.190 / $0.029 / $0.022 | $0.272 |
| AgenTrace | 77,218 | 57,951 | 1,853 | 10,595 | $0.077 / $0.023 / $0.037 | $0.142 |

- Span tools + diffs (SOTA) (30 diagnoses with per-tool counts): calls per diagnosis by tool: get_span 1.3, get_trace_preview 1.0, jq 0.9, grep_json 0.4
- AgenTrace (2 diagnoses with per-tool counts): calls per diagnosis by tool: get_event 4.0, get_file_history 1.5, get_run_summary 1.0, get_diff 1.0, list_events 1.0

### By trace length

| Trace length | Cases | Raw trace: correct, avg cost, avg input tokens | Raw trace + diffs: correct, avg cost, avg input tokens | Span tools + diffs (SOTA): correct, avg cost, avg input tokens | AgenTrace: correct, avg cost, avg input tokens |
|---|---|---|---|---|---|
| under 55 agent steps | 14 | 0/14, $0.304, 66,175 | 14/14, $0.336, 74,972 | 14/14, $0.230, 89,609 | 14/14, $0.139, 71,075 |
| 55+ agent steps | 14 | 0/14, $0.445, 97,026 | 14/14, $0.407, 95,200 | 14/14, $0.313, 150,712 | 14/14, $0.144, 83,362 |


## Suite A: short runs, causes visible in the agent's steps (10 runs) — boundary condition

| Condition | Correct step | Mechanism right (judge) | Correct when high-confidence | Avg cost | Cost per correct | Avg time | Avg turns | Avg trace queries |
|---|---|---|---|---|---|---|---|---|
| Raw trace | 9/10 (90%, CI 60-98) | 10/10 yes, 0 partial | 2/2 | $0.069 | $0.076 | 13s | 1.1 | 0.0 |
| Raw trace + diffs | 7/10 (70%, CI 40-89) | 8/10 yes, 2 partial | 5/5 | $0.060 | $0.086 | 10s | 1.0 | 0.0 |
| Span tools + diffs (SOTA) | 9/10 (90%, CI 60-98) | 9/10 yes, 1 partial | 5/6 | $0.093 | $0.103 | 17s | 3.9 | 3.6 |
| AgenTrace | 10/10 (100%, CI 72-100) | 10/10 yes, 0 partial | 9/9 | $0.193 | $0.193 | 18s | 5.3 | 6.6 |

### Paired accuracy

| Comparison | Both right | Only first | Only second | Both wrong | Exact McNemar p |
|---|---|---|---|---|---|
| AgenTrace vs Span tools + diffs (SOTA) | 9 | 1 | 0 | 0 | 1 |
| Span tools + diffs (SOTA) vs Raw trace + diffs | 7 | 2 | 0 | 1 | 0.5 |
| AgenTrace vs Raw trace + diffs | 7 | 3 | 0 | 0 | 0.25 |
| AgenTrace vs Raw trace | 9 | 1 | 0 | 0 | 1 |
| Span tools + diffs (SOTA) vs Raw trace | 9 | 0 | 0 | 1 | 1 |

### Cost and effort, paired

- AgenTrace / Span tools + diffs (SOTA), cost: **2.09x** (95% CI 1.87-2.43, 10 paired cases)
- AgenTrace / Span tools + diffs (SOTA), input tokens: **1.38x** (95% CI 1.10-1.80, 10 paired cases)
- AgenTrace / Span tools + diffs (SOTA), output tokens: **1.31x** (95% CI 1.16-1.47, 10 paired cases)
- AgenTrace / Span tools + diffs (SOTA), time: **1.08x** (95% CI 0.88-1.33, 10 paired cases)
- AgenTrace / Span tools + diffs (SOTA), turns: **1.36x** (95% CI 1.16-1.63, 10 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, cost: **1.54x** (95% CI 1.45-1.65, 10 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, input tokens: **2.86x** (95% CI 2.31-3.56, 10 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, output tokens: **1.25x** (95% CI 1.09-1.45, 10 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, time: **1.70x** (95% CI 1.49-1.96, 10 paired cases)
- Span tools + diffs (SOTA) / Raw trace + diffs, turns: **3.90x** (95% CI 3.50-4.30, 10 paired cases)

### One level deeper: where the tokens go

| Condition | Input tokens (all turns) | of which cached | Output tokens | Input tokens per turn | Est. cost: uncached input / cached input / output | Billed |
|---|---|---|---|---|---|---|
| Raw trace | 10,999 | 0 | 1,233 | 9,942 | $0.044 / $0.000 / $0.025 | $0.069 |
| Raw trace + diffs | 10,326 | 0 | 937 | 10,326 | $0.041 / $0.000 / $0.019 | $0.060 |
| Span tools + diffs (SOTA) | 29,508 | 16,015 | 1,174 | 7,489 | $0.054 / $0.006 / $0.023 | $0.093 |
| AgenTrace | 40,688 | 0 | 1,532 | 7,614 | $0.163 / $0.000 / $0.031 | $0.193 |

- Span tools + diffs (SOTA) (10 diagnoses with per-tool counts): calls per diagnosis by tool: jq 2.0, get_trace_preview 1.0, grep_json 0.3, get_span 0.3


## Repeat trials (suite B, budget-limited, pre-drawn case order)

| Condition | Cases repeated | Correct, trial 1 | Correct, trial 2 | Same step named both times | Cost trial 1 / trial 2 (mean) | Cost spread (mean abs. difference between trials) |
|---|---|---|---|---|---|---|
| Span tools + diffs (SOTA) | 2 | 2/2 | 2/2 | 2/2 | $0.222 / $0.235 | $0.015 |
| AgenTrace | 2 | 2/2 | 2/2 | 2/2 | $0.138 / $0.155 | $0.017 |


## Both suites (38 runs, trial 1)

| Condition | Correct step | Mechanism right (judge) | Correct when high-confidence | Avg cost | Cost per correct | Avg time | Avg turns | Avg trace queries |
|---|---|---|---|---|---|---|---|---|
| Raw trace | 9/38 (24%, CI 13-39) | 11/38 yes, 27 partial | 2/3 | $0.294 | $1.241 | 20s | 1.1 | 0.0 |
| Raw trace + diffs | 35/38 (92%, CI 79-97) | 36/38 yes, 2 partial | 33/33 | $0.289 | $0.314 | 13s | 1.1 | 0.0 |
| Span tools + diffs (SOTA) | 37/38 (97%, CI 87-100) | 37/38 yes, 1 partial | 33/34 | $0.225 | $0.231 | 17s | 3.7 | 3.6 |
| AgenTrace | 38/38 (100%, CI 91-100) | 38/38 yes, 0 partial | 36/36 | $0.155 | $0.155 | 22s | 6.7 | 7.7 |

| Comparison | Both right | Only first | Only second | Both wrong | Exact McNemar p |
|---|---|---|---|---|---|
| AgenTrace vs Span tools + diffs (SOTA) | 37 | 1 | 0 | 0 | 1 |

- AgenTrace / Span tools + diffs (SOTA), cost: **0.69x** (95% CI 0.59-0.83, 38 paired cases)
- AgenTrace / Span tools + diffs (SOTA), input tokens: **0.70x** (95% CI 0.61-0.81, 38 paired cases)
- AgenTrace / Span tools + diffs (SOTA), output tokens: **1.59x** (95% CI 1.45-1.73, 38 paired cases)
- AgenTrace / Span tools + diffs (SOTA), time: **1.34x** (95% CI 1.20-1.50, 38 paired cases)
- AgenTrace / Span tools + diffs (SOTA), turns: **1.79x** (95% CI 1.63-1.97, 38 paired cases)


## Reading the results

Written after the runs; the numbers above are produced by this script from the recorded diagnoses.

- **Accuracy is a tie with the strongest baseline.** On long runs both reach 28/28. Once the file changes are in the trace, the strongest existing approach finds silent side effects as well as AgenTrace does. The accuracy gap is against conventional tracing (raw trace: 0/28), and it comes from the file-change data, not from AgenTrace's tools.
- **AgenTrace is about half the cost on long runs (pre-registered primary hypothesis: holds).** One level down: span tools start with a whole-trace preview (about 20k tokens, Alyx's design) and re-read it on every later turn, about 32k input tokens per turn. AgenTrace's queries return small, targeted results (about 11k input tokens per turn), so it can take twice the turns and still read 36% fewer tokens and pay 48% less. The gap grows with trace length (55+ steps: $0.31 vs $0.14 per diagnosis).
- **AgenTrace is slower and writes more.** 1.4x the wall time and 1.7x the output tokens on long runs: more turns, each with its own reasoning. If latency matters more than cost, span tools are faster.
- **Boundary condition: on short runs AgenTrace has no cost advantage.** Short traces fit in one preview, so span tools need fewer, cheaper turns (AgenTrace read 1.38x the input tokens). Its suite-A diagnoses also ran before prompt caching was added, which inflates its billed short-run cost (2.09x); the token ratio is the fair comparison there. Accuracy: 10/10 vs 9/10 (p = 1).
- **Querying vs pasting the same data (span tools vs raw + diffs):** 0.73x the cost on long runs, but 1.5x on short runs, where pasting the whole trace is cheaper than any tool loop.

## Limits

- The span-tools baseline is a reproduction from Arize's public description of Alyx (tool names, preview, output caps) and Phoenix's span access, not their code or prompts. The file-diff span events are instrumentation a team would have to add; out of the box these platforms record no file state (that configuration is the raw-trace row).
- One trial per case and condition in the main comparison. Repeat trials were budget-limited to the first 2 cases of the pre-drawn order (both conditions gave the same answer both times; cost varied by about $0.02). Run-to-run variation is therefore only lightly measured.
- Two task families in suite B (warehouse, billing; 14 runs each, fault at a random step), which are not independent within a family. Suite A is small (10 runs).
- Ceiling effects: with both at 28/28, the suites cannot separate their accuracy. Harder cases (several interacting side effects, stale reads in long runs) would be needed to test whether the graph helps accuracy, not just cost.

Diagnosis cost across all 156 diagnoses in this report: $37.40 (billed by OpenRouter).
