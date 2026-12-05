"""H2 pilot: recover failed runs by an informed restart vs an AgenTrace fork.

    python -m coding_agent.recover --trials 2          # needs the AgenTrace servers and `coding_agent worker`s

For each case (a failed run with a known root cause) and trial, two arms get the same corrective
instruction, written from AgenTrace's own diagnosis of the run (H1, graph condition):

* restart: the agent from scratch on a fresh copy of the repository, the instruction added to its
  first message;
* fork:    the dashboard's fork of the checkpoint just before the diagnosed root cause (the files
  and the conversation as they were), resumed with the instruction by the agent's own worker.

The injected fault is not injected again in either arm (a transient fault). Both arms are measured
from their traces in the same way: success (repo + hidden acceptance tests), model calls made,
tokens, estimated cost at Qwen's list price, and wall time. Results: eval/h2/results.jsonl.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config

H2 = config.ROOT / "eval" / "h2"
# this demo lives in the AgenTrace repo, at evaluation/coding_agent_demo
AGENTRACE_REPO = Path(os.environ.get("AGENTRACE_REPO", Path(__file__).resolve().parents[3]))
DIAGNOSES = {"short": AGENTRACE_REPO / "evaluation/results/h1-2026-12-03/results.jsonl",
             "long": AGENTRACE_REPO / "evaluation/results/h1-long-2026-12-04/results.jsonl"}
CASES = {"long": ["warehouse-01", "warehouse-02", "warehouse-03", "warehouse-04",
                  "billing-01", "billing-02", "billing-03", "billing-04"],
         "short": ["sales-summary-3", "cart-discount-1"]}
CASE_FILES = {"long": config.ROOT / "eval" / "cases-long.jsonl", "short": config.ROOT / "eval" / "cases.jsonl"}
DASHBOARD_API = os.environ.get("AGENTRACE_DASHBOARD_API", "http://127.0.0.1:8000")
PRICE_IN, PRICE_OUT = 0.12e-6, 0.90e-6  # Qwen3.6-35B-A3B list price per token (both arms alike)


def instruction(explanation: str) -> str:
    return ("A review of an earlier attempt at this work found this problem:\n\n" + explanation.strip()
            + "\n\nTake it into account as you continue.")


def load_cases() -> list[dict]:
    out = []
    for suite, ids in CASES.items():
        cases = {c["case_id"]: c for c in map(json.loads, CASE_FILES[suite].read_text().splitlines())}
        diags = {r["case_id"]: r for r in map(json.loads, DIAGNOSES[suite].read_text().splitlines())
                 if r["condition"] == "graph" and not r["error"]}
        for cid in ids:
            d = diags[cid]
            assert d["correct"], f"{cid}: the diagnosis used for recovery should be the correct one"
            out.append({**cases[cid], "suite": suite, "instruction": instruction(d["explanation"]),
                        "diagnosed_event_id": d["predicted"]})
    return out


def _store():
    from agentrace.storage.home import Store

    # the dashboard server's store (not $AGENTRACE_HOME, which is this agent's own spool)
    return Store.open(os.environ.get("AGENTRACE_SERVER_HOME") or Path.home() / ".agentrace")


def measure(run_id: str) -> dict:
    """Success, effort and cost of a run, from its trace."""
    store = _store()
    run = store.db.get_run(run_id)
    events = store.db.list_events(run_id)
    calls = [e for e in events if e.event_type.value == "model_call"]
    usage = [(e.outputs or {}).get("usage") or {} for e in calls]
    p = sum(u.get("prompt_tokens") or 0 for u in usage)
    c = sum(u.get("completion_tokens") or 0 for u in usage)
    checks = [e for e in events if e.event_type.value == "validation"]
    out = (checks[-1].outputs or {}) if checks else {}
    acc = out.get("acceptance_tests") or {}
    seconds = (run.completed_at - run.started_at).total_seconds() if run and run.completed_at else None
    return {"run_id": run_id, "status": run.status.value if run else None, "passed": bool(out.get("passed")),
            "acceptance_failed": acc.get("failed"), "model_calls": len(calls), "prompt_tokens": p,
            "completion_tokens": c, "cost_est": round(p * PRICE_IN + c * PRICE_OUT, 5),
            "seconds": round(seconds, 1) if seconds else None}


# ---------------------------------------------------------------------------- the two arms

def restart_once(case_id: str) -> str:
    """Run in a subprocess: the agent from scratch, with the instruction. Prints the new run id."""
    from agentrace import AgenTrace

    from .__main__ import _sink
    from .agent import CodingAgent
    from .tasks import load_task, new_workspace

    case = next(c for c in load_cases() if c["case_id"] == case_id)
    task = load_task(case["task"])
    sink, project, _ = _sink(local=False)
    try:
        trace = AgenTrace(project=project, workspace=new_workspace(task), sink=sink)
        agent = CodingAgent(trace, task_name=task.name, prompt=task.prompt, tickets=task.tickets,
                            max_steps=task.meta.get("max_steps", config.MAX_STEPS))
        agent.state["messages"][1]["content"] += "\n\n" + case["instruction"]
        with trace.run(task=task.prompt, adapter=agent, adapter_name=config.ADAPTER_NAME) as run:
            agent.run()
        sink.flush()
    finally:
        sink.close()
    return run.run_id


def restart(case: dict, log: Path) -> dict:
    env = {**os.environ, "AGENTRACE_HOME": str(config.ROOT / f".agentrace-h2-{os.getpid()}-{time.monotonic_ns()}")}
    with log.open("a") as f:
        proc = subprocess.run([sys.executable, "-m", "coding_agent.recover", "--restart-one", case["case_id"]],
                              cwd=config.ROOT, env=env, stdout=subprocess.PIPE, stderr=f, text=True)
    run_id = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else None
    if proc.returncode or not run_id:
        return {"error": f"restart exited {proc.returncode}"}
    time.sleep(2)  # let the ingest server commit the last batch
    return {**measure(run_id), "reused_steps": 0}


def fork(case: dict) -> dict:
    from agentrace.core import fork_jobs

    store = _store()
    # the checkpoint just before the diagnosed event; for a model call, the one before the tool call it
    # issued (resuming there drops that pending call, so the model call is made again)
    seq = store.db.get_event(case["diagnosed_event_id"]).sequence_number
    ckpt = min((c for c in store.db.list_checkpoints(case["run_id"]) if c.sequence_number >= seq),
               key=lambda c: c.sequence_number)
    req = urllib.request.Request(f"{DASHBOARD_API}/checkpoints/{ckpt.checkpoint_id}/fork",
                                 data=json.dumps({"instruction": case["instruction"]}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        started = json.loads(resp.read())
    job_id = started["job_id"]
    deadline = time.time() + 3600
    while time.time() < deadline:
        job = fork_jobs.get_job(store, job_id)
        if job.status.value in ("completed", "failed", "cancelled"):
            break
        time.sleep(10)
    else:
        return {"error": f"fork job {job_id} timed out"}
    time.sleep(2)
    return {**measure(started["run_id"]), "reused_steps": (ckpt.agent_state or {}).get("step", 0) - 1,
            "checkpoint_id": ckpt.checkpoint_id, "job_status": job.status.value, "job_error": job.error}


def credit_left() -> float | None:
    key = os.environ.get("OPENROUTER_API_KEY")
    try:
        req = urllib.request.Request("https://openrouter.ai/api/v1/credits", headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            d = json.loads(resp.read())["data"]
        return d["total_credits"] - d["total_usage"]
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m coding_agent.recover", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--trials", type=int, default=2)
    p.add_argument("--parallel", type=int, default=6, help="recoveries at once (forks need that many workers)")
    p.add_argument("--min-credit", type=float, default=0.15, help="stop starting new runs below this ($)")
    p.add_argument("--only", default=None, help="comma-separated case ids (default: the pilot's ten)")
    p.add_argument("--restart-one", default=None, help=argparse.SUPPRESS)
    p.add_argument("--out", type=Path, default=H2,
                   help="folder for results.jsonl and restarts.log (default: eval/h2, the pilot's own results; "
                        "recoveries already recorded there are skipped, so use a new folder to rerun)")
    args = p.parse_args(argv)
    if args.restart_one:
        print(restart_once(args.restart_one), flush=True)
        return 0

    args.out.mkdir(parents=True, exist_ok=True)
    out, log = args.out / "results.jsonl", args.out / "restarts.log"
    done = {(r["case_id"], r["arm"], r["trial"]) for r in map(json.loads, out.read_text().splitlines())
            if not r.get("error")} if out.is_file() else set()
    cases = load_cases()
    if args.only:
        cases = [c for c in cases if c["case_id"] in args.only.split(",")]
    jobs = [(c, arm, t) for t in range(1, args.trials + 1) for c in cases for arm in ("fork", "restart")
            if (c["case_id"], arm, t) not in done]
    print(f"{len(jobs)} recoveries ({len(cases)} cases x 2 arms x {args.trials} trials, {len(done)} done)", flush=True)

    def go(job):
        case, arm, trial = job
        left = credit_left()
        if left is not None and left < args.min_credit:
            return None
        started = time.time()
        try:
            res = fork(case) if arm == "fork" else restart(case, log)
        except Exception as exc:  # recorded, so a resume retries it
            res = {"error": f"{type(exc).__name__}: {exc}"}
        row = {"case_id": case["case_id"], "task": case["task"], "category": case["category"], "suite": case["suite"],
               "arm": arm, "trial": trial, "original_run_id": case["run_id"], "original_steps": case["agent_steps"],
               "fault_step": case.get("fault_step"), "wall_s": round(time.time() - started), **res}
        with out.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"  {row['case_id']:<16} {arm:<7} t{trial} {'PASSED' if row.get('passed') else 'failed'} "
              f"calls={row.get('model_calls')} reused={row.get('reused_steps')} ${row.get('cost_est')}"
              + (f" error={row['error']}" if row.get("error") else ""), flush=True)
        return row

    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        list(pool.map(go, jobs))
    print(f"credit left: ${credit_left()}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
