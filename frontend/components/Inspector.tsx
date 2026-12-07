"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type {
  ArtifactContent,
  ArtifactVersion,
  CheckpointSummary,
  DiagnosisJob,
  EventDetail,
  EventDiff,
  FileHistory,
  RunSummary,
  TraceEvent,
} from "@/lib/types";
import { forkPointLabel, useForkPoint } from "./ForkOrigin";
import { CompareSection, DeleteRun, DiagnosisSection, type SuggestFork } from "./RunInsights";
import { Json, Mono, Section, StatusBadge, TypePill, durationMs, formatBytes, preview, shortId } from "./ui";

type Navigate = (nodeId: string, runId?: string) => void;

function BackButton({ onBack }: { onBack: () => void }) {
  return (
    <button
      type="button"
      onClick={onBack}
      title="Back to the timeline (Esc)"
      aria-label="Back to the timeline"
      className="-ml-1.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-zinc-400 hover:bg-zinc-100 hover:text-zinc-900"
    >
      <svg aria-hidden="true" viewBox="0 0 16 16" className="h-4 w-4">
        <path d="M10 3.5L5.5 8l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>
  );
}

/** "#6 deduplicate" for events we know about, a short id otherwise. */
function useLabel(eventsById: Map<string, TraceEvent>) {
  return (id: string | null | undefined) => {
    if (!id) return "—";
    const e = eventsById.get(id);
    return e ? `#${e.sequence_number} ${e.name}` : shortId(id);
  };
}

function ArtifactChip({ a, onNavigate }: { a: ArtifactVersion; onNavigate: Navigate }) {
  return (
    <button
      onClick={() => onNavigate(a.artifact_version_id, a.run_id)}
      className="flex w-full items-center gap-2 rounded px-1 py-0.5 text-left hover:bg-zinc-100"
    >
      <span className="text-amber-600">▤</span>
      <span className="min-w-0 flex-1 truncate font-mono text-[11.5px]">{a.path}</span>
      <span className="text-[10.5px] text-zinc-400">{a.change_type}</span>
    </button>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <span className="text-zinc-500">{label}</span>
      <span className="min-w-0 break-all">{children}</span>
    </>
  );
}

