# H2 pilot: recovering failed runs, informed restart vs AgenTrace fork

Agent: the demo coding agent on Qwen3.6-35B-A3B. Each failed run was recovered twice per arm. Both arms got the same instruction, written from AgenTrace's own (correct) diagnosis of the run. The restart starts over on a fresh repository. The fork resumes from the checkpoint just before the diagnosed root cause, through the dashboard's fork and the agent's worker. The injected fault is not re-injected (a transient fault). Success means the repository's tests and the hidden acceptance tests both pass. Costs are estimated from recorded token usage at list price, the same for both arms. Intervals are 95% Wilson (success) and 95% bootstrap over paired recoveries (cost ratios).


## Long runs (8 failed runs, 46-63 steps; silent side effects)

| Arm | Recovered (tests pass) | Model calls | Reused steps | Est. cost | Run time | Expected cost per recovery |
|---|---|---|---|---|---|---|
| Informed restart | 14/15 (93%, CI 70-99) | 55.9 | 0.0 | $0.0656 | 95s | $0.0703 |
| AgenTrace fork | 14/14 (100%, CI 78-100) | 29.9 | 27.3 | $0.0427 | 60s | $0.0427 |

- Fork / restart, estimated cost: **0.66x** (95% CI 0.56-0.79, 13 pairs)
- Fork / restart, model calls: **0.55x** (95% CI 0.47-0.63, 13 pairs)
- Fork / restart, run time: **0.66x** (95% CI 0.44-0.94, 13 pairs)


## Short runs (2 failed runs, agent mistakes)

| Arm | Recovered (tests pass) | Model calls | Reused steps | Est. cost | Run time | Expected cost per recovery |
|---|---|---|---|---|---|---|
| Informed restart | 4/4 (100%, CI 51-100) | 8.0 | 0.0 | $0.0031 | 8s | $0.0031 |
| AgenTrace fork | 2/2 (100%, CI 34-100) | 4.0 | 3.5 | $0.0019 | 5s | $0.0019 |

- Fork / restart, estimated cost: **0.60x** (95% CI 0.54-0.65, 2 pairs)
- Fork / restart, model calls: **0.50x** (95% CI 0.43-0.56, 2 pairs)
- Fork / restart, run time: **0.58x** (95% CI 0.44-0.69, 2 pairs)


## All

| Arm | Recovered (tests pass) | Model calls | Reused steps | Est. cost | Run time | Expected cost per recovery |
|---|---|---|---|---|---|---|
| Informed restart | 18/19 (95%, CI 75-99) | 45.8 | 0.0 | $0.0524 | 77s | $0.0553 |
| AgenTrace fork | 16/16 (100%, CI 81-100) | 26.7 | 24.3 | $0.0376 | 53s | $0.0376 |

- Fork / restart, estimated cost: **0.65x** (95% CI 0.56-0.79, 15 pairs)
- Fork / restart, model calls: **0.54x** (95% CI 0.47-0.63, 15 pairs)
- Fork / restart, run time: **0.66x** (95% CI 0.44-0.94, 15 pairs)


On long runs a fork reused on average 51% of the original run's steps (everything before the checkpoint), so it only re-ran the rest.


## Per case

| Case | Original steps | Fault at step | Restart (calls, pass) | Fork (calls, pass) |
|---|---|---|---|---|
| sales-summary-3 | 8 | - | 7 ✓, 8 ✓ | 3 ✓ |
| warehouse-03 | 55 | 29 | 66 ✓, 64 ✓ | 34 ✓, 33 ✓ |
| warehouse-01 | 61 | 34 | 59 ✓, 58 ✓ | 25 ✓, 26 ✓ |
| warehouse-02 | 60 | 30 | 63 ✓, 63 ✓ | 36 ✓, 34 ✓ |
| billing-02 | 42 | 30 | 51 ✓ | 17 ✓, 18 ✓ |
| billing-01 | 48 | 29 | 54 ✓, 51 ✗ | 24 ✓, 23 ✓ |
| billing-03 | 63 | 34 | 50 ✓, 46 ✓ | 27 ✓ |
| billing-04 | 46 | 22 | 53 ✓, 57 ✓ | 31 ✓ |
| warehouse-04 | 61 | 18 | 53 ✓, 50 ✓ | 41 ✓, 50 ✓ |
| cart-discount-1 | 5 | - | 9 ✓, 8 ✓ | 5 ✓ |

## Limits

- A pilot: 10 failed runs, 2 trials per arm. Success rates near 100% in both arms cannot separate them; the cost and effort differences follow from where the fault was, and are the finding.
- Transient faults only (not re-injected in either arm). With a persistent fault, both arms would need the instruction to avoid it.
- The instruction came from a correct diagnosis (all ten were correct in H1). A wrong diagnosis would send the fork to the wrong checkpoint; a restart is insensitive to that.
- Token cost grows with context, so a fork from mid-run saves less money than steps: its first model call already carries the whole conversation up to the checkpoint.
- Selective recovery (MVP 4) was not tested.
- 5 recoveries could not run: OpenRouter refused requests when the account's credit ran low (402, not a recovery failure): billing-02 restart t2, billing-03 fork t2, billing-04 fork t2, cart-discount-1 fork t2, sales-summary-3 fork t2. They are excluded, so some cases have one trial per arm.
