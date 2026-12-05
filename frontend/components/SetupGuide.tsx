"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";
import type { AgentDetail } from "@/lib/types";
import { CodeBlock, CopyButton } from "./Code";
import { AgentStatusPill, timeAgo } from "./shell";

function Step({ n, title, optional, children }: { n: number; title: string; optional?: boolean; children: React.ReactNode }) {
  return (
    <section className="flex gap-4">
      <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-zinc-100 text-[11px] font-semibold text-zinc-600 ring-1 ring-inset ring-zinc-200">
        {n}
      </div>
      <div className="min-w-0 flex-1 pb-6">
        <h3 className="mb-2 text-[14px] font-semibold">
          {title}
          {optional && <span className="ml-2 text-[11px] font-normal text-zinc-400">optional</span>}
        </h3>
        <div className="space-y-2 text-[12.5px] leading-relaxed text-zinc-600">{children}</div>
      </div>
    </section>
  );
}

function WaitingBanner({ detail }: { detail: AgentDetail }) {
  const { summary } = detail;
  if (summary.status !== "waiting") return null;
  const keyUsed = !!summary.active_key?.last_used_at;
  return (
    <div className="mb-6 flex items-center gap-3 rounded-md border border-indigo-200 bg-indigo-50 px-4 py-3">
      <span className="relative flex h-3 w-3">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-indigo-400 opacity-60" />
        <span className="relative inline-flex h-3 w-3 rounded-full bg-indigo-500" />
      </span>
      <div className="text-[12.5px] text-indigo-900">
        {keyUsed ? (
          <>
            <b>Your agent connected</b> with this key {timeAgo(summary.active_key!.last_used_at)}. Waiting for its first run…
          </>
        ) : (
          <>
            <b>Waiting for the first run.</b> Follow the steps below; this page switches to the agent&apos;s workspace as soon as
            a run arrives.
          </>
        )}
      </div>
    </div>
  );
}

/** Delete the agent and everything it sent; asks for the agent's name first. */
function DeleteAgent({ detail }: { detail: AgentDetail }) {
  const router = useRouter();
  const { agent, run_count } = detail.summary;
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.deleteAgent(agent.agent_id);
      router.push("/");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <div className="mt-8 rounded-lg border border-red-200 p-3">
      <div className="font-medium text-red-800">Delete this agent</div>
      {!open ? (
        <p className="mt-1 text-zinc-600">
          Removes {agent.name}, its API key and its {run_count} run{run_count === 1 ? "" : "s"} (with their forks) from
          this server.{" "}
          <button className="text-red-700 underline" onClick={() => setOpen(true)}>
            Delete agent…
          </button>
        </p>
      ) : (
        <div className="mt-1 space-y-2 text-zinc-700">
          <p>
            This permanently deletes {run_count} run{run_count === 1 ? "" : "s"}, their forks, diagnoses and fork jobs,
            and revokes the API key: an agent still using it is refused from now on. Nothing on the agent&apos;s machine
            is touched. Type <b>{agent.name}</b> to confirm.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <input
              autoFocus
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              className="w-56 rounded-md border border-zinc-200 px-2 py-1"
              aria-label="Agent name"
            />
            <button
              disabled={typed.trim() !== agent.name || busy}
              onClick={remove}
              className="rounded-lg border border-red-300 bg-red-50 px-2 py-1 text-red-800 disabled:opacity-40"
            >
              {busy ? "Deleting…" : "Delete permanently"}
            </button>
            <button className="underline" onClick={() => { setOpen(false); setTyped(""); }}>
              Cancel
            </button>
          </div>
          {error && <div className="text-red-700">{error}</div>}
        </div>
      )}
    </div>
  );
}

