# Reproducing the results

Everything the evaluation used is in this repository, under `evaluation/`. None of it is part of
the AgenTrace app (`src/`, `frontend/`): the app's tests (`pytest` from the root) and package
don't include it, and nothing here needs Supabase or accounts.

| Path | What |
|---|---|
| `coding_agent_demo/` | The coding agent that produced every failed run (Qwen3.6-35B-A3B via OpenRouter), its 7 tasks with hidden acceptance tests, fault injection, the case collector (ground truth), and the H2 recovery runner. Copied from its own repository at commit `280fe17`. |
| `coding_agent_demo/eval/` | The cases: `cases.jsonl` (10 short), `cases-long.jsonl` (28 long), and the H2 pilot's raw results (`h2/`) |
| `data/eval-runs.tar.gz` | The recorded runs those cases and the H2 results refer to (83 runs, [`data/README.md`](data/README.md)) |
| `run_diagnosis.py` | Runs the debugger (Claude Opus 5.5) on each case under each condition and scores it |
| `../src/agentrace/debugger/` | The four conditions: `raw` and `raw_diffs` (`raw_trace.py`), `span_diffs` (`span_tools.py`), `graph` (`tools.py`) |
| `analyze.py`, `analyze_sota.py`, `analyze_h2.py` | Statistics, the blind judge and the reports |
| `results/` | Every diagnosis, judgment and recovery as recorded, and the reports |
| `protocol-sota.md` | The pre-registered protocol for the comparison with span tools |

There are three levels, from free and exact to costly and statistical.

## Setup

```bash
git clone <this repository> agent-trace && cd agent-trace
python3 -m venv .venv && source .venv/bin/activate      # tested with Python 3.14.6; needs >= 3.11
pip install -e ".[dev,eval,llm]"
pytest                                                   # the app's tests
(cd evaluation/coding_agent_demo && python -m pytest tests)   # the agent's tests (offline, scripted model)
```

Run the agent's tests as `pytest tests`: a bare `pytest` there also collects the task
repositories, whose tests only run inside an agent's workspace.

## 1. Rebuild the reports from the recorded results (free, exact)

```bash
python evaluation/analyze.py         # -> results/h1-final/report.md   (3 conditions, 38 runs)
python evaluation/analyze_sota.py    # -> results/h1-sota/report.md    (4 conditions; the headline numbers)
python evaluation/analyze_h2.py      # -> results/h2-pilot/report.md   (restart vs fork)
python evaluation/plot_results.py    # -> figures/*.png, *.svg, figures/results_summary.md
git status --short evaluation/results   # nothing: every report is rebuilt byte for byte
```

No API key is needed. The blind judge's verdicts are cached in `results/*/judgments.jsonl`, so
the judge model is only called for diagnoses it hasn't judged yet.

## 2. Rerun the diagnoses on the same failed runs (about $40, statistical)

This runs the debugger again on exactly the runs in the results. Claude's answers vary from run
to run, so expect the same picture, not identical numbers.

```bash
mkdir -p /tmp/agentrace-eval && tar -xzf evaluation/data/eval-runs.tar.gz -C /tmp/agentrace-eval
export EVAL_HOME=/tmp/agentrace-eval/agentrace-home
echo "OPENROUTER_API_KEY=sk-or-..." >> .env        # or ANTHROPIC_API_KEY=... to call Anthropic directly

# check first: every case's run and ground-truth events are present (no model calls)
python evaluation/run_diagnosis.py --cases evaluation/coding_agent_demo/eval/cases.jsonl \
    --home $EVAL_HOME --conditions raw,raw_diffs,span_diffs,graph --dry-run

python evaluation/run_diagnosis.py --cases evaluation/coding_agent_demo/eval/cases.jsonl \
    --home $EVAL_HOME --conditions raw,raw_diffs,span_diffs,graph --workers 3 --out evaluation/results/rerun-short
python evaluation/run_diagnosis.py --cases evaluation/coding_agent_demo/eval/cases-long.jsonl \
    --home $EVAL_HOME --conditions raw,raw_diffs,span_diffs,graph --workers 3 --out evaluation/results/rerun-long
```

