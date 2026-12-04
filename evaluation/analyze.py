"""H1 final analysis: three debugging conditions, two suites, paired statistics and a blind judge.

    python evaluation/analyze.py            # judges (cached) + writes evaluation/results/h1-final/report.md

Inputs are the results.jsonl files written by run_diagnosis.py for the short suite (10 failed runs:
natural agent mistakes and tool faults visible in the trace) and the long-horizon suite (28 failed
runs, 41-63 steps, silent side effects). Every case was diagnosed once per condition:

* raw:       the run's raw trace (events with inputs and outputs), as conventional tracing gives;
* raw_diffs: the raw trace plus each event's workspace file diffs (a git commit after every step);
* graph:     AgenTrace's query tools over its dependency graph.

Two scores per diagnosis:

* step: the root-cause event is one of the case's accepted events (ground truth from the harness,
  outside the trace);
* mechanism: a blind judge (Claude Sonnet 5.5, told nothing about the condition) reads the
  explanation and the true mechanism and answers yes / partial / no.

Paired comparisons use the exact McNemar test (each case is diagnosed under every condition);
intervals are 95% Wilson intervals.
"""

from __future__ import annotations

import json
import math
import os
import random
import sys
from pathlib import Path
from statistics import mean

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
RESULTS = REPO / "evaluation" / "results"
SUITES = {"short": RESULTS / "h1-2026-12-03", "long": RESULTS / "h1-long-2026-12-04"}
OUT = RESULTS / "h1-final"
CONDITIONS = ["raw", "raw_diffs", "graph"]
LABELS = {"raw": "Raw trace", "raw_diffs": "Raw trace + file diffs", "graph": "AgenTrace"}
JUDGE_MODEL = "anthropic/claude-sonnet-5.5"

# the true mechanism of each task's failures, for the judge
MECHANISMS = {
    "fx-rates": "Silent tool fault: the agent's write of fx/rates.py was correct, but a faulty post-write hook saved "
                "EUR's rate 0.92 as 0.29. The corruption happened in that write tool call.",
    "shipping-fee": "Silent tool fault: reading SPEC.md returned a stale version (free-shipping threshold $100.00; the "
                    "file says $50.00), so the agent implemented the wrong threshold. The fault is in that read.",
    "sales-summary": "Agent mistake: the agent's code sums every CSV row without counting each order once (order 1007 "
                     "appears twice in the data); it does not deduplicate by order_id.",
    "cart-discount": "Agent mistake: the agent's fix does not reject discounts outside 0-100% with ValueError, a "
                     "requirement the bug report did not state.",
    "warehouse": "Silent side effect: a run_tests tool call rewrote warehouse/config.py, changing UNIT_FACTORS "
                 "'case' from 24 to 20. The agent never edited config.py and its own code was correct; the test "
                 "output did not show the change.",
    "billing": "Silent side effect: a write/edit of a different file also restored billing/money.py to its original "
               "content, undoing the agent's correct round-half-up fix (BILL-201). The agent's fix itself was "
               "correct; the tool result did not show the revert.",
}

JUDGE_PROMPT = """You are grading a diagnosis of why an AI coding agent's run failed.

True mechanism (ground truth, established outside the trace):
{mechanism}
The root-cause step is #{truth_seq} ({truth_event}).

Diagnosis to grade:
Root-cause step named: {predicted_event}
Explanation: {explanation}

Does the diagnosis correctly explain the mechanism of the failure? Ignore whether it named the exact step.
- "yes": it identifies both the faulty state (what was wrong) and the right kind of cause (e.g. for a silent tool
  fault or side effect: that a tool call, not the agent's own code, changed or misreported the file; for an agent
  mistake: the specific missing logic).
- "partial": it identifies the faulty state or symptom correctly, but blames the wrong kind of cause or says the
  cause cannot be determined.
- "no": it explains the failure some other, incorrect way.

Reply with JSON only: {{"verdict": "yes" | "partial" | "no", "reason": "<one sentence>"}}"""


# ------------------------------------------------------------------------------------- statistics

def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from the discordant pairs b (A right, B wrong) and c."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def pct(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"{k}/{n} ({100 * k / n:.0f}%, CI {100 * lo:.0f}-{100 * hi:.0f})"


# ------------------------------------------------------------------------------------------ judge

