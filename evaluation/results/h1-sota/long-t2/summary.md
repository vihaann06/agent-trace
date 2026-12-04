# H1 diagnosis evaluation: raw trace vs AgenTrace

Model: `claude-opus-5-5` · 28 failed runs · 2 conditions · 1 trial(s) each · 2026-12-04

A diagnosis is **correct** when its root-cause event is one of the case's accepted events: the injected fault's event (tool faults), or the write that introduced the faulty code or the model call that issued it (agent mistakes). **Exact** means the labelled event itself.


## Overall

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| graph | 2/2 (100%) | 2/2 | $0.155 | 82,117 | 2,006 | 7.0 | 8.5 | 25s | 0 |
| span_diffs | 2/2 (100%) | 2/2 | $0.235 | 92,126 | 1,372 | 3.5 | 3.5 | 17s | 0 |

## silent_side_effect

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| graph | 2/2 (100%) | 2/2 | $0.155 | 82,117 | 2,006 | 7.0 | 8.5 | 25s | 0 |
| span_diffs | 2/2 (100%) | 2/2 | $0.235 | 92,126 | 1,372 | 3.5 | 3.5 | 17s | 0 |

## Per case

| Case | Root cause (truth) | graph | span_diffs |
|---|---|---|---|
| billing-12 | #66 edit_file billing/invoice.py | ✓ #66 edit_file billing/invoice.py | ✓ #66 edit_file billing/invoice.py |
| billing-08 | #46 edit_file billing/tax.py | ✓ #46 edit_file billing/tax.py | ✓ #46 edit_file billing/tax.py |

Total cost: $0.78 over 4 diagnoses.
