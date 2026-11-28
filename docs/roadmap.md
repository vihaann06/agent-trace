# Roadmap

MVP 0 (this repository) establishes the representation and the recovery primitives. Later milestones turn them into a measured research contribution. Capabilities found in existing tools (LangSmith/Langfuse traces, LangGraph checkpointing) are not assumed to be novel. The contribution has to be shown by comparison.

## MVP 1: Real agent integration

- Integrate the SDK into the CS2680 coding-agent harness: wrap its file, shell and edit tools, and add `record_read` to file-reading tools.
- Implement an `AgentAdapter` over the harness's message history and plan state. Make `resume(instruction)` re-plan the pending step. Register it with the server so forks work from the dashboard.
- Coding agents run shell commands, so add coarse subprocess support: treat a shell tool's whole workspace diff as its writes, and record its declared inputs as reads.
- Add a stat-based hash cache to keep scans cheap on real repositories. Add custom ignore globs for build outputs.
- Collect real traces and note where the convention-based context edges are wrong or too coarse.

## MVP 2: Automated diagnosis

- Compare frontier LLMs (via `debugger/agent.py`) under two conditions: (a) raw-trace tools only (`list_events`, `get_event`, `search_events`) versus (b) graph tools (`get_dependencies`, `get_diff`, `get_file_history`). Use toolbox subsets to switch between them.
- Measure localization accuracy, tokens, cost, tool calls, events inspected and fraction of trace inspected. `DebugToolbox` already logs these.
- Refine the structured root-cause hypothesis format (ranked candidates, explicit evidence chains).

## MVP 3: Counterfactual validation

- Test a hypothesis automatically: fork from the checkpoint before the suspected event, apply a targeted intervention (instruction or modified tool input), re-run, and check the deterministic validator.
- Rank hypotheses by validated outcome. Separate "on the slice" (observed dependency) from "intervention fixes it" (causal evidence).

## MVP 4: Dependency-guided selective recovery

- Use the forward slice of the root cause to decide which work is invalidated. Preserve independent successful work (e.g. the `summarize_catalog` output in the demo) rather than re-executing everything after the checkpoint.
- Account for dependencies beyond the filesystem. Agent context and messages make later model calls depend on earlier results, which is the reason context edges are opt-in in slices today.
- Handle concurrent and multi-agent workspaces.

## MVP 5: Evaluation

- Build a dataset of 30 failed agent executions with known root causes: 10 for tuning, 20 held out.
- Compare conventional trace inspection, graph-guided debugging, full restart, checkpoint fork and selective recovery under controlled conditions (same models, budgets and validators).
- Report diagnosis accuracy and cost (H1) and recovery success and cost relative to a full restart (H2).
