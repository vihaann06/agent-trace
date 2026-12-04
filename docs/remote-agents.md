# Remote agents: API keys over Tailscale

Other people can send their agents' runs to **your** AgenTrace server. Their agent runs on their machine. Your machine stores the runs, and you watch, steer and stop them from your dashboard.

```text
 their machine                                    your machine
┌──────────────────────────────┐   Tailscale    ┌──────────────────────────────────────────────┐
│ agent + AgenTrace SDK        │  (WireGuard)   │ agentrace serve                              │
│  HttpSink ── batches ────────┼───────────────►│  ingest API  100.x.y.z:8001  (API keys)      │
│           ◄── steer / stop ──┼────────────────┤  dashboard API  127.0.0.1:8000  (only you) ◄─┼── dashboard :3000
│  spool/ (buffer if offline)  │                │  ~/.agentrace (SQLite + blobs)               │
└──────────────────────────────┘                └──────────────────────────────────────────────┘
```

Only you see the dashboard. There are no user accounts yet; account sign-up and login (Supabase) are planned.

## On your machine (the server)

1. **Install Tailscale and join your tailnet.** Use the [download page](https://tailscale.com/download) or `brew install --cask tailscale`, then sign in. Invite each agent owner to your tailnet, or [share your machine](https://tailscale.com/kb/1084/sharing) with them.

2. **Start the server with the ingest API on your Tailscale address:**

   ```bash
   agentrace serve --ingest-host tailscale
   ```

   ```text
   Dashboard API: http://127.0.0.1:8000
   Ingest API:    http://100.101.102.103:8001  (remote agents: AGENTRACE_API_URL)
   ```

   The dashboard API stays on `127.0.0.1`. Only the ingest API is reachable from your tailnet. Start the dashboard as usual (`cd frontend && npm run dev`).

3. **Create an agent in the dashboard.** On the home page, click **New agent** and give it a name. You get:
   - its API key, shown **once**;
   - a setup guide with install commands, the two environment variables (already filled in with your ingest URL and the key), and SDK snippets for this agent's project.

   Send the key and the guide to whoever runs the agent, privately. The page waits live for the first run, then becomes the agent's **workspace**: its runs only, with the graph, slices, steering, stop and fork. **Setup & key** brings the guide back and can regenerate the key, which revokes the old one.

4. **Keys from the command line** (optional). An agent is a name for one project, and these work on the same keys:

   ```bash
   agentrace keys create --project alice-agent --name "Alice"   # printed once
   agentrace keys list              # id, project, name, created, last used
   agentrace keys revoke key_…      # rejected from the next request on
   ```

## On the agent owner's machine

1. Install AgenTrace: `pip install git+<repo URL>`, or from a wheel you send them.
2. Instrument the agent as usual (see the README's "Instrumenting your own agent"). The project name must match the key's project.
3. Set two environment variables, then run the agent unchanged:

   ```bash
   export AGENTRACE_API_URL=http://100.101.102.103:8001
   export AGENTRACE_API_KEY=at_live_…
   python my_agent.py
   ```

   `AgenTrace(project="alice-agent", workspace=…)` sees the variables and sends everything to the server. You can also pass the sink explicitly: `AgenTrace(..., sink=HttpSink(url, key))`.

4. To check the setup, or to send runs that were saved while the server was unreachable:

   ```bash
   agentrace sync
   ```

To try it with the bundled demo agent, use project `sales-report-demo`:

```bash
python examples/remote_agent.py --step-delay 1.5
```

## What the agent owner should know

- **The agent is not slowed down.** Records are queued in memory and sent by a background thread in batches. Steer and stop requests are read from a local copy that is refreshed with every batch, and about once a second while idle. They take effect at the agent's next step, up to about a second later than for a local agent.
- **If the server is offline, nothing is lost.** The SDK retries with backoff, and a single network blip is simply retried. Once the server is clearly unreachable (two failed attempts in a row, or one that timed out), the end-of-run flush stops waiting, so the agent is not held up. When the process exits, anything undelivered is saved in `~/.agentrace/spool/<server>/`, kept per project. It is sent first by the next run with a key for that project, or by `agentrace sync`, which keeps trying for up to `--timeout` seconds.
- **File contents are captured when they are hashed.** The SDK copies them into the spool, so later changes to the file cannot corrupt the record.
- **A wrong key fails at startup** with a clear error. If a key is revoked mid-run, sending stops, everything is kept in the spool, and a replacement key for the same server picks it up.
- **What gets sent:** everything the SDK records. That includes event inputs and outputs (prompts, model responses, tool arguments), the full contents of every workspace file version it observes, and checkpointed agent state. Paths matching the SDK's ignore rules (secrets, VCS directories, dependencies) are never read.

## Security model

| Threat | Protection |
|---|---|
| Someone on the internet reaching your server | The ingest API binds to your Tailscale IP, so only your tailnet can connect. Traffic is encrypted by WireGuard. |
| A tailnet device reading your traces, or steering/forking/launching | Those routes exist only on the dashboard API, which listens on `127.0.0.1`. The ingest app does not include them: they return 404 there, and a test checks this. |
| Requests without a valid key | Every `/v1` route except `/v1/health` requires `Authorization: Bearer at_live_…`. |
| A leaked database revealing keys | Only `sha256(key)` is stored. Keys are 256-bit random secrets and are compared in constant time. |
| One key owner touching another's runs | A key can create runs only in its own project, and add only to runs that a key of the same project created. Local runs are off limits. Every record in a batch is checked before anything is stored. |
| Malformed or oversized uploads | Request bodies are size-limited as they are read: `AGENTRACE_MAX_BATCH_BYTES` (16 MiB by default) and `AGENTRACE_MAX_BLOB_BYTES` (64 MiB). Uploaded file contents must match their SHA-256. A batch is applied in one transaction: all of it or none. |
| A remote run's saved state being executed on your machine | Your server never runs a remote agent's code. A fork of a remote run is queued as a job, and the agent's own worker runs it on the agent's machine. |
| A worker fetching another project's files | `GET /v1/blobs/{sha256}` serves only contents that a run of the key's own project recorded. Knowing a hash is not enough. |

Not covered yet:
- There is no rate limiting. A key owner could fill your disk; revoke the key if that happens.
- Data from revoked keys is kept until you delete it.
- A key can put ids from other projects into its own records (for example a run's `parent_run_id`, or edge endpoints). This changes nothing outside its own runs, but a remote run can display misleading lineage.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `Tailscale is not installed` from `serve` | Install the app, or pass an explicit address with `--ingest-host 100.x.y.z`. |
| `rejected the API key` | The key is mistyped, revoked, or was created against a different `AGENTRACE_HOME`. |
| `this API key sends runs for project 'a', but the tracer's project is 'b'` | `AgenTrace(project=...)` must match the key's project. |
| `cannot reach http://…` (the agent keeps running) | The server is down, Tailscale is off on either machine, or the URL or port is wrong. The run is saved; run `agentrace sync` later. |
| The run shows but a file says "contents have not been uploaded yet" | The upload is still in progress, or the agent exited while offline. `agentrace sync` on the agent's machine sends it. |
| A remote run is stuck `running` | The agent's process died without ending the run. Same as for local runs. |

## Protocol

The wire format is defined in `src/agentrace/ingest/protocol.py`, which the server and the SDK share.

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/health` | Liveness check (no key needed) |
| GET | `/v1/whoami` | The key's id and project |
| POST | `/v1/blobs/check` | Which of these file hashes does the server lack? |
| PUT | `/v1/blobs/{sha256}` | Upload file contents (verified against the hash) |
| POST | `/v1/ingest` | An ordered batch of records, applied all-or-nothing. The response carries pending steer/stop requests and any referenced file hashes still missing. |
| GET | `/v1/runs/{run_id}/controls` | Pending steer/stop requests (polled while the agent is idle) |
| GET | `/v1/blobs/{sha256}` | Download file contents to restore a checkpoint (own project only) |
| GET | `/v1/jobs/next?wait=25` | Worker long-poll for a fork job (`204` if none). Also marks the worker online. |
| POST | `/v1/jobs/{job_id}/finish` | Worker reports a fork as completed or failed |

Records can arrive more than once, because the SDK resends batches it is unsure about. Repeats are safe: immutable records are ignored, and runs and events are replaced, but never moved from finished back to `running`.

## Forking remote runs: `agentrace worker`

A fork resumes the agent from a checkpoint with a new instruction, so it needs the agent's own code and tools. Your server does not run them. Instead:

1. In the agent's workspace, open a step marked ⚑ and click **Restore & fork from here…**. The panel shows whether the agent's worker is online. Submitting queues a **fork job**.
2. `agentrace worker`, running next to the agent with the same two environment variables, claims the job. It restores the checkpoint's files into a fresh directory (downloaded and hash-checked) and rebuilds the agent through its registered adapter, with its saved state. It then runs the branch under the run id the dashboard is waiting for.
3. The branch streams back like any run: live, steerable, linked to its parent and checkpoint. The dashboard opens it as soon as it starts.

For the agent's owner, setup is one adapter registration and one command:

```python
from agentrace.core.replay import register_adapter
register_adapter("alice-agent", MyAgent)          # MyAgent(trace) implements save_state/restore_state/resume
with trace.run(task=..., adapter=agent, adapter_name="alice-agent"):
    agent.run()
```

```bash
agentrace worker --adapter-module my_agent        # imports my_agent, which calls register_adapter
```

A queued fork can be cancelled from the panel. If no worker is running, the panel says so and shows the command.

## Not supported yet

- **"+ New run" for remote agents.** This would use the same worker mechanism.
- **A worker that dies mid-fork** leaves its job `running`, as a dead agent leaves its run `running`. There is no lease or timeout yet.
- **Accounts:** the dashboard is single-user (whoever can open it is "you"). Key owners cannot see their own runs. Sign-up and login (Supabase) are planned.
- **Hosting** the server somewhere other than your machine.
