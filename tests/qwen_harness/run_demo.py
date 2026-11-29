"""Run the Qwen tool-calling harness on the demo task and print its AgenTrace trace.

    # 1. serve a Qwen model with an OpenAI-compatible API (Mac / Apple Silicon):
    mlx_lm.server --model mlx-community/Qwen3-4B-Instruct-2507-4bit --port 8080
    # 2. from the repository root:
    python -m tests.qwen_harness.run_demo

Fork a recorded run from one of its checkpoints with a revised instruction (Qwen re-plans):

    python -m tests.qwen_harness.run_demo --fork <checkpoint_id> --instruction "..."

Options: --base-url (default $QWEN_BASE_URL or http://127.0.0.1:8080/v1), --model
(default $QWEN_MODEL or the 4-bit Qwen3-4B-Instruct), --max-steps. The trace is stored in
$AGENTRACE_HOME (default ~/.agentrace), so `agentrace serve` + the dashboard show it too.
"""

from __future__ import annotations

import argparse
import json
import os
import textwrap

from agentrace.core.queries import TraceQueries
from agentrace.models import EventType, new_id
from agentrace.storage.home import Store
from tests.qwen_harness.harness import DEFAULT_BASE_URL, DEFAULT_MODEL, MAX_STEPS, make_client, run_task

KIND = {EventType.MODEL_CALL: "MODEL", EventType.TOOL_CALL: "TOOL ", EventType.VALIDATION: "CHECK",
        EventType.AGENT_START: "START", EventType.AGENT_END: "END  "}


def _short(value, width: int = 110) -> str:
    text = value if isinstance(value, str) else json.dumps(value)
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 1] + "…"


def print_trace(store: Store, run_id: str) -> None:
    q = TraceQueries(store)
    summary = q.get_run_summary(run_id)
    print(f"\n=== AgenTrace run {run_id} ({summary.run.status.value}) ===")
    print(f"workspace: {summary.run.workspace_path}\n")
    for e in q.list_events(run_id):
        status = "✗" if e.status.value == "failed" else "✓"
        line = f"{e.sequence_number:>3} {KIND[e.event_type]} {status} {e.name:<16}"
        if e.event_type is EventType.MODEL_CALL and e.outputs:
            calls = e.outputs.get("tool_calls") or []
            said = (e.outputs.get("content") or "").strip()
            line += " → " + (", ".join(f"{c['name']}({_short(c['arguments'], 60)})" for c in calls) or f"text: {_short(said, 70)}")
        elif e.event_type is EventType.TOOL_CALL:
            detail = q.get_event(e.event_id)
            io = [f"read {a.path}" for a in detail.reads] + [f"wrote {a.path} ({a.change_type.value})" for a in detail.writes]
            line += f" {_short(e.inputs, 50)}" + (f"  [{'; '.join(io)}]" if io else "")
            if e.status.value == "failed":
                line += f"\n{'':>27}error: {_short(e.error or '', 90)}"
        elif e.event_type is EventType.VALIDATION:
            line += f" {_short(e.outputs, 100)}"
        print(line)

    print("\nfinal artifacts:")
    for a in summary.final_artifacts:
        producer = store.db.get_event(a.produced_by_event_id) if a.produced_by_event_id else None
        by = f"#{producer.sequence_number} {producer.name}" if producer else a.change_type.value
        print(f"  {a.path:<24} {a.size_bytes:>6} B  by {by}")

    report = next((a for a in summary.final_artifacts if a.path == "out/report.md"), None)
    if report:
        text = q.get_artifact_content(report.artifact_version_id).text or ""
        print("\nout/report.md:\n" + textwrap.indent(text.strip(), "  | "))

    for v in summary.validations:
        print(f"\nvalidation {v.name}: {'PASSED' if v.status.value == 'succeeded' else 'FAILED'} {json.dumps(v.outputs)}")
        up = q.get_dependencies(v.event_id)
        print("upstream (artifact) dependencies of the validation:")
        for n in up.nodes[1:]:
            print(f"  {'  ' * (n.depth or 0)}[{n.node_type}] {n.label}")
    print(f"\nprompt/completion tokens: "
          f"{sum((e.outputs or {}).get('usage', {}).get('prompt_tokens') or 0 for e in q.list_events(run_id, 'model_call'))}/"
          f"{sum((e.outputs or {}).get('usage', {}).get('completion_tokens') or 0 for e in q.list_events(run_id, 'model_call'))}")
    print(f"checkpoints: {summary.checkpoint_count}   dashboard: http://localhost:3000/?run={run_id}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", default=os.environ.get("QWEN_BASE_URL", DEFAULT_BASE_URL))
    p.add_argument("--model", default=os.environ.get("QWEN_MODEL", DEFAULT_MODEL))
    p.add_argument("--max-steps", type=int, default=MAX_STEPS)
    p.add_argument("--home", default=None, help="AgenTrace data directory")
    p.add_argument("--fork", metavar="CHECKPOINT_ID", help="fork this checkpoint instead of a fresh run")
    p.add_argument("--instruction", default=None, help="revised instruction for --fork")
    args = p.parse_args()
    os.environ["QWEN_BASE_URL"], os.environ["QWEN_MODEL"] = args.base_url, args.model  # for the fork's factory

    store = Store.open(args.home)
    if args.fork:
        from agentrace.core.replay import fork_from_checkpoint

        result = fork_from_checkpoint(store, args.fork, args.instruction)
        print(f"forked {result.run_id} from {result.checkpoint_id} (parent {result.parent_run_id}): "
              f"{result.status.value} {result.error or ''}")
        print_trace(store, result.run_id)
        return 0
    workspace = store.home / "qwen-demo" / new_id("ws")
    print(f"model {args.model} @ {args.base_url}")
    run_id, result = run_task(store, workspace, client=make_client(args.base_url), model=args.model,
                              max_steps=args.max_steps)
    if result is None:
        print("agent stopped on request")
    else:
        print(f"agent finished: {result.status} after {result.steps} steps. {result.summary}")
    print_trace(store, run_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
