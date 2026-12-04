"""H1-SOTA analysis: AgenTrace vs the strongest existing trace-debugging approach (span tools + diffs).

    python evaluation/analyze_sota.py     # judges new diagnoses (cached) + writes h1-sota/report.md

Follows evaluation/protocol-sota.md. Inputs:

* raw, raw_diffs, graph: the recorded H1 diagnoses (h1-2026-12-03, h1-long-2026-12-04);
* span_diffs, trial 1: h1-sota/{short,long}-t1;
* graph and span_diffs, trial 2 (repeat trials on long cases, budget-limited): h1-sota/long-t2.
"""

from __future__ import annotations

import json
import random
import shutil
import sys
from pathlib import Path
from statistics import mean, pstdev

sys.path.insert(0, str(Path(__file__).parent))
import analyze  # noqa: E402
from analyze import mcnemar_exact, pct  # noqa: E402

RESULTS = analyze.RESULTS
OUT = RESULTS / "h1-sota"
SOURCES = {  # (suite, trial) -> result directories
    ("short", 1): [RESULTS / "h1-2026-12-03", OUT / "short-t1"],
    ("long", 1): [RESULTS / "h1-long-2026-12-04", OUT / "long-t1"],
    ("long", 2): [OUT / "long-t2"],
}
CONDITIONS = ["raw", "raw_diffs", "span_diffs", "graph"]
LABELS = {"raw": "Raw trace", "raw_diffs": "Raw trace + diffs", "span_diffs": "Span tools + diffs (SOTA)",
          "graph": "AgenTrace"}
# Claude Opus 5.5 list prices, USD per token: estimates for splitting cost into its parts (the totals
# reported are what OpenRouter billed). Cache writes are not counted separately.
PRICE_IN, PRICE_CACHED, PRICE_OUT = 4e-6, 0.4e-6, 20e-6


def load() -> list[dict]:
    rows = []
    for (suite, trial), dirs in SOURCES.items():
        for d in dirs:
            f = d / "results.jsonl"
            if not f.is_file():
                continue
            for line in f.read_text().splitlines():
                r = json.loads(line)
                if r["condition"] in CONDITIONS and not r.get("error"):
                    rows.append({**r, "suite": suite, "trial": trial})
    return rows


def judge(rows: list[dict]) -> None:
    """Blind mechanism verdicts. Reuses the H1 judgments; trial-2 diagnoses are judged on their own."""
    cache = OUT / "judgments.jsonl"
    if not cache.is_file() and (analyze.OUT / "judgments.jsonl").is_file():
        shutil.copy(analyze.OUT / "judgments.jsonl", cache)
    analyze.OUT = OUT
    keyed = [{**r, "condition": r["condition"] + ("" if r["trial"] == 1 else f"@t{r['trial']}")} for r in rows]
    verdicts = analyze.judge_all(keyed)
    for r, k in zip(rows, keyed):
        r["mechanism"] = verdicts.get((k["suite"], k["case_id"], k["condition"]), {}).get("verdict")


def bootstrap_ratio(pairs: list[tuple[float, float]], iters: int = 10_000, seed: int = 0) -> tuple[float, float, float]:
    rng = random.Random(seed)
    point = sum(a for a, _ in pairs) / sum(b for _, b in pairs)
    samples = sorted(
        (lambda s: sum(a for a, _ in s) / sum(b for _, b in s))([pairs[rng.randrange(len(pairs))] for _ in pairs])
        for _ in range(iters))
    return point, samples[int(0.025 * iters)], samples[int(0.975 * iters)]


def _m(rs: list[dict], key: str) -> float:
    vals = [r[key] for r in rs if r.get(key) is not None]
    return mean(vals) if vals else float("nan")