Each run writes `results.jsonl` and `summary.md` (accuracy, tokens, cost and time per condition)
to compare with the recorded ones:

| Recorded | Conditions | Cases |
|---|---|---|
| `results/h1-2026-12-03` | raw, raw_diffs, graph | short |
| `results/h1-long-2026-12-04` | raw, raw_diffs, graph | long |
| `results/h1-sota/short-t1`, `long-t1` | span_diffs | short, long |
| `results/h1-sota/long-t2` | graph, span_diffs (second trial, cases in `repeat-order.jsonl`) | long |

The recorded average cost per diagnosis was $0.29 for raw, $0.29 for raw_diffs, $0.23 for
span_diffs and $0.16 for graph, so all four conditions on all 38 cases cost about $37. The
debugger model is `claude-opus-5-5` (`--model` to change it).

## 3. Regenerate the data (Qwen via OpenRouter; new runs, so new numbers)

### H2: recover the same failed runs again

`coding_agent.recover` recovers 10 of the failed runs twice per arm: an informed restart, and a
fork from the checkpoint before the root cause that AgenTrace diagnosed. Forks of these runs go
through an AgenTrace server that holds them, and are run by the agent's worker:

```bash
export EVAL_HOME=/tmp/agentrace-eval/agentrace-home          # extracted as in level 2
agentrace --home $EVAL_HOME keys create --project cs-2680-assignment-3   # prints AGENTRACE_API_KEY
AGENTRACE_NO_DOTENV=1 agentrace --home $EVAL_HOME serve --ingest-host 127.0.0.1   # single-user, ports 8000/8001

cd evaluation/coding_agent_demo && cp .env.example .env
#   .env: OPENROUTER_API_KEY=..., AGENTRACE_API_URL=http://127.0.0.1:8001,
#         AGENTRACE_API_KEY=<the key above>, AGENTRACE_PROJECT=cs-2680-assignment-3
for i in 1 2 3 4 5 6; do python -m coding_agent worker & done        # one per parallel fork
AGENTRACE_SERVER_HOME=$EVAL_HOME python -m coding_agent.recover --trials 2 --out eval/h2-rerun
python ../analyze_h2.py --results eval/h2-rerun/results.jsonl     # note: rewrites results/h2-pilot/
```

The server must be single-user: the runner calls its dashboard API without signing in, so don't
set `AGENTRACE_SUPABASE_URL` for it. The recorded pilot's Qwen usage was about $1.60.

### H1: collect new failed runs

`python -m coding_agent collect` runs the agent until each task has the wanted number of failed
runs, and labels each one's root cause from what the harness knows, not from the trace. The
rules are in `coding_agent/collect.py`. With `AGENTRACE_API_URL` empty, runs are recorded in
`AGENTRACE_HOME` (default `evaluation/coding_agent_demo/.agentrace`):

```bash
cd evaluation/coding_agent_demo
python -m coding_agent collect --plan cart-discount:2,sales-summary:3,fx-rates:3,shipping-fee:2 \
    --out eval/new-cases.jsonl                                       # the short suite's plan
python -m coding_agent collect --plan warehouse:14,billing:14 --out eval/new-cases-long.jsonl
python ../run_diagnosis.py --cases eval/new-cases-long.jsonl --home .agentrace \
    --conditions raw,raw_diffs,span_diffs,graph --out ../results/new-long
```

The original long suite was collected by several collectors in parallel (pilots, then
`eval/long/*.jsonl`, merged with `eval/merge_long.py`), and kept 28 of the failed runs. Qwen's
sampling (temperature 0.6) makes every collection different: the failures, and so the numbers,
will differ from the recorded ones.

## Not reproducible exactly

- Model outputs (Qwen's runs, Claude's diagnoses, the judge) are sampled, and OpenRouter may route
  to different providers. Level 1 is exact; levels 2 and 3 reproduce the measurements and
  should give the same conclusions, not the same numbers.
- Recorded costs are what OpenRouter billed on 2026-12-03 and 2026-12-04. Prices may change.
- `protocol-sota.md` is kept as pre-registered, so it still refers to the agent's earlier location
  `coding-agent-demo/eval/...`. That is now `evaluation/coding_agent_demo/eval/...`.
