"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type {
  ArtifactContent,
  ArtifactVersion,
  CheckpointSummary,
  EventDetail,
  EventDiff,
  FileHistory,
  RunSummary,
} from "@/lib/types";
import { Json, Mono, Section, StatusBadge, TypePill, durationMs, formatBytes, shortId } from "./ui";

type Navigate = (nodeId: string, runId?: string) => void;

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

function DiffView({ diff }: { diff: EventDiff | null }) {
  if (!diff) return <span className="text-zinc-400">loading…</span>;
  if (diff.changes.length === 0) return <span className="text-zinc-400">No file changes.</span>;
  return (
    <div className="space-y-2">
      {diff.changes.map((c) => (
        <div key={c.after_version_id} className="overflow-hidden rounded border border-zinc-200">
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
  onNavigate,
  sliceControls,
  forkPanel,
}: {
  detail: EventDetail;
  checkpoints: CheckpointSummary[];
  onNavigate: Navigate;
  sliceControls?: React.ReactNode;
  forkPanel?: (checkpoint: CheckpointSummary) => React.ReactNode;
}) {
  const e = detail.event;
  const [diff, setDiff] = useState<EventDiff | null>(null);
  useEffect(() => {
    setDiff(null);
    api.diff(e.event_id).then(setDiff).catch(() => setDiff({ event_id: e.event_id, changes: [] }));
  }, [e.event_id, e.status]);
  const checkpoint = checkpoints.find((c) => c.boundary_event_id === e.event_id);
  const contextEdges = [...detail.incoming, ...detail.outgoing].filter(
    (x) => x.edge_type !== "READ_FROM" && x.edge_type !== "WROTE",
  );

  return (
    <>
      <Section title="Event">
        <div className="flex items-center gap-2">
          <TypePill type={e.event_type} />
          <span className="text-[14px] font-semibold">{e.name}</span>
          <span className="ml-auto">
            <StatusBadge status={e.status} />
          </span>
        </div>
        <div className="mt-1.5 grid grid-cols-[80px_1fr] gap-y-0.5 text-[11.5px]">
          <span className="text-zinc-500">sequence</span>
          <span>#{e.sequence_number}</span>
          <span className="text-zinc-500">agent</span>
          <span className="font-mono text-[11px]">{e.agent_id}</span>
          <span className="text-zinc-500">duration</span>
          <span>{durationMs(e.started_at, e.completed_at)}</span>
          <span className="text-zinc-500">id</span>
          <Mono>{e.event_id}</Mono>
        </div>
      </Section>

      {sliceControls}

      {e.error && (
        <Section title="Error">
          <pre className="code max-h-48 overflow-auto rounded border border-red-200 bg-red-50 p-2 text-red-800">{e.error}</pre>
        </Section>
      )}

      <Section title="Inputs">
        <Json value={e.inputs} />
      </Section>
      <Section title="Outputs">
        <Json value={e.outputs} />
      </Section>

      {(detail.reads.length > 0 || detail.writes.length > 0) && (
        <Section title="Artifacts">
          {detail.reads.length > 0 && <div className="mb-0.5 text-[10.5px] text-zinc-500">read (declared)</div>}
          {detail.reads.map((a) => (
            <ArtifactChip key={a.artifact_version_id} a={a} onNavigate={onNavigate} />
          ))}
          {detail.writes.length > 0 && <div className="mb-0.5 mt-1 text-[10.5px] text-zinc-500">wrote (observed)</div>}
          {detail.writes.map((a) => (
            <ArtifactChip key={a.artifact_version_id} a={a} onNavigate={onNavigate} />
          ))}
        </Section>
      )}

      {detail.writes.length > 0 && (
        <Section title="File changes">
          <DiffView diff={diff} />
        </Section>
      )}

      {contextEdges.length > 0 && (
        <Section title="Context edges (loop convention)">
          {contextEdges.map((x) => {
            const other = x.source_node_id === e.event_id ? x.target_node_id : x.source_node_id;
            const dir = x.source_node_id === e.event_id ? "→" : "←";
            return (
              <button
                key={x.edge_id}
                onClick={() => onNavigate(other)}
                className="flex w-full gap-2 rounded px-1 py-0.5 text-left font-mono text-[11px] hover:bg-zinc-100"
              >
                <span className="w-24 text-zinc-500">{x.edge_type}</span>
                <span>{dir}</span>
                <span>{shortId(other)}</span>
                <span className="ml-auto text-zinc-400">{String(x.metadata.evidence ?? "")}</span>
              </button>
            );
          })}
        </Section>
      )}

      {checkpoint && (
        <Section title="Checkpoint">
          <div className="text-[11.5px] text-zinc-600">
            <span className="font-medium text-indigo-700">⚑ {shortId(checkpoint.checkpoint_id)}</span> · immediately{" "}
            {checkpoint.position} #{checkpoint.sequence_number} {checkpoint.boundary_event_name} · {checkpoint.file_count}{" "}
            files · state: {checkpoint.agent_state_keys.join(", ") || "∅"}
          </div>
          {forkPanel?.(checkpoint)}
        </Section>
      )}
    </>
  );
}

function ArtifactInspector({
  version,
  runId,
  onNavigate,
  sliceControls,
}: {
  version: ArtifactVersion;
  runId: string;
  onNavigate: Navigate;
  sliceControls?: React.ReactNode;
}) {
  const [content, setContent] = useState<ArtifactContent | null>(null);
  const [history, setHistory] = useState<FileHistory | null>(null);
  useEffect(() => {
    setContent(null);
    setHistory(null);
    if (version.content_hash) api.artifactPreview(version.artifact_version_id).then(setContent).catch(() => {});
    api.fileHistory(runId, version.path).then(setHistory).catch(() => {});
  }, [version.artifact_version_id, version.content_hash, version.path, runId]);

  let preview: React.ReactNode = <span className="text-zinc-400">loading…</span>;
  if (!version.content_hash) preview = <span className="text-zinc-500">Deleted (tombstone version).</span>;
  else if (content && !content.is_text)
    preview = (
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
    preview = (
      <>
        <pre className="code scroll-thin max-h-80 overflow-auto rounded border border-zinc-200 bg-zinc-50 p-2">{text}</pre>
        {content.truncated && <div className="text-[11px] text-zinc-500">truncated preview</div>}
      </>
    );
  }

  return (
    <>
      <Section title="Artifact version">
        <div className="flex items-center gap-2">
          <span className="text-amber-600">▤</span>
          <span className="font-mono text-[13px] font-semibold">{version.path}</span>
          <span className="ml-auto rounded bg-zinc-100 px-1.5 py-0.5 text-[11px]">{version.change_type}</span>
        </div>
        <div className="mt-1.5 grid grid-cols-[96px_1fr] gap-y-0.5 text-[11.5px]">
          <span className="text-zinc-500">produced by</span>
          {version.produced_by_event_id ? (
            <button className="text-left font-mono text-[11px] underline" onClick={() => onNavigate(version.produced_by_event_id!)}>
              {shortId(version.produced_by_event_id)}
            </button>
          ) : (
            <span className="text-zinc-500">
              {version.change_type === "baseline"
                ? "pre-existing (baseline)"
                : version.change_type === "restored"
                  ? "restored from checkpoint"
                  : "unattributed change"}
            </span>
          )}
          {version.restored_from_version_id && (
            <>
              <span className="text-zinc-500">restored from</span>
              <button
                className="text-left font-mono text-[11px] underline"
                onClick={() => onNavigate(version.restored_from_version_id!, undefined)}
              >
                {shortId(version.restored_from_version_id)} (parent run)
              </button>
            </>
          )}
          <span className="text-zinc-500">size</span>
          <span>{formatBytes(version.size_bytes)}</span>
          <span className="text-zinc-500">media type</span>
          <span>{version.media_type}</span>
          <span className="text-zinc-500">sha256</span>
          <Mono title={version.content_hash ?? ""}>{version.content_hash ? version.content_hash.slice(0, 16) + "…" : "—"}</Mono>
          <span className="text-zinc-500">version id</span>
          <Mono>{version.artifact_version_id}</Mono>
        </div>
      </Section>
      {sliceControls}
      <Section title="Content">{preview}</Section>
      <Section title="File history (this branch's lineage)">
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
    </>
  );
}

function RunOverview({
  summary,
  checkpoints,
  onNavigate,
  forkPanel,
}: {
  summary: RunSummary;
  checkpoints: CheckpointSummary[];
  onNavigate: Navigate;
  forkPanel?: (checkpoint: CheckpointSummary) => React.ReactNode;
}) {
  const run = summary.run;
  return (
    <>
      <Section title="Run">
        <div className="text-[12.5px] leading-snug">{run.task}</div>
        {run.instruction && (
          <div className="mt-2 rounded border border-indigo-200 bg-indigo-50 p-2 text-[12px] text-indigo-900">
            <div className="mb-0.5 text-[10.5px] font-semibold uppercase tracking-wider text-indigo-500">Revised instruction</div>
            {run.instruction}
          </div>
        )}
        <div className="mt-1.5 grid grid-cols-[96px_1fr] gap-y-0.5 text-[11.5px]">
          <span className="text-zinc-500">run id</span>
          <Mono>{run.run_id}</Mono>
          <span className="text-zinc-500">workspace</span>
          <Mono title={run.workspace_path}>{run.workspace_path}</Mono>
          <span className="text-zinc-500">events</span>
          <span>{summary.event_count}</span>
          <span className="text-zinc-500">artifact versions</span>
          <span>{summary.artifact_version_count}</span>
          <span className="text-zinc-500">adapter</span>
          <span>{run.adapter_name ?? "none (not resumable)"}</span>
        </div>
      </Section>
      <Section title="Validations">
        {summary.validations.length === 0 && <span className="text-zinc-400">none recorded</span>}
        {summary.validations.map((v) => (
          <button
            key={v.event_id}
            onClick={() => onNavigate(v.event_id)}
            className={`mb-1 w-full rounded border p-2 text-left ${
              v.status === "failed" ? "border-red-200 bg-red-50 hover:bg-red-100" : "border-emerald-200 bg-emerald-50 hover:bg-emerald-100"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="font-medium">{v.name}</span>
              <StatusBadge status={v.status} label={v.status === "failed" ? "failed" : "passed"} />
            </div>
            <pre className="code mt-1 text-zinc-700">{JSON.stringify(v.outputs, null, 2)}</pre>
            {v.status === "failed" && <div className="mt-1 text-[11px] text-red-700">Inspect → trace its upstream dependencies</div>}
          </button>
        ))}
      </Section>
      <Section title="Final artifacts">
        {summary.final_artifacts.map((a) => (
          <ArtifactChip key={a.artifact_version_id} a={a} onNavigate={onNavigate} />
        ))}
      </Section>
      <Section title={`Checkpoints (${checkpoints.length})`}>
        {checkpoints.map((c) => (
          <div key={c.checkpoint_id} className="mb-1">
            <button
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
          </div>
        ))}
        {forkPanel && checkpoints.length > 0 && (
          <div className="text-[11px] text-zinc-500">Select a ⚑ event to fork from its checkpoint.</div>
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
  onNavigate,
  refreshKey,
  sliceControls,
  forkPanel,
}: {
  runId: string;
  summary: RunSummary | null;
  nodeId: string | null;
  checkpoints: CheckpointSummary[];
  onNavigate: Navigate;
  refreshKey: number;
  sliceControls?: React.ReactNode;
  forkPanel?: (checkpoint: CheckpointSummary) => React.ReactNode;
}) {
  const [eventDetail, setEventDetail] = useState<EventDetail | null>(null);
  const [artifact, setArtifact] = useState<ArtifactVersion | null>(null);
  const [error, setError] = useState<string | null>(null);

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
    <aside className="scroll-thin flex w-[400px] shrink-0 flex-col overflow-y-auto border-l border-zinc-200 bg-white">
      <div className="sticky top-0 z-10 flex h-8 shrink-0 items-center justify-between border-b border-zinc-200 bg-white px-3">
        <span className="text-[10.5px] font-semibold uppercase tracking-wider text-zinc-500">Inspector</span>
        {nodeId && (
          <button className="text-[11px] text-zinc-500 hover:text-zinc-900" onClick={() => onNavigate("")}>
            run overview
          </button>
        )}
      </div>
      {error && <div className="m-3 rounded border border-red-200 bg-red-50 p-2 text-red-700">{error}</div>}
      {!nodeId && summary && (
        <RunOverview summary={summary} checkpoints={checkpoints} onNavigate={onNavigate} forkPanel={forkPanel} />
      )}
      {nodeId && eventDetail && eventDetail.event.event_id === nodeId && (
        <EventInspector
          detail={eventDetail}
          checkpoints={checkpoints}
          onNavigate={onNavigate}
          sliceControls={sliceControls}
          forkPanel={forkPanel}
        />
      )}
      {nodeId && artifact && artifact.artifact_version_id === nodeId && (
        <ArtifactInspector version={artifact} runId={runId} onNavigate={onNavigate} sliceControls={sliceControls} />
      )}
    </aside>
  );
}
