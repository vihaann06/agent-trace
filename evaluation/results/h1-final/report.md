# H1 results: raw trace vs raw trace + file diffs vs AgenTrace

Debugger: Claude Opus 5.5 (reasoning effort high), read-only, one diagnosis per case and condition. Agent under test: a coding agent on Qwen3.6-35B-A3B. Ground truth comes from the harness, outside the trace. Intervals are 95% Wilson; p-values are exact McNemar on the paired cases.


## Suite A: short runs, mixed failures (10 runs, 5-8 agent steps, 14-21 events)

Natural agent mistakes (an unstated requirement) and tool faults that leave evidence in the trace (a corrupted write, a stale read).

| Condition | Correct step | Mechanism right (judge) | High confidence | Correct when high-confidence | Avg cost | Avg input tokens | Avg turns | Avg time |
|---|---|---|---|---|---|---|---|---|
| Raw trace | 9/10 (90%, CI 60-98) | 10/10 yes, 0 partial | 2/10 | 2/2 | $0.069 | 10,999 | 1.1 | 13s |
| Raw trace + file diffs | 7/10 (70%, CI 40-89) | 8/10 yes, 2 partial | 5/10 | 5/5 | $0.060 | 10,326 | 1.0 | 10s |
| AgenTrace | 10/10 (100%, CI 72-100) | 10/10 yes, 0 partial | 9/10 | 9/9 | $0.193 | 40,688 | 5.3 | 18s |

| Comparison | Both right | Only first right | Only second right | Both wrong | Exact McNemar p |
|---|---|---|---|---|---|
| AgenTrace vs Raw trace + file diffs | 7 | 3 | 0 | 0 | 0.25 |
| AgenTrace vs Raw trace | 9 | 1 | 0 | 0 | 1 |
| Raw trace + file diffs vs Raw trace | 7 | 0 | 2 | 1 | 0.5 |

| Task | Kind | Cases | Raw trace | Raw trace + file diffs | AgenTrace |
|---|---|---|---|---|---|
| sales-summary | agent mistake | 3 | 2/3 | 2/3 | 3/3 |
| fx-rates | tool fault | 3 | 3/3 | 3/3 | 3/3 |
| shipping-fee | tool fault | 2 | 2/2 | 0/2 | 2/2 |
| cart-discount | agent mistake | 2 | 2/2 | 2/2 | 2/2 |


## Suite B: long runs, silent side effects (28 runs, 41-63 agent steps, 85-129 events)

8-ticket sessions. One tool call silently changed a file it was not about (a test run rewrote a settings file; an edit of one module restored another). Its result says nothing. Each case is kept only if the run passes with that file restored. These cases target what a plain trace cannot show, so the raw-trace column is a floor, and the raw + diffs column is the fair baseline.

| Condition | Correct step | Mechanism right (judge) | High confidence | Correct when high-confidence | Avg cost | Avg input tokens | Avg turns | Avg time |
|---|---|---|---|---|---|---|---|---|
| Raw trace | 0/28 (0%, CI 0-12) | 1/28 yes, 27 partial | 1/28 | 0/1 | $0.374 | 81,600 | 1.1 | 23s |
| Raw trace + file diffs | 28/28 (100%, CI 88-100) | 28/28 yes, 0 partial | 28/28 | 28/28 | $0.371 | 85,086 | 1.1 | 14s |
| AgenTrace | 28/28 (100%, CI 88-100) | 28/28 yes, 0 partial | 27/28 | 27/27 | $0.142 | 77,218 | 7.1 | 24s |

| Comparison | Both right | Only first right | Only second right | Both wrong | Exact McNemar p |
|---|---|---|---|---|---|
| AgenTrace vs Raw trace + file diffs | 28 | 0 | 0 | 0 | 1 |
| AgenTrace vs Raw trace | 0 | 28 | 0 | 0 | 7.5e-09 |
| Raw trace + file diffs vs Raw trace | 0 | 28 | 0 | 0 | 7.5e-09 |

| Task | Kind | Cases | Raw trace | Raw trace + file diffs | AgenTrace |
|---|---|---|---|---|---|
| warehouse | silent side effect | 14 | 0/14 | 14/14 | 14/14 |
| billing | silent side effect | 14 | 0/14 | 14/14 | 14/14 |


## Both suites together (38 runs)

| Condition | Correct step | Mechanism right (judge) | High confidence | Correct when high-confidence | Avg cost | Avg input tokens | Avg turns | Avg time |
|---|---|---|---|---|---|---|---|---|
| Raw trace | 9/38 (24%, CI 13-39) | 11/38 yes, 27 partial | 3/38 | 2/3 | $0.294 | 63,021 | 1.1 | 20s |
| Raw trace + file diffs | 35/38 (92%, CI 79-97) | 36/38 yes, 2 partial | 33/38 | 33/33 | $0.289 | 65,412 | 1.1 | 13s |
| AgenTrace | 38/38 (100%, CI 91-100) | 38/38 yes, 0 partial | 36/38 | 36/36 | $0.155 | 67,605 | 6.7 | 22s |

| Comparison | Both right | Only first right | Only second right | Both wrong | Exact McNemar p |
|---|---|---|---|---|---|
| AgenTrace vs Raw trace + file diffs | 35 | 3 | 0 | 0 | 0.25 |
| AgenTrace vs Raw trace | 9 | 29 | 0 | 0 | 3.7e-09 |
| Raw trace + file diffs vs Raw trace | 7 | 28 | 2 | 1 | 8.7e-07 |


## Notes

- Suite A was diagnosed before prompt caching was added, so its AgenTrace costs are uncached; in Suite B, multi-turn diagnoses read earlier turns from the prompt cache (a tenth of the price). Token counts are unaffected.
- raw_diffs diffs come from AgenTrace's recorded file versions, rendered as unified diffs per event (no ids, edges or read tracking); a git commit after every tool call gives the same.
- Suite B has two scenarios (14 runs each, fault at a random step between 18 and 37). Runs within a scenario are not independent, so read its numbers per scenario as well as pooled.
- The judge saw the true mechanism and one diagnosis at a time, in shuffled order, without the condition. Its verdicts and reasons are in judgments.jsonl.
- Diagnosis cost across all 114 diagnoses: $28.08.
