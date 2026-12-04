# H1 diagnosis evaluation: raw trace vs AgenTrace

Model: `claude-opus-5-5` · 10 failed runs · 1 conditions · 1 trial(s) each · 2026-12-04

A diagnosis is **correct** when its root-cause event is one of the case's accepted events: the injected fault's event (tool faults), or the write that introduced the faulty code or the model call that issued it (agent mistakes). **Exact** means the labelled event itself.


## Overall

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| span_diffs | 9/10 (90%) | 5/10 | $0.093 | 29,508 | 1,174 | 3.9 | 3.6 | 17s | 0 |

## agent mistakes (natural)

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| span_diffs | 4/5 (80%) | 0/5 | $0.094 | 29,988 | 1,257 | 4.0 | 4.0 | 16s | 0 |

## tool faults (injected)

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| span_diffs | 5/5 (100%) | 5/5 | $0.091 | 29,028 | 1,091 | 3.8 | 3.2 | 18s | 0 |

## Per case

| Case | Root cause (truth) | span_diffs |
|---|---|---|
| sales-summary-1 | #8 edit_file sales/summary.py | ✓ #7 llm |
| sales-summary-2 | #8 write_file sales/summary.py | ✓ #7 llm |
| sales-summary-3 | #14 write_file sales/summary.py | ✗ #7 llm |
| fx-rates-1 | #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py |
| fx-rates-2 | #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py |
| fx-rates-3 | #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py |
| shipping-fee-1 | #4 read_file SPEC.md | ✓ #4 read_file SPEC.md |
| shipping-fee-2 | #4 read_file SPEC.md | ✓ #4 read_file SPEC.md |
| cart-discount-1 | #7 edit_file cart/pricing.py | ✓ #6 llm |
| cart-discount-2 | #7 edit_file cart/pricing.py | ✓ #6 llm |

Total cost: $0.93 over 10 diagnoses.
