"use client";

import { useEffect, useRef } from "react";
import type { TraceEvent } from "@/lib/types";
import { StatusDot, TypePill } from "./ui";

export default function Timeline({
  events,
  checkpointEventIds,
  selectedId,
  highlighted,
  follow = false,
  onSelect,
}: {
  events: TraceEvent[];
  checkpointEventIds: Set<string>;
  selectedId: string | null;
  highlighted: Set<string> | null;
  follow?: boolean; // live run: keep the newest event in view
  onSelect: (id: string) => void;
}) {
  const selectedRef = useRef<HTMLButtonElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    selectedRef.current?.scrollIntoView({ block: "nearest" });
  }, [selectedId]);
  useEffect(() => {
    if (follow && listRef.current) listRef.current.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [follow, events.length]);

  return (
    <div className="flex h-full flex-col bg-white">
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-zinc-100 px-4">
        <span className="text-[13px] font-semibold text-zinc-900">Timeline</span>
        <span className="text-[11.5px] text-zinc-400">{events.length} events</span>
      </div>
      <div ref={listRef} className="scroll-thin flex-1 overflow-y-auto py-1">
        {events.map((e) => {
          const selected = e.event_id === selectedId;
          const dim = highlighted !== null && !highlighted.has(e.event_id);
          const inSlice = highlighted?.has(e.event_id);
          return (
            <button
              key={e.event_id}
              ref={selected ? selectedRef : undefined}
              onClick={() => onSelect(e.event_id)}
              className={`node-in mx-1.5 flex w-[calc(100%-12px)] items-center gap-2.5 rounded-md px-2 py-[5px] text-left transition-colors ${
                selected ? "bg-zinc-100" : inSlice ? "bg-amber-50 hover:bg-amber-100/60" : "hover:bg-zinc-50"
              } ${dim ? "opacity-35" : ""}`}
            >
              <span className="w-5 shrink-0 text-right font-mono text-[10.5px] tabular-nums text-zinc-300">{e.sequence_number}</span>
              <span className="w-14 shrink-0">
                <TypePill type={e.event_type} />
              </span>
              <span className={`min-w-0 flex-1 truncate ${e.status === "failed" ? "text-red-700" : selected ? "font-medium text-zinc-900" : "text-zinc-700"}`}>
                {e.event_type === "user_message" ? `“${String((e.inputs as { text?: string } | null)?.text ?? "")}”` : e.name}
              </span>
              {checkpointEventIds.has(e.event_id) && (
                <svg aria-label="checkpoint before this step" role="img" viewBox="0 0 16 16" className="h-3 w-3 shrink-0 text-zinc-300">
                  <path d="M4 14V2.5M4 3h7.5l-1.8 2.8L11.5 8.5H4" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" strokeLinecap="round" />
                </svg>
              )}
              <StatusDot status={e.status} />
            </button>
          );
        })}
      </div>
    </div>
  );
}