function DiffView({ diff }: { diff: EventDiff | null }) {
  if (!diff) return <span className="text-zinc-400">loading…</span>;
  if (diff.changes.length === 0) return <span className="text-zinc-400">No file changes.</span>;
  return (
    <div className="space-y-2">
      {diff.changes.map((c) => (
        <div key={c.after_version_id} className="overflow-hidden rounded-lg border border-zinc-200">
          <div className="flex items-center justify-between bg-zinc-50 px-2 py-1">
            <span className="font-mono text-[11px]">{c.path}</span>
            <span className="text-[10.5px] text-zinc-500">{c.change_type}</span>
          </div>
          {c.is_text && c.diff ? (
            <pre className="code scroll-thin max-h-72 overflow-auto p-0">
              {c.diff.split("\n").map((line, i) => (
                <div
                  key={i}
                  className={`px-2 ${
                    line.startsWith("+") && !line.startsWith("+++")
                      ? "bg-emerald-50 text-emerald-800"
                      : line.startsWith("-") && !line.startsWith("---")
                        ? "bg-red-50 text-red-800"
                        : line.startsWith("@@")
                          ? "text-indigo-600"
                          : "text-zinc-600"
                  }`}
                >
                  {line || " "}
                </div>
              ))}
            </pre>
          ) : (
            <div className="px-2 py-1 text-[11px] text-zinc-500">
              {c.is_text ? "identical content" : "binary or large file — no text diff"}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function EventInspector({
  detail,
  checkpoints,
  eventsById,
  onNavigate,
  onBack,
  sliceControls,
  forkPanel,
}: {
  detail: EventDetail;
  checkpoints: CheckpointSummary[];
  eventsById: Map<string, TraceEvent>;
  onNavigate: Navigate;
  onBack: () => void;
  sliceControls?: React.ReactNode;
  forkPanel?: (checkpoint: CheckpointSummary) => React.ReactNode;
}) {
  const e = detail.event;
  const label = useLabel(eventsById);
  const [diff, setDiff] = useState<EventDiff | null>(null);
  useEffect(() => {
    setDiff(null);
    if (detail.writes.length) api.diff(e.event_id).then(setDiff).catch(() => setDiff({ event_id: e.event_id, changes: [] }));
  }, [e.event_id, e.status, detail.writes.length]);
  const checkpoint = checkpoints.find((c) => c.boundary_event_id === e.event_id);
  const contextEdges = [...detail.incoming, ...detail.outgoing].filter(
    (x) => x.edge_type !== "READ_FROM" && x.edge_type !== "WROTE",
  );
  const files = [
    detail.reads.length ? `read ${detail.reads.length}` : "",
    detail.writes.length ? `wrote ${detail.writes.length}` : "",
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <>
      <div className="sticky top-0 z-10 border-b border-zinc-100 bg-white px-3 pb-3 pt-3">
        <div className="flex items-center gap-2">
          <BackButton onBack={onBack} />
          <TypePill type={e.event_type} />
          <span className="min-w-0 truncate text-[15px] font-semibold">
            {e.event_type === "user_message" ? "Your message" : e.name}
          </span>
          <span className="ml-auto shrink-0">
            <StatusBadge status={e.status} />
          </span>
        </div>
        <div className="mt-1 pl-7 text-[11.5px] text-zinc-500">
          step #{e.sequence_number} · {durationMs(e.started_at, e.completed_at)}
          {files && <> · {files}</>}
        </div>
      </div>

      {e.event_type === "user_message" && (
        <Section title="Message">
          <div className="rounded-lg border border-indigo-200/70 bg-indigo-50/60 px-3 py-2 text-[12.5px] text-indigo-950/80">
            {String((e.inputs as { text?: string } | null)?.text ?? "")}
          </div>
          <div className="mt-1 text-[11px] text-zinc-500">Sent while the run was live; delivered to the agent before its next model call.</div>
        </Section>
      )}

      {e.error && (
        <Section title="Error">
          <pre className="code max-h-48 overflow-auto rounded-lg border border-red-200 bg-red-50 p-2 text-red-800">{e.error}</pre>
        </Section>
      )}

      <Section title="Inputs" collapsible defaultOpen={false} id="event.inputs" summary={preview(e.inputs)}>
        <Json value={e.inputs} />
      </Section>
      <Section title="Outputs" collapsible defaultOpen={false} id="event.outputs" summary={preview(e.outputs)}>
        <Json value={e.outputs} />
      </Section>

      {(detail.reads.length > 0 || detail.writes.length > 0) && (
        <Section title="Files" collapsible defaultOpen={false} id="event.files" summary={files}>
          {detail.reads.length > 0 && <div className="mb-0.5 text-[10.5px] text-zinc-500">read (declared by the tool)</div>}
          {detail.reads.map((a) => (
            <ArtifactChip key={a.artifact_version_id} a={a} onNavigate={onNavigate} />
          ))}
          {detail.writes.length > 0 && <div className="mb-0.5 mt-1 text-[10.5px] text-zinc-500">wrote (observed in the workspace)</div>}
          {detail.writes.map((a) => (
            <ArtifactChip key={a.artifact_version_id} a={a} onNavigate={onNavigate} />
          ))}
        </Section>
      )}

      {detail.writes.length > 0 && (
        <Section
          title="File changes"
          collapsible
          defaultOpen={false}
          id="event.diff"
          summary={`${detail.writes.length} file${detail.writes.length > 1 ? "s" : ""}`}
        >
          <DiffView diff={diff} />
        </Section>
      )}

      {sliceControls}

      {checkpoint && (
        <Section title="Fix from here">
          <div className="text-[11.5px] text-zinc-500">
            A checkpoint was saved just before this step. Restore it and resume with new instructions.
          </div>
          {forkPanel?.(checkpoint)}
        </Section>
      )}

      {contextEdges.length > 0 && (
        <Section
          title="Agent loop links"
          collapsible
          defaultOpen={false}
          id="event.context"
          summary={`${contextEdges.length}`}
        >
          {contextEdges.map((x) => {
            const outgoing = x.source_node_id === e.event_id;
            const other = outgoing ? x.target_node_id : x.source_node_id;
            return (
              <button
                key={x.edge_id}
                onClick={() => onNavigate(other)}
                className="flex w-full gap-2 rounded px-1 py-0.5 text-left text-[11.5px] hover:bg-zinc-100"
              >
                <span className="w-24 shrink-0 font-mono text-[10.5px] text-zinc-500">{x.edge_type}</span>
                <span>{outgoing ? "→" : "←"}</span>
                <span className="truncate">{label(other)}</span>
                <span className="ml-auto shrink-0 text-[10.5px] text-zinc-400">{String(x.metadata.evidence ?? "")}</span>
              </button>
            );
          })}
        </Section>
      )}

      <Section title="Details" collapsible defaultOpen={false} id="event.details">
        <div className="grid grid-cols-[96px_1fr] gap-y-0.5 text-[11.5px]">
          <Row label="agent">
            <span className="font-mono text-[11px]">{e.agent_id}</span>
          </Row>
          <Row label="started">{new Date(e.started_at).toLocaleTimeString()}</Row>
          <Row label="event id">
            <Mono>{e.event_id}</Mono>
          </Row>
          {checkpoint && (
            <Row label="checkpoint">
              <Mono>
                {checkpoint.checkpoint_id} · {checkpoint.file_count} files · state: {checkpoint.agent_state_keys.join(", ") || "∅"}
              </Mono>
            </Row>
          )}
        </div>
      </Section>
    </>
  );
}

function ArtifactInspector({
  version,
  runId,
  eventsById,
  onNavigate,
  onBack,
  sliceControls,
}: {
  version: ArtifactVersion;
  runId: string;
  eventsById: Map<string, TraceEvent>;
  onNavigate: Navigate;
  onBack: () => void;
  sliceControls?: React.ReactNode;
}) {
  const label = useLabel(eventsById);
  const [content, setContent] = useState<ArtifactContent | null>(null);
  const [history, setHistory] = useState<FileHistory | null>(null);
  useEffect(() => {
    setContent(null);
    setHistory(null);
    if (version.content_hash) api.artifactPreview(version.artifact_version_id).then(setContent).catch(() => {});
    api.fileHistory(runId, version.path).then(setHistory).catch(() => {});
  }, [version.artifact_version_id, version.content_hash, version.path, runId]);

  let body: React.ReactNode = <span className="text-zinc-400">loading…</span>;
  let firstLine: string | undefined;
  if (!version.content_hash) body = <span className="text-zinc-500">Deleted (tombstone version).</span>;
  else if (content && !content.is_text)
    body = (
      <span className="text-zinc-500">
        Binary content ({version.media_type}).{" "}
        <a className="underline" href={api.artifactContentUrl(version.artifact_version_id)} target="_blank" rel="noreferrer">
          Download
        </a>
      </span>
    );
  else if (content?.text !== undefined && content?.text !== null) {
    let text = content.text;
    if (version.media_type === "application/json") {
      try {
        text = JSON.stringify(JSON.parse(text), null, 2);
      } catch {
        /* show raw */
      }
    }
    firstLine = preview(content.text, 70);
    body = (
      <>
        <pre className="code scroll-thin max-h-80 overflow-auto rounded-lg border border-zinc-200 bg-zinc-50 p-2">{text}</pre>
        {content.truncated && <div className="text-[11px] text-zinc-500">truncated preview</div>}
      </>
    );
  }

  const origin = version.produced_by_event_id ? (
    <>
      written by{" "}
      <button className="font-medium text-zinc-700 underline" onClick={() => onNavigate(version.produced_by_event_id!)}>
        {label(version.produced_by_event_id)}
      </button>
    </>
  ) : version.change_type === "baseline" ? (
    "already in the workspace when the run started"
  ) : version.change_type === "restored" ? (
    <>
      restored from a checkpoint
      {version.restored_from_version_id && (
        <>
          {" "}
          (
          <button className="underline" onClick={() => onNavigate(version.restored_from_version_id!)}>
            original in parent run
          </button>
          )
        </>
      )}
    </>
  ) : (
    "changed outside any traced step"
  );

  return (
    <>
      <div className="sticky top-0 z-10 border-b border-zinc-100 bg-white px-3 pb-3 pt-3">
        <div className="flex items-center gap-2">
          <BackButton onBack={onBack} />
          <span className="text-amber-600">▤</span>
          <span className="min-w-0 truncate font-mono text-[14px] font-semibold">{version.path}</span>
          <span className="ml-auto shrink-0 rounded bg-zinc-100 px-1.5 py-0.5 text-[11px]">{version.change_type}</span>
        </div>
        <div className="mt-1 pl-7 text-[11.5px] text-zinc-500">
          {origin} · {formatBytes(version.size_bytes)}
        </div>
      </div>
      <Section title="Content" collapsible defaultOpen={false} id="artifact.content" summary={firstLine}>
        {body}
      </Section>
      {sliceControls}
      <Section
        title="Versions of this file"
        collapsible
        defaultOpen={false}
        id="artifact.history"
        summary={history ? `${history.versions.length}` : undefined}
      >
        {!history && <span className="text-zinc-400">loading…</span>}
        {history?.versions.map(({ version: v, producer_name, producer_sequence_number }) => (
          <button
            key={v.artifact_version_id}
            onClick={() => onNavigate(v.artifact_version_id, v.run_id)}
            className={`flex w-full items-center gap-2 rounded px-1 py-0.5 text-left text-[11.5px] hover:bg-zinc-100 ${
              v.artifact_version_id === version.artifact_version_id ? "bg-zinc-100 font-medium" : ""
            }`}
          >
            <span className="w-16 text-zinc-500">{v.change_type}</span>
            <span className="flex-1 truncate">
              {producer_name ? `#${producer_sequence_number} ${producer_name}` : "—"}
              {v.run_id !== runId && <span className="ml-1 text-indigo-600">(parent run)</span>}
            </span>
            <Mono>{v.content_hash?.slice(0, 8) ?? "deleted"}</Mono>
          </button>
        ))}
      </Section>
      <Section title="Details" collapsible defaultOpen={false} id="artifact.details">
        <div className="grid grid-cols-[96px_1fr] gap-y-0.5 text-[11.5px]">
          <Row label="media type">{version.media_type}</Row>
          <Row label="size">{formatBytes(version.size_bytes)}</Row>
          <Row label="sha256">
            <Mono>{version.content_hash ?? "—"}</Mono>
          </Row>
          <Row label="version id">
            <Mono>{version.artifact_version_id}</Mono>
          </Row>
        </div>
      </Section>
    </>
  );
}

function RunOverview({
  summary,
  checkpoints,
  events,
  onNavigate,
  onBack,
  onSuggestFork,
  onRunDeleted,
  onDiagnosis,
}: {
  summary: RunSummary;
  checkpoints: CheckpointSummary[];
  events: TraceEvent[];
  onNavigate: Navigate;
  onBack: () => void;
  onSuggestFork?: SuggestFork;
  onRunDeleted?: () => void;
  onDiagnosis?: (job: DiagnosisJob | null) => void;
}) {
  const run = summary.run;
  const forkPoint = useForkPoint(run);
  const failed = run.status === "failed" || summary.validations.some((v) => v.status === "failed");
  return (
    <>
      <div className="border-b border-zinc-100 px-3 pb-3 pt-3">
        <div className="flex items-center gap-2">
          <BackButton onBack={onBack} />
          <span className="text-[15px] font-semibold">Run overview</span>
        </div>
        {run.parent_run_id && (
          <div className="mt-1 text-[12px] text-indigo-800">
            Fork of <span className="font-mono text-[11.5px]">{shortId(run.parent_run_id)}</span>, resumed from{" "}
            {forkPointLabel(forkPoint)}
          </div>
        )}
        {run.parent_run_id && (
          <div className="mt-3 text-[11.5px] font-medium text-zinc-500">Original prompt</div>
        )}
        <div className="mt-1 text-[12.5px] leading-snug text-zinc-700">{run.task}</div>
        {run.instruction && (
          <div className="mt-2 rounded-lg border border-indigo-200/70 bg-indigo-50/60 px-3 py-2 text-[12px] text-indigo-950/80">
            <div className="mb-0.5 text-[11.5px] font-medium text-indigo-600">Revised instruction</div>
            {run.instruction}
          </div>
        )}
      </div>
      <Section title="Validations">
        {summary.validations.length === 0 && <span className="text-zinc-400">none recorded</span>}
        {summary.validations.map((v) => (
          <button
            key={v.event_id}
            onClick={() => onNavigate(v.event_id)}
            className={`mb-1 w-full rounded-lg border p-2 text-left ${
              v.status === "failed" ? "border-red-200/80 bg-red-50/70 hover:bg-red-50" : "border-emerald-200/80 bg-emerald-50/60 hover:bg-emerald-50"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="font-medium">{v.name}</span>
              <StatusBadge status={v.status} label={v.status === "failed" ? "failed" : "passed"} />
            </div>
            <div className="mt-1 truncate font-mono text-[11px] text-zinc-600">{preview(v.outputs, 90)}</div>
            {v.status === "failed" && <div className="mt-1 text-[11px] text-red-700">Open it, then trace its upstream dependencies →</div>}
          </button>
        ))}
      </Section>
      {run.parent_run_id && run.forked_from_checkpoint_id && <CompareSection runId={run.run_id} onNavigate={onNavigate} />}
      {failed && run.status !== "running" && (
        <DiagnosisSection
          runId={run.run_id}
          events={events}
          checkpoints={checkpoints}
          onNavigate={onNavigate}
          onSuggestFork={onSuggestFork}
          onJob={onDiagnosis}
        />
      )}
      <Section
        title="Final files"
        collapsible
        defaultOpen={false}
        id="run.files"
        summary={`${summary.final_artifacts.length}`}
      >
        {summary.final_artifacts.map((a) => (
          <ArtifactChip key={a.artifact_version_id} a={a} onNavigate={onNavigate} />
        ))}
      </Section>
      <Section title="Checkpoints" collapsible defaultOpen={false} id="run.checkpoints" summary={`${checkpoints.length}`}>
        {checkpoints.map((c) => (
          <button
            key={c.checkpoint_id}
            onClick={() => onNavigate(c.boundary_event_id)}
            className="flex w-full items-center gap-2 rounded px-1 py-0.5 text-left text-[11.5px] hover:bg-zinc-100"
          >
            <span className="text-indigo-500">⚑</span>
            <span>
              {c.position} #{c.sequence_number} {c.boundary_event_name}
            </span>
            <span className="ml-auto">
              <Mono>{shortId(c.checkpoint_id)}</Mono>
            </span>
          </button>
        ))}
        {checkpoints.length > 0 && (
          <div className="mt-1 text-[11px] text-zinc-500">Open a step with ⚑ to restore and fork from its checkpoint.</div>
        )}
      </Section>
      <Section title="Details" collapsible defaultOpen={false} id="run.details">
        <div className="grid grid-cols-[110px_1fr] gap-y-0.5 text-[11.5px]">
          <Row label="run id">
            <Mono>{run.run_id}</Mono>
          </Row>
          <Row label="workspace">
            <Mono>{run.workspace_path}</Mono>
          </Row>
          <Row label="events">{summary.event_count}</Row>
          <Row label="file versions">{summary.artifact_version_count}</Row>
          <Row label="adapter">{run.adapter_name ?? "none (not resumable)"}</Row>
          {summary.remote && (
            <Row label="sent by">
              remote agent, key “{summary.remote.key_name}” <Mono>{summary.remote.key_id}</Mono>
            </Row>
          )}
        </div>
        {onRunDeleted && run.status !== "running" && (
          <DeleteRun runId={run.run_id} forks={summary.child_run_ids.length} onDeleted={onRunDeleted} />
        )}
      </Section>
    </>
  );
}

export default function Inspector({
  runId,
  summary,
  nodeId,
  checkpoints,
  events,
  onNavigate,
  onBack,
  refreshKey,
  sliceControls,
  forkPanel,
  onSuggestFork,
  onRunDeleted,
  onDiagnosis,
}: {
  runId: string;
  summary: RunSummary | null;
  nodeId: string | null;
  checkpoints: CheckpointSummary[];
  events: TraceEvent[];
  onNavigate: Navigate;
  onBack: () => void; // back to the timeline
  refreshKey: number;
  sliceControls?: React.ReactNode;
  forkPanel?: (checkpoint: CheckpointSummary) => React.ReactNode;
  onSuggestFork?: SuggestFork;
  onRunDeleted?: () => void;
  onDiagnosis?: (job: DiagnosisJob | null) => void;
}) {
  const [eventDetail, setEventDetail] = useState<EventDetail | null>(null);
  const [artifact, setArtifact] = useState<ArtifactVersion | null>(null);
  const [error, setError] = useState<string | null>(null);
  const eventsById = new Map(events.map((e) => [e.event_id, e]));
  const loaded =
    (eventDetail !== null && eventDetail.event.event_id === nodeId) ||
    (artifact !== null && artifact.artifact_version_id === nodeId);

  useEffect(() => {
    setError(null);
    if (!nodeId) {
      setEventDetail(null);
      setArtifact(null);
      return;
    }
    if (nodeId.startsWith("evt_")) {
      setArtifact(null);
      api.event(nodeId).then(setEventDetail).catch((e) => setError(String(e.message ?? e)));
    } else {
      setEventDetail(null);
      api
        .artifactPreview(nodeId)
        .then((c) => setArtifact(c.version))
        .catch((e) => setError(String(e.message ?? e)));
    }
  }, [nodeId, refreshKey]);

  return (
    <div className="scroll-thin h-full overflow-y-auto bg-white">
      {nodeId && !error && !loaded && (
        <div className="flex items-center gap-2 px-3 pt-3 text-zinc-400">
          <BackButton onBack={onBack} /> loading…
        </div>
      )}
      {error && (
        <div className="px-3 pt-3">
          <BackButton onBack={onBack} />
          <div className="mt-2 rounded-lg border border-red-200 bg-red-50 p-2 text-red-700">{error}</div>
        </div>
      )}
      {!nodeId && summary && (
        <RunOverview
          summary={summary}
          checkpoints={checkpoints}
          events={events}
          onNavigate={onNavigate}
          onBack={onBack}
          onSuggestFork={onSuggestFork}
          onRunDeleted={onRunDeleted}
          onDiagnosis={onDiagnosis}
        />
      )}
      {nodeId && eventDetail && eventDetail.event.event_id === nodeId && (
        <EventInspector
          detail={eventDetail}
          checkpoints={checkpoints}
          eventsById={eventsById}
          onNavigate={onNavigate}
          onBack={onBack}
          sliceControls={sliceControls}
          forkPanel={forkPanel}
        />
      )}
      {nodeId && artifact && artifact.artifact_version_id === nodeId && (
        <ArtifactInspector
          version={artifact}
          runId={runId}
          eventsById={eventsById}
          onNavigate={onNavigate}
          onBack={onBack}
          sliceControls={sliceControls}
        />
      )}
    </div>
  );
}
