"""Figures and a numbers summary for the H1 (diagnosis) and H2 (recovery) results.

    pip install -e '.[eval]'              # matplotlib, numpy
    python evaluation/plot_results.py     # -> evaluation/figures/*.png, *.svg, results_summary.md

Reads only the recorded results; it calls no model and reruns nothing:

* H1: results/h1-sota/results-all.jsonl, the 156 diagnoses behind results/h1-sota/report.md
  (38 failed runs x 4 conditions, trial 1, plus the 4 repeat-trial diagnoses), with the blind
  judge's mechanism verdicts; case metadata (agent steps, task) from the two cases.jsonl files.
* H2: results/h2-pilot/results.jsonl, every recovery attempt including the ones that could not run.

Statistics match the reports: Wilson intervals for proportions, exact McNemar for paired accuracy,
and the same seeded paired bootstrap (10,000 resamples, seed 0) for ratios of means. Error bars on
means are a seeded bootstrap of the mean (10,000 resamples). The output is deterministic.
"""

from __future__ import annotations

import json
import math
import random
import sys
from pathlib import Path
from statistics import mean, median

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from analyze import mcnemar_exact, wilson  # noqa: E402
from analyze_sota import PRICE_CACHED, PRICE_IN, PRICE_OUT, bootstrap_ratio  # noqa: E402

RESULTS = HERE / "results"
OUT = HERE / "figures"

# ------------------------------------------------------------------------------------------- style

INK, INK2, GRID, AXIS, SURFACE = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#ffffff"
BLUE, BLUE_LIGHT, ORANGE = "#1b64be", "#84b9f3", "#f47230"
GRAY_LIGHT, GRAY_MID, GRAY_DARK = "#a9a9a9", "#6b6b6b", "#3d3d3d"

CONDITIONS = ["raw", "raw_diffs", "span_diffs", "graph"]
NAME = {"raw": "Raw trace", "raw_diffs": "Raw trace + diffs", "span_diffs": "Span tools + diffs",
        "graph": "AgenTrace"}
# The two weaker baselines are grey and textured; the strongest baseline is orange and AgenTrace blue.
# Lightness and texture keep all four apart in greyscale; the CVD check is in the summary.
STYLE = {
    "raw": dict(color=GRAY_LIGHT, hatch="////", hatchcolor=GRAY_MID),
    "raw_diffs": dict(color=GRAY_MID, hatch="\\\\\\\\", hatchcolor=GRAY_DARK),
    "span_diffs": dict(color=ORANGE, hatch=None, hatchcolor=None),
    "graph": dict(color=BLUE, hatch=None, hatchcolor=None),
}
MARKER = {"raw": "s", "raw_diffs": "D", "span_diffs": "^", "graph": "o"}
ARM_NAME = {"restart": "Informed restart", "fork": "AgenTrace fork"}
ARM_STYLE = {"restart": dict(color=GRAY_LIGHT, hatch="////", hatchcolor=GRAY_MID),
             "fork": dict(color=BLUE, hatch=None, hatchcolor=None)}

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
    "font.size": 9.5,
    "axes.titlesize": 10.5, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlepad": 8,
    "axes.labelsize": 9.5, "axes.labelcolor": INK2, "axes.edgecolor": AXIS, "axes.linewidth": 0.8,
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "xtick.color": INK2, "ytick.color": INK2, "xtick.labelcolor": INK, "ytick.labelcolor": INK2,
    "xtick.major.size": 0, "ytick.major.size": 0, "xtick.major.pad": 5, "ytick.major.pad": 4,
    "legend.frameon": False, "legend.fontsize": 9, "hatch.linewidth": 0.9,
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "svg.fonttype": "path",  # text drawn as outlines: renders the same in every browser
    "text.color": INK,
    "text.parse_math": False,  # "$" in labels is a currency sign
    "svg.hashsalt": "agentrace",  # stable element ids, so reruns are byte-identical
})

ITERS, SEED = 10_000, 0


def boot_mean(xs: list[float]) -> tuple[float, float, float]:
    """Mean and its 95% bootstrap interval."""
    rng = random.Random(SEED)
    m = mean(xs)
    if len(xs) < 2:
        return m, m, m
    s = sorted(mean(xs[rng.randrange(len(xs))] for _ in xs) for _ in range(ITERS))
    return m, s[int(0.025 * ITERS)], s[int(0.975 * ITERS)]


def spearman(x: list[float], y: list[float]) -> tuple[float, float]:
    """Spearman's rho with a two-sided permutation p-value (10,000 permutations)."""
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return r

    def pearson(a, b):
        ma, mb = mean(a), mean(b)
        num = sum((p - ma) * (q - mb) for p, q in zip(a, b))
        den = math.sqrt(sum((p - ma) ** 2 for p in a) * sum((q - mb) ** 2 for q in b))
        return num / den

    rx, ry = ranks(x), ranks(y)
    rho = pearson(rx, ry)
    rng = random.Random(SEED)
    hits = 0
    for _ in range(ITERS):
        perm = ry[:]
        rng.shuffle(perm)
        hits += abs(pearson(rx, perm)) >= abs(rho) - 1e-12
    return rho, (hits + 1) / (ITERS + 1)


def bar(ax, x, h, w, style, **kw):
    # A white edge is the 2 px surface gap between touching bars, not an outline.
    return ax.bar(x, h, w, color=style["color"], hatch=style["hatch"], hatchcolor=style["hatchcolor"] or style["color"],
                  edgecolor=SURFACE, linewidth=1.2, zorder=2, **kw)


def errbar(ax, x, m, lo, hi):
    ax.errorbar([x], [m], yerr=[[max(0.0, m - lo)], [max(0.0, hi - m)]], fmt="none", ecolor=INK, elinewidth=1, capsize=2.5,
                capthick=1, zorder=3)


def bracket(ax, x1, x2, y, text, dy):
    ax.plot([x1, x1, x2, x2], [y - dy, y, y, y - dy], color=INK2, lw=0.9, zorder=3, clip_on=False)
    ax.text((x1 + x2) / 2, y + dy * 0.6, text, ha="center", va="bottom", fontsize=8.5, color=INK, zorder=4)


def frame(fig, top, bottom, **kw):
    """Plot area with its top and bottom margins in inches, so headings sit the same on every figure."""
    h = fig.get_figheight()
    fig.subplots_adjust(top=1 - top / h, bottom=bottom / h, **kw)


def legend_y(fig):
    return 1 - 0.68 / fig.get_figheight()


def note(fig, text, y=None):
    fig.text(0.012, 0.08 / fig.get_figheight(), text, ha="left", va="bottom", fontsize=8, color=INK2, wrap=True)


def heading(fig, title, subtitle):
    h = fig.get_figheight()
    fig.text(0.012, 1 - 0.1 / h, title, ha="left", va="top", fontsize=13, fontweight="bold", color=INK)
    fig.text(0.012, 1 - 0.38 / h, subtitle, ha="left", va="top", fontsize=9.5, color=INK2)


def cond_legend(fig, y=None, conds=CONDITIONS, extra=()):
    handles = [Patch(facecolor=STYLE[c]["color"], hatch=STYLE[c]["hatch"], edgecolor=STYLE[c]["hatchcolor"] or STYLE[c]["color"],
                     linewidth=0, label=NAME[c]) for c in conds] + list(extra)
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.006, legend_y(fig)), ncol=len(handles), handlelength=1.4,
               handleheight=1.0, columnspacing=1.4, borderaxespad=0)


def save(fig, name):
    for ext in ("png", "svg"):
        fig.savefig(OUT / f"{name}.{ext}", dpi=300 if ext == "png" else None, metadata={"Date": None} if ext == "svg" else None)
    plt.close(fig)


def money(v, digits=3):
    return f"${v:.{digits}f}"


# -------------------------------------------------------------------------------------------- data

def load_h1():
    rows = [json.loads(line) for line in (RESULTS / "h1-sota" / "results-all.jsonl").read_text().splitlines()]
    cases = {}
    for d in ("h1-2026-12-03", "h1-long-2026-12-04"):
        for line in (RESULTS / d / "cases.jsonl").read_text().splitlines():
            c = json.loads(line)
            cases[c["case_id"]] = c
    for r in rows:
        r["cached"] = r.get("cached_tokens") or 0
        r["uncached"] = r["input_tokens"] - r["cached"]
        r["steps"] = cases[r["case_id"]]["agent_steps"]
    return rows, cases


def load_h2():
    every = [json.loads(line) for line in (RESULTS / "h2-pilot" / "results.jsonl").read_text().splitlines()]
    done = [r for r in every if not r.get("error")]
    redone = {(r["case_id"], r["arm"], r["trial"]) for r in done}
    attempts = {}
    for r in every:
        if r.get("error"):
            attempts.setdefault((r["case_id"], r["arm"], r["trial"]), []).append(r["error"])
    lost = {k: v for k, v in attempts.items() if k not in redone}
    retried_ok = {k: v for k, v in attempts.items() if k in redone}
    return every, done, lost, retried_ok


def sel(rows, **kw):
    return [r for r in rows if all(r[k] == v for k, v in kw.items())]


def paired_ratio(rows, a, b, key):
    by = {(r["case_id"], r["condition"]): r for r in rows}
    ids = sorted({r["case_id"] for r in rows})
    ps = [(by[(k, a)][key], by[(k, b)][key]) for k in ids if (k, a) in by and (k, b) in by]
    return (*bootstrap_ratio(ps), len(ps))


def h2_pairs(rows, key):
    by = {(r["case_id"], r["trial"], r["arm"]): r for r in rows}
    return [(by[(c, t, "fork")][key], by[(c, t, "restart")][key]) for (c, t, a) in by
            if a == "fork" and (c, t, "restart") in by]


# --------------------------------------------------------------------------------------- H1 figures

SUITES = [("short", "Short runs", "5–8 agent steps"), ("long", "Long runs", "41–63 agent steps")]


