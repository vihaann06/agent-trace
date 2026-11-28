"use client";

import type { Run, RunSummary } from "@/lib/types";
import { Button, StatusBadge, shortId } from "./ui";

function orderRuns(runs: Run[]): { run: Run; depth: number }[] {
  const children = new Map<string, Run[]>();
  const ids = new Set(runs.map((r) => r.run_id));
  for (const r of runs) {
    if (r.parent_run_id && ids.has(r.parent_run_id)) {
      children.set(r.parent_run_id, [...(children.get(r.parent_run_id) ?? []), r]);
    }
  }
  const roots = runs
    .filter((r) => !r.parent_run_id || !ids.has(r.parent_run_id))
    .sort((a, b) => b.started_at.localeCompare(a.started_at));
  const out: { run: Run; depth: number }[] = [];
  const visit = (r: Run, depth: number) => {
    out.push({ run: r, depth });
    for (const c of children.get(r.run_id) ?? []) visit(c, depth + 1);
  };
  roots.forEach((r) => visit(r, 0));
  return out;
}

export default function TopBar({
  runs,
  runId,
  summary,
  onSelectRun,
  onStartDemo,
  busy,
}: {
  runs: Run[];
  runId: string | null;
  summary: RunSummary | null;
  onSelectRun: (runId: string) => void;
  onStartDemo: () => void;
  busy: boolean;
}) {
  const run = summary?.run;
  const validations = summary?.validations ?? [];
  const failedValidation = validations.some((v) => v.status === "failed");
  return (
    <header className="flex h-11 shrink-0 items-center gap-3 border-b border-zinc-200 bg-white px-3">
      <div className="flex items-baseline gap-2">
        <span className="font-semibold tracking-tight">AgenTrace</span>
        {run && <span className="text-zinc-400">/</span>}
        {run && <span className="font-medium text-zinc-700">{run.project_id}</span>}
      </div>

      <select
        className="h-7 max-w-[340px] rounded border border-zinc-300 bg-white px-1.5 font-mono text-[11.5px]"
        value={runId ?? ""}
        onChange={(e) => onSelectRun(e.target.value)}
      >
        {runs.length === 0 && <option value="">no runs yet</option>}
        {orderRuns(runs).map(({ run: r, depth }) => (
          <option key={r.run_id} value={r.run_id}>
            {"  ".repeat(depth)}
            {depth > 0 ? "↳ fork " : ""}
            {shortId(r.run_id)} · {new Date(r.started_at).toLocaleTimeString()} · {r.status}
          </option>
        ))}
      </select>

      {run && <StatusBadge status={run.status} label={`run ${run.status}`} />}
      {validations.length > 0 && (
        <StatusBadge
          status={failedValidation ? "failed" : "succeeded"}
          label={failedValidation ? "validation failed" : "validation passed"}
        />
      )}

      {run && (
        <div className="flex items-center gap-1.5 text-[12px] text-zinc-600">
          <span className="text-zinc-400">branch</span>
          {run.parent_run_id ? (
            <>
              <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-medium text-indigo-700">fork</span>
              <span>of</span>
              <button className="font-mono text-[11px] underline" onClick={() => onSelectRun(run.parent_run_id!)}>
                {shortId(run.parent_run_id)}
              </button>
            </>
          ) : (
            <span className="rounded bg-zinc-100 px-1.5 py-0.5 font-medium">original</span>
          )}
          {summary && summary.child_run_ids.length > 0 && (
            <span className="text-zinc-500">
              · {summary.child_run_ids.length} fork{summary.child_run_ids.length > 1 ? "s" : ""}:{" "}
              {summary.child_run_ids.map((id) => (
                <button key={id} className="mr-1 font-mono text-[11px] underline" onClick={() => onSelectRun(id)}>
                  {shortId(id)}
                </button>
              ))}
            </span>
          )}
        </div>
      )}

      <div className="ml-auto">
        <Button onClick={onStartDemo} disabled={busy} title="Run the bundled deterministic faulty agent">
          {busy ? "Running…" : "Run demo agent"}
        </Button>
      </div>
    </header>
  );
}
