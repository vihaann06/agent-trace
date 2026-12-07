"use client";

// Run overview sections: "Diagnosis" (Claude finds a failed run's root cause through AgenTrace,
// read-only; the user decides whether to fork) and "Compared with the original" (for forks).

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { CheckpointSummary, DiagnosisJob, RunComparison, TraceEvent } from "@/lib/types";
import { Button, Mono, Section, StatusBadge, shortId } from "./ui";

type Navigate = (nodeId: string, runId?: string) => void;
export type SuggestFork = (checkpoint: CheckpointSummary, instruction: string) => void;

const CONFIDENCE: Record<string, string> = {
  high: "bg-emerald-50 text-emerald-700 ring-emerald-600/15",
  medium: "bg-amber-50 text-amber-800 ring-amber-600/20",
  low: "bg-zinc-100 text-zinc-600 ring-zinc-500/15",
};

/** A long explanation, a few lines at a time: the full text is one click away. */
function Explanation({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 320;
  return (
    <div className="mt-2.5">
      <p className={`whitespace-pre-wrap leading-relaxed text-zinc-600 ${open || !long ? "" : "line-clamp-4"}`}>{text}</p>
      {long && (
        <button type="button" className="mt-1 text-[11.5px] font-medium text-zinc-500 hover:text-zinc-900" onClick={() => setOpen((o) => !o)}>
          {open ? "Show less" : "Read the full explanation"}
        </button>
      )}
    </div>
  );
}

function eventLabel(id: string, events: Map<string, TraceEvent>): string {
  const e = events.get(id);
  return e ? `#${e.sequence_number} ${e.name}` : shortId(id);
}

export function DiagnosisSection({
  runId,
  events,
  checkpoints,
  onNavigate,
  onSuggestFork,
  onJob,
}: {
  runId: string;
  events: TraceEvent[];
  checkpoints: CheckpointSummary[];
  onNavigate: Navigate;
  onSuggestFork?: SuggestFork;
  onJob?: (job: DiagnosisJob | null) => void; // the dashboard follows it (the graph's root-cause tag)
}) {
  const [job, setJobState] = useState<DiagnosisJob | null>(null);
  const onJobRef = useRef(onJob);
  onJobRef.current = onJob;
  const setJob = (j: DiagnosisJob | null) => {
    setJobState(j);
    onJobRef.current?.(j);
  };
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const byId = new Map(events.map((e) => [e.event_id, e]));

  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        const j = await api.diagnosis(runId);
        if (!alive) return;
        setJob(j);
        setLoaded(true);
        if (j?.status === "running") timer.current = setTimeout(poll, 3000);
      } catch (e) {
        if (alive) setError(String((e as Error).message ?? e));
      }
    };
    setJob(null);
    setLoaded(false);
    poll();
    return () => {
      alive = false;
      if (timer.current) clearTimeout(timer.current);
    };
  }, [runId]);

  const start = async () => {
    setError(null);
    try {
      setJob(await api.startDiagnosis(runId));
      timer.current = setTimeout(async function poll() {
        const j = await api.diagnosis(runId).catch(() => null);
        setJob(j);
        if (j?.status === "running") timer.current = setTimeout(poll, 3000);
      }, 3000);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };

  const checkpoint = job?.recommended_checkpoint_id
    ? checkpoints.find((c) => c.checkpoint_id === job.recommended_checkpoint_id)
    : undefined;

  return (
    <div id="diagnosis" className="scroll-mt-2">
    <Section title="Diagnosis">
      {!loaded && !error && <span className="text-zinc-400">loading…</span>}
      {loaded && !job && (
        <div className="text-[12px] text-zinc-600">
          <p className="mb-2">
            Claude reads this run through AgenTrace (dependency graph, file history, diffs), read-only, and names the
            step that introduced the failure.
          </p>
          <Button variant="primary" onClick={start}>
            Diagnose with Claude
          </Button>
        </div>
      )}
      {job?.status === "running" && (
        <div className="flex items-center gap-2 text-[12px] text-indigo-900">
          <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" /> Claude is reading the trace… (usually
          under a minute)
        </div>
      )}
      {job?.status === "failed" && (
        <div className="rounded border border-red-200 bg-red-50 p-2 text-[12px] text-red-700">
          The diagnosis failed: {job.error}
          <button className="ml-2 underline" onClick={start}>
            try again
          </button>
        </div>
      )}
      {job?.status === "done" && job.root_cause_event_id && (
        <div className="text-[12px]">
          <button
            onClick={() => onNavigate(job.root_cause_event_id!)}
            className="w-full rounded-lg border border-red-200/80 bg-red-50/70 px-3 py-2.5 text-left transition-colors hover:bg-red-50"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11.5px] font-medium text-red-600">Root cause</span>
              {job.confidence && (
                <span className={`rounded-full px-2 py-0.5 text-[10.5px] font-medium ring-1 ring-inset ${CONFIDENCE[job.confidence]}`}>
                  {job.confidence} confidence
                </span>
              )}
            </div>
            <div className="mt-0.5 text-[13px] font-semibold text-red-900">{eventLabel(job.root_cause_event_id, byId)}</div>
          </button>
          {job.explanation && <Explanation text={job.explanation} />}
          {job.evidence_event_ids.length > 0 && (
            <div className="mt-2.5 flex flex-wrap items-center gap-1">
              <span className="mr-0.5 text-[11.5px] text-zinc-400">Evidence</span>
              {job.evidence_event_ids.map((id) => (
                <button
                  key={id}
                  onClick={() => onNavigate(id)}
                  className="rounded-md border border-zinc-200 bg-white px-1.5 py-px text-[11px] text-zinc-600 hover:border-zinc-300 hover:text-zinc-900"
                >
                  {eventLabel(id, byId)}
                </button>
              ))}
            </div>
          )}
          {checkpoint && onSuggestFork && job.suggested_instruction && (
            <div className="mt-3 rounded-lg border border-indigo-200/70 bg-indigo-50/60 px-3 py-2.5">
              <div className="mb-2 leading-snug text-indigo-950/80">
                Recover: fork from the checkpoint before #{checkpoint.sequence_number} {checkpoint.boundary_event_name},
                with the diagnosis as the instruction. You can edit it before forking.
              </div>
              <Button variant="primary" onClick={() => onSuggestFork(checkpoint, job.suggested_instruction!)}>
                Fork from here…
              </Button>
            </div>
          )}
          <div className="mt-2.5 text-[11px] text-zinc-400">
            {job.model}
            {job.tool_calls != null && ` · ${job.tool_calls} trace queries`}
            {job.cost_usd != null && ` · $${job.cost_usd.toFixed(2)}`}
            <button className="ml-2 text-zinc-500 underline decoration-zinc-300 hover:text-zinc-900" onClick={start}>
              Diagnose again
            </button>
          </div>
        </div>
      )}
      {error && <div className="mt-1 text-[12px] text-red-700">{error}</div>}
    </Section>
    </div>
  );
}