export default function SetupGuide({
  detail,
  revealedKey,
  onDismissKey,
  onRegenerate,
}: {
  detail: AgentDetail;
  revealedKey: string | null;
  onDismissKey: () => void;
  onRegenerate: () => Promise<void>;
}) {
  const { summary, setup } = detail;
  const { agent } = summary;
  const [regenerating, setRegenerating] = useState(false);
  const url = setup.ingest_url ?? "http://<this-server>:8001";
  const keyValue = revealedKey ?? "<your API key>";
  const env = `export AGENTRACE_API_URL=${url}\nexport AGENTRACE_API_KEY=${keyValue}`;
  const project = setup.project_id;

  const instrument = `from agentrace import AgenTrace

trace = AgenTrace(project="${project}", workspace="./workspace")   # files your agent reads/writes

@trace.model
def call_llm(messages):
    ...                                  # your existing model call, unchanged

@trace.tool
def read_file(path):
    trace.record_read(path)              # declare reads, so the dashboard can trace dependencies
    return (trace.workspace / path).read_text()

@trace.tool
def write_file(path, text):
    (trace.workspace / path).write_text(text)   # writes are detected automatically

with trace.run(task="what the agent was asked to do"):
    run_my_agent()`;

  const steer = `while not done:
    for text in trace.take_steering():   # messages you send from the dashboard
        messages.append({"role": "user", "content": text})
    reply = call_llm(messages)
    ...`;

  const fork = `from agentrace.core.replay import register_adapter

class MyAgent:                            # makes a run resumable from any checkpoint
    def __init__(self, trace): ...
    def save_state(self):                 # called before every tool call
        return {"messages": self.messages}
    def restore_state(self, state):
        self.messages = state["messages"]
    def resume(self, instruction=None):   # continue, letting the instruction change the next step
        if instruction:
            self.messages.append({"role": "user", "content": instruction})
        self.run()

register_adapter("${project}", MyAgent)   # name -> factory(trace)

agent = MyAgent(trace)
with trace.run(task="...", adapter=agent, adapter_name="${project}"):
    agent.run()`;

  return (
    <div className="scroll-thin h-full overflow-y-auto">
      <div className="mx-auto max-w-3xl px-6 py-8">
        <div className="mb-1 flex items-center gap-3">
          <h1 className="text-[20px] font-semibold tracking-tight">{agent.name}</h1>
          <AgentStatusPill status={summary.status} liveRuns={summary.live_runs} />
        </div>
        <p className="mb-6 text-[12.5px] text-zinc-500">
          {agent.description || "Connect your agent with the SDK. Its runs will appear here."} · project{" "}
          <code className="font-mono text-zinc-700">{project}</code>
        </p>

        <WaitingBanner detail={detail} />

        {!setup.ingest_url && (
          <div className="mb-6 rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-[12.5px] text-amber-900">
            <b>This server is not accepting remote agents yet.</b> Restart it with{" "}
            <code className="font-mono">agentrace serve --ingest-host tailscale</code> (or{" "}
            <code className="font-mono">--ingest-host 127.0.0.1</code> to try it on this machine). The URL below fills in
            after that.
          </div>
        )}

        <Step n={1} title="Your API key">
          {revealedKey ? (
            <div className="rounded-md border border-amber-300 bg-amber-50 p-3">
              <div className="mb-2 text-[12px] text-amber-900">
                <b>Copy this key now.</b> It is shown only once; only a hash of it is stored.
              </div>
              <div className="flex items-center gap-2">
                <code className="min-w-0 flex-1 break-all rounded-lg border border-amber-200 bg-white px-2 py-1.5 font-mono text-[12px] text-zinc-900">
                  {revealedKey}
                </code>
                <CopyButton text={revealedKey} />
              </div>
              <button onClick={onDismissKey} className="mt-2 text-[11.5px] text-amber-800 underline">
                I&apos;ve saved it; hide it
              </button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-3 rounded-md border border-zinc-200 bg-white px-3 py-2">
              <code className="font-mono text-[12px] text-zinc-700">
                at_live_{summary.active_key?.key_id.replace("key_", "") ?? "…"}_••••••••
              </code>
              <span className="text-[11.5px] text-zinc-400">
                created {timeAgo(summary.active_key?.created_at ?? null)} · last used {timeAgo(summary.active_key?.last_used_at ?? null)}
              </span>
              <button
                disabled={regenerating}
                onClick={async () => {
                  if (!window.confirm("Create a new key? The current key stops working immediately.")) return;
                  setRegenerating(true);
                  try {
                    await onRegenerate();
                  } finally {
                    setRegenerating(false);
                  }
                }}
                className="ml-auto rounded-md border border-zinc-200 bg-white px-2 py-0.5 text-[11.5px] font-medium hover:bg-zinc-50 disabled:opacity-50"
              >
                {regenerating ? "Creating…" : "Regenerate key"}
              </button>
            </div>
          )}
          <p>The key lets your agent send runs to this agent&apos;s workspace, and nothing else.</p>
        </Step>

        <Step n={2} title="Install the AgenTrace SDK">
          {setup.install.map((opt) => (
            <div key={opt.label}>
              <div className="mb-1 text-[11.5px] text-zinc-500">{opt.label}</div>
              <CodeBlock code={opt.command} />
            </div>
          ))}
        </Step>

        <Step n={3} title="Point your agent at this server">
          <p>Set these where your agent runs. No other configuration is needed.</p>
          <CodeBlock code={env} />
          {!revealedKey && <p className="text-[11.5px]">Use the key you copied when you created this agent, or regenerate it above.</p>}
        </Step>

        <Step n={4} title="Instrument your agent">
          <p>
            Wrap your model call and your tools. Everything they do is recorded and sent in the background; your agent is
            never slowed down, and keeps working if this server is unreachable.
          </p>
          <CodeBlock title="python" code={instrument} />
        </Step>

        <Step n={5} title="Steer it from the dashboard" optional>
          <p>Before each model call, add any messages you sent from the dashboard to the agent&apos;s context:</p>
          <CodeBlock title="python" code={steer} />
          <p>Stopping a run from the dashboard needs no code.</p>
        </Step>

        <Step n={6} title="Fork runs from any checkpoint" optional>
          <p>
            Make the agent resumable, then run a worker next to it. Forks you start in the dashboard run on your machine,
            with your agent&apos;s own code and tools.
          </p>
          <CodeBlock title="python" code={fork} />
          <CodeBlock code={`${setup.worker_command}   # same two environment variables as the agent`} />
          <p className="text-[11.5px]">
            Worker:{" "}
            {summary.worker.online ? (
              <span className="text-emerald-700">online ({summary.worker.worker})</span>
            ) : (
              <span>not running{summary.worker.last_seen_at ? `, last seen ${timeAgo(summary.worker.last_seen_at)}` : ""}</span>
            )}
          </p>
        </Step>

        <Step n={7} title="Run it">
          <p>
            Start your agent as usual. To check the connection first, run <code className="font-mono">agentrace sync</code>. No
            agent handy? Send a run from the bundled demo agent (from the AgenTrace repository):
          </p>
          <CodeBlock code={`python examples/remote_agent.py --project ${project} --step-delay 1.5\nagentrace worker --adapter-module agentrace.demo    # optional: lets you fork its runs`} />
        </Step>

        <DeleteAgent detail={detail} />
      </div>
    </div>
  );
}
