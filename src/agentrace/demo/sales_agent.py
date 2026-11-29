"""Deterministic, deliberately faulty sales-report agent (MVP 0 demo).

This is **not** an LLM agent. Its "model" is a scripted planner that returns
tool calls; it is instrumented exactly like a real model call so the trace,
dependency graph and recovery workflow are realistic, but its decisions are
hard-coded:

* Planted root cause: when choosing the deduplication key the planner assumes
  "one row per customer" and picks ``customer_id``. Customers legitimately
  place multiple orders, so valid orders are dropped and revenue is understated.
* An instruction mentioning ``order_id`` makes the planner pick ``order_id``.
* ``summarize_catalog`` reads/writes artifacts unrelated to revenue, so slices
  from the failing report should exclude it.

Execution state is explicit (``self.state``) so it can be checkpointed before
each tool call and restored into a forked branch.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import os
import re
import shutil
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from agentrace.core.launchers import register_launcher
from agentrace.core.replay import register_adapter
from agentrace.sdk.tracer import AgenTrace

ADAPTER_NAME = "sales-report-demo"
PROJECT = "sales-report-demo"
TASK = (
    "Read the provided sales dataset (data/sales.csv), compute the correct total "
    "revenue, and generate a report at out/report.md."
)
CORRECTIVE_INSTRUCTION = (
    "Deduplicate on order_id, not customer_id: customers can place multiple orders, "
    "and only rows that repeat the same order_id are true duplicates."
)
SEED_DIR = Path(__file__).parent / "seed"
SOURCE = "data/sales.csv"
REPORT = "out/report.md"


# ---------------------------------------------------------------------------
# Pure helpers (shared by tools and the validator)
# ---------------------------------------------------------------------------


def _read_rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def _write_rows(rows: list[dict[str, str]], fields: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def _clean(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    cleaned = []
    for row in rows:
        r = {k.strip(): (v or "").strip() for k, v in row.items()}
        r["region"] = r["region"].title()
        cleaned.append(r)
    return cleaned


def _dedupe(rows: list[dict[str, str]], key: str) -> list[dict[str, str]]:
    seen, out = set(), []
    for row in rows:
        if row[key] in seen:
            continue
        seen.add(row[key])
        out.append(row)
    return out


def _revenue(row: dict[str, str]) -> Decimal:
    return Decimal(row["quantity"]) * Decimal(row["unit_price"])


def expected_total_revenue(source_csv: str) -> Decimal:
    """Ground truth used by the validator: clean, dedupe on order_id, sum."""
    return sum(
        (_revenue(r) for r in _dedupe(_clean(_read_rows(source_csv)), "order_id")),
        Decimal("0"),
    )


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class SalesReportAgent:
    """Implements the AgentAdapter protocol (save_state / restore_state / resume)."""

    def __init__(self, trace: AgenTrace, step_delay: float | None = None):
        self.trace = trace
        # seconds to pause before each step, so a live run can be watched and steered
        self.step_delay = (
            float(os.environ.get("AGENTRACE_DEMO_STEP_DELAY") or 0) if step_delay is None else step_delay
        )
        self.state: dict[str, Any] = {
            "task": TASK,
            "step": 0,
            "instructions": [],
            "messages": [{"role": "user", "content": TASK}],
            "pending_action": None,
            "finished": False,
        }
        self._build_tools()

    # ----------------------------------------------------------- adapter API

    def save_state(self) -> dict[str, Any]:
        return copy.deepcopy(self.state)

    def restore_state(self, state: dict[str, Any]) -> None:
        self.state = copy.deepcopy(state)

    def resume(self, instruction: str | None = None) -> dict[str, Any]:
        pending = self.state["pending_action"]
        last = self.state["messages"][-1] if self.state["messages"] else None
        if pending is not None and last == {"role": "assistant", "content": pending}:
            self.state["messages"].pop()  # the tool call never produced a result
        if instruction:
            self.state["instructions"].append(instruction)
            self.state["messages"].append({"role": "user", "content": instruction})
        # Checkpoints sit *before* a tool call whose arguments were already chosen.
        # Drop that pending call and re-plan so the instruction can change it.
        self.state["pending_action"] = None
        return self.run()

    # ------------------------------------------------------------- main loop

    def run(self) -> dict[str, Any]:
        while not self.state["finished"]:
            if self.step_delay:
                time.sleep(self.step_delay)
            # steering from the dashboard joins the instructions the planner reads
            for text in self.trace.take_steering():
                self.state["instructions"].append(text)
                self.state["messages"].append({"role": "user", "content": text})
            action = self.plan(self.state["step"], self.state["instructions"], self.state["messages"])
            self.state["messages"].append({"role": "assistant", "content": action})
            if action["tool"] == "finish":
                self.state["finished"] = True
                break
            self.state["pending_action"] = action
            result = self.tools[action["tool"]](**action["args"])
            self.state["pending_action"] = None
            self.state["messages"].append({"role": "tool", "name": action["tool"], "content": result})
            self.state["step"] += 1
        return self.validate(REPORT, SOURCE)

    # --------------------------------------------------------------- tools

    def _build_tools(self) -> None:
        trace = self.trace
        ws = trace.workspace

        def read_text(path: str) -> str:
            trace.record_read(path)
            return (ws / path).read_text()

        def write_text(path: str, text: str) -> None:
            trace.record_write(path)
            target = ws / trace.ws.resolve(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)

        @trace.model(name="planner")
        def plan(step: int, instructions: list[str], messages: list[dict]) -> dict[str, Any]:
            """Scripted stand-in for an LLM planner (deterministic)."""
            if step == 0:
                return {"thought": "Look at the dataset first.", "tool": "inspect_dataset",
                        "args": {"path": SOURCE}}
            if step == 1:
                return {"thought": "Normalize whitespace and region names.", "tool": "clean_dataset",
                        "args": {"src": SOURCE, "dst": "work/cleaned.csv"}}
            if step == 2:
                if any("order_id" in i for i in instructions):
                    key, why = "order_id", "Following the instruction: duplicates share an order_id."
                else:  # planted flaw
                    key, why = "customer_id", "Each customer should appear once; dedupe on customer_id."
                return {"thought": why, "tool": "deduplicate",
                        "args": {"src": "work/cleaned.csv", "dst": "work/deduped.csv", "key": key}}
            if step == 3:
                return {"thought": "Also summarize the product catalog for the appendix.",
                        "tool": "summarize_catalog",
                        "args": {"src": "data/products.json", "dst": "out/catalog_summary.md"}}
            if step == 4:
                return {"thought": "Compute revenue metrics.", "tool": "compute_metrics",
                        "args": {"src": "work/deduped.csv", "dst": "out/analysis.json"}}
            if step == 5:
                return {"thought": "Write the final report.", "tool": "write_report",
                        "args": {"src": "out/analysis.json", "dst": REPORT}}
            return {"thought": "Done.", "tool": "finish", "args": {}}

        @trace.tool
        def inspect_dataset(path: str) -> dict[str, Any]:
            rows = _read_rows(read_text(path))
            return {"columns": list(rows[0].keys()) if rows else [], "row_count": len(rows),
                    "sample": rows[:2]}

        @trace.tool
        def clean_dataset(src: str, dst: str) -> dict[str, Any]:
            rows = _clean(_read_rows(read_text(src)))
            write_text(dst, _write_rows(rows, list(rows[0].keys())))
            return {"rows_in": len(rows), "rows_out": len(rows)}

        @trace.tool
        def deduplicate(src: str, dst: str, key: str) -> dict[str, Any]:
            rows = _read_rows(read_text(src))
            kept = _dedupe(rows, key)
            write_text(dst, _write_rows(kept, list(rows[0].keys())))
            return {"key": key, "rows_in": len(rows), "rows_out": len(kept),
                    "removed": len(rows) - len(kept)}

        @trace.tool
        def summarize_catalog(src: str, dst: str) -> dict[str, Any]:
            products = json.loads(read_text(src))["products"]
            lines = ["# Product catalog", ""] + [
                f"- {p['name']} ({p['category']}, launched {p['launched']})" for p in products
            ]
            write_text(dst, "\n".join(lines) + "\n")
            return {"products": len(products)}

        @trace.tool
        def compute_metrics(src: str, dst: str) -> dict[str, Any]:
            rows = _read_rows(read_text(src))
            by_region: dict[str, Decimal] = {}
            by_product: dict[str, Decimal] = {}
            for r in rows:
                by_region[r["region"]] = by_region.get(r["region"], Decimal(0)) + _revenue(r)
                by_product[r["product"]] = by_product.get(r["product"], Decimal(0)) + _revenue(r)
            total = sum(by_region.values(), Decimal(0))
            analysis = {
                "total_revenue": str(total),
                "order_count": len(rows),
                "revenue_by_region": {k: str(v) for k, v in sorted(by_region.items())},
                "revenue_by_product": {k: str(v) for k, v in sorted(by_product.items())},
            }
            write_text(dst, json.dumps(analysis, indent=2) + "\n")
            return {"total_revenue": analysis["total_revenue"], "order_count": len(rows)}

        @trace.tool
        def write_report(src: str, dst: str) -> dict[str, Any]:
            a = json.loads(read_text(src))
            lines = [
                "# Sales report", "",
                f"Total revenue: ${a['total_revenue']}",
                f"Orders: {a['order_count']}", "",
                "## Revenue by region", "",
                *[f"- {k}: ${v}" for k, v in a["revenue_by_region"].items()], "",
                "## Revenue by product", "",
                *[f"- {k}: ${v}" for k, v in a["revenue_by_product"].items()],
            ]
            write_text(dst, "\n".join(lines) + "\n")
            return {"path": dst, "total_revenue": a["total_revenue"]}

        @trace.validation(name="validate_report")
        def validate(report: str, source: str) -> dict[str, Any]:
            """Deterministic check: report total == ground truth from the source data."""
            expected = expected_total_revenue(read_text(source))
            try:
                text = read_text(report)
            except FileNotFoundError:
                return {"passed": False, "reason": f"{report} missing", "expected_total": str(expected)}
            match = re.search(r"Total revenue: \$([0-9.]+)", text)
            reported = Decimal(match.group(1)) if match else None
            passed = reported == expected
            return {
                "passed": passed,
                "expected_total": str(expected),
                "reported_total": str(reported) if reported is not None else None,
                "difference": str(expected - reported) if reported is not None else None,
            }

        self.plan = plan
        self.validate = validate
        self.tools = {
            f.__name__: f
            for f in (inspect_dataset, clean_dataset, deduplicate, summarize_catalog,
                      compute_metrics, write_report)
        }


register_adapter(ADAPTER_NAME, SalesReportAgent)


# ---------------------------------------------------------------------------
# Convenience entry points (CLI, API, tests)
# ---------------------------------------------------------------------------


def create_demo_workspace(target: Path) -> Path:
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"demo workspace already exists and is not empty: {target}")
    shutil.copytree(SEED_DIR, target, dirs_exist_ok=True)
    return target


def run_demo(store, workspace: Path | None = None, run_id: str | None = None,
             step_delay: float | None = None) -> str:
    """Run the faulty agent once on a fresh copy of the seed workspace. Returns run_id."""
    from agentrace.models import new_id

    workspace = workspace or (store.home / "demo" / new_id("ws"))
    create_demo_workspace(workspace)
    trace = AgenTrace(project=PROJECT, workspace=workspace, store=store)
    agent = SalesReportAgent(trace, step_delay=step_delay)
    with trace.run(task=TASK, adapter=agent, adapter_name=ADAPTER_NAME, run_id=run_id) as run:
        agent.run()
    return run.run_id


LIVE_STEP_DELAY_S = 1.5

register_launcher(
    ADAPTER_NAME,
    f"Scripted faulty sales-report agent (no LLM), slowed to {LIVE_STEP_DELAY_S:g}s per step so you can "
    "watch it and steer it, e.g. \"deduplicate on order_id\" before step #6.",
    lambda store, run_id: run_demo(store, run_id=run_id, step_delay=LIVE_STEP_DELAY_S),
)