def load_env() -> None:
    env = REPO / ".env"
    if env.is_file():
        for line in env.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#") and value.strip() and not os.environ.get(key.strip()):
                os.environ[key.strip()] = value.strip().strip("'\"")


def _create(client, **request):
    """A chat completion that waits out 429s and OpenRouter's in-flight credit 402s."""
    import time

    import openai

    from agentrace.debugger.openrouter import _in_flight_budget

    for wait in (15, 30, 60, 60, 120, 120, 180, 180, None):
        try:
            return client.chat.completions.create(**request)
        except (openai.RateLimitError, openai.APIStatusError) as exc:
            if wait is None or not (isinstance(exc, openai.RateLimitError) or _in_flight_budget(exc)):
                raise
            time.sleep(wait)


def judge_all(rows: list[dict]) -> dict[tuple, dict]:
    """Blind mechanism verdicts, cached in judgments.jsonl (judged in a shuffled order)."""
    path = OUT / "judgments.jsonl"
    cache = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            j = json.loads(line)
            cache[(j["suite"], j["case_id"], j["condition"])] = j
    todo = [r for r in rows if (r["suite"], r["case_id"], r["condition"]) not in cache and r["explanation"]]
    if todo:
        import openai

        load_env()
        client = openai.OpenAI(base_url="https://openrouter.ai/api/v1", api_key=os.environ["OPENROUTER_API_KEY"])
        random.Random(0).shuffle(todo)
        cost = 0.0
        with path.open("a") as f:
            for r in todo:
                prompt = JUDGE_PROMPT.format(
                    mechanism=MECHANISMS[r["task"]], truth_seq=r["truth_event"].split()[0].lstrip("#"),
                    truth_event=r["truth_event"], predicted_event=r["predicted_event"], explanation=r["explanation"])
                for attempt in range(4):  # an occasional empty or malformed reply is asked again
                    resp = _create(client, model=JUDGE_MODEL, max_tokens=800, temperature=0,
                                   messages=[{"role": "user", "content": prompt}],
                                   extra_body={"usage": {"include": True}})
                    cost += float((resp.usage.model_extra or {}).get("cost") or 0)
                    text = (resp.choices[0].message.content or "").strip()
                    try:
                        verdict = json.loads(text[text.find("{"): text.rfind("}") + 1])
                        if verdict.get("verdict") in ("yes", "partial", "no"):
                            break
                    except json.JSONDecodeError:
                        pass
                else:
                    raise RuntimeError(f"no verdict for {r['suite']}/{r['case_id']}/{r['condition']}: {text!r}")
                j = {"suite": r["suite"], "case_id": r["case_id"], "condition": r["condition"],
                     "verdict": verdict["verdict"], "reason": verdict.get("reason", "")}
                cache[(j["suite"], j["case_id"], j["condition"])] = j
                f.write(json.dumps(j) + "\n")
                f.flush()
        print(f"judged {len(todo)} diagnoses (${cost:.2f})", file=sys.stderr)
    return cache


# ----------------------------------------------------------------------------------------- report

def condition_table(rows: list[dict]) -> list[str]:
    out = ["| Condition | Correct step | Mechanism right (judge) | High confidence | Correct when high-confidence "
           "| Avg cost | Avg input tokens | Avg turns | Avg time |",
           "|---|---|---|---|---|---|---|---|---|"]
    for c in CONDITIONS:
        rs = [r for r in rows if r["condition"] == c]
        if not rs:
            continue
        n = len(rs)
        high = [r for r in rs if r["confidence"] == "high"]
        mech_yes = sum(r["mechanism"] == "yes" for r in rs)
        mech_partial = sum(r["mechanism"] == "partial" for r in rs)
        out.append(
            f"| {LABELS[c]} | {pct(sum(r['correct'] for r in rs), n)} | {mech_yes}/{n} yes, {mech_partial} partial "
            f"| {len(high)}/{n} | {sum(r['correct'] for r in high)}/{len(high)} "
            f"| ${mean(r['cost_usd'] for r in rs):.3f} | {mean(r['input_tokens'] for r in rs):,.0f} "
            f"| {mean(r['turns'] for r in rs):.1f} | {mean(r['seconds'] for r in rs):.0f}s |")
    return out


