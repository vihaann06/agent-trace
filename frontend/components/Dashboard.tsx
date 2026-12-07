"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type {
  CheckpointSummary,
  DependencySlice,
  ForkResult,
  LauncherInfo,
  RunControl,
  RunGraph,
  RunListItem,
  RunSummary,
  TraceEvent,
} from "@/lib/types";
import DebugButton, { useRunDiagnosis } from "./DebugButton";
import ForkOrigin from "./ForkOrigin";
import ForkPanel from "./ForkPanel";
import GraphView, { type Highlight } from "./GraphView";
import Inspector from "./Inspector";
import LiveBar from "./LiveBar";
import ResizeHandle, { usePanelWidth } from "./ResizeHandle";
import RunsPanel from "./RunsPanel";
import SlicePanel from "./SlicePanel";
import Timeline from "./Timeline";
import type { Crumb } from "./shell";
import TopBar from "./TopBar";

const RUNS_POLL_MS = 2000; // the runs panel picks up runs started anywhere (SDK in another process)
const RUNS_PANEL_COLLAPSED_W = 40;
const TOPBAR_H = 44;

interface RunData {
  runId: string;
  summary: RunSummary;
  events: TraceEvent[];
  graph: RunGraph;
  checkpoints: CheckpointSummary[];
  controls: RunControl[];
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

/**
 * Width/height of the graph area next to the timeline (stable while the inspector opens and
 * closes). Recomputed when a panel resize ends, not on every pixel, so the layout doesn't jump.
 */
function useGraphAspect(leftWidth: number, rightWidth: number): number {
  const [aspect, setAspect] = useState(1.6);
  useEffect(() => {
    const update = () =>
      setAspect(Math.max(0.6, (window.innerWidth - leftWidth - rightWidth) / Math.max(300, window.innerHeight - TOPBAR_H)));
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [leftWidth, rightWidth]);
  return aspect;
}

/** A small floating hint on the graph: where to start, or which slice is highlighted. */
function GraphHint({
  data,
  selected,
  overviewOpen,
  slice,
  onOpen,
  onClearSlice,
}: {
  data: RunData;
  selected: string | null;
  overviewOpen: boolean;
  slice: DependencySlice | null;
  onOpen: (id: string) => void;
  onClearSlice: () => void;
}) {
  const pill =
    "pointer-events-auto flex items-center gap-2 whitespace-nowrap rounded-full border bg-white px-3.5 py-1.5 text-[12px] shadow-[0_2px_10px_rgb(0_0_0/0.06)]";
  if (slice) {
    const root = slice.nodes.find((n) => n.node_id === slice.root_id);
    return (
      <div className={`${pill} border-amber-200`}>
        <span className="text-amber-600">{slice.direction === "upstream" ? "↑" : "↓"}</span>
        <span>
          {slice.direction === "upstream" ? "What led to" : "What was affected by"} <b>{root?.label}</b> ·{" "}
          {slice.nodes.length - 1} node{slice.nodes.length === 2 ? "" : "s"}
        </span>
        <button className="text-zinc-400 hover:text-zinc-900" onClick={onClearSlice}>
          Clear
        </button>
      </div>
    );
  }
  if (selected || overviewOpen) return null;
  const failed = data.summary.validations.find((v) => v.status === "failed");
  return (
    <div className={`${pill} border-zinc-200 text-zinc-500`}>
      <span>Click any step or file to inspect it.</span>
      {failed && (
        <button className="font-medium text-red-700 hover:underline" onClick={() => onOpen(failed.event_id)}>
          Start with the failed check: {failed.name} →
        </button>
      )}
    </div>
  );
}

export default function Dashboard({
  projectId,
  crumbs,
  actions,
  canLaunch = true,
  markRemote = true,
  emptyState,
}: {
  /** only this project's runs (an agent's workspace, or one local project) */
  projectId?: string;
  crumbs?: Crumb[];
  actions?: React.ReactNode;
  /** show "+ New run" (agents started from the dashboard); off in a remote agent's workspace */
  canLaunch?: boolean;
  /** badge remote runs (off in an agent's workspace, where every run is remote) */
  markRemote?: boolean;
  emptyState?: React.ReactNode;
} = {}) {
  const [items, setItems] = useState<RunListItem[]>([]);
  const [itemsLoaded, setItemsLoaded] = useState(false);
  const [launchers, setLaunchers] = useState<LauncherInfo[]>([]);
  const [launching, setLaunching] = useState(false);
  const [runsCollapsed, setRunsCollapsed] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [data, setData] = useState<RunData | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [slice, setSlice] = useState<DependencySlice | null>(null);
  const [preset, setPreset] = useState("default");
  const [sliceLoading, setSliceLoading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [overviewOpen, setOverviewOpen] = useState(false);
  // a diagnosis's recovery suggestion: the fork form at that checkpoint opens with this instruction
  const [forkSuggestion, setForkSuggestion] = useState<{ checkpointId: string; instruction: string } | null>(null);
  const loadSeq = useRef(0);
  // the ?run=&node= this page was opened with, read once: the URL is rewritten as you navigate, and
  // React's development mode mounts twice, so reading it again later would find it already replaced
  const openedWith = useRef(readUrl());
  const runsPanel = usePanelWidth("agentrace.width.runs", 240, 180, 480);
  const timelinePanel = usePanelWidth("agentrace.width.timeline", 260, 200, 560);
  const inspectorPanel = usePanelWidth("agentrace.width.inspector", 400, 320, 760);
  // widths the graph layout is fitted to (updated when a drag ends)
  const [layoutWidths, setLayoutWidths] = useState<{ runs: number; timeline: number } | null>(null);
  const leftWidth = runsCollapsed ? RUNS_PANEL_COLLAPSED_W : (layoutWidths?.runs ?? runsPanel.width);
  const aspect = useGraphAspect(leftWidth, layoutWidths?.timeline ?? timelinePanel.width);

  const loadItems = useCallback(async () => {
    const list = await api.runsOverview(projectId);
    setItems(list);
    setItemsLoaded(true);
    return list;
  }, [projectId]);

  const loadRun = useCallback(async (id: string) => {
    const seq = ++loadSeq.current;
    const [summary, events, graph, checkpoints, controls] = await Promise.all([
      api.summary(id),
      api.events(id),
      api.graph(id),
      api.checkpoints(id),
      api.controls(id),
    ]);
    if (seq === loadSeq.current) {
      setData({ runId: id, summary, events, graph, checkpoints, controls });
      setRefreshKey((k) => k + 1);
    }
  }, []);

  // Initial load: ?run=&node= if present, else a live run, else the newest run.
  useEffect(() => {
    const url = openedWith.current;
    if (canLaunch) api.launchers().then(setLaunchers).catch(() => {});
    loadItems()
      .then((list) => {
        const byNewest = [...list].sort((a, b) => b.run.started_at.localeCompare(a.run.started_at));
        const initial =
          url.run && list.some((i) => i.run.run_id === url.run)
            ? url.run
            : (byNewest.find((i) => i.run.status === "running") ?? byNewest[0])?.run.run_id ?? null;
        setRunId(initial);
        if (initial === url.run) setSelected(url.node);
      })
      .catch((e: ApiError) => setError(e.message));
  }, [loadItems]);

  // The runs panel polls so runs started anywhere show up (and live ones update their counts).
  useEffect(() => {
    const t = window.setInterval(() => loadItems().catch(() => {}), RUNS_POLL_MS);
    return () => window.clearInterval(t);
  }, [loadItems]);

  useEffect(() => {
    if (!runId) return;
    loadRun(runId).catch((e: ApiError) => setError(e.message));
  }, [runId, loadRun]);

  // Live updates for the open run while it is in progress (SSE; the server polls SQLite).
  const current = data && data.runId === runId ? data : null;
  const live = current?.summary.run.status === "running";
  useEffect(() => {
    if (!runId || !live) return;
    const es = new EventSource(api.streamUrl(runId));
    es.addEventListener("update", () => loadRun(runId).catch(() => {}));
    es.addEventListener("done", () => {
      es.close();
      loadRun(runId).catch(() => {});
      loadItems().catch(() => {});
    });
    es.onerror = () => es.close();
    return () => es.close();
  }, [runId, live, loadRun, loadItems]);

  useEffect(() => {
    writeUrl(runId, selected);
  }, [runId, selected]);

  const selectRun = useCallback((id: string) => {
    setSelected(null);
    setSlice(null);
    setOverviewOpen(false);
    setRunId(id);
  }, []);

  // The right panel shows the timeline; selecting a node (or Run info) swaps in the inspector.
  const backToTimeline = useCallback(() => {
    setSelected(null);
    setOverviewOpen(false);
    setSlice(null);
  }, []);
  const inspectorOpen = !!selected || overviewOpen;

  const showOverview = useCallback(() => {
    setSelected(null);
    setOverviewOpen(true);
  }, []);

  // "Debug" on the graph: the debugger agent's root-cause analysis for this run
  const diagnosis = useRunDiagnosis(runId);
  const runFailed =
    !!current && (current.summary.run.status === "failed" || current.summary.validations.some((v) => v.status === "failed"));
  const debug = useCallback(async () => {
    const job = diagnosis.job;
    if (!job || job.status === "failed") await diagnosis.start();
    showOverview();
    window.setTimeout(() => document.getElementById("diagnosis")?.scrollIntoView({ behavior: "smooth", block: "start" }), 250);
  }, [diagnosis, showOverview]);

  const toggleRunInfo = useCallback(() => {
    if (overviewOpen && !selected) backToTimeline();
    else showOverview();
  }, [overviewOpen, selected, backToTimeline, showOverview]);

  // Esc steps back: closes the inspector (and its highlighted slice), or clears a slice left on its own.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (e.key !== "Escape" || (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))) return;
      if (inspectorOpen) backToTimeline();
      else setSlice(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [inspectorOpen, backToTimeline]);

  // Freeze the widths the graph is fitted to while a panel is being dragged.
  const freezeLayout = useCallback(
    () => setLayoutWidths((l) => l ?? { runs: runsPanel.width, timeline: timelinePanel.width }),
    [runsPanel.width, timelinePanel.width],
  );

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

  const graphNodeIds = useMemo(() => new Set(current?.graph.nodes.map((n) => n.node_id) ?? []), [current]);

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
      await loadItems();
      selectRun(result.run_id);
      setNotice(
        result.mode === "worker"
          ? `Forked from ${result.checkpoint_id} on your agent's machine: the new branch is running live. The original run is unchanged.`
          : result.status === "running"
            ? `Forked from ${result.checkpoint_id}: the new branch is running live. The original run is unchanged.`
            : `Forked from ${result.checkpoint_id}: branch ${result.status}. The original run is unchanged.`,
      );
    },
    [loadItems, selectRun],
  );

  const launch = useCallback(
    async (name: string) => {
      setLaunching(true);
      setError(null);
      try {
        const { run_id } = await api.launch(name);
        await loadItems();
        selectRun(run_id);
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setLaunching(false);
      }
    },
    [loadItems, selectRun],
  );

  const sendMessage = useCallback(
    async (text: string) => {
      if (!runId) return;
      await api.sendMessage(runId, text);
      await loadRun(runId);
    },
    [runId, loadRun],
  );

  const stopRun = useCallback(async () => {
    if (!runId) return;
    await api.stopRun(runId);
    await loadRun(runId);
  }, [runId, loadRun]);

  const checkpointEventIds = useMemo(
    () => new Set(current?.checkpoints.map((c) => c.boundary_event_id) ?? []),
    [current],
  );

  return (
    <div className="flex h-full flex-col">
      <TopBar
        summary={current?.summary ?? null}
        crumbs={crumbs}
        actions={actions}
        markRemote={markRemote}
        onSelectRun={selectRun}
        onShowRunInfo={toggleRunInfo}
        onOpenNode={setSelected}
        runInfoOpen={overviewOpen && !selected}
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
      <div className="flex min-h-0 flex-1">
        <aside
          style={{ width: runsCollapsed ? RUNS_PANEL_COLLAPSED_W : runsPanel.width }}
          className="relative shrink-0 border-r border-zinc-200 bg-white"
        >
          <RunsPanel
            items={items}
            selectedRunId={runId}
            launchers={launchers}
            canLaunch={canLaunch}
            markRemote={markRemote}
            launching={launching}
            collapsed={runsCollapsed}
            onSelect={selectRun}
            onLaunch={launch}
            onToggle={() => setRunsCollapsed((c) => !c)}
          />
          {!runsCollapsed && (
            <ResizeHandle edge="right" panel={runsPanel} onDragStart={freezeLayout} onDragEnd={(w) => setLayoutWidths((l) => ({ runs: w, timeline: l?.timeline ?? timelinePanel.width }))} />
          )}
        </aside>
        <main className="relative min-w-0 flex-1 bg-zinc-50">
          {current && (
            <GraphView
              key={current.runId}
              graph={current.graph}
              selectedId={selected}
              inspectorOpen={inspectorOpen}
              aspect={aspect}
              live={live}
              highlight={highlight}
              onSelect={setSelected}
              onPaneClick={backToTimeline}
              toolbar={
                current.summary.run.status !== "running" ? (
                  <DebugButton job={diagnosis.job} failed={runFailed} onDebug={debug} />
                ) : undefined
              }
              rootCauseId={diagnosis.job?.status === "done" ? diagnosis.job.root_cause_event_id : null}
              origin={
                current.summary.run.parent_run_id ? (
                  <ForkOrigin run={current.summary.run} onNavigate={navigate} onOpenRun={selectRun} />
                ) : undefined
              }
            />
          )}
          {!runId && itemsLoaded && !error && (
            <div className="flex h-full items-center justify-center px-6 text-center text-zinc-500">
              {emptyState ?? (
                <>
                  No runs recorded yet. Start one with <b className="mx-1">+ New run</b> on the left, or run an agent
                  instrumented with the SDK.
                </>
              )}
            </div>
          )}
          {current && (
            <div className="pointer-events-none absolute bottom-4 left-1/2 z-10 flex w-full -translate-x-1/2 justify-center">
              {live ? (
                <LiveBar events={current.events} controls={current.controls} onSend={sendMessage} onStop={stopRun} />
              ) : (
                <GraphHint
                  data={current}
                  selected={selected}
                  overviewOpen={overviewOpen}
                  slice={slice}
                  onOpen={setSelected}
                  onClearSlice={() => setSlice(null)}
                />
              )}
            </div>
          )}
        </main>
        {runId && (
          <aside
            style={{ width: inspectorOpen ? inspectorPanel.width : timelinePanel.width }}
            className="relative shrink-0 border-l border-zinc-200 bg-white"
          >
            <ResizeHandle
              edge="left"
              panel={inspectorOpen ? inspectorPanel : timelinePanel}
              onDragStart={freezeLayout}
              onDragEnd={(w) => {
                if (!inspectorOpen) setLayoutWidths((l) => ({ runs: l?.runs ?? runsPanel.width, timeline: w }));
              }}
            />
            {/* the timeline stays mounted (scroll position kept) while the inspector covers it */}
            <div className={inspectorOpen ? "hidden" : "h-full"}>
              <Timeline
                events={current?.events ?? []}
                checkpointEventIds={checkpointEventIds}
                selectedId={selected}
                highlighted={highlight?.nodes ?? null}
                follow={live && !inspectorOpen}
                onSelect={setSelected}
              />
            </div>
            {inspectorOpen && (
              <Inspector
                runId={runId}
                summary={current?.summary ?? null}
                nodeId={selected}
                checkpoints={current?.checkpoints ?? []}
                events={current?.events ?? []}
                onNavigate={navigate}
                onBack={backToTimeline}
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
                forkPanel={(checkpoint: CheckpointSummary) => {
                  const suggested =
                    forkSuggestion?.checkpointId === checkpoint.checkpoint_id ? forkSuggestion.instruction : undefined;
                  return (
                    <ForkPanel
                      key={`${checkpoint.checkpoint_id}:${suggested ? "suggested" : ""}`}
                      checkpoint={checkpoint}
                      onForked={(r) => {
                        setForkSuggestion(null);
                        onForked(r);
                      }}
                      suggestedInstruction={suggested}
                    />
                  );
                }}
                onRunDeleted={() => {
                  setSelected(null);
                  setOverviewOpen(false);
                  setRunId(null);
                  setData(null);
                  loadItems();
                }}
                onDiagnosis={diagnosis.setJob}
                onSuggestFork={(checkpoint, instruction) => {
                  setForkSuggestion({ checkpointId: checkpoint.checkpoint_id, instruction });
                  setSelected(checkpoint.boundary_event_id);
                }}
              />
            )}
          </aside>
        )}
      </div>
    </div>
  );
}