def main_table(rows: list[dict]) -> list[str]:
    out = ["| Condition | Correct step | Mechanism right (judge) | Correct when high-confidence | Avg cost "
           "| Cost per correct | Avg time | Avg turns | Avg trace queries |",
           "|---|---|---|---|---|---|---|---|---|"]
    for c in CONDITIONS:
        rs = [r for r in rows if r["condition"] == c]
        if not rs:
            continue
        n, k = len(rs), sum(r["correct"] for r in rs)
        high = [r for r in rs if r["confidence"] == "high"]
        cost = _m(rs, "cost_usd")
        out.append(f"| {LABELS[c]} | {pct(k, n)} | {sum(r['mechanism'] == 'yes' for r in rs)}/{n} yes, "
                   f"{sum(r['mechanism'] == 'partial' for r in rs)} partial | {sum(r['correct'] for r in high)}/{len(high)} "
                   f"| ${cost:.3f} | {'$%.3f' % (cost * n / k) if k else 'n/a'} | {_m(rs, 'seconds'):.0f}s "
                   f"| {_m(rs, 'turns'):.1f} | {_m(rs, 'tool_calls'):.1f} |")
    return out


def deeper_table(rows: list[dict]) -> list[str]:
    """One level down: where the tokens and the money go."""
    out = ["| Condition | Input tokens (all turns) | of which cached | Output tokens | Input tokens per turn "
           "| Est. cost: uncached input / cached input / output | Billed |",
           "|---|---|---|---|---|---|---|"]
    for c in CONDITIONS:
        rs = [r for r in rows if r["condition"] == c]
        if not rs:
            continue
        inp, cached, outp = _m(rs, "input_tokens"), _m(rs, "cached_tokens") if any(r.get("cached_tokens") for r in rs) else 0.0, _m(rs, "output_tokens")
        per_turn = mean(r["input_tokens"] / r["turns"] for r in rs if r.get("turns"))
        parts = ((inp - cached) * PRICE_IN, cached * PRICE_CACHED, outp * PRICE_OUT)
        out.append(f"| {LABELS[c]} | {inp:,.0f} | {cached:,.0f} | {outp:,.0f} | {per_turn:,.0f} "
                   f"| ${parts[0]:.3f} / ${parts[1]:.3f} / ${parts[2]:.3f} | ${_m(rs, 'cost_usd'):.3f} |")
    return out


def paired(rows: list[dict], comparisons) -> list[str]:
    out = ["| Comparison | Both right | Only first | Only second | Both wrong | Exact McNemar p |", "|---|---|---|---|---|---|"]
    by = {(r["case_id"], r["condition"]): r["correct"] for r in rows}
    cases = sorted({r["case_id"] for r in rows})
    for a, b in comparisons:
        ps = [(by[(k, a)], by[(k, b)]) for k in cases if (k, a) in by and (k, b) in by]
        if not ps:
            continue
        both, oa = sum(x and y for x, y in ps), sum(x and not y for x, y in ps)
        ob, nn = sum(y and not x for x, y in ps), sum(not x and not y for x, y in ps)
        out.append(f"| {LABELS[a]} vs {LABELS[b]} | {both} | {oa} | {ob} | {nn} | {mcnemar_exact(oa, ob):.2g} |")
    return out


def ratios(rows: list[dict], a: str, b: str) -> list[str]:
    by = {(r["case_id"], r["condition"]): r for r in rows}
    cases = sorted({r["case_id"] for r in rows})
    out = []
    for key, what in (("cost_usd", "cost"), ("input_tokens", "input tokens"), ("output_tokens", "output tokens"),
                      ("seconds", "time"), ("turns", "turns")):
        ps = [(by[(k, a)][key], by[(k, b)][key]) for k in cases if (k, a) in by and (k, b) in by
              and by[(k, a)].get(key) is not None and by[(k, b)].get(key) is not None]
        if len(ps) >= 2 and sum(y for _, y in ps) > 0:
            pt, lo, hi = bootstrap_ratio(ps)
            out.append(f"- {LABELS[a]} / {LABELS[b]}, {what}: **{pt:.2f}x** (95% CI {lo:.2f}-{hi:.2f}, {len(ps)} paired cases)")
    return out


def tool_usage(rows: list[dict]) -> list[str]:
    out = []
    for c in ("span_diffs", "graph"):
        rs = [r for r in rows if r["condition"] == c and r.get("tool_counts")]
        if not rs:
            continue
        names: dict[str, int] = {}
        for r in rs:
            for name, n in r["tool_counts"].items():
                names[name] = names.get(name, 0) + n
        top = ", ".join(f"{n} {k / len(rs):.1f}" for n, k in sorted(names.items(), key=lambda x: -x[1]))
        out.append(f"- {LABELS[c]} ({len(rs)} diagnoses with per-tool counts): calls per diagnosis by tool: {top}")
    return out


