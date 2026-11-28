"use client";

import { useEffect, useRef } from "react";
import type { TraceEvent } from "@/lib/types";
import { StatusDot, TypePill } from "./ui";

export default function Timeline({
  events,
  checkpointEventIds,
  selectedId,
  highlighted,
  onSelect,
}: {
  events: TraceEvent[];
  checkpointEventIds: Set<string>;
  selectedId: string | null;
  highlighted: Set<string> | null;
  onSelect: (id: string) => void;
}) {
  const selectedRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    selectedRef.current?.scrollIntoView({ block: "nearest" });
  }, [selectedId]);

  return (
    <aside className="flex w-64 shrink-0 flex-col border-r border-zinc-200 bg-white">
      <div className="flex h-8 items-center justify-between border-b border-zinc-200 px-3">
        <span className="text-[10.5px] font-semibold uppercase tracking-wider text-zinc-500">Timeline</span>
        <span className="text-[11px] text-zinc-400">{events.length} events</span>
      </div>
      <div className="scroll-thin flex-1 overflow-y-auto">
        {events.map((e) => {
          const selected = e.event_id === selectedId;
          const dim = highlighted !== null && !highlighted.has(e.event_id);
          const inSlice = highlighted?.has(e.event_id);
          return (
            <button
              key={e.event_id}
              ref={selected ? selectedRef : undefined}
              onClick={() => onSelect(e.event_id)}
              className={`flex w-full items-center gap-2 border-l-2 px-2.5 py-1.5 text-left transition-colors ${
                selected
                  ? "border-l-zinc-900 bg-zinc-100"
                  : inSlice
                    ? "border-l-amber-400 bg-amber-50/60 hover:bg-amber-50"
                    : "border-l-transparent hover:bg-zinc-50"
              } ${dim ? "opacity-40" : ""}`}
            >
              <span className="w-5 shrink-0 text-right font-mono text-[10.5px] text-zinc-400">{e.sequence_number}</span>
              <TypePill type={e.event_type} />
              <span className={`min-w-0 flex-1 truncate ${e.status === "failed" ? "text-red-700" : ""}`}>{e.name}</span>
              {checkpointEventIds.has(e.event_id) && (
                <span title="checkpoint before this event" className="text-[11px] text-indigo-500">
                  ⚑
                </span>
              )}
              <StatusDot status={e.status} />
            </button>
          );
        })}
      </div>
    </aside>
  );
}
