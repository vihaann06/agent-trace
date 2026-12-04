# H1 diagnosis evaluation: raw trace vs AgenTrace

Model: `claude-opus-5-5` · 28 failed runs · 1 conditions · 1 trial(s) each · 2026-12-04

A diagnosis is **correct** when its root-cause event is one of the case's accepted events: the injected fault's event (tool faults), or the write that introduced the faulty code or the model call that issued it (agent mistakes). **Exact** means the labelled event itself.


## Overall

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| span_diffs | 28/28 (100%) | 28/28 | $0.272 | 120,160 | 1,094 | 3.6 | 3.5 | 17s | 0 |

## silent_side_effect

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| span_diffs | 28/28 (100%) | 28/28 | $0.272 | 120,160 | 1,094 | 3.6 | 3.5 | 17s | 0 |

## Per case

| Case | Root cause (truth) | span_diffs |
|---|---|---|
| warehouse-01 | #68 run_tests | ✓ #68 run_tests |
| billing-01 | #58 edit_file billing/invoice.py | ✓ #58 edit_file billing/invoice.py |
| billing-02 | #60 edit_file billing/invoice.py | ✓ #60 edit_file billing/invoice.py |
| billing-03 | #68 edit_file billing/tax.py | ✓ #68 edit_file billing/tax.py |
| billing-04 | #44 edit_file billing/tax.py | ✓ #44 edit_file billing/tax.py |
| billing-05 | #54 edit_file billing/invoice.py | ✓ #54 edit_file billing/invoice.py |
| billing-06 | #36 edit_file billing/discounts.py | ✓ #36 edit_file billing/discounts.py |
| billing-07 | #56 edit_file billing/invoice.py | ✓ #56 edit_file billing/invoice.py |
| billing-08 | #46 edit_file billing/tax.py | ✓ #46 edit_file billing/tax.py |
| billing-09 | #52 edit_file billing/invoice.py | ✓ #52 edit_file billing/invoice.py |
| billing-10 | #72 edit_file billing/customers.py | ✓ #72 edit_file billing/customers.py |
| billing-11 | #58 edit_file billing/invoice.py | ✓ #58 edit_file billing/invoice.py |
| billing-12 | #66 edit_file billing/invoice.py | ✓ #66 edit_file billing/invoice.py |
| billing-13 | #60 edit_file billing/invoice.py | ✓ #60 edit_file billing/invoice.py |
| billing-14 | #66 edit_file billing/customers.py | ✓ #66 edit_file billing/customers.py |
| warehouse-02 | #60 run_tests | ✓ #60 run_tests |
| warehouse-03 | #58 run_tests | ✓ #58 run_tests |
| warehouse-04 | #36 run_tests | ✓ #36 run_tests |
| warehouse-05 | #38 run_tests | ✓ #38 run_tests |
| warehouse-06 | #50 run_tests | ✓ #50 run_tests |
| warehouse-07 | #50 run_tests | ✓ #50 run_tests |
| warehouse-08 | #38 run_tests | ✓ #38 run_tests |
| warehouse-09 | #74 run_tests | ✓ #74 run_tests |
| warehouse-10 | #60 run_tests | ✓ #60 run_tests |
| warehouse-11 | #60 run_tests | ✓ #60 run_tests |
| warehouse-12 | #56 run_tests | ✓ #56 run_tests |
| warehouse-13 | #36 run_tests | ✓ #36 run_tests |
| warehouse-14 | #58 run_tests | ✓ #58 run_tests |

Total cost: $7.61 over 28 diagnoses.