def by_length(rows: list[dict], cases: dict[str, dict]) -> list[str]:
    out = ["| Trace length | Cases | " + " | ".join(f"{LABELS[c]}: correct, avg cost, avg input tokens" for c in CONDITIONS) + " |",
           "|---|---|" + "---|" * len(CONDITIONS)]
    present = {r["case_id"] for r in rows if r["case_id"] in cases}
    steps = sorted(cases[k]["agent_steps"] for k in present)
    if not steps:
        return []
    cut = steps[len(steps) // 2]
    for title, sel in ((f"under {cut} agent steps", lambda s: s < cut), (f"{cut}+ agent steps", lambda s: s >= cut)):
        ids = {k for k in present if sel(cases[k]["agent_steps"])}
        cells = []
        for c in CONDITIONS:
            rs = [r for r in rows if r["condition"] == c and r["case_id"] in ids]
            cells.append(f"{sum(r['correct'] for r in rs)}/{len(rs)}, ${_m(rs, 'cost_usd'):.3f}, {_m(rs, 'input_tokens'):,.0f}" if rs else "")
        out.append(f"| {title} | {len(ids)} | " + " | ".join(cells) + " |")
    return out


def repeats(t1: list[dict], t2: list[dict]) -> list[str]:
    out = ["| Condition | Cases repeated | Correct, trial 1 | Correct, trial 2 | Same step named both times "
           "| Cost trial 1 / trial 2 (mean) | Cost spread (mean abs. difference between trials) |",
           "|---|---|---|---|---|---|---|"]
    by1 = {(r["case_id"], r["condition"]): r for r in t1}
    by2 = {(r["case_id"], r["condition"]): r for r in t2}
    both_conditions = {k for k, _ in by2 if (k, "graph") in by2 and (k, "span_diffs") in by2}
    for c in ("span_diffs", "graph"):
        keys = [(k, c) for k in sorted(both_conditions) if (k, c) in by1]
        if not keys:
            continue
        a, b = [by1[k] for k in keys], [by2[k] for k in keys]
        out.append(f"| {LABELS[c]} | {len(keys)} | {sum(r['correct'] for r in a)}/{len(a)} | {sum(r['correct'] for r in b)}/{len(b)} "
                   f"| {sum(x['predicted'] == y['predicted'] for x, y in zip(a, b))}/{len(a)} "
                   f"| ${mean(r['cost_usd'] for r in a):.3f} / ${mean(r['cost_usd'] for r in b):.3f} "
                   f"| ${mean(abs(x['cost_usd'] - y['cost_usd']) for x, y in zip(a, b)):.3f} |")
    return out


def main() -> int:
    rows = load()
    judge(rows)
    t1 = [r for r in rows if r["trial"] == 1]
    t2 = [r for r in rows if r["trial"] == 2]
    cases = {}
    for d in (RESULTS / "h1-2026-12-03", RESULTS / "h1-long-2026-12-04"):
        for line in (d / "cases.jsonl").read_text().splitlines():
            c = json.loads(line)
            cases[c["case_id"]] = c
    (OUT / "results-all.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    lines = ["# H1-SOTA: AgenTrace vs the strongest existing trace-debugging approach\n",
             "Protocol: `evaluation/protocol-sota.md` (fixed before the runs). Debugger: Claude Opus 5.5, reasoning "
             "effort high, read-only. Agent under test: a coding agent on Qwen3.6-35B-A3B. Ground truth comes from the "
             "harness, outside the trace. Intervals: 95% Wilson (accuracy), 95% paired bootstrap (ratios). "
             "p-values: exact McNemar on paired cases.\n",
             "Conditions, each adding one thing: **Raw trace** (conventional tracing, in the prompt) → **+ diffs** "
             "(each step's file changes, in the prompt) → **Span tools + diffs** (the same data as OpenTelemetry "
             "spans, through Alyx/Phoenix-style query tools: the strongest existing system) → **AgenTrace** (its "
             "dependency graph: which file version each step read and wrote, artifact versions, checkpoints).\n"]
    for suite, title in (("long", "Suite B: long runs, silent side effects (28 runs, 41-63 agent steps) — primary"),
                         ("short", "Suite A: short runs, causes visible in the agent's steps (10 runs) — boundary condition")):
        rs = [r for r in t1 if r["suite"] == suite]
        lines += [f"\n## {title}\n", *main_table(rs), "", "### Paired accuracy\n",
                  *paired(rs, [("graph", "span_diffs"), ("span_diffs", "raw_diffs"), ("graph", "raw_diffs"),
                               ("graph", "raw"), ("span_diffs", "raw")]), "",
                  "### Cost and effort, paired\n", *ratios(rs, "graph", "span_diffs"), *ratios(rs, "span_diffs", "raw_diffs"),
                  "", "### One level deeper: where the tokens go\n", *deeper_table(rs), "", *tool_usage(rs + [r for r in t2 if r["suite"] == suite]), ""]
        if suite == "long":
            lines += ["### By trace length\n", *by_length(rs, cases), ""]
    if t2:
        lines += ["\n## Repeat trials (suite B, budget-limited, pre-drawn case order)\n", *repeats(t1, t2), ""]
    lines += ["\n## Both suites (38 runs, trial 1)\n", *main_table(t1), "", *paired(t1, [("graph", "span_diffs")]), "",
              *ratios(t1, "graph", "span_diffs"), ""]
    lines += [
        "\n## Reading the results\n",
        "Written after the runs; the numbers above are produced by this script from the recorded diagnoses.\n",
        "- **Accuracy is a tie with the strongest baseline.** On long runs both reach 28/28. Once the file changes "
        "are in the trace, the strongest existing approach finds silent side effects as well as AgenTrace does. "
        "The accuracy gap is against conventional tracing (raw trace: 0/28), and it comes from the file-change data, "
        "not from AgenTrace's tools.",
        "- **AgenTrace is about half the cost on long runs (pre-registered primary hypothesis: holds).** One level "
        "down: span tools start with a whole-trace preview (about 20k tokens, Alyx's design) and re-read it on every "
        "later turn, about 32k input tokens per turn. AgenTrace's queries return small, targeted results (about 11k "
        "input tokens per turn), so it can take twice the turns and still read 36% fewer tokens and pay 48% less. "
        "The gap grows with trace length (55+ steps: $0.31 vs $0.14 per diagnosis).",
        "- **AgenTrace is slower and writes more.** 1.4x the wall time and 1.7x the output tokens on long runs: more "
        "turns, each with its own reasoning. If latency matters more than cost, span tools are faster.",
        "- **Boundary condition: on short runs AgenTrace has no cost advantage.** Short traces fit in one preview, "
        "so span tools need fewer, cheaper turns (AgenTrace read 1.38x the input tokens). Its suite-A diagnoses also "
        "ran before prompt caching was added, which inflates its billed short-run cost (2.09x); the token ratio is "
        "the fair comparison there. Accuracy: 10/10 vs 9/10 (p = 1).",
        "- **Querying vs pasting the same data (span tools vs raw + diffs):** 0.73x the cost on long runs, but "
        "1.5x on short runs, where pasting the whole trace is cheaper than any tool loop.",
        "\n## Limits\n",
        "- The span-tools baseline is a reproduction from Arize's public description of Alyx (tool names, preview, "
        "output caps) and Phoenix's span access, not their code or prompts. The file-diff span events are "
        "instrumentation a team would have to add; out of the box these platforms record no file state "
        "(that configuration is the raw-trace row).",
        "- One trial per case and condition in the main comparison. Repeat trials were budget-limited to the first "
        "2 cases of the pre-drawn order (both conditions gave the same answer both times; cost varied by about "
        "$0.02). Run-to-run variation is therefore only lightly measured.",
        "- Two task families in suite B (warehouse, billing; 14 runs each, fault at a random step), which are not "
        "independent within a family. Suite A is small (10 runs).",
        "- Ceiling effects: with both at 28/28, the suites cannot separate their accuracy. Harder cases (several "
        "interacting side effects, stale reads in long runs) would be needed to test whether the graph helps "
        "accuracy, not just cost.",
    ]
    total = sum(r.get("cost_usd") or 0 for r in rows)
    lines.append(f"\nDiagnosis cost across all {len(rows)} diagnoses in this report: ${total:.2f} (billed by OpenRouter).")
    (OUT / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
