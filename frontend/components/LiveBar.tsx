"use client";

import { useState } from "react";
import type { RunControl, TraceEvent } from "@/lib/types";

/** Floating control bar for a run in progress: what it is doing, steer it, stop it. */
export default function LiveBar({
  events,
  controls,
  onSend,
  onStop,
}: {
  events: TraceEvent[];
  controls: RunControl[];
  onSend: (text: string) => Promise<void>;
  onStop: () => Promise<void>;
}) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const queued = controls.filter((c) => c.kind === "message" && !c.delivered_at);
  const stopping = controls.some((c) => c.kind === "stop");
  const current = [...events].reverse().find((e) => e.status === "running") ?? events.at(-1);

  const send = async () => {
    const t = text.trim();
    if (!t) return;
    setSending(true);
    setError(null);
    try {
      await onSend(t);
      setText("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSending(false);
    }
  };

  const stop = async () => {
    setError(null);
    try {
      await onStop();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="pointer-events-auto w-[min(640px,calc(100%-32px))] rounded-xl border border-zinc-200 bg-white shadow-[0_8px_24px_rgb(0_0_0/0.08)]">
      <div className="flex items-center gap-2 border-b border-zinc-100 px-3.5 py-2 text-[12px]">
        <span className="flex items-center gap-1.5 font-medium text-amber-700">
          <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" /> Live
        </span>
        <span className="truncate text-zinc-500">
          {stopping
            ? "Stopping after the current step…"
            : current
              ? `${current.status === "running" ? "now" : "last"}: #${current.sequence_number} ${current.name} · ${events.length} events`
              : "starting…"}
        </span>
        <button
          onClick={stop}
          disabled={stopping}
          title="Stop the agent at its next step (the current call finishes first)"
          className="ml-auto shrink-0 rounded-md border border-red-300 px-2 py-0.5 text-[11.5px] font-medium text-red-700 hover:bg-red-50 disabled:opacity-50"
        >
          ■ {stopping ? "Stopping" : "Stop"}
        </button>
      </div>
      <div className="flex items-center gap-2 px-3.5 py-2.5">
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
          disabled={stopping}
          placeholder="Steer the agent… (delivered before its next model call)"
          className="h-8 min-w-0 flex-1 rounded-md border border-zinc-200 px-2.5 text-[12.5px] placeholder:text-zinc-400 focus:border-indigo-300 focus:outline-none focus:ring-2 focus:ring-indigo-500/15 disabled:bg-zinc-50"
        />
        <button
          onClick={send}
          disabled={sending || stopping || !text.trim()}
          className="h-8 shrink-0 rounded-md bg-zinc-900 px-3 text-[12px] font-medium text-white hover:bg-zinc-800 disabled:opacity-40"
        >
          {sending ? "Sending…" : "Send"}
        </button>
      </div>
      {(queued.length > 0 || error) && (
        <div className="space-y-1 px-3 pb-2">
          {queued.map((c) => (
            <div key={c.control_id} className="flex items-center gap-1.5 text-[11.5px] text-zinc-600">
              <span className="rounded-full bg-indigo-50 px-1.5 text-[10.5px] font-medium text-indigo-600">queued</span>
              <span className="truncate">{c.text}</span>
            </div>
          ))}
          {error && <div className="text-[11.5px] text-red-700">{error}</div>}
        </div>
      )}
    </div>
  );
}
