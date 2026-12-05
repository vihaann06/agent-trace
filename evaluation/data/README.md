# Recorded runs used in the evaluation

`eval-runs.tar.gz` (16.4 MB; sha256 `9a141da1138a48e9bc6f10fec3d6619f3360efdf2c5b48ca57bcffb0259f3913`)
is an AgenTrace data directory (`agentrace-home/`: `agentrace.db` + `blobs/`) holding exactly the
runs that the results in `evaluation/results/` refer to:

| Runs | What |
|---|---|
| 38 | The failed runs diagnosed in H1: 10 short-suite (`coding_agent_demo/eval/cases.jsonl`) and 28 long-suite (`cases-long.jsonl`) |
| 45 | The H2 pilot's recoveries of 10 of them: 19 restarts and 26 forks (`results/h2-pilot/results.jsonl`) |

Each run has its events (model calls with the model's messages, tool calls, validations), every
file version, dependency edges, checkpoints (agent state and workspace manifest), and the contents
of every file version and checkpoint (541 snapshots). It's 109 MB uncompressed: checkpoints store
the agent's conversation before each step.

All runs were recorded by the demo coding agent (Qwen3.6-35B-A3B via OpenRouter) on 2026-12-03 and
2026-12-04 and sent to an AgenTrace server with the API key "CS 2680 Assignment 3" (project
`cs-2680-assignment-3`). The key's hash isn't included. The 26 H2 forks are branches of the short
and long runs they recover. They were recorded from 2026-12-04 06:42 UTC, after the 2026-12-03 H1
diagnoses, so those diagnoses saw the runs without forks. Slicing upstream from a failure never
enters a fork.

## Use

Extract it outside the repository, or into `evaluation/data/` (git-ignored there), and pass the
directory as `--home`:

```bash
mkdir -p /tmp/agentrace-eval && tar -xzf evaluation/data/eval-runs.tar.gz -C /tmp/agentrace-eval
python evaluation/run_diagnosis.py --cases evaluation/coding_agent_demo/eval/cases-long.jsonl \
    --home /tmp/agentrace-eval/agentrace-home --conditions graph --dry-run
agentrace --home /tmp/agentrace-eval/agentrace-home raw-trace <run_id>      # what the raw condition sees
AGENTRACE_HOME=/tmp/agentrace-eval/agentrace-home agentrace serve            # browse them in the dashboard
```

## How it was made

`python evaluation/export_runs.py --from ~/.agentrace` copied these runs out of the author's
AgenTrace data directory, which also held unrelated runs. `python evaluation/export_runs.py --check`
then compared what every debugging condition sees for every run in the source and in the export:
the raw trace, the raw trace with diffs, the span export, and the graph tools' summary, checkpoints
and upstream and downstream slices from each validation. All 561 views were identical.