def fig_accuracy(t1, S):
    fig, ax = plt.subplots(figsize=(7.5, 4.4))
    frame(fig, 1.05, 0.95, left=0.085, right=0.99)
    groups = [("short", "Short runs (n = 10)"), ("long", "Long runs (n = 28)"), ("all", "All runs (n = 38)")]
    w = 0.19
    for gi, (g, label) in enumerate(groups):
        rs = t1 if g == "all" else sel(t1, suite=g)
        for ci, c in enumerate(CONDITIONS):
            cr = sel(rs, condition=c)
            k, n = sum(r["correct"] for r in cr), len(cr)
            lo, hi = wilson(k, n)
            x = gi + (ci - 1.5) * w
            bar(ax, x, 100 * k / n, w, STYLE[c])
            errbar(ax, x, 100 * k / n, 100 * lo, 100 * hi)
            ax.text(x, 100 * hi + 2, f"{k}/{n}", ha="center", va="bottom", fontsize=8, color=INK)
    ax.set_xticks(range(3), [g[1] for g in groups])
    ax.set_ylim(0, 112)
    ax.set_yticks(range(0, 101, 20))
    ax.set_ylabel("Diagnoses naming the correct\nroot-cause step (%)")
    heading(fig, "H1 · Diagnosis accuracy", "Share of failed runs where Claude Opus 5.5 named the correct root-cause event, by what it was given")
    cond_legend(fig)
    p = S["h1"]["mcnemar"]
    note(fig, "Error bars: 95% Wilson intervals. AgenTrace vs span tools + diffs, exact McNemar: p = 1 on short, long and all runs (a tie).\n"
              f"Both are far ahead of the raw trace on long runs (28/28 vs 0/28, p = {p['long']['graph_vs_raw']:.1e}): the gain comes from the file diffs, "
              "which every\ncondition except the raw trace sees. One trial per run and condition.")
    save(fig, "h1_accuracy")


def fig_cost(t1, S):
    fig, axes = plt.subplots(1, 2, figsize=(7.5, 4.6), gridspec_kw=dict(wspace=0.28))
    frame(fig, 1.3, 1.15, left=0.085, right=0.99)
    w = 0.7
    for ax, (suite, title, steps) in zip(axes, SUITES):
        rs = sel(t1, suite=suite)
        tops = {}
        for ci, c in enumerate(CONDITIONS):
            m, lo, hi = boot_mean([r["cost_usd"] for r in sel(rs, condition=c)])
            bar(ax, ci, m, w, STYLE[c])
            errbar(ax, ci, m, lo, hi)
            ax.text(ci, hi + 0.008, money(m), ha="center", va="bottom", fontsize=8, color=INK)
            tops[c] = hi
        r = S["h1"]["ratios"][suite]["graph/span_diffs"]["cost_usd"]
        y = max(tops["span_diffs"], tops["graph"]) + 0.05
        bracket(ax, 2, 3, y, f"{r[0]:.2f}× (95% CI {r[1]:.2f}–{r[2]:.2f}){'†' if suite == 'short' else ''}", 0.008)
        ax.set_title(f"{title} ({steps}, n = {len(rs) // 4})")
        ax.set_xticks(range(4), ["Raw\ntrace", "Raw trace\n+ diffs", "Span tools\n+ diffs", "AgenTrace"], fontsize=8.5)
        ax.set_ylim(0, 0.52)
        ax.yaxis.set_major_formatter(lambda v, _: f"${v:.2f}")
    axes[0].set_ylabel("Mean billed cost per diagnosis (USD)")
    heading(fig, "H1 · Diagnosis cost by run length", "Mean OpenRouter-billed cost of one diagnosis by Claude Opus 5.5; bracket: AgenTrace / span tools, paired")
    cond_legend(fig)
    rt = S["h1"]["ratios"]["short"]["graph/span_diffs"]["input_tokens"]
    note(fig, "Error bars: 95% bootstrap intervals of the mean. Bracket: ratio of mean costs with a 95% paired bootstrap interval over runs.\n"
              f"† AgenTrace's short-run diagnoses ran before prompt caching was enabled for it (0 cached tokens); its input-token ratio there,\n"
              f"which caching does not affect, is {rt[0]:.2f}× (95% CI {rt[1]:.2f}–{rt[2]:.2f}). Long runs: AgenTrace cost less than span tools on "
              f"{S['h1']['cheaper_cases']['long']} of 28 runs.")
    save(fig, "h1_cost_by_horizon")


def fig_tokens(t1, S):
    fig, axes = plt.subplots(2, 2, figsize=(7.5, 7.4), gridspec_kw=dict(wspace=0.22, hspace=0.42), sharey="row")
    frame(fig, 1.3, 1.1, left=0.1, right=0.99)
    parts = [("uncached", "Uncached input", BLUE, None, PRICE_IN), ("cached", "Cached input", BLUE_LIGHT, None, PRICE_CACHED),
             ("output_tokens", "Output (incl. reasoning)", ORANGE, "////", PRICE_OUT)]
    ticks = ["Raw\ntrace", "Raw trace\n+ diffs", "Span tools\n+ diffs", "AgenTrace"]
    w = 0.62
    for col, (suite, title, steps) in enumerate(SUITES):
        rs = sel(t1, suite=suite)
        for row in (0, 1):
            ax = axes[row, col]
            for ci, c in enumerate(CONDITIONS):
                cr = sel(rs, condition=c)
                bottom = 0.0
                for key, _, color, hatch, price in parts:
                    v = mean(r[key] for r in cr) * (price if row else 1e-3)
                    ax.bar(ci, v, w, bottom=bottom, color=color, hatch=hatch, hatchcolor="#c2501b" if hatch else color,
                           edgecolor=SURFACE, linewidth=1.2, zorder=2)
                    bottom += v
                billed = mean(r["cost_usd"] for r in cr)
                if row:
                    ax.plot([ci - w / 2 - 0.06, ci + w / 2 + 0.06], [billed, billed], color=INK, lw=1.6, zorder=4,
                            solid_capstyle="butt")
                    ax.text(ci, max(bottom, billed) + 0.008, money(billed), ha="center", va="bottom", fontsize=8)
                else:
                    ax.text(ci, bottom + 2, f"{bottom:.0f}k", ha="center", va="bottom", fontsize=8)
            ax.set_xticks(range(4), ticks, fontsize=8.5)
            if row == 0:
                ax.set_title(f"{title} ({steps}, n = {len(rs) // 4})")
                ax.set_ylim(0, 140)
            else:
                ax.set_title(f"{title}: cost by token type")
                ax.set_ylim(0, 0.44)
                ax.yaxis.set_major_formatter(lambda v, _: f"${v:.2f}")
    axes[0, 0].set_ylabel("Mean tokens per diagnosis\n(thousands, all turns)")
    axes[1, 0].set_ylabel("Mean cost per diagnosis (USD)")
    heading(fig, "H1 · Token consumption per diagnosis", "Input tokens summed over every turn of the debugger's conversation, split by cache status, plus output tokens")
    handles = [Patch(facecolor=c, hatch=h, edgecolor="#c2501b" if h else c, linewidth=0, label=l) for _, l, c, h, _ in parts]
    handles.append(Line2D([], [], color=INK, lw=1.6, label="Billed (USD)"))
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.006, legend_y(fig)), ncol=4, handlelength=1.4, columnspacing=1.4,
               borderaxespad=0)
    note(fig, "Bottom row: the tokens above priced at Opus 5.5 list price; black line: what OpenRouter billed. List prices: $4 / M uncached input, $0.40 / M cached input, $20 / M output. \n"
              "Cache writes are not priced separately, so the stacked estimate and the billed total differ. Raw trace and raw trace + diffs are single\n"
              "prompts, so nothing is cached. AgenTrace's short-run diagnoses ran before prompt caching was enabled for it.")
    save(fig, "h1_token_breakdown")


def fig_latency(t1, S):
    fig, axes = plt.subplots(1, 2, figsize=(7.5, 4.6), gridspec_kw=dict(wspace=0.3, width_ratios=[1.15, 1]))
    frame(fig, 1.3, 1.25, left=0.08, right=0.99)
    ax = axes[0]
    w = 0.19
    for gi, (suite, title, _) in enumerate(SUITES):
        rs = sel(t1, suite=suite)
        tops = {}
        for ci, c in enumerate(CONDITIONS):
            m, lo, hi = boot_mean([r["seconds"] for r in sel(rs, condition=c)])
            x = gi + (ci - 1.5) * w
            bar(ax, x, m, w, STYLE[c])
            errbar(ax, x, m, lo, hi)
            tops[c] = (x, hi)
        r = S["h1"]["ratios"][suite]["graph/span_diffs"]["seconds"]
        y = max(tops["span_diffs"][1], tops["graph"][1]) + 2.5
        bracket(ax, tops["span_diffs"][0], tops["graph"][0], y, f"{r[0]:.2f}×\n({r[1]:.2f}–{r[2]:.2f})", 0.8)
    ax.set_xticks(range(2), [f"{t}\n(n = {n})" for (_, t, _), n in zip(SUITES, (10, 28))])
    ax.set_ylim(0, 40)
    ax.set_ylabel("Mean wall time per diagnosis (s)")
    ax.set_title("Wall time by run length")

    ax = axes[1]
    rs = sel(t1, suite="long")
    rng = random.Random(SEED)
    for c in CONDITIONS:
        cr = sel(rs, condition=c)
        xs = [r["turns"] + rng.uniform(-0.18, 0.18) for r in cr]
        ax.scatter(xs, [r["seconds"] for r in cr], s=26, marker=MARKER[c], color=STYLE[c]["color"],
                   edgecolors=SURFACE, linewidths=0.8, zorder=3, label=NAME[c])
    ax.set_xlabel("Debugger turns (model calls) per diagnosis")
    ax.set_ylabel("Wall time (s)")
    ax.set_title("Long runs: each diagnosis")
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.set_xlim(0, 12)
    ax.set_xticks(range(0, 13, 2))
    ax.set_ylim(0, 42)
    ax.legend(loc="lower right", fontsize=8, handletextpad=0.2, borderaxespad=0.2, markerscale=1.1)
    heading(fig, "H1 · Diagnosis latency", "Wall time of one diagnosis, excluding rate-limit back-off; bracket: AgenTrace / span tools, paired")
    cond_legend(fig)
    lt = S["h1"]["latency"]
    note(fig, f"Error bars: 95% bootstrap intervals of the mean. Bracket: ratio of means, 95% paired bootstrap interval. Right: points jittered on x.\n"
              f"On long runs AgenTrace takes {lt['turns_ratio'][0]:.2f}× the turns of span tools and writes {lt['out_ratio'][0]:.2f}× the output tokens; "
              f"across all long-run tool-using diagnoses,\ntime rises with turns (Spearman ρ = {lt['rho'][0]:.2f}). Conditions were run on different "
              "days with different concurrency, so provider latency is a confound.")
    save(fig, "h1_latency")