function Outcome({ label, o }: { label: string; o: RunComparison["original"] }) {
  const ok = o.passed;
  return (
    <div className={`rounded-lg border px-3 py-2.5 ${ok ? "border-emerald-200/80 bg-emerald-50/60" : "border-red-200/80 bg-red-50/60"}`}>
      <div className="flex items-center justify-between">
        <span className="font-medium">{label}</span>
        <StatusBadge status={ok ? "succeeded" : "failed"} label={ok === null ? o.status : ok ? "passed" : "failed"} />
      </div>
      <div className="mt-0.5 text-[11px] text-zinc-600">{o.model_calls} model calls from the fork point</div>
    </div>
  );
}

function StepList({ steps, runId, onNavigate }: { steps: RunComparison["fork"]["steps"]; runId: string; onNavigate: Navigate }) {
  return (
    <ol className="space-y-0.5">
      {steps.map((s) => (
        <li key={s.event_id}>
          <button
            onClick={() => onNavigate(s.event_id, runId)}
            className={`w-full truncate rounded px-1 py-0.5 text-left text-[11.5px] hover:bg-zinc-100 ${
              s.status === "failed" ? "text-red-700" : "text-zinc-700"
            }`}
            title={s.summary}
          >
            <span className="text-zinc-400">#{s.sequence_number}</span> {s.name}{" "}
            <span className="text-zinc-500">{s.summary}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}

export function CompareSection({ runId, onNavigate }: { runId: string; onNavigate: Navigate }) {
  const [cmp, setCmp] = useState<RunComparison | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setCmp(null);
    api.compare(runId).then(setCmp).catch((e) => setError(String(e.message ?? e)));
  }, [runId]);

  if (error) return <Section title="Compared with the original">{<span className="text-red-700">{error}</span>}</Section>;
  if (!cmp) return <Section title="Compared with the original">{<span className="text-zinc-400">loading…</span>}</Section>;
  return (
    <Section title="Compared with the original">
      <div className="text-[12px]">
        <p className="mb-2 text-zinc-600">
          Both runs are identical up to step #{cmp.fork_sequence_number}. From there the original went on as recorded,
          and this fork resumed{cmp.instruction ? " with the revised instruction" : ""}.{" "}
          {(cmp.original.validation_event_id ?? cmp.original.steps[0]?.event_id) && (
            <button
              className="underline"
              onClick={() => onNavigate((cmp.original.validation_event_id ?? cmp.original.steps[0].event_id)!, cmp.parent_run_id)}
            >
              Open the original
            </button>
          )}
        </p>
        <div className="grid grid-cols-2 gap-2">
          <Outcome label="Original" o={cmp.original} />
          <Outcome label="This fork" o={cmp.fork} />
        </div>
        <div className="mt-3 font-medium">
          Files that ended differently <span className="font-normal text-zinc-500">({cmp.files.length})</span>
        </div>
        {cmp.files.length === 0 && <div className="text-zinc-500">none: both runs left the same files</div>}
        {cmp.files.map((f) => (
          <details key={f.path} className="mt-1.5 overflow-hidden rounded-lg border border-zinc-200">
            <summary className="cursor-pointer px-2 py-1">
              <Mono>{f.path}</Mono>{" "}
              <span className="text-[11px] text-zinc-500">
                {f.change === "different" ? "changed" : f.change === "only_fork" ? "only in the fork" : "only in the original"}
              </span>
            </summary>
            <pre className="scroll-thin max-h-72 overflow-auto border-t border-zinc-100 bg-zinc-50 p-2 text-[11px] leading-snug">
              {f.diff.split("\n").map((line, i) => (
                <div
                  key={i}
                  className={line.startsWith("+") && !line.startsWith("+++") ? "text-emerald-700" : line.startsWith("-") && !line.startsWith("---") ? "text-red-700" : ""}
                >
                  {line || " "}
                </div>
              ))}
            </pre>
          </details>
        ))}
        <div className="mt-3 grid grid-cols-2 gap-2">
          <div>
            <div className="mb-1 font-medium">Original, from the fork point</div>
            <StepList steps={cmp.original.steps} runId={cmp.parent_run_id} onNavigate={onNavigate} />
          </div>
          <div>
            <div className="mb-1 font-medium">This fork</div>
            <StepList steps={cmp.fork.steps} runId={cmp.run_id} onNavigate={onNavigate} />
          </div>
        </div>
      </div>
    </Section>
  );
}

export function DeleteRun({ runId, forks, onDeleted }: { runId: string; forks: number; onDeleted: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const remove = async () => {
    try {
      await api.deleteRun(runId, forks > 0);
      onDeleted();
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  return (
    <div className="mt-2 text-[11.5px]">
      {!confirming ? (
        <button className="text-red-700 underline" onClick={() => setConfirming(true)}>
          Delete this run{forks > 0 ? ` and its ${forks} fork${forks > 1 ? "s" : ""}` : ""}…
        </button>
      ) : (
        <span className="flex items-center gap-2">
          <span>Delete permanently? Its events, files and checkpoints go too.</span>
          <button className="rounded border border-red-300 bg-red-50 px-1.5 text-red-800" onClick={remove}>
            Delete
          </button>
          <button className="underline" onClick={() => setConfirming(false)}>
            Keep
          </button>
        </span>
      )}
      {error && <div className="mt-1 text-red-700">{error}</div>}
    </div>
  );
}
