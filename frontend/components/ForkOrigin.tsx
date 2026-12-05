"use client";

// Where a fork came from: the original run, the step it was forked before, the original prompt
// and the revised instruction. Shown over the fork's graph and at the top of its run overview.

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { CheckpointSummary, Run } from "@/lib/types";
import { shortId } from "./ui";

type Navigate = (nodeId: string, runId?: string) => void;

/** The checkpoint in the original run that this fork was restored from (null until loaded, or if gone). */
export function useForkPoint(run: Run | null | undefined): CheckpointSummary | null {
  const [checkpoint, setCheckpoint] = useState<CheckpointSummary | null>(null);
  const parent = run?.parent_run_id;
  const id = run?.forked_from_checkpoint_id;
  useEffect(() => {
    setCheckpoint(null);
    if (!parent || !id) return;
    let alive = true;
    api
      .checkpoints(parent)
      .then((cs) => alive && setCheckpoint(cs.find((c) => c.checkpoint_id === id) ?? null))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [parent, id]);
  return checkpoint;
}

export function forkPointLabel(c: CheckpointSummary | null): string {
  if (!c) return "a checkpoint";
  return `${c.position === "after" ? "just after" : "just before"} #${c.sequence_number} ${c.boundary_event_name ?? "step"}`;
}

function Clamp({ label, text, tone }: { label: string; text: string; tone: "zinc" | "indigo" }) {
  const [open, setOpen] = useState(false);
  const flat = text.replace(/\s+/g, " ").trim(); // the preview shows content, not blank lines
  return (
    <div className={tone === "indigo" ? "text-indigo-900" : "text-zinc-700"}>
      <div className={`text-[10px] font-semibold uppercase tracking-wider ${tone === "indigo" ? "text-indigo-500" : "text-zinc-500"}`}>
        {label}
      </div>
      <div className={`leading-snug ${open ? "whitespace-pre-wrap" : "line-clamp-3"}`}>{open ? text : flat}</div>
      {flat.length > 180 && (
        <button type="button" className="text-[11px] underline opacity-80" onClick={() => setOpen((o) => !o)}>
          {open ? "show less" : "show all"}
        </button>
      )}
    </div>
  );
}

/** The card over a fork's graph: one line by default, the prompts on request. */
export default function ForkOrigin({ run, onNavigate, onOpenRun }: { run: Run; onNavigate: Navigate; onOpenRun: (runId: string) => void }) {
  const checkpoint = useForkPoint(run);
  const [open, setOpen] = useState(false);
  if (!run.parent_run_id) return null;
  return (
    <div className={`${open ? "w-[440px]" : ""} max-w-[60vw] space-y-2 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-[12px] text-zinc-600 shadow-[0_2px_10px_rgb(0_0_0/0.06)]`}>
      <div className="flex items-center gap-2 leading-snug">
        <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700 ring-1 ring-inset ring-indigo-600/15">fork</span>
        <span>
          of{" "}
          <button type="button" className="font-mono text-[11.5px] underline" onClick={() => onOpenRun(run.parent_run_id!)}>
            {shortId(run.parent_run_id)}
          </button>
          , resumed from{" "}
          {checkpoint ? (
            <button
              type="button"
              className="underline decoration-indigo-300"
              title="Open this step in the original run"
              onClick={() => onNavigate(checkpoint.boundary_event_id, run.parent_run_id!)}
            >
              {forkPointLabel(checkpoint)}
            </button>
          ) : (
            forkPointLabel(null)
          )}
        </span>
        <button type="button" className="ml-auto shrink-0 text-[11px] text-indigo-700 underline" onClick={() => setOpen((o) => !o)}>
          {open ? "hide" : "prompts"}
        </button>
      </div>
      {open && (
        <>
          <Clamp label="Original prompt" text={run.task} tone="zinc" />
          {run.instruction && <Clamp label="Revised instruction" text={run.instruction} tone="indigo" />}
        </>
      )}
    </div>
  );
}
