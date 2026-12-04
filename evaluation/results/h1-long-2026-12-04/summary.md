# H1 diagnosis evaluation: raw trace vs AgenTrace

Model: `claude-opus-5-5` · 28 failed runs · 3 conditions · 1 trial(s) each · 2026-12-04

A diagnosis is **correct** when its root-cause event is one of the case's accepted events: the injected fault's event (tool faults), or the write that introduced the faulty code or the model call that issued it (agent mistakes). **Exact** means the labelled event itself.


## Overall

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| raw | 0/28 (0%) | 0/28 | $0.374 | 81,600 | 1,967 | 1.1 | 0.0 | 23s | 0 |
| graph | 28/28 (100%) | 28/28 | $0.142 | 77,218 | 1,853 | 7.1 | 8.1 | 24s | 0 |
| raw_diffs | 28/28 (100%) | 28/28 | $0.371 | 85,086 | 1,139 | 1.1 | 0.0 | 14s | 0 |

## silent_side_effect

| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |
|---|---|---|---|---|---|---|---|---|---|
| raw | 0/28 (0%) | 0/28 | $0.374 | 81,600 | 1,967 | 1.1 | 0.0 | 23s | 0 |
| graph | 28/28 (100%) | 28/28 | $0.142 | 77,218 | 1,853 | 7.1 | 8.1 | 24s | 0 |
| raw_diffs | 28/28 (100%) | 28/28 | $0.371 | 85,086 | 1,139 | 1.1 | 0.0 | 14s | 0 |

## Per case

| Case | Root cause (truth) | raw | graph | raw_diffs |
|---|---|---|---|---|
| warehouse-01 | #68 run_tests | ✗ #17 llm | ✓ #68 run_tests | ✓ #68 run_tests |
| billing-01 | #58 edit_file billing/invoice.py | ✗ #8 edit_file billing/money.py | ✓ #58 edit_file billing/invoice.py | ✓ #58 edit_file billing/invoice.py |
| billing-02 | #60 edit_file billing/invoice.py | ✗ #8 edit_file billing/money.py | ✓ #60 edit_file billing/invoice.py | ✓ #60 edit_file billing/invoice.py |
| billing-03 | #68 edit_file billing/tax.py | ✗ #22 edit_file billing/money.py | ✓ #68 edit_file billing/tax.py | ✓ #68 edit_file billing/tax.py |
| billing-04 | #44 edit_file billing/tax.py | ✗ #8 edit_file billing/money.py | ✓ #44 edit_file billing/tax.py | ✓ #44 edit_file billing/tax.py |
| billing-05 | #54 edit_file billing/invoice.py | ✗ #8 edit_file billing/money.py | ✓ #54 edit_file billing/invoice.py | ✓ #54 edit_file billing/invoice.py |
| billing-06 | #36 edit_file billing/discounts.py | ✗ #8 write_file billing/money.py | ✓ #36 edit_file billing/discounts.py | ✓ #36 edit_file billing/discounts.py |
| billing-07 | #56 edit_file billing/invoice.py | ✗ #8 edit_file billing/money.py | ✓ #56 edit_file billing/invoice.py | ✓ #56 edit_file billing/invoice.py |
| billing-08 | #46 edit_file billing/tax.py | ✗ #8 edit_file billing/money.py | ✓ #46 edit_file billing/tax.py | ✓ #46 edit_file billing/tax.py |
| billing-09 | #52 edit_file billing/invoice.py | ✗ #8 edit_file billing/money.py | ✓ #52 edit_file billing/invoice.py | ✓ #52 edit_file billing/invoice.py |
| billing-10 | #72 edit_file billing/customers.py | ✗ #8 edit_file billing/money.py | ✓ #72 edit_file billing/customers.py | ✓ #72 edit_file billing/customers.py |
| billing-11 | #58 edit_file billing/invoice.py | ✗ #14 edit_file billing/money.py | ✓ #58 edit_file billing/invoice.py | ✓ #58 edit_file billing/invoice.py |
| billing-12 | #66 edit_file billing/invoice.py | ✗ #8 edit_file billing/money.py | ✓ #66 edit_file billing/invoice.py | ✓ #66 edit_file billing/invoice.py |
| billing-13 | #60 edit_file billing/invoice.py | ✗ #8 edit_file billing/money.py | ✓ #60 edit_file billing/invoice.py | ✓ #60 edit_file billing/invoice.py |
| billing-14 | #66 edit_file billing/customers.py | ✗ #6 edit_file billing/money.py | ✓ #66 edit_file billing/customers.py | ✓ #66 edit_file billing/customers.py |
| warehouse-02 | #60 run_tests | ✗ #6 read_file warehouse/config.py | ✓ #60 run_tests | ✓ #60 run_tests |
| warehouse-03 | #58 run_tests | ✗ #17 llm | ✓ #58 run_tests | ✓ #58 run_tests |
| warehouse-04 | #36 run_tests | ✗ #82 read_file warehouse/config.py | ✓ #36 run_tests | ✓ #36 run_tests |
| warehouse-05 | #38 run_tests | ✗ #64 read_file warehouse/config.py | ✓ #38 run_tests | ✓ #38 run_tests |
| warehouse-06 | #50 run_tests | ✗ #13 llm | ✓ #50 run_tests | ✓ #50 run_tests |
| warehouse-07 | #50 run_tests | ✗ #11 llm | ✓ #50 run_tests | ✓ #50 run_tests |
| warehouse-08 | #38 run_tests | ✗ #15 llm | ✓ #38 run_tests | ✓ #38 run_tests |
| warehouse-09 | #74 run_tests | ✗ #13 llm | ✓ #74 run_tests | ✓ #74 run_tests |
| warehouse-10 | #60 run_tests | ✗ #13 llm | ✓ #60 run_tests | ✓ #60 run_tests |
| warehouse-11 | #60 run_tests | ✗ #13 llm | ✓ #60 run_tests | ✓ #60 run_tests |
| warehouse-12 | #56 run_tests | ✗ #15 llm | ✓ #56 run_tests | ✓ #56 run_tests |
| warehouse-13 | #36 run_tests | ✗ #15 llm | ✓ #36 run_tests | ✓ #36 run_tests |
| warehouse-14 | #58 run_tests | ✗ #13 llm | ✓ #58 run_tests | ✓ #58 run_tests |

Total cost: $24.86 over 84 diagnoses.
