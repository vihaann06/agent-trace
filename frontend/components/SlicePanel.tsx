"use client";

import type { DependencySlice } from "@/lib/types";
import { Button, Section, StatusDot, TypePill } from "./ui";

export const EDGE_PRESETS: { value: string; label: string; help: string }[] = [
  { value: "default", label: "artifact + agent flow", help: "READ_FROM, WROTE, RESTORED_FROM, SPAWNED, RETURNED" },
  { value: "with_context", label: "+ context edges", help: "also INVOKED / TOOL_RESULT (loop convention)" },
  { value: "all", label: "everything (+ sequential)", help: "all edges, including pure temporal order" },
];

export default function SlicePanel({
  canTraverse,
  slice,
  preset,
  onPreset,
  onTraverse,
  onClear,
  onNavigate,
  currentRunId,
  loading,
}: {
  canTraverse: boolean;
  slice: DependencySlice | null;
  preset: string;
  onPreset: (p: string) => void;
  onTraverse: (direction: "upstream" | "downstream") => void;
  onClear: () => void;
  onNavigate: (nodeId: string, runId?: string) => void;
  currentRunId: string;
  loading: boolean;
}) {
  const byDepth = new Map<number, DependencySlice["nodes"]>();
  for (const n of slice?.nodes ?? []) {
    const d = n.depth ?? 0;
    byDepth.set(d, [...(byDepth.get(d) ?? []), n]);
  }
  return (
    <Section
      title="Trace dependencies"
      right={
        slice && (
          <button className="text-[11px] text-zinc-500 hover:text-zinc-900" onClick={onClear}>
            clear
          </button>
        )
      }
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <Button onClick={() => onTraverse("upstream")} disabled={!canTraverse || loading} title="Highlight everything this depends on">
          ↑ What led here
        </Button>
        <Button onClick={() => onTraverse("downstream")} disabled={!canTraverse || loading} title="Highlight everything that depends on this">
          ↓ What it affected
        </Button>
        {slice && (
        <select
          className="h-[26px] rounded border border-zinc-300 bg-white px-1 text-[11.5px]"
          value={preset}
          onChange={(e) => onPreset(e.target.value)}
          title={EDGE_PRESETS.find((p) => p.value === preset)?.help}
        >
          {EDGE_PRESETS.map((p) => (
            <option key={p.value} value={p.value}>
              {p.label}
            </option>
          ))}
        </select>
        )}
      </div>
      {slice && (
        <div className="mt-2">
          <div className="mb-1 text-[11px] text-zinc-500">
            {slice.direction} slice of <span className="font-mono">{slice.nodes.find((n) => n.node_id === slice.root_id)?.label}</span>{" "}
            · {slice.nodes.length} node{slice.nodes.length === 1 ? "" : "s"} · {slice.edges.length} edge{slice.edges.length === 1 ? "" : "s"}
            {slice.truncated && <span className="ml-1 text-amber-700">(truncated)</span>}
          </div>
          <div className="scroll-thin max-h-64 overflow-y-auto rounded border border-zinc-200">
            {[...byDepth.entries()].map(([depth, nodes]) => (
              <div key={depth}>
                <div className="bg-zinc-50 px-2 py-0.5 text-[10px] uppercase tracking-wider text-zinc-400">
                  {depth === 0 ? "root" : `${depth} hop${depth > 1 ? "s" : ""}`}
                </div>
                {nodes.map((n) => (
                  <button
                    key={n.node_id}
                    onClick={() => onNavigate(n.node_id, n.run_id)}
                    className="flex w-full items-center gap-1.5 px-2 py-0.5 text-left hover:bg-amber-50"
                  >
                    {n.node_type === "event" && n.event_type ? (
                      <TypePill type={n.event_type} />
                    ) : (
                      <span className="text-amber-600">▤</span>
                    )}
                    <span className={`min-w-0 flex-1 truncate ${n.node_type === "artifact" ? "font-mono text-[11px]" : ""}`}>
                      {n.label}
                    </span>
                    {n.run_id !== currentRunId && <span className="text-[10px] text-indigo-600">parent run</span>}
                    {n.status && <StatusDot status={n.status} />}
                  </button>
                ))}
              </div>
            ))}
          </div>
        </div>
      )}
    </Section>
  );
}
