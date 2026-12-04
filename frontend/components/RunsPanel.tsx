"use client";

import { useState } from "react";
import type { LauncherInfo, RunListItem } from "@/lib/types";
import { shortId } from "./ui";

function when(iso: string): string {
  const d = new Date(iso);
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString()
    ? time
    : `${d.toLocaleDateString([], { month: "short", day: "numeric" })} ${time}`;
}

function Outcome({ item }: { item: RunListItem }) {
  const { status } = item.run;
  if (status === "running") return <span title="running" className="inline-block h-2 w-2 animate-pulse rounded-full bg-amber-400" />;
  if (status === "failed") return <span title="crashed" className="text-[12px] font-bold text-red-600">!</span>;
  if (status === "stopped") return <span title="stopped" className="inline-block h-2 w-2 rounded-[2px] bg-zinc-400" />;
  if (item.validation === "failed") return <span title="validation failed" className="text-[12px] font-bold text-red-600">✗</span>;
  if (item.validation === "passed") return <span title="validation passed" className="text-[12px] font-bold text-emerald-600">✓</span>;
  return <span title="completed" className="inline-block h-2 w-2 rounded-full border border-zinc-400" />;
}

function RunRow({
  item,
  depth,
  selected,
  onSelect,
  markRemote,
}: {
  item: RunListItem;
  depth: number;
  selected: boolean;
  onSelect: (id: string) => void;
  markRemote: boolean;
}) {
  const r = item.run;
  return (
    <button
      onClick={() => onSelect(r.run_id)}
      style={{ paddingLeft: 12 + depth * 14 }}
      className={`flex w-full items-center gap-2 py-1.5 pr-3 text-left transition-colors ${
        selected ? "bg-zinc-900 text-white" : "hover:bg-zinc-100"
      }`}
    >
      <span className="flex w-3 shrink-0 justify-center">
        <Outcome item={item} />
      </span>
      <span className="min-w-0 flex-1">
        <span className={`block truncate font-mono text-[11.5px] ${selected ? "" : "text-zinc-800"}`}>
          {depth > 0 && <span className={selected ? "text-zinc-400" : "text-zinc-400"}>↳ fork </span>}
          {shortId(r.run_id)}
        </span>
        <span className={`block truncate text-[10.5px] ${selected ? "text-zinc-300" : "text-zinc-400"}`}>
          {when(r.started_at)} · {item.event_count} events
          {r.status === "stopped" && " · stopped"}
          {markRemote && item.remote && <span title={`Sent by a remote agent with the key “${item.remote.key_name}”`}> · remote</span>}
        </span>
      </span>
    </button>
  );
}

