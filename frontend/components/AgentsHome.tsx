"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import type { AgentSummary, RunListItem } from "@/lib/types";
import NewAgentDialog from "./NewAgentDialog";
import { AgentStatusPill, AppHeader, timeAgo } from "./shell";

const POLL_MS = 3000;

interface LocalProject {
  projectId: string;
  runs: number;
  live: number;
  lastRunAt: string;
}

function AgentCard({ s }: { s: AgentSummary }) {
  return (
    <Link
      href={`/agents/${s.agent.agent_id}`}
      className="flex flex-col rounded-lg border border-zinc-200 bg-white p-4 transition-shadow hover:border-zinc-300 hover:shadow-sm"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate text-[14px] font-semibold">{s.agent.name}</div>
          <div className="truncate font-mono text-[11px] text-zinc-400">{s.agent.project_id}</div>
        </div>
        <AgentStatusPill status={s.status} liveRuns={s.live_runs} />
      </div>
      <p className="mt-2 line-clamp-2 min-h-[2.6em] text-[12px] leading-snug text-zinc-500">
        {s.agent.description || (s.status === "waiting" ? "Not connected yet: open it for the setup steps." : "")}
      </p>
      <div className="mt-3 flex items-center gap-3 border-t border-zinc-100 pt-2.5 text-[11.5px] text-zinc-500">
        <span>
          <b className="font-medium text-zinc-700">{s.run_count}</b> run{s.run_count === 1 ? "" : "s"}
        </span>
        <span>last run {timeAgo(s.last_run_at)}</span>
        <span className="ml-auto flex items-center gap-1" title={s.worker.online ? `worker ${s.worker.worker}` : "no fork worker running"}>
          <span className={`h-1.5 w-1.5 rounded-full ${s.worker.online ? "bg-emerald-500" : "bg-zinc-300"}`} />
          worker
        </span>
      </div>
    </Link>
  );
}

function EmptyAgents({ onCreate }: { onCreate: () => void }) {
  const steps = [
    ["Create an agent", "You get an API key for it."],
    ["Connect it with the SDK", "A few lines around your model call and tools."],
    ["Watch, steer and fork", "Every run streams here live."],
  ];
  return (
    <div className="rounded-lg border border-dashed border-zinc-300 bg-white px-6 py-10 text-center">
      <h2 className="text-[15px] font-semibold">Connect your first agent</h2>
      <p className="mx-auto mt-1 max-w-md text-[12.5px] text-zinc-500">
        See every model call, tool call and file your agent touches, steer it while it runs, and fork any run from any step.
      </p>
      <div className="mx-auto mt-6 grid max-w-2xl gap-3 text-left sm:grid-cols-3">
        {steps.map(([title, body], i) => (
          <div key={title} className="rounded-md bg-zinc-50 p-3">
            <div className="text-[11px] font-semibold text-zinc-400">{i + 1}</div>
            <div className="text-[12.5px] font-medium">{title}</div>
            <div className="text-[11.5px] text-zinc-500">{body}</div>
          </div>
        ))}
      </div>
      <button onClick={onCreate} className="mt-6 rounded bg-zinc-900 px-4 py-2 text-[12.5px] font-medium text-white hover:bg-zinc-700">
        New agent
      </button>
    </div>
  );
}

/** Old links (/?run=...) open the run inside its agent's workspace or its local project. */
function useLegacyRunRedirect(agents: AgentSummary[] | null) {
  const router = useRouter();
  useEffect(() => {
    if (!agents) return;
    const params = new URLSearchParams(window.location.search);
    const runId = params.get("run");
    if (!runId) return;
    api
      .run(runId)
      .then((run) => {
        const owner = agents.find((a) => a.agent.project_id === run.project_id);
        const base = owner ? `/agents/${owner.agent.agent_id}` : `/projects/${encodeURIComponent(run.project_id)}`;
        router.replace(`${base}?${params.toString()}`);
      })
      .catch(() => {});
  }, [agents, router]);
}

