"use client";

// "Debug" on the run graph: runs the debugger agent (Claude, read-only, through AgenTrace's trace
// tools) on the open run. Its root-cause analysis appears in the run overview, and the graph marks
// the root-cause step. A run that was already diagnosed shows its analysis without a new request.

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { DiagnosisJob } from "@/lib/types";

/** The open run's diagnosis: loaded with the run, polled while the debugger works. */
export function useRunDiagnosis(runId: string | null) {
  const [job, setJob] = useState<DiagnosisJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [poll, setPoll] = useState(0); // bumped to (re)start polling

  useEffect(() => {
    setJob(null);
    setError(null);
  }, [runId]);

  useEffect(() => {
    if (!runId) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      try {
        const j = await api.diagnosis(runId);
        if (!alive) return;
        setJob(j);
        if (j?.status === "running") timer = setTimeout(tick, 3000);
      } catch {
        /* the overview shows request errors */
      }
    };
    tick();
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [runId, poll]);

  const start = useCallback(async () => {
    if (!runId) return;
    setError(null);
    try {
      setJob(await api.startDiagnosis(runId));
      setPoll((n) => n + 1);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [runId]);

  return { job, setJob, start, error };
}

function BugIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3.5 w-3.5">
      <path
        d="M5.5 5.5V5a2.5 2.5 0 0 1 5 0v.5M4 7.5h8M4.5 5.5h7v4a3.5 3.5 0 0 1-7 0zM8 9v4M2 7.5h2M12 7.5h2M2.5 11l2-1M13.5 11l-2-1M3 4l1.6 1.4M13 4l-1.6 1.4"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export default function DebugButton({
  job,
  failed,
  onDebug,
}: {
  job: DiagnosisJob | null;
  failed: boolean; // the run crashed or a validation failed: something to debug
  onDebug: () => void;
}) {
  const working = job?.status === "running";
  const done = job?.status === "done";
  const base =
    "flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[12px] font-medium shadow-[0_1px_2px_rgb(0_0_0/0.08)] transition-colors disabled:cursor-not-allowed";
  if (working)
    return (
      <button type="button" onClick={onDebug} className={`${base} border border-zinc-200 bg-white text-zinc-700`} title="Claude is reading the trace">
        <span className="h-3 w-3 animate-spin rounded-full border-[1.5px] border-zinc-300 border-t-zinc-700" />
        Debugging…
      </button>
    );
  if (done)
    return (
      <button
        type="button"
        onClick={onDebug}
        className={`${base} border border-red-200 bg-red-50 text-red-700 hover:bg-red-100`}
        title="Show the root-cause analysis"
      >
        <BugIcon />
        Root cause
      </button>
    );
  return (
    <button
      type="button"
      onClick={onDebug}
      disabled={!failed}
      className={`${base} bg-zinc-900 text-white hover:bg-zinc-800 disabled:bg-zinc-300`}
      title={failed ? "Find this run's root cause with the debugger agent (Claude, read-only)" : "This run passed: nothing to debug"}
    >
      <BugIcon />
      {job?.status === "failed" ? "Debug again" : "Debug"}
    </button>
  );
}
