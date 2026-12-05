"""H1 evaluation: can the Claude debugger find a failed run's root cause, from a raw trace vs with AgenTrace?

    python evaluation/run_diagnosis.py --cases evaluation/coding_agent_demo/eval/cases.jsonl --home <runs>

For every case (a failed run with a known root cause, see evaluation/coding_agent_demo/coding_agent/collect.py)
and every condition, runs LLMDebugger once, read-only, and scores its root_cause_event_id against
the case's accepted events:

* raw:   the run's raw trace in the prompt, no trace tools (agentrace.debugger.raw_trace);
* graph: AgenTrace's tools (dependency slices, file history, diffs, artifacts).

Writes results.jsonl (one row per diagnosis), summary.md and config.json to --out. Cost is what
OpenRouter reports per request when running through OpenRouter (no ANTHROPIC_API_KEY set).

The recorded runs are in evaluation/data/eval-runs.tar.gz (see evaluation/REPRODUCE.md); pass the
extracted directory as --home. --dry-run checks the cases against it without calling a model.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from agentrace.debugger.agent import DEFAULT_MODEL, LLMDebugger  # noqa: E402
from agentrace.debugger.tools import DebugToolbox  # noqa: E402
from agentrace.storage.home import Store  # noqa: E402

CATEGORY_NAMES = {"agent_mistake": "agent mistakes (natural)", "tool_fault": "tool faults (injected)"}


def load_env(path: Path) -> None:
    if path.is_file():
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#") and value.strip() and not os.environ.get(key.strip()):
                os.environ[key.strip()] = value.strip().strip("'\"")


def describe(store: Store, event_id: str | None) -> str:
    e = store.db.get_event(event_id) if event_id else None
    if e is None:
        return f"{event_id} (not an event of this run)" if event_id else "none"
    path = (e.inputs or {}).get("path") if isinstance(e.inputs, dict) else None
    return f"#{e.sequence_number} {e.name}" + (f" {path}" if path else "")


def openrouter_balance() -> float | None:
    """Credit left on the OpenRouter account (None if it cannot be read)."""
    import urllib.request

    req = urllib.request.Request("https://openrouter.ai/api/v1/credits",
                                 headers={"Authorization": f"Bearer {os.environ.get('OPENROUTER_API_KEY', '')}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)["data"]
        return float(data["total_credits"]) - float(data["total_usage"])
    except Exception:  # noqa: BLE001 - a failed check must not stop the suite
        return None


def diagnose(store: Store, case: dict, condition: str, model: str, min_credit: float | None = None) -> dict:
    if min_credit is not None:
        balance = openrouter_balance()
        if balance is not None and balance < min_credit:
            return {"case_id": case["case_id"], "task": case["task"], "category": case["category"],
                    "condition": condition, "run_id": case["run_id"], "skipped": True,
                    "error": f"skipped: OpenRouter balance ${balance:.2f} below --min-credit ${min_credit:.2f}"}
    client = None
    if not os.environ.get("ANTHROPIC_API_KEY"):
        from agentrace.debugger.openrouter import OpenRouterAnthropic

        client = OpenRouterAnthropic()
    debugger = LLMDebugger(DebugToolbox(store, allow_fork=False), model=model, client=client, condition=condition)
    started = time.monotonic()
    try:
        result = debugger.diagnose(case["run_id"])
        error, diag, metrics = result.error, result.diagnosis, result.metrics
    except Exception as exc:  # a failed request counts as a failed diagnosis, not a crash of the suite
        error, diag, metrics = f"{type(exc).__name__}: {exc}", None, None
    predicted = diag.root_cause_event_id if diag else None
    return {
        "case_id": case["case_id"], "task": case["task"], "category": case["category"], "condition": condition,
        "run_id": case["run_id"], "truth": case["root_cause_event_id"], "truth_event": describe(store, case["root_cause_event_id"]),
        "accepted": case["accepted_event_ids"], "predicted": predicted, "predicted_event": describe(store, predicted),
        "correct": predicted in case["accepted_event_ids"], "exact": predicted == case["root_cause_event_id"],
        "confidence": diag.confidence if diag else None, "explanation": diag.explanation if diag else None,
        "cost_usd": round(client.total_cost_usd, 5) if client else None,
        "requests": client.requests if client else None,
        "cached_tokens": client.cached_tokens if client else None,
        "input_tokens": metrics.input_tokens if metrics else None, "output_tokens": metrics.output_tokens if metrics else None,
        "turns": metrics.turns if metrics else None, "tool_calls": metrics.tool_calls if metrics else None,
        "tool_counts": metrics.tool_counts if metrics else None,
        "events_inspected": metrics.events_inspected if metrics else None,
        "total_events": metrics.total_events if metrics else None,
        "trace_chars": metrics.response_chars if metrics else None,
        "seconds": round(time.monotonic() - started - (client.rate_limited_s if client else 0), 1),
        "rate_limited_s": round(client.rate_limited_s, 1) if client else 0, "error": error,
    }


def _avg(rows: list[dict], key: str) -> float:
    vals = [r[key] for r in rows if r.get(key) is not None]
    return mean(vals) if vals else float("nan")


def summarize(rows: list[dict], conditions: list[str], config: dict) -> str:
    out = [f"# H1 diagnosis evaluation: raw trace vs AgenTrace\n",
           f"Model: `{config['model']}` · {config['cases']} failed runs · {len(conditions)} conditions · "
           f"{config['trials']} trial(s) each · {config['date']}\n",
           "A diagnosis is **correct** when its root-cause event is one of the case's accepted events: "
           "the injected fault's event (tool faults), or the write that introduced the faulty code or the "
           "model call that issued it (agent mistakes). **Exact** means the labelled event itself.\n"]

    def table(title: str, subset: list[dict]) -> None:
        out.append(f"\n## {title}\n")
        out.append("| Condition | Correct | Exact | Avg cost | Avg input tokens | Avg output tokens | Avg turns | Avg tool calls | Avg time | Errors |")
        out.append("|---|---|---|---|---|---|---|---|---|---|")
        for c in conditions:
            rs = [r for r in subset if r["condition"] == c]
            if not rs:
                continue
            n = len(rs)
            out.append(f"| {c} | {sum(r['correct'] for r in rs)}/{n} ({100 * sum(r['correct'] for r in rs) / n:.0f}%) "
                       f"| {sum(r['exact'] for r in rs)}/{n} | ${_avg(rs, 'cost_usd'):.3f} | {_avg(rs, 'input_tokens'):,.0f} "
                       f"| {_avg(rs, 'output_tokens'):,.0f} | {_avg(rs, 'turns'):.1f} | {_avg(rs, 'tool_calls'):.1f} "
                       f"| {_avg(rs, 'seconds'):.0f}s | {sum(1 for r in rs if r['error'])} |")

    table("Overall", rows)
    for cat in sorted({r["category"] for r in rows}):
        table(CATEGORY_NAMES.get(cat, cat), [r for r in rows if r["category"] == cat])

    out.append("\n## Per case\n")
    out.append("| Case | Root cause (truth) | " + " | ".join(conditions) + " |")
    out.append("|---|---|" + "---|" * len(conditions))
    for case_id in dict.fromkeys(r["case_id"] for r in rows):
        rs = {r["condition"]: r for r in rows if r["case_id"] == case_id}
        first = next(iter(rs.values()))
        cells = []
        for c in conditions:
            r = rs.get(c)
            cells.append("" if r is None else f"{'✓' if r['correct'] else '✗'} {r['predicted_event']}" + (f" (error)" if r["error"] else ""))
        out.append(f"| {case_id} | {first['truth_event']} | " + " | ".join(cells) + " |")
    total = sum(r["cost_usd"] or 0 for r in rows)
    out.append(f"\nTotal cost: ${total:.2f} over {len(rows)} diagnoses.\n")
    return "\n".join(out)


def dry_run(store: Store, cases: list[dict], conditions: list[str], trials: int) -> int:
    problems = []
    for case in cases:
        run = store.db.get_run(case["run_id"])
        if run is None:
            problems.append(f"{case['case_id']}: run {case['run_id']} is not in {store.home}")
            continue
        for event_id in case["accepted_event_ids"]:
            event = store.db.get_event(event_id)
            if event is None or event.run_id != run.run_id:
                problems.append(f"{case['case_id']}: accepted event {event_id} is not in run {run.run_id}")
    for line in problems:
        print("  " + line)
    print(f"{len(cases)} cases, {len(cases) - len({p.split(':')[0] for p in problems})} complete in {store.home}; "
          f"would run {len(cases) * len(conditions) * trials} diagnoses ({conditions} x {trials} trial(s))")
    return 1 if problems else 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cases", type=Path, required=True)
    p.add_argument("--conditions", default="raw,graph")
    p.add_argument("--model", default=os.environ.get("AGENTRACE_DEBUG_MODEL") or DEFAULT_MODEL)
    p.add_argument("--trials", type=int, default=1)
    p.add_argument("--workers", type=int, default=1, help="diagnoses at once (OpenRouter rate-limits new accounts)")
    p.add_argument("--home", default=None, help="AgenTrace data directory holding the runs")
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--min-credit", type=float, default=None,
                   help="stopping rule: skip the remaining diagnoses once the OpenRouter balance is below this")
    p.add_argument("--resume", action="store_true",
                   help="keep the successful diagnoses already in --out/results.jsonl and run only the rest")
    p.add_argument("--dry-run", action="store_true",
                   help="check that every case's run and ground-truth events are in --home, list the diagnoses "
                        "that would run, and stop (no model calls, nothing written)")
    args = p.parse_args()
    load_env(REPO / ".env")

    cases = [json.loads(line) for line in args.cases.read_text().splitlines() if line.strip()]
    conditions = [c.strip() for c in args.conditions.split(",")]
    if args.dry_run:
        return dry_run(Store.open(args.home), cases, conditions, args.trials)
    out = args.out or REPO / "evaluation" / "results" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(args.cases, out / "cases.jsonl")
    commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    config = {"model": args.model, "cases": len(cases), "conditions": conditions, "trials": args.trials,
              "date": time.strftime("%Y-%m-%d"), "agentrace_commit": commit,
              "provider": "anthropic" if os.environ.get("ANTHROPIC_API_KEY") else "openrouter"}
    (out / "config.json").write_text(json.dumps(config, indent=2))

    store = Store.open(args.home)
    jobs = [(case, cond) for _ in range(args.trials) for case in cases for cond in conditions]
    rows = []
    results = out / "results.jsonl"
    if args.resume and results.is_file():  # successful diagnoses are kept; failed requests are retried
        rows = [r for r in map(json.loads, results.read_text().splitlines()) if not r["error"]]
        done: dict[tuple, int] = {}
        for r in rows:
            done[(r["case_id"], r["condition"])] = done.get((r["case_id"], r["condition"]), 0) + 1
        remaining = []
        for case, cond in jobs:
            key = (case["case_id"], cond)
            if done.get(key, 0) > 0:
                done[key] -= 1
            else:
                remaining.append((case, cond))
        print(f"resuming: {len(rows)} diagnoses kept, {len(remaining)} to run")
        jobs = remaining
    print(f"{len(jobs)} diagnoses ({len(cases)} cases x {conditions} x {args.trials}) with {args.model} -> {out}")
    with ThreadPoolExecutor(max_workers=args.workers) as pool, results.open("w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
        for row in pool.map(lambda job: diagnose(store, *job, args.model, args.min_credit), jobs):
            if row.get("skipped"):
                print(f"  {row['case_id']:<16} {row['condition']:<6} {row['error']}")
                continue
            rows.append(row)
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(f"  {row['case_id']:<16} {row['condition']:<6} {'correct' if row['correct'] else 'WRONG  '} "
                  f"predicted {row['predicted_event']:<28} ${row['cost_usd'] or 0:.3f} {row['seconds']:>5}s"
                  + (f"  error: {row['error'][:80]}" if row["error"] else ""))
    summary = summarize(rows, conditions, config)
    (out / "summary.md").write_text(summary)
    print("\n" + summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