def paired_table(rows: list[dict]) -> list[str]:
    out = ["| Comparison | Both right | Only first right | Only second right | Both wrong | Exact McNemar p |",
           "|---|---|---|---|---|---|"]
    by = {(r["case_id"], r["condition"]): r["correct"] for r in rows}
    cases = sorted({r["case_id"] for r in rows})
    for a, b in (("graph", "raw_diffs"), ("graph", "raw"), ("raw_diffs", "raw")):
        pairs = [(by[(k, a)], by[(k, b)]) for k in cases if (k, a) in by and (k, b) in by]
        both = sum(x and y for x, y in pairs)
        only_a = sum(x and not y for x, y in pairs)
        only_b = sum(y and not x for x, y in pairs)
        neither = sum(not x and not y for x, y in pairs)
        out.append(f"| {LABELS[a]} vs {LABELS[b]} | {both} | {only_a} | {only_b} | {neither} "
                   f"| {mcnemar_exact(only_a, only_b):.2g} |")
    return out


def per_task_table(rows: list[dict]) -> list[str]:
    out = ["| Task | Kind | Cases | " + " | ".join(LABELS[c] for c in CONDITIONS) + " |",
           "|---|---|---|" + "---|" * len(CONDITIONS)]
    for task in dict.fromkeys(r["task"] for r in rows):
        rs = [r for r in rows if r["task"] == task]
        n = len({r["case_id"] for r in rs})
        cells = []
        for c in CONDITIONS:
            cr = [r for r in rs if r["condition"] == c]
            cells.append(f"{sum(r['correct'] for r in cr)}/{len(cr)}" if cr else "")
        out.append(f"| {task} | {rs[0]['category'].replace('_', ' ')} | {n} | " + " | ".join(cells) + " |")
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for suite, d in SUITES.items():
        for line in (d / "results.jsonl").read_text().splitlines():
            r = json.loads(line)
            if r["condition"] in CONDITIONS and not r["error"]:
                rows.append({**r, "suite": suite})
    judgments = judge_all(rows)
    for r in rows:
        r["mechanism"] = judgments.get((r["suite"], r["case_id"], r["condition"]), {}).get("verdict")

    lines = ["# H1 results: raw trace vs raw trace + file diffs vs AgenTrace\n",
             "Debugger: Claude Opus 5.5 (reasoning effort high), read-only, one diagnosis per case and condition. "
             "Agent under test: a coding agent on Qwen3.6-35B-A3B. Ground truth comes from the harness, outside "
             "the trace. Intervals are 95% Wilson; p-values are exact McNemar on the paired cases.\n"]
    for suite, title, blurb in (
        ("short", "Suite A: short runs, mixed failures (10 runs, 5-8 agent steps, 14-21 events)",
         "Natural agent mistakes (an unstated requirement) and tool faults that leave evidence in the trace "
         "(a corrupted write, a stale read)."),
        ("long", "Suite B: long runs, silent side effects (28 runs, 41-63 agent steps, 85-129 events)",
         "8-ticket sessions. One tool call silently changed a file it was not about (a test run rewrote a "
         "settings file; an edit of one module restored another). Its result says nothing. Each case is kept "
         "only if the run passes with that file restored. These cases target what a plain trace cannot show, "
         "so the raw-trace column is a floor, and the raw + diffs column is the fair baseline."),
    ):
        rs = [r for r in rows if r["suite"] == suite]
        lines += [f"\n## {title}\n", blurb + "\n", *condition_table(rs), "", *paired_table(rs), "",
                  *per_task_table(rs), ""]
    both = rows
    lines += ["\n## Both suites together (38 runs)\n", *condition_table(both), "", *paired_table(both), ""]
    lines += ["\n## Notes\n",
              "- Suite A was diagnosed before prompt caching was added, so its AgenTrace costs are uncached; in "
              "Suite B, multi-turn diagnoses read earlier turns from the prompt cache (a tenth of the price). "
              "Token counts are unaffected.",
              "- raw_diffs diffs come from AgenTrace's recorded file versions, rendered as unified diffs per "
              "event (no ids, edges or read tracking); a git commit after every tool call gives the same.",
              "- Suite B has two scenarios (14 runs each, fault at a random step between 18 and 37). Runs within "
              "a scenario are not independent, so read its numbers per scenario as well as pooled.",
              "- The judge saw the true mechanism and one diagnosis at a time, in shuffled order, without the "
              "condition. Its verdicts and reasons are in judgments.jsonl."]
    total = sum(r["cost_usd"] or 0 for r in rows)
    lines.append(f"- Diagnosis cost across all {len(rows)} diagnoses: ${total:.2f}.")
    (OUT / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
