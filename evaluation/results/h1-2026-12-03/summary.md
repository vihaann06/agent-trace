# H1 diagnosis evaluation: raw trace vs AgenTrace

Model: `claude-opus-5-5` · 10 failed runs · 3 conditions · 1 trial(s) each · 2026-12-04

A diagnosis is **correct** when its root-cause event is one of the case's accepted events: the injected fault's event (tool faults), or the write that introduced the faulty code or the model call that issued it (agent mistakes). **Exact** means the labelled event itself.


## Overall

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| raw | 9/10 (90%) | 5/10 | $0.069 | 10,999 | 1,233 | 1.1 | 0.0 | 13s | 0 |
| graph | 10/10 (100%) | 5/10 | $0.193 | 40,688 | 1,532 | 5.3 | 6.6 | 18s | 0 |
| raw_diffs | 7/10 (70%) | 3/10 | $0.060 | 10,326 | 937 | 1.0 | 0.0 | 10s | 0 |

## agent mistakes (natural)

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| raw | 4/5 (80%) | 0/5 | $0.060 | 10,406 | 942 | 1.0 | 0.0 | 10s | 0 |
| graph | 5/5 (100%) | 0/5 | $0.184 | 37,332 | 1,715 | 5.0 | 6.0 | 19s | 0 |
| raw_diffs | 4/5 (80%) | 0/5 | $0.063 | 10,866 | 967 | 1.0 | 0.0 | 10s | 0 |

## tool faults (injected)

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| raw | 5/5 (100%) | 5/5 | $0.077 | 11,593 | 1,524 | 1.2 | 0.0 | 15s | 0 |
| graph | 5/5 (100%) | 5/5 | $0.203 | 44,045 | 1,349 | 5.6 | 7.2 | 17s | 0 |
| raw_diffs | 3/5 (60%) | 3/5 | $0.057 | 9,786 | 907 | 1.0 | 0.0 | 10s | 0 |

## Per case

| Case | Root cause (truth) | raw | graph | raw_diffs |
|---|---|---|---|---|
| sales-summary-1 | #8 edit_file sales/summary.py | ✓ #7 llm | ✓ #7 llm | ✓ #7 llm |
| sales-summary-2 | #8 write_file sales/summary.py | ✓ #7 llm | ✓ #7 llm | ✓ #7 llm |
| sales-summary-3 | #14 write_file sales/summary.py | ✗ #7 llm | ✓ #13 llm | ✗ #7 llm |
| fx-rates-1 | #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py |
| fx-rates-2 | #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py |
| fx-rates-3 | #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py | ✓ #8 write_file fx/rates.py |
| shipping-fee-1 | #4 read_file SPEC.md | ✓ #4 read_file SPEC.md | ✓ #4 read_file SPEC.md | ✗ #3 llm |
| shipping-fee-2 | #4 read_file SPEC.md | ✓ #4 read_file SPEC.md | ✓ #4 read_file SPEC.md | ✗ #3 llm |
| cart-discount-1 | #7 edit_file cart/pricing.py | ✓ #6 llm | ✓ #6 llm | ✓ #6 llm |
| cart-discount-2 | #7 edit_file cart/pricing.py | ✓ #6 llm | ✓ #6 llm | ✓ #6 llm |

Total cost: $3.22 over 30 diagnoses.
