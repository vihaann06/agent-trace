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

const AVATAR_TONES = [
  "bg-sky-100 text-sky-700",
  "bg-violet-100 text-violet-700",
  "bg-amber-100 text-amber-800",
  "bg-emerald-100 text-emerald-700",
  "bg-rose-100 text-rose-700",
  "bg-indigo-100 text-indigo-700",
];

function Avatar({ name, id }: { name: string; id: string }) {
  const tone = AVATAR_TONES[[...id].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7) % AVATAR_TONES.length];
  const initials = name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
  return (
    <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-[12.5px] font-semibold ${tone}`}>
      {initials || "A"}
    </span>
  );
}

/** The agent's most recent runs as small squares, oldest to newest: green passed, red failed. */
function RecentRuns({ runs }: { runs: RunListItem[] }) {
  if (runs.length === 0) return <span className="text-[11.5px] text-zinc-400">No runs yet</span>;
  return (
    <span className="flex items-center gap-[3px]" aria-label={`last ${runs.length} runs`}>
      {runs.map((r) => {
        const failed = r.run.status === "failed" || r.validation === "failed";
        const cls =
          r.run.status === "running"
            ? "bg-amber-400 animate-pulse"
            : failed
              ? "bg-red-400"
              : r.validation === "passed"
                ? "bg-emerald-400"
                : "bg-zinc-300";
        const title = `${r.run.run_id} · ${r.run.status === "running" ? "running" : failed ? "failed" : r.validation === "passed" ? "passed" : r.run.status}`;
        return <span key={r.run.run_id} title={title} className={`h-3.5 w-1.5 rounded-[2px] ${cls}`} />;
      })}
    </span>
  );
}

function Stat({ label, value, tone }: { label: string; value: number | string; tone?: "red" | "amber" }) {
  return (
    <div className="flex-1 rounded-lg border border-zinc-200/80 bg-white px-4 py-3">
      <div className="text-[11.5px] font-medium text-zinc-500">{label}</div>
      <div
        className={`mt-0.5 text-[22px] font-semibold tabular-nums tracking-tight ${
          tone === "red" ? "text-red-600" : tone === "amber" ? "text-amber-600" : "text-zinc-900"
        }`}
      >
        {value}
      </div>
    </div>
  );
}

function AgentCard({ s, recent }: { s: AgentSummary; recent: RunListItem[] }) {
  return (
    <Link
      href={`/agents/${s.agent.agent_id}`}
      className="group flex flex-col rounded-xl border border-zinc-200/80 bg-white p-4 shadow-[0_1px_2px_rgb(0_0_0/0.03)] transition-all hover:-translate-y-px hover:border-zinc-300 hover:shadow-[0_4px_16px_rgb(0_0_0/0.06)]"
    >
      <div className="flex items-start gap-3">
        <Avatar name={s.agent.name} id={s.agent.agent_id} />
        <div className="min-w-0 flex-1">
          <div className="truncate text-[14px] font-semibold text-zinc-900" title={s.agent.name}>
            {s.agent.name}
          </div>
          <div className="mt-1 flex items-center gap-2">
            <span className="truncate font-mono text-[11px] text-zinc-400">{s.agent.project_id}</span>
            <AgentStatusPill status={s.status} liveRuns={s.live_runs} />
          </div>
        </div>
      </div>
      <p className="mt-3 line-clamp-2 min-h-[2.8em] text-[12.5px] leading-relaxed text-zinc-500">
        {s.agent.description || (s.status === "waiting" ? "Not connected yet. Open it for the setup steps." : "No description.")}
      </p>
      <div className="mt-3 flex items-center justify-between gap-3">
        <RecentRuns runs={recent} />
        <span className="text-[11.5px] text-zinc-400">{s.last_run_at ? timeAgo(s.last_run_at) : ""}</span>
      </div>
      <div className="mt-3 flex items-center gap-4 border-t border-zinc-100 pt-3 text-[11.5px] text-zinc-500">
        <span>
          <b className="font-semibold text-zinc-800">{s.run_count}</b> run{s.run_count === 1 ? "" : "s"}
        </span>
        <span className="flex items-center gap-1.5" title={s.worker.online ? `worker ${s.worker.worker}` : "no fork worker running"}>
          <span className={`h-1.5 w-1.5 rounded-full ${s.worker.online ? "bg-emerald-500" : "bg-zinc-300"}`} />
          {s.worker.online ? "Fork worker online" : "No fork worker"}
        </span>
        <span className="ml-auto text-zinc-300 transition-colors group-hover:text-zinc-500" aria-hidden="true">
          →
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
    <div className="rounded-xl border border-dashed border-zinc-300 bg-white px-6 py-12 text-center">
      <h2 className="text-[15px] font-semibold">Connect your first agent</h2>
      <p className="mx-auto mt-1 max-w-md text-[12.5px] text-zinc-500">
        See every model call, tool call and file your agent touches, steer it while it runs, and fork any run from any step.
      </p>
      <div className="mx-auto mt-6 grid max-w-2xl gap-3 text-left sm:grid-cols-3">
        {steps.map(([title, body], i) => (
          <div key={title} className="rounded-lg bg-zinc-50 p-3.5">
            <div className="text-[11px] font-semibold text-zinc-400">{i + 1}</div>
            <div className="text-[12.5px] font-medium">{title}</div>
            <div className="text-[11.5px] text-zinc-500">{body}</div>
          </div>
        ))}
      </div>
      <button onClick={onCreate} className="mt-6 h-9 rounded-md bg-zinc-900 px-4 text-[12.5px] font-medium text-white hover:bg-zinc-800">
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

  // each agent's last 16 runs (oldest first), and totals for the summary
  const recentByProject = useMemo(() => {
    const m = new Map<string, RunListItem[]>();
    for (const i of [...runs].sort((a, b) => a.run.started_at.localeCompare(b.run.started_at))) {
      m.set(i.run.project_id, [...(m.get(i.run.project_id) ?? []), i].slice(-16));
    }
    return m;
  }, [runs]);
  const agentRuns = useMemo(() => {
    const ids = new Set(agents?.map((a) => a.agent.project_id));
    return runs.filter((i) => ids.has(i.run.project_id));
  }, [agents, runs]);
  const failedRuns = agentRuns.filter((i) => i.run.status === "failed" || i.validation === "failed").length;
  const liveRuns = agentRuns.filter((i) => i.run.status === "running").length;

  return (
    <div className="flex h-screen flex-col">
      <AppHeader crumbs={[{ label: "Agents" }]} />
      {error && <div className="border-b border-red-200 bg-red-50 px-4 py-1.5 text-red-700">{error}</div>}
      <div className="scroll-thin flex-1 overflow-y-auto">
        <div className="mx-auto max-w-5xl px-6 py-8">
          <div className="mb-6 flex items-end justify-between gap-4">
            <div>
              <h1 className="text-[24px] font-semibold tracking-tight text-zinc-900">Agents</h1>
              <p className="mt-0.5 text-[13px] text-zinc-500">Each agent has its own API key and workspace of runs.</p>
            </div>
            {agents && agents.length > 0 && (
              <button
                onClick={() => setCreating(true)}
                className="flex h-9 items-center gap-1.5 rounded-md bg-zinc-900 px-3.5 text-[12.5px] font-medium text-white shadow-[0_1px_2px_rgb(0_0_0/0.1)] hover:bg-zinc-800"
              >
                <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3.5 w-3.5">
                  <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                </svg>
                New agent
              </button>
            )}
          </div>

          {agents && agents.length > 0 && (
            <div className="mb-6 flex gap-3">
              <Stat label="Agents" value={agents.length} />
              <Stat label="Runs" value={agentRuns.length} />
              <Stat label="Failed runs" value={failedRuns} tone={failedRuns ? "red" : undefined} />
              <Stat label="Live now" value={liveRuns} tone={liveRuns ? "amber" : undefined} />
            </div>
          )}

          {agents === null ? (
            <div className="text-zinc-400">Loading…</div>
          ) : agents.length === 0 ? (
            <EmptyAgents onCreate={() => setCreating(true)} />
          ) : (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {agents.map((s) => (
                <AgentCard key={s.agent.agent_id} s={s} recent={recentByProject.get(s.agent.project_id) ?? []} />
              ))}
            </div>
          )}

          {localProjects.length > 0 && (
            <div className="mt-12">
              <h2 className="text-[14px] font-semibold text-zinc-900">Local projects</h2>
              <p className="mb-3 mt-0.5 text-[12.5px] text-zinc-500">
                Runs recorded on this machine (the bundled demos, or scripts using the SDK without an API key).
              </p>
              <div className="divide-y divide-zinc-100 overflow-hidden rounded-xl border border-zinc-200/80 bg-white shadow-[0_1px_2px_rgb(0_0_0/0.03)]">
                {localProjects.map((p) => (
                  <Link
                    key={p.projectId}
                    href={`/projects/${encodeURIComponent(p.projectId)}`}
                    className="flex items-center gap-3 px-4 py-3 transition-colors hover:bg-zinc-50"
                  >
                    <svg aria-hidden="true" viewBox="0 0 16 16" className="h-4 w-4 shrink-0 text-zinc-400">
                      <path d="M2 4.5c0-.6.4-1 1-1h3.2l1.3 1.5H13c.6 0 1 .4 1 1V12c0 .6-.4 1-1 1H3c-.6 0-1-.4-1-1z" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
                    </svg>
                    <span className="font-mono text-[12px] font-medium text-zinc-800">{p.projectId}</span>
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
