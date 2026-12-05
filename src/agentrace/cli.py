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


def _server_env() -> None:
    """The server reads its settings (accounts, database, LLM keys) from a .env in the working directory too."""
    from pathlib import Path

    from agentrace.envfile import load_dotenv

    load_dotenv(Path.cwd() / ".env")


def cmd_serve(args: argparse.Namespace) -> int:
    import os

    from agentrace.server.serve import Listener, ServeError, resolve_host, serve

    _server_env()
    try:
        ingest = Listener(resolve_host(args.ingest_host), args.ingest_port) if args.ingest_host else None
        serve(Listener(args.host, args.port), ingest, home=args.home,
              database_url=os.environ.get("AGENTRACE_DATABASE_URL") or None)
    except ServeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_keys_create(args: argparse.Namespace) -> int:
    from agentrace.core.keys import create_key

    created = create_key(Store.open(args.home), args.project, args.name or "")
    print(f"Created API key {created.key.key_id} for project {created.key.project_id!r}.\n")
    print(f"  AGENTRACE_API_KEY={created.secret}\n")
    print("This is the only time the full key is shown; it is stored as a hash.")
    print("Give it to the agent's owner with your ingest URL (see `agentrace serve --ingest-host`):")
    print("  AGENTRACE_API_URL=http://<your-tailscale-ip>:8001")
    return 0


def cmd_keys_list(args: argparse.Namespace) -> int:
    from agentrace.core.keys import list_keys

    keys = list_keys(Store.open(args.home), include_revoked=args.all)
    if not keys:
        print("no API keys" + ("" if args.all else " (use --all to include revoked keys)"))
        return 0
    fmt = "{:<22} {:<24} {:<20} {:<17} {:<17} {}"
    print(fmt.format("KEY ID", "PROJECT", "NAME", "CREATED", "LAST USED", "STATUS"))
    for k in keys:
        when = lambda t: f"{t:%Y-%m-%d %H:%M}" if t else "never"  # noqa: E731
        status = f"revoked {k.revoked_at:%Y-%m-%d}" if k.revoked_at else "active"
        print(fmt.format(k.key_id, k.project_id[:24], k.name[:20], when(k.created_at), when(k.last_used_at), status))
    return 0


def cmd_keys_revoke(args: argparse.Namespace) -> int:
    from agentrace.core.errors import NotFoundError
    from agentrace.core.keys import revoke_key

    try:
        key = revoke_key(Store.open(args.home), args.key_id)
    except NotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"revoked {key.key_id} (project {key.project_id!r}); agents using it are rejected from now on")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    """For agent owners: check the connection and send runs saved while the server was unreachable."""
    from agentrace.sdk.sinks import HttpSink, HttpSinkError

    try:
        sink = HttpSink.from_env(args.home)
    except HttpSinkError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        if sink.project is None:
            print(f"cannot reach {sink.url} right now", file=sys.stderr)
        else:
            print(f"connected to {sink.url} (project {sink.project!r})")
        pending = sink.stats()
        print(f"saved and not yet sent: {pending.spooled_files} batch file(s), "
              f"{pending.blobs_to_upload} file content(s)")
        delivered = sink.flush(timeout=args.timeout, give_up_offline=False)
    finally:
        sink.close(timeout=0)
    stats = sink.stats()
    if stats.dropped:
        print(f"the server refused {stats.dropped} record(s); see the log above")
    if delivered:
        print("everything is delivered")
        return 0
    print(f"not everything was delivered; it stays saved in {sink.spool_dir}", file=sys.stderr)
    return 1


def cmd_worker(args: argparse.Namespace) -> int:
    """For agent owners: run forks requested from the dashboard on this machine."""
    import logging

    from agentrace.sdk.worker import main as worker_main

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    return worker_main(args.adapter_module, args.home)


def cmd_raw_trace(args: argparse.Namespace) -> int:
    """Print a run's raw trace: what the debugger sees in the raw evaluation condition."""
    from agentrace.debugger.raw_trace import export_raw_trace, render

    trace = export_raw_trace(Store.open(args.home), args.run_id, diffs=args.diffs)
    print(trace.model_dump_json(indent=2) if args.json else render(trace))
    return 0


def cmd_delete_run(args: argparse.Namespace) -> int:
    from agentrace.core.errors import AgenTraceError
    from agentrace.core.retention import delete_run

    try:
        deleted = delete_run(Store.open(args.home), args.run_id, cascade=args.cascade)
    except AgenTraceError as exc:
        print(f"error: {exc}")
        return 1
    print(f"deleted {len(deleted.run_ids)} run(s): {', '.join(deleted.run_ids)} (run `agentrace gc` to free space)")
    return 0


def cmd_gc(args: argparse.Namespace) -> int:
    import os

    from agentrace.core.retention import gc_blobs

    _server_env()
    also_used: set[str] = set()
    if os.environ.get("AGENTRACE_DATABASE_URL"):  # the server's runs share these file snapshots
        from agentrace.storage.postgres import PostgresDatabase

        also_used = PostgresDatabase(os.environ["AGENTRACE_DATABASE_URL"]).referenced_content_hashes()
    r = gc_blobs(Store.open(args.home), min_age_s=args.min_age_hours * 3600, also_used=also_used)
    print(f"removed {r.blobs} unused file snapshot(s), {r.bytes / 1e6:.1f} MB")
    return 0


