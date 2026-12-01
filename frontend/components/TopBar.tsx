"use client";

import type { RunSummary } from "@/lib/types";
import { Button, StatusBadge, shortId } from "./ui";

export default function TopBar({
  summary,
  onSelectRun,
  onShowRunInfo,
  onOpenNode,
  runInfoOpen,
}: {
  summary: RunSummary | null;
  onSelectRun: (runId: string) => void;
  onShowRunInfo: () => void;
  onOpenNode: (nodeId: string) => void;
  runInfoOpen: boolean;
}) {
  const run = summary?.run;
  const validations = summary?.validations ?? [];
  const failedValidation = validations.find((v) => v.status === "failed");
  return (
    <header className="flex h-11 shrink-0 items-center gap-3 border-b border-zinc-200 bg-white px-3">
      <span className="font-semibold tracking-tight">AgenTrace</span>
      {run && (
        <>
          <span className="text-zinc-300">/</span>
          <span className="font-medium text-zinc-700">{run.project_id}</span>
          <span className="font-mono text-[11.5px] text-zinc-400">{shortId(run.run_id)}</span>
          {run.status === "running" && (
            <span className="flex items-center gap-1.5 rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-700">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" /> live
            </span>
          )}
          {(run.status === "failed" || run.status === "stopped") && (
            <StatusBadge status={run.status} label={run.status === "failed" ? "run crashed" : "stopped"} />
          )}
          {validations.length > 0 && (
            <button
              type="button"
              title="Open the validation step"
              onClick={() => onOpenNode((failedValidation ?? validations[0]).event_id)}
              className="rounded transition-opacity hover:opacity-80"
            >
              <StatusBadge
                status={failedValidation ? "failed" : "succeeded"}
                label={failedValidation ? "validation failed →" : "validation passed"}
              />
            </button>
          )}
          {summary?.remote && (
            <span
              title={`Sent by a remote agent with the API key “${summary.remote.key_name}” (${summary.remote.key_id})`}
              className="rounded bg-sky-50 px-1.5 py-0.5 text-[12px] font-medium text-sky-700"
            >
              remote · {summary.remote.key_name}
            </span>
          )}
          {run.parent_run_id && (
            <span className="flex items-center gap-1.5 text-[12px] text-zinc-500">
              <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-medium text-indigo-700">fork</span>
              of
              <button className="font-mono text-[11px] underline" onClick={() => onSelectRun(run.parent_run_id!)}>
                {shortId(run.parent_run_id)}
              </button>
            </span>
          )}
          <div className="ml-auto">
            <Button variant={runInfoOpen ? "primary" : "default"} onClick={onShowRunInfo} title="Task, validations, files and checkpoints">
              Run info
            </Button>
          </div>
        </>
      )}
    </header>
  );
}
