"""Command line: python -m coding_agent <tasks | run | worker>

    python -m coding_agent tasks                          # the tasks you can run
    python -m coding_agent run --task cart-discount       # run the agent on a task
    python -m coding_agent run --task cart-discount --step-delay 3   # slower: time to steer it
    python -m coding_agent run --task parse-duration --prompt "..."  # your own prompt, on a task's repo
    python -m coding_agent run --task fx-rates --inject   # with the task's silent tool fault (demo)
    python -m coding_agent worker                         # run forks started from the dashboard
"""

from __future__ import annotations

import argparse
import os
import sys

from . import config


def cmd_tasks(args) -> int:
    from .tasks import list_tasks

    for t in list_tasks():
        print(f"{t.name:<18} {t.title}")
    return 0


def _sink(local: bool):
    from agentrace.sdk.sinks import HttpSink, LocalSink, default_sink

    sink = LocalSink.open() if local else default_sink()
    remote = isinstance(sink, HttpSink)
    project = (sink.project if remote else None) or os.environ.get("AGENTRACE_PROJECT") or config.LOCAL_PROJECT
    if remote and sink.project is None and not os.environ.get("AGENTRACE_PROJECT"):
        print("warning: the AgenTrace server is unreachable and AGENTRACE_PROJECT is not set; runs will be saved "
              "but may be refused later", file=sys.stderr)
    return sink, project, remote


def cmd_run(args) -> int:
    from agentrace import AgenTrace

    from .agent import CodingAgent
    from .tasks import load_task, new_workspace

    task = load_task(args.task)
    fault = None
    if args.inject:
        from .tools import Fault

        if "fault" not in task.meta:
            print(f"task {task.name} has no fault to inject (task.json \"fault\")", file=sys.stderr)
            return 2
        fault = Fault.from_dict(task.meta["fault"])
    prompt = args.prompt or task.prompt
    workspace = new_workspace(task)
    sink, project, remote = _sink(args.local)
    where = f"AgenTrace at {sink.url} (project {project})" if remote else f"the local AgenTrace store (project {project})"
    print(f"task: {task.name} | model: {config.MODEL}\nworkspace: {workspace}\nsending to {where}")
    trace = AgenTrace(project=project, workspace=workspace, sink=sink)
    agent = CodingAgent(trace, task_name=task.name, prompt=prompt, max_steps=args.max_steps or task.meta.get("max_steps", config.MAX_STEPS),
                        tickets=() if args.prompt else task.tickets,
                        step_delay=args.step_delay, verbose=True, fault=fault)
    result = None
    try:
        with trace.run(task=prompt, adapter=agent, adapter_name=config.ADAPTER_NAME) as run:
            print(f"run: {run.run_id} (open it in the dashboard to watch and steer)\n")
            result = agent.run()
    finally:
        sink.close()
    if result is None:  # stopped from the dashboard: trace.run absorbed RunStopped
        print("\nstopped from the dashboard")
        return 1
    print(f"\nagent: {result.status} after {result.steps} steps. {result.summary}")
    check = agent.last_check or {}
    for name in ("repo_tests", "acceptance_tests"):
        if name in check:
            c = check[name]
            print(f"{name.replace('_', ' ')}: {c['passed']} passed, {c['failed']} failed")
    print("result: PASSED" if check.get("passed") else "result: FAILED (see the validation step in the dashboard)")
    return 0 if check.get("passed") else 1


def cmd_worker(args) -> int:
    from agentrace.sdk.worker import main as worker_main

    return worker_main(["coding_agent.agent"])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m coding_agent", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("tasks", help="list the tasks").set_defaults(func=cmd_tasks)
    r = sub.add_parser("run", help="run the agent on a task")
    r.add_argument("--task", required=True)
    r.add_argument("--prompt", default=None, help="your own instruction instead of the task's (same repo)")
    r.add_argument("--max-steps", type=int, default=None, help="default: the task's max_steps, else config.MAX_STEPS")
    r.add_argument("--step-delay", type=float, default=0.0, help="seconds to pause before each model call")
    r.add_argument("--inject", action="store_true",
                   help="inject the task's silent tool fault (task.json), e.g. fx-rates: a write hook corrupts a rate")
    r.add_argument("--local", action="store_true", help="record locally instead of sending to the server")
    r.set_defaults(func=cmd_run)
    sub.add_parser("worker", help="run forks started from the dashboard").set_defaults(func=cmd_worker)
    if argv is None:
        import sys as _sys
        argv = _sys.argv[1:]
    if argv[:1] == ["collect"]:  # evaluation: failed runs with known root causes (coding_agent/collect.py)
        from .collect import main as collect_main
        return collect_main(argv[1:])
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