def cmd_import_local(args: argparse.Namespace) -> int:
    """Copy the local SQLite database into Postgres (AGENTRACE_DATABASE_URL), owned by one account."""
    import os

    from agentrace.storage.import_local import ImportConflict, import_local
    from agentrace.storage.postgres import PostgresDatabase

    _server_env()
    url = os.environ.get("AGENTRACE_DATABASE_URL")
    if not url:
        print("error: set AGENTRACE_DATABASE_URL (in the environment or .env) to the Supabase Postgres URL",
              file=sys.stderr)
        return 1
    src = Store.open(args.home)
    dst = PostgresDatabase(url)
    user_id = dst.user_id_for_email(args.user)
    if user_id is None:
        print(f"error: no account with the email {args.user!r}; sign up in the dashboard first", file=sys.stderr)
        return 1
    try:
        report = import_local(src.db, dst, user_id)
    except ImportConflict as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Imported {src.db.path} into {dst.description} for {args.user}:")
    for table, n in report.copied.items():
        skipped = report.skipped[table]
        print(f"  {table:<18} {n:>7} copied" + (f", {skipped} already there" if skipped else ""))
    print(f"File contents stay in {src.blobs.root}; serve with the same AGENTRACE_HOME to read them.")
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

    serve = sub.add_parser("serve", help="start the dashboard API (and optionally the ingest API)")
    serve.add_argument("--host", default="127.0.0.1", help="dashboard API address (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8000, help="dashboard API port (default: 8000)")
    serve.add_argument("--ingest-host", default=None,
                       help="also serve the ingest API for remote agents on this address; "
                            "'tailscale' = this machine's Tailscale IP (off by default)")
    serve.add_argument("--ingest-port", type=int, default=8001, help="ingest API port (default: 8001)")
    serve.set_defaults(func=cmd_serve)

    keys = sub.add_parser("keys", help="manage API keys for remote agents")
    keys_sub = keys.add_subparsers(dest="keys_command", required=True)
    kc = keys_sub.add_parser("create", help="create a key for one project (printed once)")
    kc.add_argument("--project", required=True, help="the project the key may send runs to")
    kc.add_argument("--name", default=None, help="a label, e.g. who the key is for")
    kc.set_defaults(func=cmd_keys_create)
    kl = keys_sub.add_parser("list", help="list keys (secrets are never shown)")
    kl.add_argument("--all", action="store_true", help="include revoked keys")
    kl.set_defaults(func=cmd_keys_list)
    kr = keys_sub.add_parser("revoke", help="revoke a key by id (key_…) or by the full key")
    kr.add_argument("key_id")
    kr.set_defaults(func=cmd_keys_revoke)

    sync = sub.add_parser("sync", help="send runs saved while the remote server was unreachable "
                                       "(uses AGENTRACE_API_URL / AGENTRACE_API_KEY)")
    sync.add_argument("--timeout", type=float, default=120.0, help="seconds to keep trying (default: 120)")
    sync.set_defaults(func=cmd_sync)

    worker = sub.add_parser("worker", help="run forks of this agent's runs, requested from the dashboard "
                                           "(uses AGENTRACE_API_URL / AGENTRACE_API_KEY)")
    worker.add_argument("--adapter-module", action="append", default=[],
                        help="module that registers your agent's adapter (repeatable; default: "
                             "$AGENTRACE_ADAPTER_MODULES)")
    worker.set_defaults(func=cmd_worker)

    rm = sub.add_parser("delete-run", help="delete a run and everything recorded for it")
    rm.add_argument("run_id")
    rm.add_argument("--cascade", action="store_true", help="also delete its forks (required if it has any)")
    rm.set_defaults(func=cmd_delete_run)

    gc = sub.add_parser("gc", help="remove file snapshots no remaining run uses")
    gc.add_argument("--min-age-hours", type=float, default=1.0, help="keep snapshots younger than this (default 1)")
    gc.set_defaults(func=cmd_gc)

    raw = sub.add_parser("raw-trace", help="print a run's raw trace (events with inputs/outputs, no graph): "
                                           "what the debugger sees in the raw evaluation condition")
    raw.add_argument("run_id")
    raw.add_argument("--json", action="store_true", help="structured JSON instead of one line per event")
    raw.add_argument("--diffs", action="store_true", help="add each event's workspace file diffs (raw_diffs condition)")
    raw.set_defaults(func=cmd_raw_trace)

    imp = sub.add_parser("import-local", help="copy this machine's runs and agents into your account's "
                                              "Postgres database (AGENTRACE_DATABASE_URL)")
    imp.add_argument("--user", required=True, help="the email of the account to own them")
    imp.set_defaults(func=cmd_import_local)

    diag = sub.add_parser("diagnose", help="diagnose a failed run with the debugging agent")
    diag.add_argument("run_id")
    diag.add_argument("--mode", choices=["scripted", "llm"], default="scripted",
                      help="scripted = deterministic demo heuristic; llm = Claude via native tool use")
    diag.add_argument("--model", default=None, help="LLM model id (default: claude-opus-5-5)")
    diag.add_argument("--allow-fork", action="store_true", help="authorize the fork_checkpoint tool")
    diag.add_argument("--condition", choices=["graph", "raw", "raw_diffs", "span_diffs"], default="graph",
                      help="llm mode: graph = AgenTrace's tools; raw = only the run's raw trace in the prompt; "
                           "raw_diffs = the raw trace plus each event's file diffs (evaluation baselines; see "
                           "`agentrace raw-trace`)")
    diag.set_defaults(func=cmd_diagnose)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