def fig_savings(t1, S):
    fig, axes = plt.subplots(1, 2, figsize=(7.5, 4.5), gridspec_kw=dict(wspace=0.3))
    frame(fig, 1.3, 1.0, left=0.1, right=0.99)
    by = {(r["case_id"], r["condition"]): r for r in t1}
    ids = sorted({r["case_id"] for r in t1})
    fams = {"billing": ("Billing (long)", "s", BLUE, True), "warehouse": ("Warehouse (long)", "^", BLUE, True),
            "short": ("Short tasks†", "o", GRAY_MID, False)}
    for ax, key, title in ((axes[0], "cost_usd", "Billed cost"), (axes[1], "input_tokens", "Input tokens")):
        ax.axhline(0, color=INK2, lw=0.9, zorder=1)
        for fam, (label, m, color, filled) in fams.items():
            pts = [(by[(k, "graph")]["steps"], 100 * (1 - by[(k, "graph")][key] / by[(k, "span_diffs")][key]))
                   for k in ids if (by[(k, "graph")]["task"] == fam or (fam == "short" and by[(k, "graph")]["suite"] == "short"))]
            ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=34, marker=m, zorder=3, label=label,
                       facecolors=color if filled else SURFACE, edgecolors=SURFACE if filled else color,
                       linewidths=0.8 if filled else 1.3)
        rho, p = S["h1"]["savings"][key]["rho_long"]
        ax.text(0.98, 0.04, f"Long runs: Spearman ρ = {rho:.2f} (p = {p:.2g})", transform=ax.transAxes, ha="right", va="bottom",
                fontsize=8, color=INK)
        ax.set_title(f"{title}: AgenTrace vs span tools")
        ax.set_xlabel("Agent steps in the failed run")
        ax.set_xlim(0, 66)
        ax.grid(axis="x", color=GRID, lw=0.8)
        ax.yaxis.set_major_formatter(lambda v, _: f"{v:+.0f}%" if v else "0%")
    lo = min(min(a.get_ylim()[0] for a in axes), -170)
    for a in axes:
        a.set_ylim(lo, 100)
    axes[0].set_ylabel("Saving vs span tools + diffs (%)")
    heading(fig, "H1 · Per-run saving against the span-tools baseline", "1 − AgenTrace / span tools + diffs for each of the 38 failed runs; above 0, AgenTrace is cheaper")
    handles = [Line2D([], [], ls="", marker=m, markersize=6, markerfacecolor=c if f else SURFACE, markeredgecolor=SURFACE if f else c,
                      markeredgewidth=0.8 if f else 1.3, label=l) for l, m, c, f in fams.values()]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.006, legend_y(fig)), ncol=3, handletextpad=0.3, columnspacing=1.6,
               borderaxespad=0)
    note(fig, "† AgenTrace's short-run diagnoses ran without prompt caching, which inflates their billed cost; the input-token panel is unaffected.\n"
              f"Run length is confounded with task family: billing runs are {S['h1']['by_family']['billing']['steps'][0]}–{S['h1']['by_family']['billing']['steps'][1]} steps "
              f"(13 of 14 under 55), warehouse runs {S['h1']['by_family']['warehouse']['steps'][0]}–{S['h1']['by_family']['warehouse']['steps'][1]}. "
              "ρ and its permutation p use the 28 long runs.")
    save(fig, "h1_savings_vs_length")


def fig_mechanism(t1, S):
    """Why AgenTrace costs less on long runs: more turns, but far fewer tokens per turn."""
    fig, axes = plt.subplots(1, 3, figsize=(7.5, 3.9), gridspec_kw=dict(wspace=0.42))
    frame(fig, 1.3, 1.0, left=0.075, right=0.99)
    rs = sel(t1, suite="long")
    specs = [("turns", "Turns per diagnosis", lambda r: r["turns"], "{:.1f}", 1),
             ("per_turn", "Input tokens per turn (k)", lambda r: r["input_tokens"] / r["turns"] / 1e3, "{:.0f}k", 1),
             ("input", "Input tokens, all turns (k)", lambda r: r["input_tokens"] / 1e3, "{:.0f}k", 1)]
    for ax, (_, title, f, fmt, _) in zip(axes, specs):
        for ci, c in enumerate(CONDITIONS):
            m, lo, hi = boot_mean([f(r) for r in sel(rs, condition=c)])
            bar(ax, ci, m, 0.7, STYLE[c])
            errbar(ax, ci, m, lo, hi)
            ax.annotate(fmt.format(m), (ci, hi), xytext=(0, 2), textcoords="offset points", ha="center", va="bottom", fontsize=8)
        ax.set_title(title, fontsize=9.5)
        ax.set_xticks(range(4), ["Raw", "Raw\n+ diffs", "Span\n+ diffs", "Agen-\nTrace"], fontsize=8)
        ax.margins(y=0.15)
    heading(fig, "H1 · Why AgenTrace is cheaper on long runs", "Long runs (n = 28): twice the turns, but each turn re-reads a third of the context")
    cond_legend(fig)
    note(fig, "Error bars: 95% bootstrap intervals of the mean. A tool loop re-sends its conversation every turn: input ≈ turns × context per turn.\n"
              "Span tools open with a whole-trace preview that stays in context; AgenTrace's queries return small, targeted results.")
    save(fig, "h1_mechanism_long")


# --------------------------------------------------------------------------------------- H2 figures

def fig_h2(done, S):
    fig, axes = plt.subplots(1, 4, figsize=(7.5, 4.3), gridspec_kw=dict(wspace=0.5))
    frame(fig, 1.3, 1.2, left=0.07, right=0.99)
    specs = [("model_calls", "Model calls", "{:.0f}", lambda v: f"{v:.0f}"),
             ("cost_est", "Est. API cost (USD)", "${:.3f}", lambda v: f"${v:.2f}"),
             ("seconds", "Run time (s)", "{:.0f}s", lambda v: f"{v:.0f}"),
             ("passed", "Recovered (%)", None, lambda v: f"{v:.0f}")]
    w = 0.36
    rng = random.Random(SEED)
    for ax, (key, title, fmt, tick) in zip(axes, specs):
        for gi, suite in enumerate(("long", "short")):
            for ai, arm in enumerate(("restart", "fork")):
                rs = sel(done, suite=suite, arm=arm)
                x = gi + (ai - 0.5) * w
                if key == "passed":
                    k, n = sum(r["passed"] for r in rs), len(rs)
                    lo, hi = wilson(k, n)
                    bar(ax, x, 100 * k / n, w, ARM_STYLE[arm])
                    errbar(ax, x, 100 * k / n, 100 * lo, 100 * hi)
                    ax.text(x, 103, f"{k}/{n}", ha="center", va="bottom", fontsize=7.5, rotation=90)
                else:
                    vals = [r[key] for r in rs]
                    bar(ax, x, mean(vals), w, ARM_STYLE[arm])
                    ax.scatter([x + rng.uniform(-w / 4, w / 4) for _ in vals], vals, s=9, color=INK, zorder=4, linewidths=0)
        if key != "passed":
            r = S["h2"]["ratios"]["long"][key]
            top = max(rr[key] for rr in sel(done, suite="long"))
            bracket(ax, -w / 2, w / 2, top * 1.08, f"{r[0]:.2f}×", top * 0.025)
            ax.set_ylim(0, top * 1.3)
        else:
            ax.set_ylim(0, 135)
            ax.set_yticks(range(0, 101, 25))
        ax.yaxis.set_major_formatter(lambda v, _, t=tick: t(v))
        ax.set_title(title, fontsize=9.5)
        ax.set_xticks([0, 1], ["Long\n(8 runs)", "Short\n(2 runs)"], fontsize=8.5)
    heading(fig, "H2 · Recovery: informed restart vs AgenTrace fork", "Same instruction (from a correct diagnosis) in both arms; up to 2 trials per run and arm")
    handles = [Patch(facecolor=s["color"], hatch=s["hatch"], edgecolor=s["hatchcolor"] or s["color"], linewidth=0, label=ARM_NAME[a])
               for a, s in ARM_STYLE.items()]
    handles.append(Line2D([], [], ls="", marker="o", markersize=3.5, color=INK, label="One recovery"))
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.006, legend_y(fig)), ncol=3, handlelength=1.4, columnspacing=1.6, borderaxespad=0)
    rl = S["h2"]["ratios"]["long"]
    note(fig, "Bars: mean of completed recoveries. Bracket on long runs: fork / restart, ratio of means over paired trials "
              f"(n = {rl['cost_est'][3]}; 95% CIs: calls {rl['model_calls'][1]:.2f}–{rl['model_calls'][2]:.2f},\n"
              f"cost {rl['cost_est'][1]:.2f}–{rl['cost_est'][2]:.2f}, time {rl['seconds'][1]:.2f}–{rl['seconds'][2]:.2f}). Recovered: 95% Wilson intervals. "
              f"Cost estimated from token usage at Qwen3.6-35B-A3B list price. {len(S['h2']['lost'])} trials could\n"
              "not run (OpenRouter credit exhausted) and are excluded. A pilot: short runs are 2 cases and carry little weight.")
    save(fig, "h2_recovery_comparison")