export default function RunsPanel({
  items,
  selectedRunId,
  launchers,
  canLaunch = true,
  markRemote = true,
  launching,
  collapsed,
  onSelect,
  onLaunch,
  onToggle,
}: {
  items: RunListItem[];
  selectedRunId: string | null;
  launchers: LauncherInfo[];
  canLaunch?: boolean;
  markRemote?: boolean;
  launching: boolean;
  collapsed: boolean;
  onSelect: (id: string) => void;
  onLaunch: (name: string) => void;
  onToggle: () => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const live = items.filter((i) => i.run.status === "running");

  if (collapsed) {
    return (
      <div className="flex h-full flex-col items-center gap-2 bg-white py-2">
        <button
          onClick={onToggle}
          title="Show runs"
          className="rounded px-1.5 py-1 text-[13px] text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900"
        >
          »
        </button>
        {live.length > 0 && (
          <span title={`${live.length} live run(s)`} className="flex items-center gap-1 text-[10px] text-amber-600">
            <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" />
            {live.length}
          </span>
        )}
      </div>
    );
  }

  // tree: forks under their parent, projects newest first
  const byId = new Map(items.map((i) => [i.run.run_id, i]));
  const children = new Map<string, RunListItem[]>();
  for (const i of items) {
    const parent = i.run.parent_run_id;
    if (parent && byId.has(parent)) children.set(parent, [...(children.get(parent) ?? []), i]);
  }
  const roots = items
    .filter((i) => !i.run.parent_run_id || !byId.has(i.run.parent_run_id))
    .sort((a, b) => b.run.started_at.localeCompare(a.run.started_at));
  const projects: string[] = [];
  for (const r of roots) if (!projects.includes(r.run.project_id)) projects.push(r.run.project_id);

  const renderTree = (item: RunListItem, depth: number): React.ReactNode[] => [
    <RunRow key={item.run.run_id} item={item} depth={depth} selected={item.run.run_id === selectedRunId} onSelect={onSelect} markRemote={markRemote} />,
    ...(children.get(item.run.run_id) ?? [])
      .sort((a, b) => a.run.started_at.localeCompare(b.run.started_at))
      .flatMap((c) => renderTree(c, depth + 1)),
  ];

  return (
    <div className="flex h-full flex-col bg-white">
      <div className="relative flex h-10 shrink-0 items-center justify-between border-b border-zinc-200 pl-3 pr-1.5">
        <span className="text-[10.5px] font-semibold uppercase tracking-wider text-zinc-500">Runs</span>
        <div className="flex items-center gap-0.5">
          {canLaunch && (
            <button
              onClick={() => setMenuOpen((o) => !o)}
              disabled={launching || launchers.length === 0}
              className="rounded border border-zinc-300 bg-white px-2 py-0.5 text-[11.5px] font-medium text-zinc-700 hover:bg-zinc-50 disabled:opacity-50"
            >
              {launching ? "Starting…" : "+ New run"}
            </button>
          )}
          <button
            onClick={onToggle}
            title="Hide runs"
            className="rounded px-1.5 py-0.5 text-[13px] text-zinc-400 hover:bg-zinc-100 hover:text-zinc-900"
          >
            «
          </button>
        </div>
        {menuOpen && (
          <div className="absolute left-2 right-2 top-9 z-20 rounded-md border border-zinc-200 bg-white p-1 shadow-lg">
            <div className="px-2 pb-1 pt-1.5 text-[10.5px] text-zinc-500">Start an agent and watch it live</div>
            {launchers.map((l) => (
              <button
                key={l.name}
                onClick={() => {
                  setMenuOpen(false);
                  onLaunch(l.name);
                }}
                className="block w-full rounded px-2 py-1.5 text-left hover:bg-zinc-100"
              >
                <div className="font-mono text-[12px] font-medium">{l.name}</div>
                <div className="text-[11px] leading-snug text-zinc-500">{l.description}</div>
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="scroll-thin flex-1 overflow-y-auto pb-3">
        {live.length > 0 && (
          <>
            <div className="flex items-center gap-1.5 px-3 pb-1 pt-3 text-[10.5px] font-semibold uppercase tracking-wider text-amber-600">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" /> Live now
            </div>
            {live.map((i) => (
              <button
                key={i.run.run_id}
                onClick={() => onSelect(i.run.run_id)}
                className={`mx-2 mb-1 block w-[calc(100%-16px)] rounded-md border px-2.5 py-1.5 text-left ${
                  i.run.run_id === selectedRunId ? "border-amber-400 bg-amber-50" : "border-amber-200 hover:bg-amber-50/60"
                }`}
              >
                <div className="truncate text-[12px] font-medium text-zinc-800">{i.run.project_id}</div>
                <div className="truncate text-[10.5px] text-zinc-500">
                  {shortId(i.run.run_id)} · {i.event_count} events
                  {i.pending_controls > 0 && ` · ${i.pending_controls} queued`}
                </div>
              </button>
            ))}
          </>
        )}
        {projects.map((p) => (
          <div key={p}>
            <div className="truncate px-3 pb-1 pt-3 text-[10.5px] font-semibold uppercase tracking-wider text-zinc-400">{p}</div>
            {roots.filter((r) => r.run.project_id === p).flatMap((r) => renderTree(r, 0))}
          </div>
        ))}
        {items.length === 0 && (
          <div className="px-3 pt-4 text-[12px] leading-snug text-zinc-500">
            No runs yet. Start one with <b>+ New run</b>, or trace an agent with the SDK and it appears here.
          </div>
        )}
      </div>
    </div>
  );
}
