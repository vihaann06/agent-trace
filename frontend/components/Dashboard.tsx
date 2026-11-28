"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type {
  CheckpointSummary,
  DependencySlice,
  ForkResult,
  Run,
  RunGraph,
  RunSummary,
  TraceEvent,
} from "@/lib/types";
import ForkPanel from "./ForkPanel";
import GraphView, { type Highlight } from "./GraphView";
import Inspector from "./Inspector";
import SlicePanel from "./SlicePanel";
import Timeline from "./Timeline";
import TopBar from "./TopBar";

interface RunData {
  runId: string;
  summary: RunSummary;
  events: TraceEvent[];
  graph: RunGraph;
  checkpoints: CheckpointSummary[];
}

function readUrl(): { run: string | null; node: string | null } {
  if (typeof window === "undefined") return { run: null, node: null };
  const p = new URLSearchParams(window.location.search);
  return { run: p.get("run"), node: p.get("node") };
}

function writeUrl(run: string | null, node: string | null) {
  const p = new URLSearchParams();
  if (run) p.set("run", run);
  if (node) p.set("node", node);
  const qs = p.toString();
  window.history.replaceState(null, "", qs ? `?${qs}` : window.location.pathname);
}

export default function Dashboard() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const [data, setData] = useState<RunData | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [slice, setSlice] = useState<DependencySlice | null>(null);
  const [preset, setPreset] = useState("default");
  const [sliceLoading, setSliceLoading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const loadSeq = useRef(0);

  const loadRuns = useCallback(async () => {
    const list = await api.runs();
    setRuns(list);
    return list;
  }, []);

  const loadRun = useCallback(async (id: string) => {
    const seq = ++loadSeq.current;
    const [summary, events, graph, checkpoints] = await Promise.all([
      api.summary(id),
      api.events(id),
      api.graph(id),
      api.checkpoints(id),
    ]);
    if (seq === loadSeq.current) {
      setData({ runId: id, summary, events, graph, checkpoints });
      setRefreshKey((k) => k + 1);
    }
  }, []);

  // Initial load: honour ?run=&node= if present, otherwise newest run.
  useEffect(() => {
    const url = readUrl();
    loadRuns()
      .then((list) => {
        const initial = url.run && list.some((r) => r.run_id === url.run) ? url.run : list.at(-1)?.run_id ?? null;
        setRunId(initial);
        if (initial === url.run) setSelected(url.node);
      })
      .catch((e: ApiError) => setError(e.message));
  }, [loadRuns]);

  useEffect(() => {
    if (!runId) return;
    loadRun(runId).catch((e: ApiError) => setError(e.message));
  }, [runId, loadRun]);

  // Live updates while a run is in progress (SSE; server polls SQLite).
  const runStatus = data?.runId === runId ? data?.summary.run.status : undefined;
  useEffect(() => {
    if (!runId || runStatus !== "running") return;
    const es = new EventSource(api.streamUrl(runId));
    es.addEventListener("update", () => loadRun(runId).catch(() => {}));
    es.addEventListener("done", () => {
      es.close();
      loadRun(runId).catch(() => {});
      loadRuns().catch(() => {});
    });
    es.onerror = () => es.close();
    return () => es.close();
  }, [runId, runStatus, loadRun, loadRuns]);

  useEffect(() => {
    writeUrl(runId, selected);
  }, [runId, selected]);

  const selectRun = useCallback((id: string) => {
    setSelected(null);
    setSlice(null);
    setRunId(id);
  }, []);

  useEffect(() => setSlice(null), [runId]);

  const traverse = useCallback(
    async (direction: "upstream" | "downstream", rootId?: string, edgePreset?: string) => {
      const root = rootId ?? selected;
      if (!root) return;
      setSliceLoading(true);
      try {
        setSlice(await api.slice(root, direction, edgePreset ?? preset));
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setSliceLoading(false);
      }
    },
    [selected, preset],
  );

  const changePreset = useCallback(
    (p: string) => {
      setPreset(p);
      if (slice) traverse(slice.direction, slice.root_id, p);
    },
    [slice, traverse],
  );

  const highlight: Highlight | null = useMemo(
    () =>
      slice
        ? {
            rootId: slice.root_id,
            direction: slice.direction,
            nodes: new Set(slice.nodes.map((n) => n.node_id)),
            edges: new Set(slice.edges.map((e) => e.edge_id)),
          }
        : null,
    [slice],
  );

  const graphNodeIds = useMemo(() => new Set(data?.graph.nodes.map((n) => n.node_id) ?? []), [data]);

  const navigate = useCallback(
    async (nodeId: string, targetRun?: string) => {
      if (!nodeId) return setSelected(null);
      if (targetRun && targetRun !== runId) {
        setRunId(targetRun);
        setSelected(nodeId);
        return;
      }
      if (graphNodeIds.has(nodeId) || targetRun === runId) return setSelected(nodeId);
      // Node from another run (e.g. a RESTORED_FROM source): find its run first.
      try {
        const owner = nodeId.startsWith("evt_")
          ? (await api.event(nodeId)).event.run_id
          : (await api.artifactPreview(nodeId)).version.run_id;
        setRunId(owner);
        setSelected(nodeId);
      } catch (e) {
        setError((e as Error).message);
      }
    },
    [runId, graphNodeIds],
  );

  const onForked = useCallback(
    async (result: ForkResult) => {
      await loadRuns();
      selectRun(result.run_id);
      setNotice(
        `Forked ${result.run_id} from ${result.checkpoint_id} — branch ${result.status}. The original run is unchanged.`,
      );
    },
    [loadRuns, selectRun],
  );

  const startDemo = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const { run_id } = await api.startDemo();
      await loadRuns();
      selectRun(run_id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }, [loadRuns, selectRun]);

  const checkpointEventIds = useMemo(
    () => new Set(data?.checkpoints.map((c) => c.boundary_event_id) ?? []),
    [data],
  );

  const current = data && data.runId === runId ? data : null;

  return (
    <div className="flex h-screen flex-col">
      <TopBar
        runs={runs}
        runId={runId}
        summary={current?.summary ?? null}
        onSelectRun={selectRun}
        onStartDemo={startDemo}
        busy={busy}
      />
      {error && (
        <div className="flex items-center justify-between border-b border-red-200 bg-red-50 px-3 py-1.5 text-red-700">
          <span>{error}</span>
          <button className="text-[11px] underline" onClick={() => setError(null)}>
            dismiss
          </button>
        </div>
      )}
      {notice && (
        <div className="flex items-center justify-between border-b border-indigo-200 bg-indigo-50 px-3 py-1.5 text-indigo-800">
          <span>{notice}</span>
          <button className="text-[11px] underline" onClick={() => setNotice(null)}>
            dismiss
          </button>
        </div>
      )}
      {!runId && !error && (
        <div className="flex flex-1 items-center justify-center text-zinc-500">
          No runs recorded yet. Click “Run demo agent” or run <code className="mx-1 font-mono">agentrace demo run</code>.
        </div>
      )}
      {runId && (
        <div className="flex min-h-0 flex-1">
          <Timeline
            events={current?.events ?? []}
            checkpointEventIds={checkpointEventIds}
            selectedId={selected}
            highlighted={highlight?.nodes ?? null}
            onSelect={setSelected}
          />
          <main className="relative min-w-0 flex-1 bg-zinc-50">
            {current && (
              <GraphView
                key={current.runId}
                graph={current.graph}
                selectedId={selected}
                highlight={highlight}
                onSelect={setSelected}
              />
            )}
          </main>
          <Inspector
            runId={runId}
            summary={current?.summary ?? null}
            nodeId={selected}
            checkpoints={current?.checkpoints ?? []}
            onNavigate={navigate}
            refreshKey={refreshKey}
            sliceControls={
              <SlicePanel
                canTraverse={!!selected}
                slice={slice}
                preset={preset}
                onPreset={changePreset}
                onTraverse={(d) => traverse(d)}
                onClear={() => setSlice(null)}
                onNavigate={navigate}
                currentRunId={runId}
                loading={sliceLoading}
              />
            }
            forkPanel={(checkpoint: CheckpointSummary) => (
              <ForkPanel key={checkpoint.checkpoint_id} checkpoint={checkpoint} onForked={onForked} />
            )}
          />
        </div>
      )}
    </div>
  );
}
