"use client";

import { memo, useEffect, useMemo, useRef, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Panel,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge as RFEdge,
  type Node as RFNode,
  type NodeChange,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { ArtifactVersion, EdgeType, RunGraph, TraceEvent } from "@/lib/types";
import { StatusDot, TypePill } from "./ui";

// --- layout constants (px) ------------------------------------------------------------------
const NODE_W = 144;
const COL = 184; // column pitch
const EVENT_H = 50;
const MODEL_PITCH = 60; // vertical distance between stacked model calls / model and its tool
const ART_OFFSET = 86; // event top -> first artifact top
const ART_PITCH = 52;
const ROW_GAP = 60;

export const EDGE_STYLE: Record<EdgeType, { color: string; dash?: string; width: number; label: string }> = {
  READ_FROM: { color: "#5b8def", width: 1.4, label: "read from" },
  WROTE: { color: "#e39b3b", width: 1.4, label: "wrote" },
  INVOKED: { color: "#a78bfa", dash: "4 3", width: 1, label: "invoked" },
  TOOL_RESULT: { color: "#c4b5fd", dash: "4 3", width: 1, label: "tool result" },
  STEERED: { color: "#6366f1", width: 1.4, label: "steered" },
  SPAWNED: { color: "#6366f1", width: 1.2, label: "spawned" },
  RETURNED: { color: "#6366f1", dash: "2 2", width: 1.2, label: "returned" },
  RESTORED_FROM: { color: "#14b8a6", width: 1.2, label: "restored from" },
  SEQUENTIAL: { color: "#e4e4e7", dash: "3 4", width: 1, label: "next" },
};

// Loop-convention edges toggled under View. STEERED (your message -> the model call it reached)
// is always shown: it was delivered explicitly.
const CONTEXT: EdgeType[] = ["INVOKED", "TOOL_RESULT", "SPAWNED", "RETURNED"];

type EventData = { event: TraceEvent; selected: boolean; dim: boolean; root: boolean; rootCause: boolean };
type ArtifactData = { artifact: ArtifactVersion; selected: boolean; dim: boolean; root: boolean };

function ringClass(selected: boolean, root: boolean) {
  if (selected) return "ring-2 ring-indigo-500/70 ring-offset-2 ring-offset-zinc-50";
  if (root) return "ring-2 ring-amber-400/80 ring-offset-2 ring-offset-zinc-50";
  return "";
}

const handle = "!h-1.5 !w-1.5 !min-h-0 !min-w-0 !border-0 !opacity-0";

const EventNode = memo(function EventNode({ data }: NodeProps<RFNode<EventData>>) {
  const e = data.event;
  const failed = e.status === "failed";
  const border = failed
    ? "border-red-300 bg-red-50/70"
    : e.event_type === "user_message"
      ? "border-indigo-200 bg-indigo-50/60"
      : e.event_type === "validation"
        ? "border-emerald-300 bg-emerald-50/60"
        : e.event_type === "agent_start" || e.event_type === "agent_end"
          ? "border-zinc-200 bg-zinc-50"
          : "border-zinc-200 bg-white";
  return (
    <div
      style={{ width: NODE_W }}
      className={`node-in relative cursor-grab rounded-lg border px-2.5 py-1.5 shadow-[0_1px_2px_rgb(0_0_0/0.04)] transition-[opacity,box-shadow] hover:shadow-[0_2px_8px_rgb(0_0_0/0.07)] active:cursor-grabbing ${border} ${ringClass(data.selected, data.root)} ${data.dim ? "opacity-20" : ""}`}
    >
      <Handle type="target" position={Position.Left} id="l" className={handle} />
      <Handle type="source" position={Position.Right} id="r" className={handle} />
      <Handle type="target" position={Position.Top} id="t" style={{ left: "35%" }} className={handle} />
      <Handle type="source" position={Position.Bottom} id="b" style={{ left: "35%" }} className={handle} />
      <Handle type="target" position={Position.Bottom} id="bt" style={{ left: "70%" }} className={handle} />
      <div className="flex items-center gap-1.5">
        <TypePill type={e.event_type} />
        <span className="font-mono text-[10px] tabular-nums text-zinc-300">#{e.sequence_number}</span>
        <span className="ml-auto">
          <StatusDot status={e.status} />
        </span>
      </div>
      <div className={`mt-0.5 truncate text-[12.5px] font-medium ${failed ? "text-red-700" : "text-zinc-800"}`}>
        {e.event_type === "user_message" ? String((e.inputs as { text?: string } | null)?.text ?? "message") : e.name}
      </div>
      {data.rootCause && (
        <span className="pointer-events-none absolute -top-2.5 right-2 rounded-full bg-red-600 px-1.5 py-px text-[9.5px] font-semibold uppercase tracking-wide text-white shadow-sm">
          Root cause
        </span>
      )}
    </div>
  );
});

const ArtifactNode = memo(function ArtifactNode({ data }: NodeProps<RFNode<ArtifactData>>) {
  const a = data.artifact;
  const parts = a.path.split("/");
  const file = parts.pop();
  const dir = parts.join("/");
  const deleted = !a.content_hash;
  return (
    <div
      style={{ width: NODE_W }}
      className={`node-in cursor-grab rounded-lg border border-amber-200/80 bg-[#fffbf3] px-2.5 py-1.5 shadow-[0_1px_2px_rgb(0_0_0/0.04)] transition-[opacity,box-shadow] hover:shadow-[0_2px_8px_rgb(0_0_0/0.07)] active:cursor-grabbing ${ringClass(data.selected, data.root)} ${data.dim ? "opacity-20" : ""}`}
    >
      <Handle type="target" position={Position.Top} id="t" style={{ left: "35%" }} className={handle} />
      <Handle type="source" position={Position.Right} id="r" className={handle} />
      <div className={`flex items-center gap-1.5 truncate font-mono text-[11.5px] font-medium text-zinc-800 ${deleted ? "line-through" : ""}`}>
        <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3 w-3 shrink-0 text-amber-500">
          <path d="M4 1.75h5.5L13 5.25v9H4z M9.5 1.75v3.5H13" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
        </svg>
        <span className="truncate">{file}</span>
      </div>
      <div className="mt-0.5 flex justify-between text-[10px] text-zinc-400">
        <span className="truncate font-mono">{dir || "./"}</span>
        <span>{a.change_type}</span>
      </div>
    </div>
  );
});

const nodeTypes = { event: EventNode, artifact: ArtifactNode };

export interface Highlight {
  rootId: string;
  direction: "upstream" | "downstream";
  nodes: Set<string>;
  edges: Set<string>;
}

interface Props {
  graph: RunGraph;
  selectedId: string | null;
  inspectorOpen?: boolean;
  aspect?: number; // width / height of the graph area with the inspector closed
  live?: boolean; // run in progress: follow the graph as it grows
  highlight: Highlight | null;
  onSelect: (id: string) => void;
  origin?: React.ReactNode; // a fork: where it came from (ForkOrigin), pinned top left
  onPaneClick?: () => void; // a click on empty canvas: clear the selection and any highlighted slice
  toolbar?: React.ReactNode; // actions beside "View" (the Debug button)
  rootCauseId?: string | null; // the diagnosed root-cause step, tagged on the graph
}

// --- layout ---------------------------------------------------------------------------------
//
// The run is cut into "steps": each non-model event (tool call, validation, agent start/end) with
// the model call(s) that led to it stacked above and the file versions it wrote stacked below.
// Steps flow left to right and wrap into rows like text; the number of steps per row is chosen so
// the whole run's bounding box matches the screen's aspect ratio.

interface Step {
  models: TraceEvent[];
  anchor: TraceEvent | null;
  artifacts: ArtifactVersion[];
}

function buildSteps(graph: RunGraph, showModel: boolean): Step[] {
  const events = graph.nodes
    .filter((n) => n.node_type === "event" && n.event)
    .map((n) => n.event!)
    .sort((a, b) => a.sequence_number - b.sequence_number);
  const steps: Step[] = [];
  const stepOf = new Map<string, Step>();
  let pending: TraceEvent[] = [];
  for (const e of events) {
    if (e.event_type === "model_call" || e.event_type === "user_message") {
      pending.push(e);
      continue;
    }
    const step: Step = { models: showModel ? pending : [], anchor: e, artifacts: [] };
    pending.forEach((m) => stepOf.set(m.event_id, step));
    stepOf.set(e.event_id, step);
    steps.push(step);
    pending = [];
  }
  if (pending.length && showModel) {
    const step: Step = { models: pending, anchor: null, artifacts: [] };
    pending.forEach((m) => stepOf.set(m.event_id, step));
    steps.push(step);
  }

  const artifacts = graph.nodes
    .filter((n) => n.node_type === "artifact" && n.artifact)
    .map((n) => n.artifact!);
  for (const a of artifacts) {
    let step = a.produced_by_event_id ? stepOf.get(a.produced_by_event_id) : undefined;
    if (!step) {
      // baseline/restored files sit under the run's start; unattributed changes under the first
      // step that began after they were observed
      const preexisting = a.change_type === "baseline" || a.change_type === "restored";
      step = preexisting
        ? steps[0]
        : steps.find((s) => s.anchor && s.anchor.started_at >= a.created_at) ?? steps.at(-1);
    }
    step?.artifacts.push(a);
  }
  return steps;
}

function rowHeight(row: Step[]): { modelBlock: number; height: number } {
  const maxModels = Math.max(0, ...row.map((s) => s.models.length));
  const maxArts = Math.max(0, ...row.map((s) => s.artifacts.length));
  const modelBlock = maxModels * MODEL_PITCH;
  const artBlock = maxArts ? ART_OFFSET - EVENT_H + maxArts * ART_PITCH : 0;
  return { modelBlock, height: modelBlock + EVENT_H + artBlock + ROW_GAP };
}

function chooseColumns(steps: Step[], targetAspect: number): number {
  const n = steps.length;
  if (n <= 3) return Math.max(n, 1);
  let best = n;
  let bestScore = Infinity;
  for (let k = 3; k <= n; k++) {
    let height = 0;
    for (let i = 0; i < n; i += k) height += rowHeight(steps.slice(i, i + k)).height;
    const width = Math.min(k, n) * COL;
    const score = Math.abs(Math.log(width / height / targetAspect));
    if (score < bestScore - 1e-6) {
      best = k;
      bestScore = score;
    }
  }
  return best;
}

function layout(graph: RunGraph, showModel: boolean, targetAspect: number) {
  const steps = buildSteps(graph, showModel);
  const columns = chooseColumns(steps, targetAspect);
  const pos = new Map<string, { x: number; y: number }>();
  let top = 0;
  for (let i = 0; i < steps.length; i += columns) {
    const row = steps.slice(i, i + columns);
    const { modelBlock, height } = rowHeight(row);
    const eventY = top + modelBlock;
    row.forEach((step, c) => {
      const x = c * COL;
      step.models.forEach((m, j) => pos.set(m.event_id, { x, y: eventY - (step.models.length - j) * MODEL_PITCH }));
      if (step.anchor) pos.set(step.anchor.event_id, { x, y: eventY });
      step.artifacts.forEach((a, j) =>
        pos.set(a.artifact_version_id, { x, y: eventY + ART_OFFSET + j * ART_PITCH }),
      );
    });
    top += height;
  }
  return { pos, columns };
}

// --- user-moved nodes, remembered per run --------------------------------------------------------
// Stored as offsets from each node's automatic position, so nudges survive the layout re-flowing
// (panel resized, live run grew) instead of leaving nodes stranded on top of others.

type Positions = Record<string, { x: number; y: number }>;
const positionsKey = (runId: string) => `agentrace.offsets.${runId}`;

function loadPositions(runId: string): Positions {
  try {
    return JSON.parse(window.localStorage.getItem(positionsKey(runId)) ?? "{}") ?? {};
  } catch {
    return {};
  }
}

function savePositions(runId: string, positions: Positions) {
  try {
    if (Object.keys(positions).length) window.localStorage.setItem(positionsKey(runId), JSON.stringify(positions));
    else window.localStorage.removeItem(positionsKey(runId));
  } catch {
    /* ignore */
  }
}

function Popover({
  label,
  children,
  position,
  before,
}: {
  label: string;
  children: React.ReactNode;
  position: "top-right" | "bottom-right";
  before?: React.ReactNode; // shown to the left of the toggle (e.g. the Debug button)
}) {
  const [open, setOpen] = useState(false);
  return (
    <Panel position={position} className="flex flex-col items-end gap-1">
      {position === "bottom-right" && open && (
        <div className="rounded-lg border border-zinc-200 bg-white px-3 py-2.5 text-[12px] text-zinc-700 shadow-[0_4px_16px_rgb(0_0_0/0.06)]">{children}</div>
      )}
      <div className="flex items-center gap-2">
      {before}
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className={`h-7 rounded-md border px-2.5 text-[12px] font-medium shadow-[0_1px_1px_rgb(0_0_0/0.03)] ${open ? "border-zinc-300 bg-zinc-100 text-zinc-900" : "border-zinc-200 bg-white text-zinc-600 hover:text-zinc-900"}`}
      >
        {label}
      </button>
      </div>
      {position === "top-right" && open && (
        <div className="rounded-lg border border-zinc-200 bg-white px-3 py-2.5 text-[12px] text-zinc-700 shadow-[0_4px_16px_rgb(0_0_0/0.06)]">{children}</div>
      )}
    </Panel>
  );
}

function GraphInner({ graph, selectedId, inspectorOpen = false, aspect = 1.6, live = false, highlight, onSelect, origin, onPaneClick, toolbar, rootCauseId = null }: Props) {
  const [showModel, setShowModel] = useState(true);
  // Loop-convention edges (model -> tool -> next model) are inferred, not observed, and wrap
  // across rows; the stacking already shows which model call led to which tool, so they are opt-in.
  const [showContext, setShowContext] = useState(false);
  const [showSequential, setShowSequential] = useState(false);
  const { setCenter, getViewport, fitView } = useReactFlow();
  const containerRef = useRef<HTMLDivElement | null>(null);
  // Live runs: re-fit as nodes arrive, until the user pans/zooms (then "Follow live" resumes).
  const [following, setFollowing] = useState(true);

  const { pos: auto, columns } = useMemo(() => layout(graph, showModel, aspect), [graph, showModel, aspect]);

  // Dragged nodes keep their offset from the automatic layout; the rest follow it exactly.
  const [moved, setMoved] = useState<Positions>(() => (typeof window === "undefined" ? {} : loadPositions(graph.run_id)));
  useEffect(() => {
    const t = window.setTimeout(() => savePositions(graph.run_id, moved), 300);
    return () => window.clearTimeout(t);
  }, [graph.run_id, moved]);
  const positions = useMemo(() => {
    const m = new Map(auto);
    for (const [id, d] of Object.entries(moved)) {
      const base = m.get(id);
      if (base) m.set(id, { x: base.x + d.x, y: base.y + d.y });
    }
    return m;
  }, [auto, moved]);
  // React Flow measures each node once. Our node objects are rebuilt on every update (drag frame,
  // selection, live refresh), so pass the measured size back in: a node object without it is
  // treated as new, hidden until re-measured, and its edges are torn down and redrawn, which made
  // the whole graph flash on every drag frame.
  const measured = useRef<Record<string, { width: number; height: number }>>({});
  const onNodesChange = (changes: NodeChange[]) => {
    const updates: Positions = {};
    for (const c of changes) {
      if (c.type === "dimensions" && c.dimensions) measured.current[c.id] = c.dimensions;
      const base = c.type === "position" && c.position ? auto.get(c.id) : undefined;
      if (base && c.type === "position" && c.position) updates[c.id] = { x: c.position.x - base.x, y: c.position.y - base.y };
    }
    if (Object.keys(updates).length) setMoved((m) => ({ ...m, ...updates }));
  };

  const nodes: RFNode[] = useMemo(() => {
    return graph.nodes
      .filter((n) => positions.has(n.node_id))
      .map((n) => {
        const dim = highlight !== null && !highlight.nodes.has(n.node_id);
        const root = highlight?.rootId === n.node_id;
        const selected = n.node_id === selectedId;
        const base = { id: n.node_id, position: positions.get(n.node_id)!, measured: measured.current[n.node_id] };
        return n.node_type === "event"
          ? { ...base, type: "event", data: { event: n.event!, selected, dim, root, rootCause: n.node_id === rootCauseId } }
          : { ...base, type: "artifact", data: { artifact: n.artifact!, selected, dim, root } };
      });
  }, [graph, positions, highlight, selectedId, rootCauseId]);

  const edges: RFEdge[] = useMemo(() => {
    return graph.edges
      .filter((e) => positions.has(e.source_node_id) && positions.has(e.target_node_id))
      .filter((e) => (e.edge_type === "SEQUENTIAL" ? showSequential : true))
      .filter((e) => (CONTEXT.includes(e.edge_type) ? showContext : true))
      .map((e) => {
        const style = EDGE_STYLE[e.edge_type];
        const inSlice = highlight?.edges.has(e.edge_id) ?? false;
        const dim = highlight !== null && !inSlice;
        const src = positions.get(e.source_node_id)!;
        const dst = positions.get(e.target_node_id)!;
        const stacked = Math.abs(src.x - dst.x) < 1 && src.y < dst.y;
        const handles =
          e.edge_type === "WROTE"
            ? { sourceHandle: "b", targetHandle: "t" }
            : e.edge_type === "READ_FROM"
              ? { sourceHandle: "r", targetHandle: src.y < dst.y - 20 ? "t" : "bt" }
              : (e.edge_type === "INVOKED" || e.edge_type === "STEERED") && stacked
                ? { sourceHandle: "b", targetHandle: "t" }
                : { sourceHandle: "r", targetHandle: "l" };
        return {
          id: e.edge_id,
          source: e.source_node_id,
          target: e.target_node_id,
          ...handles,
          animated: inSlice,
          label: inSlice ? style.label : undefined,
          labelStyle: { fontSize: 10.5, fontWeight: 500, fill: style.color },
          labelBgStyle: { fill: "#fafafa" },
          labelBgPadding: [4, 2],
          markerEnd: { type: MarkerType.ArrowClosed, color: style.color, width: 11, height: 11 },
          style: {
            stroke: style.color,
            strokeWidth: inSlice ? style.width + 1.2 : style.width,
            strokeDasharray: style.dash,
            // reads are many and long, so they stay quiet; writes (what changed a file) stay clear
            opacity: dim ? 0.08 : inSlice ? 1 : e.edge_type === "READ_FROM" ? 0.55 : 0.95,
          },
        } satisfies RFEdge;
      });
  }, [graph, positions, highlight, showContext, showSequential]);

  const nodeCount = nodes.length;
  const wasLive = useRef(live);
  useEffect(() => {
    const justFinished = wasLive.current && !live;
    wasLive.current = live;
    if (!following || !(live || justFinished)) return;
    const t = window.setTimeout(() => fitView({ padding: 0.08, duration: 350, maxZoom: 1 }), 80);
    return () => window.clearTimeout(t);
  }, [live, following, nodeCount, fitView]);

  // When the inspector closes, zoom back out to the whole run (after the canvas has resized).
  const wasOpen = useRef(inspectorOpen);
  useEffect(() => {
    if (wasOpen.current && !inspectorOpen) {
      const t = window.setTimeout(() => fitView({ padding: 0.06, duration: 300, maxZoom: 1 }), 60);
      wasOpen.current = inspectorOpen;
      return () => window.clearTimeout(t);
    }
    wasOpen.current = inspectorOpen;
  }, [inspectorOpen, fitView]);

  // Bring the selected node into view (keeping the zoom) only if it is off-screen. Runs when the
  // selection changes, not when nodes move (dragging must never pan the canvas).
  const positionsRef = useRef(positions);
  positionsRef.current = positions;
  useEffect(() => {
    if (!selectedId) return;
    const p = positionsRef.current.get(selectedId);
    const box = containerRef.current?.getBoundingClientRect();
    if (!p || !box) return;
    const { x, y, zoom } = getViewport();
    const sx = p.x * zoom + x;
    const sy = p.y * zoom + y;
    const margin = 40;
    const visible = sx > margin && sy > margin && sx + NODE_W * zoom < box.width - margin && sy + EVENT_H * zoom < box.height - margin;
    if (!visible) setCenter(p.x + NODE_W / 2, p.y + EVENT_H / 2, { zoom, duration: 250 });
  }, [selectedId, setCenter, getViewport]);

  return (
    <div ref={containerRef} className="h-full w-full">
      <ReactFlow
        key={`${columns}-${showModel}`}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodeClick={(_, n) => onSelect(n.id)}
        onPaneClick={onPaneClick}
        onNodesChange={onNodesChange}
        onMoveStart={(event) => {
          if (event && live) setFollowing(false); // a user gesture, not a programmatic fit
        }}
        nodesDraggable
        nodeDragThreshold={4}
        nodesConnectable={false}
        fitView
        fitViewOptions={{ padding: 0.06, maxZoom: 1 }}
        minZoom={0.15}
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={20} size={1} color="#e7e7ea" />
        <Controls showInteractive={false} position="bottom-left" />
        {(origin || (live && !following)) && (
          <Panel position="top-left" className="flex flex-col items-start gap-1.5">
            {origin}
            {live && !following && (
              <button
                type="button"
                onClick={() => setFollowing(true)}
                className="rounded-md border border-amber-300 bg-white/95 px-2 py-1 text-[11.5px] text-amber-700 shadow-sm hover:bg-amber-50"
              >
                ⤢ Follow live
              </button>
            )}
          </Panel>
        )}
        <Popover label="View" position="top-right" before={toolbar}>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={showModel} onChange={(e) => setShowModel(e.target.checked)} /> model calls
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={showContext} onChange={(e) => setShowContext(e.target.checked)} /> context
            edges
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={showSequential} onChange={(e) => setShowSequential(e.target.checked)} />{" "}
            sequential edges
          </label>
          <button
            type="button"
            disabled={Object.keys(moved).length === 0}
            onClick={() => setMoved({})}
            className="mt-1.5 w-full rounded border border-zinc-300 px-2 py-0.5 text-left text-[11.5px] hover:bg-zinc-50 disabled:opacity-40"
            title="Put dragged nodes back in the automatic layout"
          >
            Reset layout{Object.keys(moved).length ? ` (${Object.keys(moved).length} moved)` : ""}
          </button>
        </Popover>
        <Popover label="Legend" position="bottom-right">
          <div className="mb-1.5 space-y-0.5">
            <div className="flex items-center gap-1.5">
              <span className="h-2.5 w-4 rounded-sm border border-violet-300 bg-white" /> model call
            </div>
            <div className="flex items-center gap-1.5">
              <span className="h-2.5 w-4 rounded-sm border border-sky-300 bg-white" /> tool call
            </div>
            <div className="flex items-center gap-1.5">
              <span className="h-2.5 w-4 rounded-sm border border-emerald-400 bg-emerald-50" /> validation
            </div>
            <div className="flex items-center gap-1.5">
              <span className="h-2.5 w-4 rounded-sm border border-amber-300 bg-amber-50" /> file version
            </div>
            <div className="flex items-center gap-1.5">
              <span className="h-2.5 w-4 rounded-sm border border-indigo-300 bg-indigo-50" /> your message
            </div>
          </div>
          {(["READ_FROM", "WROTE", "STEERED", "INVOKED", "TOOL_RESULT", "SEQUENTIAL"] as EdgeType[]).map((t) => (
            <div key={t} className="flex items-center gap-1.5">
              <svg width="22" height="6">
                <line x1="0" y1="3" x2="22" y2="3" stroke={EDGE_STYLE[t].color} strokeWidth={2} strokeDasharray={EDGE_STYLE[t].dash} />
              </svg>
              <span>{EDGE_STYLE[t].label}</span>
            </div>
          ))}
        </Popover>
      </ReactFlow>
    </div>
  );
}

export default function GraphView(props: Props) {
  return (
    <ReactFlowProvider>
      <GraphInner {...props} />
    </ReactFlowProvider>
  );
}