export default function AgentsHome() {
  const [agents, setAgents] = useState<AgentSummary[] | null>(null);
  const [runs, setRuns] = useState<RunListItem[]>([]);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useLegacyRunRedirect(agents);

  useEffect(() => {
    let stopped = false;
    const load = () =>
      Promise.all([api.agents(), api.runsOverview()])
        .then(([a, r]) => {
          if (stopped) return;
          setAgents(a);
          setRuns(r);
          setError(null);
        })
        .catch((e) => !stopped && setError((e as Error).message));
    load();
    const t = window.setInterval(load, POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(t);
    };
  }, []);

  const localProjects = useMemo(() => {
    const agentProjects = new Set(agents?.map((a) => a.agent.project_id));
    const byProject = new Map<string, LocalProject>();
    for (const i of runs) {
      const id = i.run.project_id;
      if (agentProjects.has(id)) continue;
      const p = byProject.get(id) ?? { projectId: id, runs: 0, live: 0, lastRunAt: i.run.started_at };
      p.runs += 1;
      p.live += i.run.status === "running" ? 1 : 0;
      if (i.run.started_at > p.lastRunAt) p.lastRunAt = i.run.started_at;
      byProject.set(id, p);
    }
    return [...byProject.values()].sort((a, b) => b.lastRunAt.localeCompare(a.lastRunAt));
  }, [agents, runs]);

  return (
    <div className="flex h-screen flex-col">
      <AppHeader crumbs={[{ label: "Agents" }]} />
      {error && <div className="border-b border-red-200 bg-red-50 px-4 py-1.5 text-red-700">{error}</div>}
      <div className="scroll-thin flex-1 overflow-y-auto">
        <div className="mx-auto max-w-5xl px-6 py-8">
          <div className="mb-5 flex items-end justify-between">
            <div>
              <h1 className="text-[22px] font-semibold tracking-tight text-zinc-900">Agents</h1>
              <p className="text-[12.5px] text-zinc-500">Each agent has its own API key and workspace of runs.</p>
            </div>
            {agents && agents.length > 0 && (
              <button
                onClick={() => setCreating(true)}
                className="rounded bg-zinc-900 px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-zinc-700"
              >
                New agent
              </button>
            )}
          </div>

          {agents === null ? (
            <div className="text-zinc-400">Loading…</div>
          ) : agents.length === 0 ? (
            <EmptyAgents onCreate={() => setCreating(true)} />
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {agents.map((s) => (
                <AgentCard key={s.agent.agent_id} s={s} />
              ))}
            </div>
          )}

          {localProjects.length > 0 && (
            <div className="mt-10">
              <h2 className="text-[13px] font-semibold">Local projects</h2>
              <p className="mb-2 text-[12px] text-zinc-500">
                Runs recorded on this machine (the bundled demos, or scripts using the SDK without an API key).
              </p>
              <div className="divide-y divide-zinc-100 overflow-hidden rounded-lg border border-zinc-200 bg-white">
                {localProjects.map((p) => (
                  <Link
                    key={p.projectId}
                    href={`/projects/${encodeURIComponent(p.projectId)}`}
                    className="flex items-center gap-4 px-4 py-2.5 hover:bg-zinc-50"
                  >
                    <span className="font-mono text-[12px] font-medium">{p.projectId}</span>
                    {p.live > 0 && (
                      <span className="flex items-center gap-1 text-[11px] text-amber-700">
                        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" /> live
                      </span>
                    )}
                    <span className="ml-auto text-[11.5px] text-zinc-500">
                      {p.runs} run{p.runs === 1 ? "" : "s"} · last {timeAgo(p.lastRunAt)}
                    </span>
                  </Link>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
      {creating && <NewAgentDialog onClose={() => setCreating(false)} />}
    </div>
  );
}