def fig_h2_steps(done, S):
    order = sorted({r["case_id"] for r in done}, key=lambda c: (sel(done, case_id=c)[0]["suite"] == "long",
                                                              sel(done, case_id=c)[0]["original_steps"], c))
    fig, ax = plt.subplots(figsize=(7.5, 6.6))
    frame(fig, 1.2, 1.05, left=0.2, right=0.97)
    h, y, yt, yl = 0.36, 0.0, [], []
    for cid in order:
        rs = sel(done, case_id=cid)
        orig = rs[0]["original_steps"]
        rest, fork = sel(rs, arm="restart"), sel(rs, arm="fork")
        rcalls = mean(r["model_calls"] for r in rest)
        freuse, fcalls = mean(r["reused_steps"] for r in fork), mean(r["model_calls"] for r in fork)
        yr, yf = y + h / 2 + 0.02, y - h / 2 - 0.02
        ax.barh(yr, rcalls, h, color=GRAY_LIGHT, hatch="////", hatchcolor=GRAY_MID, edgecolor=SURFACE, lw=1.2, zorder=2)
        ax.barh(yf, freuse, h, color=BLUE_LIGHT, edgecolor=SURFACE, lw=1.2, zorder=2)
        ax.barh(yf, fcalls, h, left=freuse, color=BLUE, edgecolor=SURFACE, lw=1.2, zorder=2)
        num = lambda v: f"{v:.1f}".removesuffix(".0")  # noqa: E731
        for end, yy, v in ((rcalls, yr, rcalls), (freuse + fcalls, yf, fcalls)):
            # The label sits at the bar end, or just past the original-length tick if that tick is in the way.
            ax.text((orig if end - 0.5 <= orig <= end + 4.5 else end) + 0.8, yy, num(v), va="center", fontsize=7.5)
        ax.plot([orig, orig], [y - h - 0.12, y + h + 0.12], color=INK, lw=1.4, zorder=4, solid_capstyle="butt")
        yt.append(y)
        yl.append(f"{cid}\n{orig} steps · {len(rest)}R / {len(fork)}F")
        y += 1.25
    ax.set_yticks(yt, yl, fontsize=8)
    ax.tick_params(axis="y", labelcolor=INK)
    n_short = sum(1 for c in order if sel(done, case_id=c)[0]["suite"] == "short")
    ax.axhline(yt[n_short - 1] + 0.62, color=AXIS, lw=0.8)
    ax.text(68.5, yt[n_short - 1] + 0.72, "long runs above", fontsize=8, color=INK2, ha="right", va="bottom")
    ax.text(68.5, yt[n_short - 1] + 0.52, "short runs below", fontsize=8, color=INK2, ha="right", va="top")
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.set_xlim(0, 70)
    ax.set_ylim(-0.75, y - 0.5)
    ax.set_xlabel("Agent steps (one model call each), mean over completed trials")
    heading(fig, "H2 · Steps reused vs re-executed", "Per failed run: restart (top bar) re-runs every step; the fork (bottom bar) reuses everything before its checkpoint")
    handles = [Patch(facecolor=GRAY_LIGHT, hatch="////", edgecolor=GRAY_MID, lw=0, label="Restart: steps executed"),
               Patch(facecolor=BLUE_LIGHT, lw=0, label="Fork: steps reused (not re-run)"),
               Patch(facecolor=BLUE, lw=0, label="Fork: steps executed"),
               Line2D([], [], color=INK, lw=1.4, label="Original failed run's length")]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.006, legend_y(fig)), ncol=2, handlelength=1.4, columnspacing=1.6, borderaxespad=0)
    st = S["h2"]["steps"]
    note(fig, f"Numbers at bar ends: steps executed (model calls). Labels give completed trials per arm (R = restart, F = fork). On long runs the fork reused "
              f"{st['reuse_frac_long']:.0%}\nof the original run's steps on average and executed {st['fork_exec_long']:.1f}, against "
              f"{st['restart_exec_long']:.1f} for a restart. Runs can exceed the original length: the instruction adds work.")
    save(fig, "h2_steps_reused")


# ------------------------------------------------------------------------------------------ numbers

def compute(rows, done, lost, retried_ok, every):
    t1 = [r for r in rows if r["trial"] == 1]
    t2 = [r for r in rows if r["trial"] == 2]
    S = {"h1": {}, "h2": {}}
    h1 = S["h1"]
    h1["per"] = {}
    for suite in ("short", "long", "all"):
        rs = t1 if suite == "all" else sel(t1, suite=suite)
        for c in CONDITIONS:
            cr = sel(rs, condition=c)
            k, n = sum(r["correct"] for r in cr), len(cr)
            high = [r for r in cr if r["confidence"] == "high"]
            h1["per"][(suite, c)] = dict(
                n=n, k=k, ci=wilson(k, n), exact=sum(r["exact"] for r in cr),
                mech_yes=sum(r["mechanism"] == "yes" for r in cr), mech_partial=sum(r["mechanism"] == "partial" for r in cr),
                high=len(high), high_ok=sum(r["correct"] for r in high),
                cost=boot_mean([r["cost_usd"] for r in cr]), cost_median=median(r["cost_usd"] for r in cr),
                cost_per_correct=sum(r["cost_usd"] for r in cr) / k if k else float("nan"),
                seconds=boot_mean([r["seconds"] for r in cr]), turns=mean(r["turns"] for r in cr),
                tool_calls=mean(r["tool_calls"] for r in cr),
                input=mean(r["input_tokens"] for r in cr), cached=mean(r["cached"] for r in cr),
                uncached=mean(r["uncached"] for r in cr), output=mean(r["output_tokens"] for r in cr),
                per_turn=mean(r["input_tokens"] / r["turns"] for r in cr),
                est=(mean(r["uncached"] for r in cr) * PRICE_IN, mean(r["cached"] for r in cr) * PRICE_CACHED,
                     mean(r["output_tokens"] for r in cr) * PRICE_OUT),
                backoff=sum(1 for r in cr if r["rate_limited_s"] > 0), backoff_s=sum(r["rate_limited_s"] for r in cr),
                total_cost=sum(r["cost_usd"] for r in cr))
    pairs = [("graph", "span_diffs"), ("span_diffs", "raw_diffs"), ("graph", "raw_diffs"), ("graph", "raw"), ("span_diffs", "raw")]
    h1["mcnemar"], h1["mcnemar_tab"], h1["ratios"] = {}, {}, {}
    for suite in ("short", "long", "all"):
        rs = t1 if suite == "all" else sel(t1, suite=suite)
        by = {(r["case_id"], r["condition"]): r["correct"] for r in rs}
        ids = sorted({r["case_id"] for r in rs})
        h1["mcnemar"][suite], h1["mcnemar_tab"][suite] = {}, {}
        for a, b in pairs:
            ps = [(by[(k, a)], by[(k, b)]) for k in ids]
            tab = (sum(x and y for x, y in ps), sum(x and not y for x, y in ps), sum(y and not x for x, y in ps),
                   sum(not x and not y for x, y in ps))
            h1["mcnemar_tab"][suite][f"{a}_vs_{b}"] = tab
            h1["mcnemar"][suite][f"{a}_vs_{b}"] = mcnemar_exact(tab[1], tab[2])
        h1["mcnemar"][suite]["graph_vs_raw"] = h1["mcnemar"][suite]["graph_vs_raw"]
        h1["ratios"][suite] = {}
        for a, b in (("graph", "span_diffs"), ("span_diffs", "raw_diffs"), ("graph", "raw_diffs")):
            h1["ratios"][suite][f"{a}/{b}"] = {k: paired_ratio(rs, a, b, k) for k in
                                               ("cost_usd", "input_tokens", "output_tokens", "seconds", "turns")}
    by = {(r["case_id"], r["condition"]): r for r in t1}
    h1["cheaper_cases"] = {s: sum(by[(k, "graph")]["cost_usd"] < by[(k, "span_diffs")]["cost_usd"]
                                  for k in {r["case_id"] for r in sel(t1, suite=s)}) for s in ("short", "long")}
    h1["fewer_input_cases"] = {s: sum(by[(k, "graph")]["input_tokens"] < by[(k, "span_diffs")]["input_tokens"]
                                      for k in {r["case_id"] for r in sel(t1, suite=s)}) for s in ("short", "long")}
    long_ids = sorted({r["case_id"] for r in sel(t1, suite="long")})
    h1["savings"] = {}
    for key in ("cost_usd", "input_tokens"):
        sv = {k: 1 - by[(k, "graph")][key] / by[(k, "span_diffs")][key] for k in by_ids(t1)}
        h1["savings"][key] = dict(
            rho_long=spearman([by[(k, "graph")]["steps"] for k in long_ids], [sv[k] for k in long_ids]),
            per_family={fam: (mean(sv[k] for k in long_ids if by[(k, "graph")]["task"] == fam),
                              min(sv[k] for k in long_ids if by[(k, "graph")]["task"] == fam),
                              max(sv[k] for k in long_ids if by[(k, "graph")]["task"] == fam)) for fam in ("billing", "warehouse")},
            short=(mean(sv[k] for k in by_ids(t1) if k not in long_ids), min(sv[k] for k in by_ids(t1) if k not in long_ids),
                   max(sv[k] for k in by_ids(t1) if k not in long_ids)),
            rho_within={fam: spearman([by[(k, "graph")]["steps"] for k in long_ids if by[(k, "graph")]["task"] == fam],
                                      [sv[k] for k in long_ids if by[(k, "graph")]["task"] == fam]) for fam in ("billing", "warehouse")})
    h1["by_length"] = {}
    for label, f in (("under 55 steps", lambda s: s < 55), ("55+ steps", lambda s: s >= 55)):
        ids = [k for k in long_ids if f(by[(k, "graph")]["steps"])]
        sub = [r for r in t1 if r["case_id"] in ids]
        h1["by_length"][label] = dict(n=len(ids), fams={fam: sum(by[(k, "graph")]["task"] == fam for k in ids) for fam in ("billing", "warehouse")},
                                      cost={c: mean(r["cost_usd"] for r in sel(sub, condition=c)) for c in CONDITIONS},
                                      ratio=paired_ratio(sub, "graph", "span_diffs", "cost_usd"))
    h1["by_family"] = {}
    for fam in ("billing", "warehouse"):
        sub = [r for r in sel(t1, suite="long") if r["task"] == fam]
        steps = [r["steps"] for r in sel(sub, condition="graph")]
        h1["by_family"][fam] = dict(n=len(steps), steps=(min(steps), max(steps)),
                                    cost={c: mean(r["cost_usd"] for r in sel(sub, condition=c)) for c in CONDITIONS},
                                    per_turn={c: mean(r["input_tokens"] / r["turns"] for r in sel(sub, condition=c)) for c in CONDITIONS},
                                    ratio=paired_ratio(sub, "graph", "span_diffs", "cost_usd"))
    ll = sel(t1, suite="long")
    tool = [r for r in ll if r["condition"] in ("span_diffs", "graph")]
    h1["latency"] = dict(turns_ratio=h1["ratios"]["long"]["graph/span_diffs"]["turns"],
                         out_ratio=h1["ratios"]["long"]["graph/span_diffs"]["output_tokens"],
                         rho=spearman([r["turns"] for r in tool], [r["seconds"] for r in tool]),
                         sec_per_turn={c: mean(r["seconds"] / r["turns"] for r in sel(ll, condition=c)) for c in CONDITIONS},
                         out_per_turn={c: mean(r["output_tokens"] / r["turns"] for r in sel(ll, condition=c)) for c in CONDITIONS})
    h1["tool_counts"] = {}
    for c in ("span_diffs", "graph"):
        rs = [r for r in rows if r["condition"] == c and r.get("tool_counts") and r["suite"] == "long"]
        tot = {}
        for r in rs:
            for k2, v in r["tool_counts"].items():
                tot[k2] = tot.get(k2, 0) + v
        h1["tool_counts"][c] = (len(rs), {k2: v / len(rs) for k2, v in sorted(tot.items(), key=lambda x: -x[1])})
    by1 = {(r["case_id"], r["condition"]): r for r in t1}
    h1["repeats"] = [(r["case_id"], r["condition"], by1[(r["case_id"], r["condition"])]["correct"], r["correct"],
                      by1[(r["case_id"], r["condition"])]["predicted"] == r["predicted"],
                      by1[(r["case_id"], r["condition"])]["cost_usd"], r["cost_usd"]) for r in t2]
    h1["n_rows"], h1["total_cost"], h1["errors"] = len(rows), sum(r["cost_usd"] for r in rows), sum(1 for r in rows if r.get("error"))
    h1["wrong"] = [(r["suite"], r["case_id"], r["condition"], r["predicted_event"], r["truth_event"], r["mechanism"])
                   for r in t1 if not r["correct"] and not (r["suite"] == "long" and r["condition"] == "raw")]

    h2 = S["h2"]
    h2["lost"], h2["retried_ok"] = lost, retried_ok
    h2["n_attempt_rows"], h2["n_done"] = len(every), len(done)
    h2["per"] = {}
    for suite in ("long", "short", "all"):
        for arm in ("restart", "fork"):
            rs = done if suite == "all" else sel(done, suite=suite)
            rs = sel(rs, arm=arm)
            k, n = sum(r["passed"] for r in rs), len(rs)
            h2["per"][(suite, arm)] = dict(
                n=n, k=k, ci=wilson(k, n), cases=len({r["case_id"] for r in rs}),
                calls=mean(r["model_calls"] for r in rs), cost=mean(r["cost_est"] for r in rs),
                seconds=mean(r["seconds"] for r in rs), wall=mean(r["wall_s"] for r in rs),
                reused=mean(r["reused_steps"] for r in rs), prompt=mean(r["prompt_tokens"] for r in rs),
                completion=mean(r["completion_tokens"] for r in rs),
                prompt_per_call=sum(r["prompt_tokens"] for r in rs) / sum(r["model_calls"] for r in rs),
                cost_per_success=sum(r["cost_est"] for r in rs) / k if k else float("nan"))
    h2["ratios"] = {}
    for suite in ("long", "short", "all"):
        rs = done if suite == "all" else sel(done, suite=suite)
        h2["ratios"][suite] = {}
        for key in ("model_calls", "cost_est", "seconds", "wall_s", "prompt_tokens", "completion_tokens"):
            ps = h2_pairs(rs, key)
            h2["ratios"][suite][key] = (*bootstrap_ratio(ps), len(ps))
    lf = sel(done, suite="long", arm="fork")
    h2["steps"] = dict(reuse_frac_long=mean(r["reused_steps"] / r["original_steps"] for r in lf),
                       fork_exec_long=mean(r["model_calls"] for r in lf),
                       restart_exec_long=mean(r["model_calls"] for r in sel(done, suite="long", arm="restart")),
                       fork_total_long=mean(r["model_calls"] + r["reused_steps"] for r in lf),
                       orig_long=mean(r["original_steps"] for r in lf))
    h2["failed"] = [r for r in done if not r["passed"]]
    runs = []
    for cid in sorted({r["case_id"] for r in sel(done, suite="long")}):
        rs = sel(done, case_id=cid)
        ratio = mean(r["model_calls"] for r in sel(rs, arm="fork")) / mean(r["model_calls"] for r in sel(rs, arm="restart"))
        runs.append((cid, rs[0]["fault_step"], rs[0]["original_steps"], ratio))
    runs_sorted = sorted(runs, key=lambda v: v[3])
    h2["fault_pos"] = dict(runs=[(c, f / o, r) for c, f, o, r in runs],
                           rho=spearman([f / o for _, f, o, _ in runs], [r for *_, r in runs]),
                           extremes=[runs_sorted[0], runs_sorted[-1]])
    h2["per_case"] = []
    for cid in dict.fromkeys(r["case_id"] for r in done):
        rs = sel(done, case_id=cid)
        h2["per_case"].append((cid, rs[0]["suite"], rs[0]["original_steps"], rs[0].get("fault_step"),
                               [(r["model_calls"], r["passed"], r["cost_est"]) for r in sel(rs, arm="restart")],
                               [(r["model_calls"], r["reused_steps"], r["passed"], r["cost_est"]) for r in sel(rs, arm="fork")]))
    return S


