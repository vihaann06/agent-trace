"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { CheckpointSummary, ForkJobView, ForkResult } from "@/lib/types";
import { Button } from "./ui";

const JOB_POLL_MS = 1000;

/** A fork of a remote run, queued for the agent's own worker: follow it until the branch starts. */
function WorkerJob({
  result,
  onStarted,
  onDone,
}: {
  result: ForkResult;
  onStarted: (result: ForkResult) => void;
  onDone: () => void;
}) {
  const [view, setView] = useState<ForkJobView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(onStarted); // latest callback, without restarting the polling loop
  started.current = onStarted;
  useEffect(() => {
    let stopped = false;
    const tick = async () => {
      try {
        const v = await api.forkJob(result.job_id!);
        if (stopped) return;
        setView(v);
        if (v.run_started) return started.current(result);
        if (["failed", "cancelled", "completed"].includes(v.job.status)) return;
      } catch (e) {
        if (!stopped) setError((e as Error).message);
      }
      if (!stopped) window.setTimeout(tick, JOB_POLL_MS);
    };
    tick();
    return () => {
      stopped = true;
    };
  }, [result]);

  const status = view?.job.status ?? "queued";
  return (
    <div className="mt-2 rounded-lg border border-indigo-200 bg-indigo-50/50 p-2 text-[11.5px] leading-snug">
      {status === "queued" && (
        <>
          <div className="flex items-center gap-2 font-medium text-indigo-900">
            <span className="h-2 w-2 animate-pulse rounded-full bg-indigo-400" /> Waiting for your agent&apos;s worker…
          </div>
          {view && !view.worker_online && (
            <div className="mt-1 text-zinc-600">
              No worker is running. Start one next to your agent (same environment variables):
              <code className="mt-1 block rounded bg-white px-1.5 py-1 font-mono text-[11px]">
                agentrace worker --adapter-module your_agent_module
              </code>
            </div>
          )}
          <button
            className="mt-1.5 text-zinc-500 underline hover:text-zinc-900"
            onClick={async () => {
              await api.cancelForkJob(result.job_id!).catch(() => {});
              onDone();
            }}
          >
            Cancel
          </button>
        </>
      )}
      {status === "running" && (
        <div className="flex items-center gap-2 font-medium text-indigo-900">
          <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" /> {view?.job.worker} is starting the branch…
        </div>
      )}
      {status === "failed" && (
        <div className="text-red-700">
          The worker could not run the fork: {view?.job.error}
          <button className="ml-2 underline" onClick={onDone}>
            close
          </button>
        </div>
      )}
      {status === "cancelled" && <div className="text-zinc-500">Cancelled.</div>}
      {error && <div className="mt-1 text-red-700">{error}</div>}
    </div>
  );
}

export default function ForkPanel({
  checkpoint,
  onForked,
  suggestedInstruction,
}: {
  checkpoint: CheckpointSummary;
  onForked: (result: ForkResult) => void;
  suggestedInstruction?: string; // from a diagnosis: the form opens prefilled
}) {
  const [open, setOpen] = useState(!!suggestedInstruction);
  const [instruction, setInstruction] = useState(suggestedInstruction ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [job, setJob] = useState<ForkResult | null>(null);
  const viaWorker = checkpoint.fork_mode === "worker";

  if (!checkpoint.resumable) {
    return (
      <div className="mt-1.5 text-[11px] text-zinc-500">
        {checkpoint.not_resumable_reason ?? "This run is not resumable."}
      </div>
    );
  }

  if (job) {
    return (
      <WorkerJob
        result={job}
        onStarted={(r) => {
          setJob(null);
          onForked(r);
        }}
        onDone={() => setJob(null)}
      />
    );
  }

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api.fork(checkpoint.checkpoint_id, instruction.trim());
      setOpen(false);
      setInstruction("");
      if (result.mode === "worker") return setJob(result);
      if (result.error) setError(`Branch created but execution failed: ${result.error}`);
      onForked(result);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const workerNote = viaWorker && (
    <div className="mt-1 text-[11px] text-zinc-500">
      Runs on your agent&apos;s machine, with its own code and tools ·{" "}
      {checkpoint.worker_online ? (
        <span className="text-emerald-700">worker online</span>
      ) : (
        <span className="text-amber-700">no worker running (start `agentrace worker`)</span>
      )}
    </div>
  );

  if (!open) {
    return (
      <div className="mt-2">
        <Button variant="primary" onClick={() => setOpen(true)}>
          Restore &amp; fork from here…
        </Button>
        {workerNote}
      </div>
    );
  }
  return (
    <div className="mt-2 rounded-lg border border-indigo-200 bg-indigo-50/50 p-2">
      <div className="mb-1 text-[11px] text-zinc-600">
        Restores {checkpoint.file_count} workspace files and the agent state from immediately{" "}
        <b>{checkpoint.position}</b> #{checkpoint.sequence_number} {checkpoint.boundary_event_name} into a new isolated
        workspace{viaWorker ? " on your agent's machine" : ""}, then resumes with your instruction. The pending call is
        re-planned. The original run is not modified.
      </div>
      <textarea
        autoFocus
        rows={3}
        value={instruction}
        onChange={(e) => setInstruction(e.target.value)}
        placeholder="Revised instruction, e.g. “Deduplicate on order_id, not customer_id.”"
        className="w-full rounded-md border border-zinc-200 bg-white p-1.5 text-[12px] focus:border-indigo-400 focus:outline-none"
      />
      {error && <div className="mt-1 text-[11px] text-red-700">{error}</div>}
      <div className="mt-1.5 flex gap-1.5">
        <Button variant="primary" onClick={submit} disabled={busy}>
          {busy ? "Forking…" : "Fork & resume"}
        </Button>
        <Button variant="ghost" onClick={() => setOpen(false)} disabled={busy}>
          Cancel
        </Button>
      </div>
      {workerNote}
    </div>
  );
}
