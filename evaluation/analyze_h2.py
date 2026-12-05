"""H2 pilot analysis: recovering failed runs by informed restart vs AgenTrace fork.

    python evaluation/analyze_h2.py [--results evaluation/coding_agent_demo/eval/h2/results.jsonl]

Reads the rows written by `python -m coding_agent.recover` (one per case, arm and trial) and
writes evaluation/results/h2-pilot/{results.jsonl,report.md}. Costs are estimated from each
run's recorded token usage at Qwen3.6-35B-A3B list prices, the same way for both arms.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import shutil
import sys
from pathlib import Path
from statistics import mean

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "evaluation" / "results" / "h2-pilot"
sys.path.insert(0, str(Path(__file__).parent))
from analyze import wilson  # noqa: E402

ARMS = {"restart": "Informed restart", "fork": "AgenTrace fork"}


def ci_pct(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"{k}/{n} ({100 * k / n:.0f}%, CI {100 * lo:.0f}-{100 * hi:.0f})"


def bootstrap_ratio(pairs: list[tuple[float, float]], iters: int = 10_000, seed: int = 0) -> tuple[float, float, float]:
    """Ratio of mean fork cost to mean restart cost, with a 95% bootstrap interval over pairs."""
    rng = random.Random(seed)
    point = sum(f for f, _ in pairs) / sum(r for _, r in pairs)
    samples = []
    for _ in range(iters):
        s = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        samples.append(sum(f for f, _ in s) / sum(r for _, r in s))
    samples.sort()
    return point, samples[int(0.025 * iters)], samples[int(0.975 * iters)]


def table(rows: list[dict]) -> list[str]:
    out = ["| Arm | Recovered (tests pass) | Model calls | Reused steps | Est. cost | Run time | Expected cost per recovery |",
           "|---|---|---|---|---|---|---|"]
    for arm, label in ARMS.items():
        rs = [r for r in rows if r["arm"] == arm]
        if not rs:
            continue
        k = sum(r["passed"] for r in rs)
        cost = mean(r["cost_est"] for r in rs)
        out.append(f"| {label} | {ci_pct(k, len(rs))} | {mean(r['model_calls'] for r in rs):.1f} "
                   f"| {mean(r['reused_steps'] for r in rs):.1f} | ${cost:.4f} "
                   f"| {mean(r['seconds'] for r in rs if r['seconds']):.0f}s "
                   f"| {'$%.4f' % (cost * len(rs) / k) if k else 'n/a'} |")
    return out


def pairs_of(rows: list[dict], key: str) -> list[tuple[float, float]]:
    by = {(r["case_id"], r["trial"], r["arm"]): r for r in rows}
    return [(by[(c, t, "fork")][key], by[(c, t, "restart")][key])
            for (c, t, a) in by if a == "fork" and (c, t, "restart") in by]


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--results", type=Path, default=REPO / "evaluation" / "coding_agent_demo" / "eval" / "h2" / "results.jsonl")
    args = p.parse_args()
    every = list(map(json.loads, args.results.read_text().splitlines()))
    rows = [r for r in every if not r.get("error")]
    redone = {(r["case_id"], r["arm"], r["trial"]) for r in rows}
    lost = sorted({(r["case_id"], r["arm"], r["trial"]) for r in every if r.get("error")} - redone)
    OUT.mkdir(parents=True, exist_ok=True)
    shutil.copy(args.results, OUT / "results.jsonl")

    lines = ["# H2 pilot: recovering failed runs, informed restart vs AgenTrace fork\n",
             "Agent: the demo coding agent on Qwen3.6-35B-A3B. Each failed run was recovered twice per arm. Both arms "
             "got the same instruction, written from AgenTrace's own (correct) diagnosis of the run. The restart "
             "starts over on a fresh repository. The fork resumes from the checkpoint just before the diagnosed "
             "root cause, through the dashboard's fork and the agent's worker. The injected fault is not "
             "re-injected (a transient fault). Success means the repository's tests and the hidden acceptance "
             "tests both pass. Costs are estimated from recorded token usage at list price, the same for both "
             "arms. Intervals are 95% Wilson (success) and 95% bootstrap over paired recoveries (cost ratios).\n"]
    for title, sel in (("Long runs (8 failed runs, 46-63 steps; silent side effects)", lambda r: r["suite"] == "long"),
                       ("Short runs (2 failed runs, agent mistakes)", lambda r: r["suite"] == "short"),
                       ("All", lambda r: True)):
        rs = [r for r in rows if sel(r)]
        if not rs:
            continue
        lines += [f"\n## {title}\n", *table(rs), ""]
        for key, what in (("cost_est", "estimated cost"), ("model_calls", "model calls"), ("seconds", "run time")):
            pairs = [(f, r) for f, r in pairs_of(rs, key) if f is not None and r is not None]
            if len(pairs) >= 2 and sum(r for _, r in pairs) > 0:
                pt, lo, hi = bootstrap_ratio(pairs)
                lines.append(f"- Fork / restart, {what}: **{pt:.2f}x** (95% CI {lo:.2f}-{hi:.2f}, {len(pairs)} pairs)")
        lines.append("")
    long_forks = [r for r in rows if r["suite"] == "long" and r["arm"] == "fork"]
    if long_forks:
        frac = mean(r["reused_steps"] / r["original_steps"] for r in long_forks)
        lines.append(f"\nOn long runs a fork reused on average {100 * frac:.0f}% of the original run's steps "
                     "(everything before the checkpoint), so it only re-ran the rest.\n")
    lines += ["\n## Per case\n", "| Case | Original steps | Fault at step | Restart (calls, pass) | Fork (calls, pass) |",
              "|---|---|---|---|---|"]
    for cid in dict.fromkeys(r["case_id"] for r in rows):
        rs = [r for r in rows if r["case_id"] == cid]

        def cell(arm: str) -> str:
            return ", ".join(f"{r['model_calls']} {'✓' if r['passed'] else '✗'}" for r in sorted(
                (r for r in rs if r["arm"] == arm), key=lambda r: r["trial"]))
        lines.append(f"| {cid} | {rs[0]['original_steps']} | {rs[0].get('fault_step') or '-'} | {cell('restart')} "
                     f"| {cell('fork')} |")
    lines += ["\n## Limits\n",
              "- A pilot: 10 failed runs, 2 trials per arm. Success rates near 100% in both arms cannot separate "
              "them; the cost and effort differences follow from where the fault was, and are the finding.",
              "- Transient faults only (not re-injected in either arm). With a persistent fault, both arms would "
              "need the instruction to avoid it.",
              "- The instruction came from a correct diagnosis (all ten were correct in H1). A wrong diagnosis "
              "would send the fork to the wrong checkpoint; a restart is insensitive to that.",
              "- Token cost grows with context, so a fork from mid-run saves less money than steps: its first "
              "model call already carries the whole conversation up to the checkpoint.",
              "- Selective recovery (MVP 4) was not tested.",
              f"- {len(lost)} recoveries could not run: OpenRouter refused requests when the account's credit ran "
              "low (402, not a recovery failure): " + ", ".join(f"{c} {a} t{t}" for c, a, t in lost) + ". They are "
              "excluded, so some cases have one trial per arm."]
    (OUT / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