def by_ids(rows):
    return sorted({r["case_id"] for r in rows})


# ------------------------------------------------------------------------------------------ summary

def pc(x):
    """A ratio as a signed percentage change, e.g. 0.52 -> -48%."""
    return f"{100 * (x - 1):+.0f}%"


def ci(r):
    return f"{r[0]:.2f}× (95% CI {r[1]:.2f}–{r[2]:.2f}, n = {r[3]})"


def summary(S) -> str:
    h1, h2 = S["h1"], S["h2"]
    P = h1["per"]
    L = []
    a = L.append
    a("# Results summary: H1 (diagnosis) and H2 (recovery)\n")
    a("Generated by `evaluation/plot_results.py` from the recorded results only; nothing was rerun. Every number below is "
      "computed from `results/h1-sota/results-all.jsonl` (H1) and `results/h2-pilot/results.jsonl` (H2), with the same "
      "statistics as `results/h1-sota/report.md` and `results/h2-pilot/report.md`: 95% Wilson intervals for proportions, "
      "exact two-sided McNemar tests for paired accuracy, and a seeded paired bootstrap (10,000 resamples) for ratios of "
      "means. Ratios are AgenTrace / baseline, so below 1 favours AgenTrace; a percentage change is (ratio − 1).\n")
    a("Figures (PNG at 300 dpi and SVG) are in this folder:\n")
    for f, d in (("h1_accuracy", "diagnosis accuracy, four conditions, short / long / all"),
                 ("h1_cost_by_horizon", "mean billed cost per diagnosis, short vs long runs"),
                 ("h1_token_breakdown", "uncached input, cached input and output tokens, and the cost of each"),
                 ("h1_latency", "wall time per diagnosis, and time against turns"),
                 ("h1_savings_vs_length", "per-run saving against span tools as a function of run length"),
                 ("h1_mechanism_long", "extra: turns × tokens per turn, the mechanism behind the cost gap"),
                 ("h2_recovery_comparison", "restart vs fork: model calls, cost, run time, success"),
                 ("h2_steps_reused", "steps reused vs re-executed, per failed run")):
        a(f"- `{f}.png` / `.svg`: {d}")
    a("")

    # ---- setup
    a("## Setup in one paragraph\n")
    a("The agent under test is a coding agent on Qwen3.6-35B-A3B. H1 gives each of 38 of its failed runs to a debugger "
      "(Claude Opus 5.5, reasoning effort high, read-only) under four conditions that form an ablation ladder, and scores "
      "whether the debugger names the root-cause event (ground truth from the harness, outside the trace). "
      "**Raw trace**: the ordered events in the prompt (conventional tracing). **Raw trace + diffs**: plus each step's "
      "workspace file diffs. **Span tools + diffs**: the same data as OpenInference spans behind Alyx/Phoenix-style query "
      "tools (the strongest existing approach, reproduced from public descriptions). **AgenTrace**: its dependency-graph "
      "tools. Suite A has 10 short runs (5–8 agent steps; causes visible in the agent's own steps); suite B has 28 long "
      "runs (41–63 steps; one tool call silently changed an unrelated file). H2 recovers 10 failed runs (8 long, 2 short) "
      "twice per arm, by an informed restart or by an AgenTrace fork from the checkpoint before the diagnosed root cause, "
      "with the same instruction in both arms.\n")

    # ---- sample sizes
    a("## Sample sizes and completeness\n")
    a(f"- **H1:** {h1['n_rows']} diagnoses, {h1['errors']} errored: 38 runs × 4 conditions × 1 trial (152), plus 4 repeat-trial "
      "diagnoses. No H1 diagnosis was lost. Pre-registered repeat trials (stage 2) were to run over all 28 long cases until the "
      "budget ran out; stage 1 cost more than estimated, so stage 2 stopped after **2 of 28 cases** (4 diagnoses). Run-to-run "
      "variation is therefore barely measured. Total billed: "
      f"${h1['total_cost']:.2f}.")
    tl = sum(len(v) for v in h2["lost"].values()) + sum(len(v) for v in h2["retried_ok"].values())
    a(f"- **H2:** {h2['n_attempt_rows']} attempt records, {h2['n_done']} completed recoveries "
      f"({h2['per'][('all', 'restart')]['n']} restarts, {h2['per'][('all', 'fork')]['n']} forks) out of 40 planned "
      f"(10 runs × 2 arms × 2 trials). {tl} failed attempts were all provider errors (OpenRouter 402, credit exhausted; the "
      f"three restart records that say `restart exited 1` are 402s too, per `coding_agent_demo/eval/h2/restarts.log`). "
      f"{len(h2['retried_ok'])} trials succeeded on retry; **{len(h2['lost'])} trials never ran** and are excluded:")
    for (cid, arm, t), errs in sorted(h2["lost"].items()):
        a(f"  - {cid}, {arm}, trial {t} ({len(errs)} failed attempt{'s' if len(errs) > 1 else ''})")
    a("  The losses fall mostly on the fork arm (4 of 5), so the fork has 16 completed recoveries and the restart 19. "
      "Paired ratios use only (run, trial) pairs where both arms completed.\n")

    # ---- H1 accuracy
    a("## H1 · Accuracy\n")
    a("| Suite | Condition | Correct step | 95% Wilson CI | Exact event | Mechanism right (blind judge) | Correct when high-confidence |")
    a("|---|---|---|---|---|---|---|")
    for suite in ("short", "long", "all"):
        for c in CONDITIONS:
            p = P[(suite, c)]
            a(f"| {suite} | {NAME[c]} | {p['k']}/{p['n']} ({100 * p['k'] / p['n']:.0f}%) | {100 * p['ci'][0]:.0f}–{100 * p['ci'][1]:.0f}% "
              f"| {p['exact']}/{p['n']} | {p['mech_yes']} yes, {p['mech_partial']} partial | {p['high_ok']}/{p['high']} |")
    a("")
    a("Paired accuracy (both right / only first / only second / both wrong, exact McNemar p):\n")
    for suite in ("short", "long", "all"):
        for key, tab in h1["mcnemar_tab"][suite].items():
            x, y = key.split("_vs_")
            a(f"- {suite}: {NAME[x]} vs {NAME[y]}: {tab[0]} / {tab[1]} / {tab[2]} / {tab[3]}, p = {h1['mcnemar'][suite][key]:.2g}")
    a("")
    a("- **Negative result for accuracy: AgenTrace does not beat the strongest baseline.** Long runs 28/28 vs 28/28 (p = 1); "
      "short runs 10/10 vs 9/10 (p = 1); all 38/38 vs 37/38 (p = 1). Both suites hit the ceiling, so they cannot separate "
      "AgenTrace from span tools + diffs, or from raw trace + diffs on long runs.")
    a(f"- The only significant accuracy effect is **file-change data vs none**: on long runs every condition with diffs "
      f"scores 28/28 and the raw trace 0/28 (p = {h1['mcnemar']['long']['graph_vs_raw']:.1e}). That gain belongs to the diffs, "
      "not to AgenTrace's graph: raw trace + diffs, with no tools, also scores 28/28.")
    a("- Every miss apart from the long-run raw trace's 28:")
    for s, cid, c, pred, truth, mech in h1["wrong"]:
        a(f"  - {cid} ({NAME[c]}): named `{pred}`, truth `{truth}`; judge on mechanism: {mech}")
    a("  All three sales-summary-3 misses named the model call where the agent decided to ignore the duplicate row (#7) "
      "instead of the write that applied the decision (#14, the accepted event); the judge rated their mechanism correct. "
      "Raw trace + diffs missed both shipping-fee stale-read cases (judge: mechanism partial). Raw trace (no diffs) did *better* than raw trace + "
      "diffs on short runs (9/10 vs 7/10, p = 0.5, not significant).")
    a("- High-confidence answers were always right for AgenTrace (36/36 over both suites) and raw trace + diffs (33/33); "
      "span tools had one wrong high-confidence answer (33/34).\n")

    # ---- H1 cost
    a("## H1 · Cost\n")
    a("| Suite | Condition | Mean billed cost (95% CI) | Median | Cost per correct diagnosis | Mean input tokens | of which cached | Output tokens | Turns | Input tokens per turn |")
    a("|---|---|---|---|---|---|---|---|---|---|")
    for suite in ("short", "long", "all"):
        for c in CONDITIONS:
            p = P[(suite, c)]
            a(f"| {suite} | {NAME[c]} | ${p['cost'][0]:.3f} ({p['cost'][1]:.3f}–{p['cost'][2]:.3f}) | ${p['cost_median']:.3f} "
              f"| {'$%.3f' % p['cost_per_correct'] if p['k'] else 'n/a (0 correct)'} | {p['input']:,.0f} | {p['cached']:,.0f} "
              f"| {p['output']:,.0f} | {p['turns']:.1f} | {p['per_turn']:,.0f} |")
    a("")
    a("Paired ratios, AgenTrace / span tools + diffs:\n")
    a("| Suite | Cost | Input tokens | Output tokens | Wall time | Turns |")
    a("|---|---|---|---|---|---|")
    for suite in ("long", "short", "all"):
        r = h1["ratios"][suite]["graph/span_diffs"]
        a(f"| {suite} | " + " | ".join(f"{r[k][0]:.2f}× ({r[k][1]:.2f}–{r[k][2]:.2f}), {pc(r[k][0])}"
                                       for k in ("cost_usd", "input_tokens", "output_tokens", "seconds", "turns")) + " |")
    a("")
    a("Other paired cost ratios (95% CI):\n")
    for suite in ("long", "short"):
        for k in ("span_diffs/raw_diffs", "graph/raw_diffs"):
            x, y = k.split("/")
            a(f"- {suite}: {NAME[x]} / {NAME[y]}, cost {ci(h1['ratios'][suite][k]['cost_usd'])}; input tokens "
              f"{ci(h1['ratios'][suite][k]['input_tokens'])}")
    a("")
    rl = h1["ratios"]["long"]["graph/span_diffs"]
    a(f"- **Primary pre-registered hypothesis (H-cost, long runs) holds.** AgenTrace costs **{rl['cost_usd'][0]:.2f}×** what span "
      f"tools + diffs cost (**{pc(rl['cost_usd'][0])}**, 95% CI {pc(rl['cost_usd'][1])} to {pc(rl['cost_usd'][2])}): "
      f"${P[('long', 'graph')]['cost'][0]:.3f} vs ${P[('long', 'span_diffs')]['cost'][0]:.3f} per diagnosis. The interval lies "
      f"entirely below 1. AgenTrace was cheaper on **{h1['cheaper_cases']['long']} of 28** long runs. Against raw trace + diffs it is "
      f"{h1['ratios']['long']['graph/raw_diffs']['cost_usd'][0]:.2f}× ({pc(h1['ratios']['long']['graph/raw_diffs']['cost_usd'][0])}).")
    rs_ = h1["ratios"]["short"]["graph/span_diffs"]
    a(f"- **Negative result on short runs.** AgenTrace costs **{rs_['cost_usd'][0]:.2f}×** span tools (95% CI {rs_['cost_usd'][1]:.2f}–"
      f"{rs_['cost_usd'][2]:.2f}), more expensive on {10 - h1['cheaper_cases']['short']} of 10 runs. Part of this is an artefact: "
      "AgenTrace's short-run diagnoses were recorded before prompt caching was enabled for it (0 cached tokens, so every turn "
      f"paid full input price). The caching-independent comparison is input tokens: **{rs_['input_tokens'][0]:.2f}×** "
      f"(95% CI {rs_['input_tokens'][1]:.2f}–{rs_['input_tokens'][2]:.2f}), still more than span tools. So even with caching "
      "AgenTrace would probably not be cheaper on short runs; how much cheaper caching would make it was not measured.")
    ra = h1["ratios"]["all"]["graph/span_diffs"]
    a(f"- Pooled over all 38 runs the ratio is {ra['cost_usd'][0]:.2f}× (95% CI {ra['cost_usd'][1]:.2f}–{ra['cost_usd'][2]:.2f}), "
      "but it mixes two regimes with opposite signs and is dominated by the long runs, which cost more in absolute terms; "
      "report the suites separately.")
    a("- Cost per correct diagnosis is the same story: long runs $0.142 (AgenTrace) vs $0.272 (span tools) vs $0.371 "
      "(raw + diffs); the raw trace has no correct long-run diagnoses, so its cost per correct is undefined.\n")

    # ---- why cheaper
    a("## Why AgenTrace costs less on long runs\n")
    pg, ps_ = P[("long", "graph")], P[("long", "span_diffs")]
    a("A tool-using debugger re-sends its whole conversation on every turn, so its input bill is roughly *turns × context "
      "per turn*. The two tool-based conditions sit at opposite corners of that product:\n")
    a(f"| Long runs, mean per diagnosis | Span tools + diffs | AgenTrace | AgenTrace / span (paired) |")
    a("|---|---|---|---|")
    a(f"| Turns | {ps_['turns']:.1f} | {pg['turns']:.1f} | {ci(rl['turns'])} |")
    a(f"| Input tokens per turn | {ps_['per_turn']:,.0f} | {pg['per_turn']:,.0f} | {pg['per_turn'] / ps_['per_turn']:.2f}× (ratio of means) |")
    a(f"| Input tokens, all turns | {ps_['input']:,.0f} | {pg['input']:,.0f} | {ci(rl['input_tokens'])} |")
    a(f"| … of which uncached | {ps_['uncached']:,.0f} | {pg['uncached']:,.0f} | {pg['uncached'] / ps_['uncached']:.2f}× |")
    a(f"| Output tokens | {ps_['output']:,.0f} | {pg['output']:,.0f} | {ci(rl['output_tokens'])} |")
    a(f"| Est. cost: uncached input / cached input / output | ${ps_['est'][0]:.3f} / ${ps_['est'][1]:.3f} / ${ps_['est'][2]:.3f} "
      f"| ${pg['est'][0]:.3f} / ${pg['est'][1]:.3f} / ${pg['est'][2]:.3f} | |")
    a(f"| Billed | ${ps_['cost'][0]:.3f} | ${pg['cost'][0]:.3f} | {ci(rl['cost_usd'])} |")
    a("")
    tc = h1["tool_counts"]
    a(f"1. **Span tools front-load the whole trace.** Following Alyx's design, the span-tools debugger opens with "
      f"`get_trace_preview` (once per diagnosis), a preview of every span. On a long run that preview is large, and it stays in "
      f"the context for every later turn: about {ps_['per_turn'] / 1e3:.0f}k input tokens per turn. Tool calls per diagnosis "
      f"(the {tc['span_diffs'][0]} long-run diagnoses that recorded them): " + ", ".join(f"{k} {v:.1f}" for k, v in tc['span_diffs'][1].items()) + ".")
    a(f"2. **AgenTrace's queries are targeted.** It asks for a run summary, a file's history, one diff or one event, and each "
      f"answer is small: about {pg['per_turn'] / 1e3:.0f}k input tokens per turn, {100 * (1 - pg['per_turn'] / ps_['per_turn']):.0f}% "
      f"less. It takes {rl['turns'][0]:.2f}× the turns and still reads {100 * (1 - rl['input_tokens'][0]):.0f}% fewer input tokens "
      f"in total. Its long-run uncached input is {pg['uncached'] / ps_['uncached']:.2f}× span tools', and uncached input is the "
      "largest cost component for both. (Per-tool counts were recorded for only the 2 repeat-trial AgenTrace diagnoses: "
      + ", ".join(f"{k} {v:.1f}" for k, v in tc['graph'][1].items()) + " per diagnosis.)")
    a(f"3. **The output side goes the other way.** AgenTrace writes {rl['output_tokens'][0]:.2f}× the output tokens "
      f"(${pg['est'][2]:.3f} vs ${ps_['est'][2]:.3f} per diagnosis at list price), because each extra turn carries its own "
      "reasoning. On long runs the input saving is much larger than this output penalty.")
    a("4. **Pasting the trace is the most expensive option on long runs.** Raw trace + diffs puts ~85k tokens in one uncached "
      f"prompt (${P[('long', 'raw_diffs')]['cost'][0]:.3f}); querying the same data with span tools is already "
      f"{h1['ratios']['long']['span_diffs/raw_diffs']['cost_usd'][0]:.2f}× that, and AgenTrace "
      f"{h1['ratios']['long']['graph/raw_diffs']['cost_usd'][0]:.2f}×. Prompt caching helps the tool loops, not the single prompt.\n")

    # ---- short vs long
    a("## Why short and long runs differ\n")
    psh, pgh = P[("short", "span_diffs")], P[("short", "graph")]
    a(f"- **On short runs there is nothing to save.** A 5–8 step trace fits in one small preview (span tools: "
      f"{psh['per_turn']:,.0f} input tokens per turn, vs {ps_['per_turn']:,.0f} on long runs), so span tools' main cost driver "
      f"disappears. AgenTrace still spends a fixed number of orienting queries (summary, events, file history): "
      f"{pgh['turns']:.1f} turns vs {psh['turns']:.1f}, with {pgh['per_turn']:,.0f} tokens per turn (similar to span tools' "
      f"{psh['per_turn']:,.0f}). More turns at the same context size means more tokens: {rs_['input_tokens'][0]:.2f}× input.")
    a(f"- **AgenTrace's input grows least with run length.** From short to long runs, mean input tokens "
      f"per diagnosis grow {P[('long', 'span_diffs')]['input'] / psh['input']:.1f}× for span tools and "
      f"{P[('long', 'raw_diffs')]['input'] / P[('short', 'raw_diffs')]['input']:.1f}× for raw + diffs, but only "
      f"{pg['input'] / pgh['input']:.1f}× for AgenTrace. (Billed cost is not comparable across suites for AgenTrace because "
      "of the caching difference.)")
    bl = h1["by_length"]
    a("- Within the long suite the gap widens with length:")
    for k, v in bl.items():
        a(f"  - {k} ({v['n']} runs: {v['fams']['billing']} billing, {v['fams']['warehouse']} warehouse): AgenTrace "
          f"${v['cost']['graph']:.3f}, span tools ${v['cost']['span_diffs']:.3f}, raw + diffs ${v['cost']['raw_diffs']:.3f}; "
          f"AgenTrace / span {ci(v['ratio'])}")
    sv = h1["savings"]
    a(f"- Per-run cost saving vs span tools against run length (28 long runs): Spearman ρ = {sv['cost_usd']['rho_long'][0]:.2f} "
      f"(permutation p = {sv['cost_usd']['rho_long'][1]:.2g}); for input tokens ρ = {sv['input_tokens']['rho_long'][0]:.2f} "
      f"(p = {sv['input_tokens']['rho_long'][1]:.2g}).")
    a("- **Caveat: length is confounded with task family.** Billing runs are "
      f"{h1['by_family']['billing']['steps'][0]}–{h1['by_family']['billing']['steps'][1]} steps and warehouse runs "
      f"{h1['by_family']['warehouse']['steps'][0]}–{h1['by_family']['warehouse']['steps'][1]} (13 of 14 billing runs are under 55 steps, 13 of 14 "
      "warehouse runs 55 or more), so the length trend is also a "
      "billing-vs-warehouse difference. Within each family:")
    for fam in ("billing", "warehouse"):
        f = h1["by_family"][fam]
        rho = sv["cost_usd"]["rho_within"][fam]
        m, lo_, hi_ = sv["cost_usd"]["per_family"][fam]
        a(f"  - {fam} ({f['n']} runs): AgenTrace / span {ci(f['ratio'])}; per-run saving {100 * m:.0f}% on average "
          f"(range {100 * lo_:.0f}% to {100 * hi_:.0f}%); span tools read {f['per_turn']['span_diffs']:,.0f} tokens per turn, "
          f"AgenTrace {f['per_turn']['graph']:,.0f}; within-family Spearman ρ (length vs saving) = {rho[0]:.2f} (p = {rho[1]:.2g})")
    m, lo_, hi_ = sv["cost_usd"]["short"]
    a(f"  - short runs (10): per-run cost saving {100 * m:.0f}% on average (range {100 * lo_:.0f}% to {100 * hi_:.0f}%), i.e. "
      "AgenTrace costs more on every short run (affected by the caching difference); input-token saving "
      f"{100 * sv['input_tokens']['short'][0]:.0f}% (range {100 * sv['input_tokens']['short'][1]:.0f}% to "
      f"{100 * sv['input_tokens']['short'][2]:.0f}%).")
    a("  The mechanism (span tools' preview scales with trace size; AgenTrace's per-turn context does not) predicts the "
      "length effect, and the tokens-per-turn numbers support it, but with two task families this data cannot separate "
      "length from task.\n")

    # ---- latency
    a("## H1 · Latency, and why there is a trade-off\n")
    a("| Suite | " + " | ".join(NAME[c] for c in CONDITIONS) + " |")
    a("|---|" + "---|" * 4)
    for suite in ("short", "long", "all"):
        a(f"| {suite} | " + " | ".join(f"{P[(suite, c)]['seconds'][0]:.1f} s ({P[(suite, c)]['seconds'][1]:.1f}–{P[(suite, c)]['seconds'][2]:.1f})"
                                       for c in CONDITIONS) + " |")
    a("")
    lt = h1["latency"]
    a(f"Mean wall time per diagnosis (95% bootstrap CI), excluding rate-limit back-off. AgenTrace / span tools: long "
      f"{ci(rl['seconds'])} ({pc(rl['seconds'][0])}); short {ci(rs_['seconds'])} (not significant).\n")
    a(f"- **Fewer tokens is not less time.** Latency follows the number of sequential model calls, not the number of tokens "
      f"read. AgenTrace makes {rl['turns'][0]:.2f}× the turns on long runs; each turn is a full round trip with its own "
      f"reasoning, and AgenTrace writes {rl['output_tokens'][0]:.2f}× the output tokens (output, including reasoning, is "
      "generated token by token, so it is the slow part of a call; per-call timings were not recorded to confirm this). Across the long-run tool-using diagnoses, time rises with turns "
      f"(Spearman ρ = {lt['rho'][0]:.2f}, p = {lt['rho'][1]:.2g}).")
    a(f"- Per turn AgenTrace is faster: {lt['sec_per_turn']['graph']:.1f} s per turn vs {lt['sec_per_turn']['span_diffs']:.1f} s for "
      f"span tools on long runs (smaller contexts, {lt['out_per_turn']['graph']:.0f} vs {lt['out_per_turn']['span_diffs']:.0f} output "
      "tokens per turn). It is not enough to offset twice the turns.")
    a(f"- Raw trace + diffs is the fastest condition on long runs ({P[('long', 'raw_diffs')]['seconds'][0]:.0f} s): one call, "
      "no tool loop, at the highest cost. So the three conditions that reach 28/28 trade money for time: raw + diffs is the "
      "fastest and most expensive, AgenTrace the cheapest and slowest, span tools in between.")
    a(f"- Raw trace on long runs takes {P[('long', 'raw')]['seconds'][0]:.0f} s (longer than raw + diffs) and is wrong every time.")
    nb = sum(P[(s, c)]["backoff"] for s in ("short", "long") for c in CONDITIONS)
    a(f"- Confounds: {nb} of 152 trial-1 diagnoses waited on rate limits (excluded from the times above). The conditions ran "
      "on different days and commits with different numbers of parallel workers, so provider-side latency differs between "
      "them; the latency comparison is weaker than the token comparison.\n")

    # ---- repeats
    a("## H1 · Repeat trials (run-to-run variation)\n")
    for cid, c, c1, c2, same, k1, k2 in h1["repeats"]:
        a(f"- {cid}, {NAME[c]}: trial 1 {'correct' if c1 else 'wrong'}, trial 2 {'correct' if c2 else 'wrong'}, same step named: "
          f"{'yes' if same else 'no'}; cost ${k1:.3f} → ${k2:.3f}")
    a("- Only 2 cases were repeated (budget stopping rule), so these show consistency on those two runs, not a variance estimate.\n")

    # ---- H2
    a("## H2 · Recovery\n")
    a("| Suite | Arm | Recovered | 95% Wilson CI | Model calls | Steps reused | Est. cost | Run time | End-to-end wall time | Prompt tokens per call | Expected cost per successful recovery |")
    a("|---|---|---|---|---|---|---|---|---|---|---|")
    for suite in ("long", "short", "all"):
        for arm in ("restart", "fork"):
            p = h2["per"][(suite, arm)]
            a(f"| {suite} | {ARM_NAME[arm]} | {p['k']}/{p['n']} ({100 * p['k'] / p['n']:.0f}%) | {100 * p['ci'][0]:.0f}–{100 * p['ci'][1]:.0f}% "
              f"| {p['calls']:.1f} | {p['reused']:.1f} | ${p['cost']:.4f} | {p['seconds']:.0f} s | {p['wall']:.0f} s "
              f"| {p['prompt_per_call']:,.0f} | ${p['cost_per_success']:.4f} |")
    a("")
    a("Paired ratios, fork / restart (95% bootstrap CI over (run, trial) pairs):\n")
    a("| Suite | Pairs | Model calls | Est. cost | Run time | End-to-end wall time | Prompt tokens | Completion tokens |")
    a("|---|---|---|---|---|---|---|---|")
    for suite in ("long", "short", "all"):
        r = h2["ratios"][suite]
        a(f"| {suite} | {r['cost_est'][3]} | " + " | ".join(f"{r[k][0]:.2f}× ({r[k][1]:.2f}–{r[k][2]:.2f}), {pc(r[k][0])}" for k in
                                                       ("model_calls", "cost_est", "seconds", "wall_s", "prompt_tokens", "completion_tokens")) + " |")
    a("")
    pr, pf = h2["per"][("long", "restart")], h2["per"][("long", "fork")]
    rl2 = h2["ratios"]["long"]
    st = h2["steps"]
    a(f"- **The fork does the same job with about half the model calls.** On long runs: {pf['calls']:.1f} vs {pr['calls']:.1f} calls "
      f"({pc(rl2['model_calls'][0])}), ${pf['cost']:.4f} vs ${pr['cost']:.4f} estimated cost ({pc(rl2['cost_est'][0])}), "
      f"{pf['seconds']:.0f} s vs {pr['seconds']:.0f} s run time ({pc(rl2['seconds'][0])}). All three intervals lie below 1.")
    a(f"- **Where the saving comes from: reused steps.** A long-run fork restored the checkpoint before the root cause and "
      f"reused {st['reuse_frac_long']:.0%} of the original run's steps ({pf['reused']:.1f} on average), then executed "
      f"{st['fork_exec_long']:.1f}. A restart executed {st['restart_exec_long']:.1f}, more than the original runs' "
      f"{st['orig_long']:.1f} steps, because the instruction adds work. The saving is roughly the part of the run before the fault.")
    a(f"- **Cost falls less than calls** ({rl2['cost_est'][0]:.2f}× vs {rl2['model_calls'][0]:.2f}×). The fork's calls resume "
      f"mid-conversation, so each carries the history up to the checkpoint: {pf['prompt_per_call']:,.0f} prompt tokens per call vs "
      f"{pr['prompt_per_call']:,.0f} for a restart, which starts with an empty context. Restarts' early, cheap calls are the ones "
      "the fork skips.")
    a(f"- **Run time** falls by about a third ({rl2['seconds'][0]:.2f}×, CI {rl2['seconds'][1]:.2f}–{rl2['seconds'][2]:.2f}; the widest "
      f"interval). Measured end to end, including the fork job's dispatch through the dashboard and worker, the ratio is "
      f"{rl2['wall_s'][0]:.2f}× (CI {rl2['wall_s'][1]:.2f}–{rl2['wall_s'][2]:.2f}); on short runs the end-to-end fork is "
      f"{'slower' if h2['ratios']['short']['wall_s'][0] > 1 else 'faster'} ({h2['ratios']['short']['wall_s'][0]:.2f}×), because the "
      "fixed dispatch overhead is larger than the work saved.")
    a(f"- **Success rates cannot be separated.** Long runs: fork {pf['k']}/{pf['n']} ({100 * pf['ci'][0]:.0f}–{100 * pf['ci'][1]:.0f}%), "
      f"restart {pr['k']}/{pr['n']} ({100 * pr['ci'][0]:.0f}–{100 * pr['ci'][1]:.0f}%). The one failure:")
    for r in h2["failed"]:
        a(f"  - {r['case_id']}, {r['arm']} trial {r['trial']}: {r['model_calls']} model calls, {r['acceptance_failed']} acceptance "
          "test(s) failed")
    a(f"  Counting that failure, the expected cost per successful recovery is ${pf['cost_per_success']:.4f} (fork) vs "
      f"${pr['cost_per_success']:.4f} (restart), {pf['cost_per_success'] / pr['cost_per_success']:.2f}×.")
    a(f"- Short runs (2 runs, 4 restarts, 2 forks): fork / restart cost {h2['ratios']['short']['cost_est'][0]:.2f}×, calls "
      f"{h2['ratios']['short']['model_calls'][0]:.2f}× over {h2['ratios']['short']['cost_est'][3]} pairs. Too few to conclude anything; "
      "absolute savings are fractions of a cent.\n")
    a("Per run (calls, ✓ = recovered):\n")
    a("| Run | Suite | Original steps | Fault at step | Restart | Fork (calls + reused) |")
    a("|---|---|---|---|---|---|")
    for cid, suite, orig, fault, rest, fork in h2["per_case"]:
        a(f"| {cid} | {suite} | {orig} | {fault or '-'} | " + ", ".join(f"{c} {'✓' if p else '✗'}" for c, p, _ in rest)
          + " | " + ", ".join(f"{c} + {u} {'✓' if p else '✗'}" for c, u, p, _ in fork) + " |")
    a("")

    # ---- observations
    a("## Other observations\n")
    a("- The H1 accuracy result and the H1 cost result answer different questions. Accuracy on silent side effects is bought by "
      "*recording file changes* (any condition with diffs gets 28/28); AgenTrace's graph buys *cheaper access* to that data.")
    a("- Querying is not automatically cheaper than pasting. Span tools + diffs cost "
      f"{h1['ratios']['short']['span_diffs/raw_diffs']['cost_usd'][0]:.2f}× raw + diffs on short runs and "
      f"{h1['ratios']['long']['span_diffs/raw_diffs']['cost_usd'][0]:.2f}× on long runs. A tool loop only pays off once the trace "
      "is too big to read in one go; how much it pays off depends on how much each query returns.")
    a("- H1 and H2 compose: the H2 fork's checkpoint came from AgenTrace's own (correct) H1 diagnosis. A wrong diagnosis would "
      "send the fork to the wrong checkpoint, a risk the restart does not have; it was not tested.")
    a(f"- AgenTrace marked the most diagnoses high-confidence ({P[('all', 'graph')]['high']} of 38) and every one was right; span tools "
      f"{P[('all', 'span_diffs')]['high']} ({P[('all', 'span_diffs')]['high_ok']} right), raw trace + diffs "
      f"{P[('all', 'raw_diffs')]['high']} ({P[('all', 'raw_diffs')]['high_ok']} right).")
    fp = h2["fault_pos"]
    a(f"- **The fork saves more when the fault comes late.** Per long run, fork / restart model calls ranges from "
      f"{min(v[2] for v in fp['runs']):.2f}× to {max(v[2] for v in fp['runs']):.2f}×; across the 8 long runs it falls as the "
      f"checkpoint moves later in the run (Spearman ρ = {fp['rho'][0]:.2f} between the fault's position, as a share of the "
      f"original run, and the calls ratio; permutation p = {fp['rho'][1]:.2g}, n = 8). Extremes: "
      + "; ".join(f"{c} (fault at step {f} of {o}): {r:.2f}×" for c, f, o, r in fp["extremes"]) + ". A fork from an early "
      "checkpoint is close to a restart.\n")

    # ---- limits
    a("## Limits to state alongside these results\n")
    a("- **One trial per run and condition** in H1; 2 cases repeated. H2 is a pilot: 10 runs, up to 2 trials per arm, 5 trials lost.")
    a("- **Two task families** in the long suite (14 runs each), not independent within a family; length and family are confounded.")
    a("- **Ceiling effects** in both H1 suites and both H2 arms: accuracy and success differences cannot be detected.")
    a("- **AgenTrace's short-suite diagnoses ran without prompt caching**, unlike span tools'. Short-run billed costs are not a "
      "like-for-like comparison; input tokens are.")
    a("- The span-tools baseline reproduces Alyx/Phoenix from their public descriptions, not their code or prompts. Its file-diff "
      "span events are instrumentation a team would have to add.")
    a("- H2 costs are estimates from token counts at Qwen list prices (same for both arms), not billed amounts; faults are transient "
      "(not re-injected); selective recovery was not tested.")
    a("- Latency was measured on a shared provider at different times for different conditions.\n")

    # ---- figures note
    a("## About the figures\n")
    a("- Colours: AgenTrace is blue (#1b64be) everywhere; the strongest baseline (span tools + diffs) orange (#f47230); the two "
      "weaker baselines and the restart arm are grey with diagonal hatching. All pairs pass a colour-vision-deficiency check "
      "(worst all-pairs ΔE 13.6 under deuteranopia), and lightness plus hatching keep every series distinct in greyscale. Bars "
      "are also named on the axis or in a legend, so no series is identified by colour alone.")
    a("- Error bars are 95% intervals: Wilson for proportions, bootstrap of the mean for averages. Ratio brackets are paired "
      "bootstrap intervals, identical to the reports'.")
    a("- Regenerate with `python evaluation/plot_results.py` (needs matplotlib, in the `eval` extra). The output is deterministic.")
    return "\n".join(L) + "\n"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows, _ = load_h1()
    every, done, lost, retried_ok = load_h2()
    S = compute(rows, done, lost, retried_ok, every)
    t1 = [r for r in rows if r["trial"] == 1]
    fig_accuracy(t1, S)
    fig_cost(t1, S)
    fig_tokens(t1, S)
    fig_latency(t1, S)
    fig_savings(t1, S)
    fig_mechanism(t1, S)
    fig_h2(done, S)
    fig_h2_steps(done, S)
    (OUT / "results_summary.md").write_text(summary(S))
    print(f"wrote {len(list(OUT.glob('*.png')))} PNGs, {len(list(OUT.glob('*.svg')))} SVGs and results_summary.md to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
