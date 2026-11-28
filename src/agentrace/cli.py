"""Command-line entry point: ``agentrace <command>``."""

from __future__ import annotations

import argparse
import json
import sys

from agentrace.storage.home import Store


def _print(obj) -> None:
    if hasattr(obj, "model_dump"):
        obj = obj.model_dump(mode="json")
    print(json.dumps(obj, indent=2))


def cmd_demo_run(args: argparse.Namespace) -> int:
    from agentrace.core.queries import TraceQueries
    from agentrace.demo import run_demo

    store = Store.open(args.home)
    run_id = run_demo(store)
    summary = TraceQueries(store).get_run_summary(run_id)
    print(f"run_id: {run_id}")
    print(f"workspace: {summary.run.workspace_path}")
    for v in summary.validations:
        print(f"validation {v.name}: {v.status.value} {json.dumps(v.outputs)}")
    return 0


def cmd_demo_recover(args: argparse.Namespace) -> int:
    """Scripted recovery: fork from the checkpoint before `deduplicate` (known root cause)."""
    from agentrace.core.queries import TraceQueries
    from agentrace.core.replay import fork_from_checkpoint
    from agentrace.demo import CORRECTIVE_INSTRUCTION

    store = Store.open(args.home)
    q = TraceQueries(store)
    ckpt = next(
        (c for c in q.list_checkpoints(args.run_id) if c.boundary_event_name == "deduplicate"),
        None,
    )
    if ckpt is None:
        print("no checkpoint before a `deduplicate` event in that run", file=sys.stderr)
        return 1
    print(f"[scripted] forking from {ckpt.checkpoint_id} (before #{ckpt.sequence_number} deduplicate)")
    result = fork_from_checkpoint(store, ckpt.checkpoint_id, args.instruction or CORRECTIVE_INSTRUCTION)
    _print(result)
    for v in q.get_run_summary(result.run_id).validations:
        print(f"validation {v.name}: {v.status.value} {json.dumps(v.outputs)}")
    return 0


def cmd_fork(args: argparse.Namespace) -> int:
    import agentrace.demo  # noqa: F401  (registers the demo adapter)
    from agentrace.core.replay import fork_from_checkpoint

    store = Store.open(args.home)
    _print(fork_from_checkpoint(store, args.checkpoint_id, args.instruction))
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    store = Store.open(args.home)
    for r in store.db.list_runs():
        parent = f" fork-of={r.parent_run_id}" if r.parent_run_id else ""
        print(f"{r.run_id}  {r.status.value:<9} {r.project_id}{parent}  {r.started_at:%Y-%m-%d %H:%M:%S}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from agentrace.server.app import create_app

    uvicorn.run(create_app(args.home), host=args.host, port=args.port, log_level="info")
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    from agentrace.debugger.agent import main as diagnose_main

    return diagnose_main(args)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agentrace", description=__doc__)
    p.add_argument("--home", default=None, help="data directory (default: $AGENTRACE_HOME or ~/.agentrace)")
    sub = p.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="deterministic failure-and-recovery demo")
    demo_sub = demo.add_subparsers(dest="demo_command", required=True)
    demo_sub.add_parser("run", help="run the faulty sales-report agent").set_defaults(func=cmd_demo_run)
    rec = demo_sub.add_parser("recover", help="scripted fork before the known root cause")
    rec.add_argument("run_id")
    rec.add_argument("--instruction", default=None)
    rec.set_defaults(func=cmd_demo_recover)

    fork = sub.add_parser("fork", help="fork a run from a checkpoint with a revised instruction")
    fork.add_argument("checkpoint_id")
    fork.add_argument("--instruction", default=None)
    fork.set_defaults(func=cmd_fork)

    sub.add_parser("runs", help="list recorded runs").set_defaults(func=cmd_runs)

    serve = sub.add_parser("serve", help="start the API server (localhost only by default)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(func=cmd_serve)

    diag = sub.add_parser("diagnose", help="diagnose a failed run with the debugging agent")
    diag.add_argument("run_id")
    diag.add_argument("--mode", choices=["scripted", "llm"], default="scripted",
                      help="scripted = deterministic demo heuristic; llm = Claude via native tool use")
    diag.add_argument("--model", default=None, help="LLM model id (default: claude-opus-5-5)")
    diag.add_argument("--allow-fork", action="store_true", help="authorize the fork_checkpoint tool")
    diag.set_defaults(func=cmd_diagnose)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
