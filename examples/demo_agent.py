"""End-to-end MVP 0 demo without the dashboard.

    python examples/demo_agent.py            # uses $AGENTRACE_HOME or ~/.agentrace

1. Runs the deterministic, deliberately faulty sales-report agent.
2. Walks the backward dependency slice from the failing validation.
3. Forks from the checkpoint before the root-cause event with a corrective
   instruction and shows that the new branch passes validation.

Step 3 picks the root cause by name; that part is scripted. The dashboard
(or `agentrace diagnose`) is where diagnosis actually happens.
"""

from agentrace.core.queries import TraceQueries
from agentrace.core.replay import fork_from_checkpoint
from agentrace.demo import CORRECTIVE_INSTRUCTION, run_demo
from agentrace.storage.home import Store


def main() -> None:
    store = Store.open()
    q = TraceQueries(store)

    run_id = run_demo(store)
    summary = q.get_run_summary(run_id)
    (validation,) = summary.validations
    print(f"original run {run_id}: validation {validation.status.value} -> {validation.outputs}")

    print("\nupstream dependencies of the failed validation (artifact edges only):")
    for node in q.get_dependencies(validation.event_id).nodes:
        print(f"  depth {node.depth}: [{node.node_type}] {node.label}")

    ckpt = next(c for c in q.list_checkpoints(run_id) if c.boundary_event_name == "deduplicate")
    print(f"\n[scripted] forking from {ckpt.checkpoint_id} (before #{ckpt.sequence_number} deduplicate)")
    result = fork_from_checkpoint(store, ckpt.checkpoint_id, CORRECTIVE_INSTRUCTION)
    (fixed,) = q.get_run_summary(result.run_id).validations
    print(f"forked run {result.run_id}: validation {fixed.status.value} -> {fixed.outputs}")
    print(f"forked workspace: {result.workspace_path}")


if __name__ == "__main__":
    main()
