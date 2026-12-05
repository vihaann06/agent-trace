# coding-agent-demo

> Part of AgenTrace's evaluation, not of the AgenTrace app: it produced the failed runs that
> `evaluation/` diagnoses (H1) and recovers (H2). Developed as a separate repository and copied
> here at its commit `280fe17` (2026-12-04) so the results can be reproduced from one place.
> See [`../REPRODUCE.md`](../REPRODUCE.md).

A small, real coding agent, traced with [AgenTrace](../..). It's for showing what AgenTrace does with an LLM agent: watch it work live, steer it mid-run, see where it diverged from what was expected, and fork any run from any step.

- **Model:** `qwen/qwen3.6-35b-a3b` (Qwen3.6-35B-A3B, the model family used in CS2680) through OpenRouter, with native tool calling.
- **Tools:** `list_files`, `read_file`, `search`, `edit_file`, `write_file`, `run_tests` (pytest) and `done`. All of them are confined to the run's workspace; paths outside it are refused.
- **Tasks:** each is a small repository plus a prompt, with **hidden acceptance tests** the agent never sees. When the agent finishes, its result is checked against them, and the check is recorded as a validation step.

## Setup

```bash
# from the AgenTrace repository root
python3 -m venv .venv && .venv/bin/pip install -e ".[server,eval]" pytest   # AgenTrace SDK + openai
cd evaluation/coding_agent_demo
cp .env.example .env                                         # then fill in the keys
```

`.env` (git-ignored) holds the following:
- `OPENROUTER_API_KEY` and `OPENROUTER_MODEL`.
- `AGENTRACE_API_URL` and `AGENTRACE_API_KEY`, from the agent's setup page in the AgenTrace dashboard. Runs then go to that agent's workspace. Leave them empty, or pass `--local`, to record locally instead.
- `AGENTRACE_PROJECT`: the key's project, used if the server is unreachable at startup.
- `AGENTRACE_HOME`: this machine's AgenTrace buffer and fork workspaces.

## Use

```bash
.venv/bin/python -m coding_agent tasks                                 # list the tasks
.venv/bin/python -m coding_agent run --task cart-discount              # run one
.venv/bin/python -m coding_agent run --task cart-discount --step-delay 3   # slower: time to steer
.venv/bin/python -m coding_agent run --task parse-duration --prompt "..."  # your own prompt, same repo
.venv/bin/python -m coding_agent worker                                # runs forks started from the dashboard
```

Each run works in a fresh copy of the task's repository under `runs/`. The terminal prints each step; the dashboard shows everything.

## Tasks

| Task | The ask | What the hidden tests also expect |
|---|---|---|
| `cart-discount` | Fix a bug: a 10% discount on $80 comes to $70, not $72 | Discounts outside 0–100% raise `ValueError` (the bug report never says so) |
| `parse-duration` | Implement `parse_duration("1h30m") -> 5400`, rejecting invalid input | Edge cases: wrong order (`30m1h`), decimals, spaces, signs |

`cart-discount` is the demo. The model reliably fixes the arithmetic, and the repository's tests pass, but the hidden acceptance tests fail because the out-of-range check is missing. That's an agent doing what it was told but not what was meant.

## What to show in the dashboard

1. **Watch it live.** Start a run and open the agent's workspace. You see each model call (with the model's reasoning), each tool call, and each file it read or edited, appear as it happens.
2. **Where it diverged.** On a failed run, click **validation failed →**, then **↑ What led here**. The slice runs from the failing check back through `cart/pricing.py` to the `edit_file` call that wrote it. Open that model call to see what the model was thinking when it made the change.
3. **Steer it.** Run with `--step-delay 3` and send from the steering bar: *"One more requirement: a discount below 0% or above 100% is invalid and must raise ValueError. Add a test for it too."* The agent picks it up before its next step, and the run passes.
4. **Fork it.** With `python -m coding_agent worker` running, open the failed run's last step (`done`). Click **Restore & fork from here…** and give the same instruction. The worker restores the workspace and the conversation on this machine, the agent re-plans, and the new branch passes next to the unchanged original.

## Tested

These were tested on 2026-12-02, with `qwen/qwen3.6-35b-a3b` via OpenRouter:

| Scenario | Result |
|---|---|
| `cart-discount`, no steering | Done in 5 steps (~8 s). Repository tests passed 2/2; acceptance 4 passed, 3 failed. |
| `cart-discount`, with the steering message | Done in 8 steps. Acceptance passed 7/7. |
| Fork of the failed run from before `done` | Worker finished in 7 s. Acceptance passed 7/7. |
| `parse-duration` | Done in 8 steps. Acceptance passed 15/15. |

## Layout

```text
coding_agent/
  config.py      settings (.env), model, loop limits
  llm.py         OpenRouter client
  tools.py       the tools; reads declared to AgenTrace, writes detected
  agent.py       the loop: traced model and tool calls, steering, AgentAdapter for forks
  tasks.py       task loading, fresh workspaces, repository + hidden acceptance checks
  __main__.py    CLI: tasks | run | worker
tasks/<name>/    task.md (prompt), repo/ (starting code), acceptance/ (hidden tests)
tests/           offline tests with a scripted fake model (python -m pytest tests)
```

## Notes

- `run_tests` runs code the model wrote, on this machine, in the run's workspace, with a timeout. That's fine for these toy repositories, but it isn't a sandbox.
- Forks need the worker (`python -m coding_agent worker`) running on the same machine, with the same `.env`.
