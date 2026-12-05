"""Collect failed runs with known root causes, for evaluating debuggers (AgenTrace H1).

    python -m coding_agent collect --plan cart-discount:2,sales-summary:3,fx-rates:3,shipping-fee:2

For each task in the plan, runs the agent until it has that many failed runs (or runs out of
attempts) and writes one case per failed run to eval/cases.jsonl. Ground truth is computed outside
the trace, from what the harness knows:

* tool_fault tasks (task.json "fault"): the fault is injected; the root cause is the event it hit.
* agent_mistake tasks (task.json "requirement"): the root cause is the earliest write to the faulty
  file after which the file never contains the required logic (e.g. "ValueError"); the model call
  that issued that write is accepted too, since that is where the decision was made.
* side-effect faults (corrupt_on_tests, revert; long-horizon tasks): the root cause is the tool call
  whose side effect changed the file, kept only if it is the sole cause of the failure: the file was
  not changed again afterwards, and the run passes every check when the file is put back as it was
  just before the fault (a counterfactual re-check, no model calls).

Runs that pass, or that fail without a labelable cause, are discarded (and counted).
"""

from __future__ import annotations

import argparse
import json
import posixpath
import shutil
import tempfile
import time
from pathlib import Path

from agentrace import AgenTrace

from . import config
from .agent import CodingAgent
from .tasks import check, load_task, new_workspace
from .tools import Fault

OUT = config.ROOT / "eval" / "cases.jsonl"


def _norm(path: str | None) -> str | None:
    return posixpath.normpath(path.lstrip("./")) if path else None


def _sole_cause(task, workspace: Path, fault: Fault) -> bool:
    """Would the run have passed without the side effect? (the file restored, everything else kept)"""
    if (workspace / fault.path).read_text() != fault.post_content:
        return False  # changed again after the fault: the counterfactual is not well defined
    with tempfile.TemporaryDirectory(prefix="counterfactual-") as tmp:
        copy = Path(tmp) / "ws"
        shutil.copytree(workspace, copy, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        (copy / fault.path).write_text(fault.pre_content)
        return bool(check(task, copy).get("passed"))


def label(task, agent: CodingAgent, fault: Fault | None) -> dict | None:
    """Ground truth for a failed run, or None if its cause cannot be labelled."""
    if fault is not None and fault.kind in Fault.SIDE_EFFECTS:
        if not fault.hit_event_ids or not _sole_cause(task, agent.trace.workspace, fault):
            return None
        hit = fault.hit_event_ids[0]
        what = (f"rewrote {fault.path} ({fault.find!r} -> {fault.replace!r})" if fault.kind == "corrupt_on_tests"
                else f"restored {fault.path} to its original content")
        return {"root_cause_event_id": hit, "accepted_event_ids": [hit],
                "rule": f"{fault.kind}: a {next(e['name'] for e in agent.tool_log if e['event_id'] == hit)} call at "
                        f"step {fault.hit_step} silently {what}; the run passes with the file restored",
                "fault_step": fault.hit_step, "fault_after_step": fault.after_step}
    if fault is not None:
        if not fault.hit_event_ids:
            return None  # the fault never fired: the run failed for some other reason
        return {"root_cause_event_id": fault.hit_event_ids[0], "accepted_event_ids": [fault.hit_event_ids[0]],
                "rule": f"{fault.kind} injected into {fault.path} ({fault.find!r} -> {fault.replace!r})"}
    req = task.meta.get("requirement")
    if not req:
        return None
    writes = [e for e in agent.tool_log if e["name"] in ("write_file", "edit_file") and not e["is_error"]
              and _norm(e["path"]) == req["path"] and "content_after" in e]
    if not writes or req["must_contain"] in writes[-1]["content_after"]:
        return None  # never wrote the file, or its final version meets the requirement
    first = len(writes) - 1
    while first > 0 and req["must_contain"] not in writes[first - 1]["content_after"]:
        first -= 1
    w = writes[first]
    return {"root_cause_event_id": w["event_id"], "accepted_event_ids": [w["event_id"], w["model_event_id"]],
            "rule": f"earliest write to {req['path']} after which it never contains {req['must_contain']!r}"}


def run_once(task, sink, project: str, verbose: bool = False) -> tuple[str, dict, CodingAgent, Fault | None]:
    fault = Fault.from_dict(task.meta["fault"]) if task.meta.get("fault") else None
    trace = AgenTrace(project=project, workspace=new_workspace(task), sink=sink)
    agent = CodingAgent(trace, task_name=task.name, prompt=task.prompt, fault=fault, tickets=task.tickets,
                        max_steps=task.meta.get("max_steps", config.MAX_STEPS), verbose=verbose)
    with trace.run(task=task.prompt, adapter=agent, adapter_name=config.ADAPTER_NAME) as run:
        agent.run()
    return run.run_id, agent.last_check or {}, agent, fault


def main(argv: list[str] | None = None) -> int:
    from .__main__ import _sink

    p = argparse.ArgumentParser(prog="python -m coding_agent collect", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--plan", required=True, help="task:count,... failed runs wanted per task")
    p.add_argument("--max-attempts", type=int, default=5, help="runs per task before giving up")
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--verbose", action="store_true", help="print every step")
    args = p.parse_args(argv)
    plan = [(name, int(n)) for name, n in (item.split(":") for item in args.plan.split(","))]

    sink, project, _ = _sink(local=False)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    summary = []
    try:
        for name, wanted in plan:
            task = load_task(name)
            got = attempts = 0
            while got < wanted and attempts < args.max_attempts * wanted:
                attempts += 1
                run_id, check, agent, fault = run_once(task, sink, project, verbose=args.verbose)
                sink.flush()
                acc = check.get("acceptance_tests", {})
                if check.get("passed"):
                    print(f"{name}: run {run_id} passed ({agent.state['step']} steps): discarded")
                    continue
                gt = label(task, agent, fault)
                if gt is None:
                    hit = f"fault at step {fault.hit_step}" if fault and fault.hit_event_ids else "fault never fired"
                    print(f"{name}: run {run_id} failed ({agent.state['step']} steps, {hit}) without a labelable "
                          f"cause: discarded")
                    continue
                got += 1
                case = {"case_id": f"{name}-{got}", "run_id": run_id, "task": name,
                        "category": task.meta.get("category"), "note": task.meta.get("note"),
                        "acceptance": {"passed": acc.get("passed"), "failed": acc.get("failed")},
                        "agent_steps": agent.state["step"], **gt, "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
                with args.out.open("a") as f:
                    f.write(json.dumps(case) + "\n")
                print(f"{name}: run {run_id} FAILED ({acc.get('failed')} hidden tests): case {case['case_id']}, "
                      f"root cause {gt['root_cause_event_id']}")
            summary.append((name, got, attempts))
    finally:
        sink.close()
    print("\ncollected:", ", ".join(f"{n} {g}/{a} attempts" for n, g, a in summary), f"-> {args.out}")
    return 0
