"""Send a run to a remote AgenTrace server: the agent owner's side.

The server owner creates a key (``agentrace keys create --project sales-report-demo``)
and sends you the key and their ingest URL. Then, on your machine::

    export AGENTRACE_API_URL=http://100.x.y.z:8001      # the server's Tailscale address
    export AGENTRACE_API_KEY=at_live_...
    python examples/remote_agent.py --step-delay 1.5

Nothing in the agent code refers to the server: with those two variables set,
``AgenTrace(...)`` sends everything there instead of recording locally. This
script runs the bundled, deliberately faulty sales-report agent (no LLM). With
``--step-delay`` it is slow enough to steer or stop from the server's dashboard.
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from agentrace import AgenTrace
from agentrace.demo.sales_agent import ADAPTER_NAME, PROJECT, TASK, SalesReportAgent, create_demo_workspace


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", default=PROJECT, help=f"must match the key's project (default: {PROJECT})")
    parser.add_argument("--step-delay", type=float, default=0.0, help="seconds to pause before each step")
    args = parser.parse_args()

    workspace = create_demo_workspace(Path(tempfile.mkdtemp(prefix="agentrace-remote-")) / "ws")
    trace = AgenTrace(project=args.project, workspace=workspace)  # HttpSink, from the environment
    print(f"sending to {getattr(trace.sink, 'url', 'the local store (AGENTRACE_API_URL is not set)')}")
    agent = SalesReportAgent(trace, step_delay=args.step_delay)
    with trace.run(task=TASK, adapter=agent, adapter_name=ADAPTER_NAME) as run:
        print(f"run {run.run_id} started; open it in the dashboard")
        agent.run()
    print(f"run {run.run_id} finished: {run.status.value}")


if __name__ == "__main__":
    main()
