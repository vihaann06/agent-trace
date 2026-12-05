"use client";

import type { RunSummary } from "@/lib/types";
import { Breadcrumbs, type Crumb, HEADER_H, UserMenu } from "./shell";
import { Button, StatusBadge, shortId } from "./ui";

export default function TopBar({
  summary,
  crumbs,
  actions,
  onSelectRun,
  onShowRunInfo,
  onOpenNode,
  runInfoOpen,
  markRemote = true,
}: {
  summary: RunSummary | null;
  /** badge runs sent by remote agents (pointless in an agent's workspace, where all are) */
  markRemote?: boolean;
  /** where this run view sits (e.g. Agents / Support bot); defaults to the run's project */
  crumbs?: Crumb[];
  /** extra buttons on the right (e.g. the agent's setup) */
  actions?: React.ReactNode;
  onSelectRun: (runId: string) => void;
  onShowRunInfo: () => void;
  onOpenNode: (nodeId: string) => void;
  runInfoOpen: boolean;
}) {
  const run = summary?.run;
  const validations = summary?.validations ?? [];
  const failedValidation = validations.find((v) => v.status === "failed");
  return (
    <header style={{ height: HEADER_H }} className="flex shrink-0 items-center gap-2 border-b border-zinc-200/70 bg-white px-4">
      <Breadcrumbs crumbs={crumbs ?? (run ? [{ label: run.project_id }] : [])} />
      {run && (
        <>
          <span className="ml-1 font-mono text-[11.5px] text-zinc-400">{shortId(run.run_id)}</span>
          {run.status === "running" && (
            <span className="flex items-center gap-1.5 rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800 ring-1 ring-inset ring-amber-600/20">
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
          {markRemote && summary?.remote && (
            <span
              title={`Sent by a remote agent with the API key “${summary.remote.key_name}” (${summary.remote.key_id})`}
              className="rounded-full bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-700 ring-1 ring-inset ring-sky-600/15"
            >
              remote · {summary.remote.key_name}
            </span>
          )}
          {run.parent_run_id && (
            <span className="flex items-center gap-1.5 text-[12px] text-zinc-500">
              <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700 ring-1 ring-inset ring-indigo-600/15">fork</span>
              of
              <button className="font-mono text-[11px] underline" onClick={() => onSelectRun(run.parent_run_id!)}>
                {shortId(run.parent_run_id)}
              </button>
            </span>
          )}
        </>
      )}
      <div className="ml-auto flex items-center gap-2">
        {run && (
          <Button variant={runInfoOpen ? "primary" : "ghost"} onClick={onShowRunInfo} title="Task, validations, files and checkpoints">
            Run info
          </Button>
        )}
        {actions}
        <UserMenu />
      </div>
    </header>
  );
}
