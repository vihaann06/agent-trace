"use client";

import { memo, useEffect, useMemo, useState } from "react";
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
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { ArtifactVersion, EdgeType, RunGraph, TraceEvent } from "@/lib/types";
import { StatusDot, TypePill } from "./ui";

const COL = 210;
const NODE_W = 150;
const ART_ROW_Y = 150;
const ART_ROW_GAP = 62;
const MODEL_ROW_Y = -105;

export const EDGE_STYLE: Record<EdgeType, { color: string; dash?: string; width: number; label: string }> = {
  READ_FROM: { color: "#0284c7", width: 1.6, label: "read from" },
  WROTE: { color: "#d97706", width: 1.6, label: "wrote" },
  INVOKED: { color: "#8b5cf6", dash: "4 3", width: 1.1, label: "invoked" },
  TOOL_RESULT: { color: "#a78bfa", dash: "4 3", width: 1.1, label: "tool result" },
  SPAWNED: { color: "#4f46e5", width: 1.3, label: "spawned" },
  RETURNED: { color: "#4f46e5", dash: "2 2", width: 1.3, label: "returned" },
  RESTORED_FROM: { color: "#0d9488", width: 1.3, label: "restored from" },
  SEQUENTIAL: { color: "#d4d4d8", dash: "3 4", width: 1, label: "next" },
};

const CONTEXT: EdgeType[] = ["INVOKED", "TOOL_RESULT", "SPAWNED", "RETURNED"];

type EventData = { event: TraceEvent; selected: boolean; dim: boolean; root: boolean };
type ArtifactData = { artifact: ArtifactVersion; selected: boolean; dim: boolean; root: boolean };

function ringClass(selected: boolean, root: boolean) {
  if (selected) return "ring-2 ring-zinc-900 ring-offset-1";
  if (root) return "ring-2 ring-amber-400 ring-offset-1";
  return "";
}

const EventNode = memo(function EventNode({ data }: NodeProps<RFNode<EventData>>) {
  const e = data.event;
  const failed = e.status === "failed";
  const border =
    failed
      ? "border-red-400 bg-red-50"
      : e.event_type === "model_call"
        ? "border-violet-300 bg-white"
        : e.event_type === "validation"
          ? "border-emerald-400 bg-emerald-50"
          : e.event_type === "tool_call"
            ? "border-sky-300 bg-white"
            : "border-zinc-300 bg-zinc-50";
  return (
    <div
      style={{ width: NODE_W }}
      className={`rounded-md border px-2 py-1.5 shadow-sm transition-opacity ${border} ${ringClass(data.selected, data.root)} ${data.dim ? "opacity-25" : ""}`}
    >
      <Handle type="target" position={Position.Left} id="l" className="!h-1.5 !w-1.5 !bg-zinc-400" />
      <Handle type="source" position={Position.Right} id="r" className="!h-1.5 !w-1.5 !bg-zinc-400" />
      <Handle type="source" position={Position.Bottom} id="b" style={{ left: "35%" }} className="!h-1.5 !w-1.5 !bg-amber-500" />
      <Handle type="target" position={Position.Bottom} id="bt" style={{ left: "70%" }} className="!h-1.5 !w-1.5 !bg-sky-500" />
      <div className="flex items-center gap-1.5">
        <TypePill type={e.event_type} />
        <span className="font-mono text-[10px] text-zinc-400">#{e.sequence_number}</span>
        <span className="ml-auto">
          <StatusDot status={e.status} />
        </span>
      </div>
      <div className={`mt-0.5 truncate text-[12px] font-medium ${failed ? "text-red-700" : "text-zinc-800"}`}>{e.name}</div>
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
      className={`rounded-md border border-amber-300 bg-amber-50/70 px-2 py-1 shadow-sm transition-opacity ${ringClass(data.selected, data.root)} ${data.dim ? "opacity-25" : ""}`}
    >
      <Handle type="target" position={Position.Top} id="t" className="!h-1.5 !w-1.5 !bg-amber-500" />
      <Handle type="source" position={Position.Right} id="r" className="!h-1.5 !w-1.5 !bg-sky-500" />
      <div className={`truncate font-mono text-[11.5px] font-semibold text-zinc-800 ${deleted ? "line-through" : ""}`}>
        ▤ {file}
      </div>
      <div className="flex justify-between font-mono text-[9.5px] text-zinc-500">
        <span className="truncate">{dir || "./"}</span>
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
  highlight: Highlight | null;
  onSelect: (id: string) => void;
}

function layout(graph: RunGraph, showModel: boolean) {
  const events = graph.nodes
    .filter((n) => n.node_type === "event" && n.event)
    .map((n) => n.event!)
    .filter((e) => showModel || e.event_type !== "model_call")
    .sort((a, b) => a.sequence_number - b.sequence_number);
  const pos = new Map<string, { x: number; y: number }>();

  // Columns for non-model events; model calls sit above, between neighbours.
  let col = 1;
  const pendingModels: TraceEvent[] = [];
  for (const e of events) {
    if (e.event_type === "model_call") {
      pendingModels.push(e);
      continue;
    }
    const x = col * COL;
    pendingModels.forEach((m, i) => pos.set(m.event_id, { x: x - COL / 2 - i * 20, y: MODEL_ROW_Y - i * 20 }));
    pendingModels.length = 0;
    pos.set(e.event_id, { x, y: 0 });
    col += 1;
  }
  pendingModels.forEach((m, i) => pos.set(m.event_id, { x: col * COL - COL / 2, y: MODEL_ROW_Y - i * 20 }));

  // Artifacts under their producer; unproduced (baseline/restored/unattributed) in column 0.
  const stack = new Map<string, number>();
  for (const n of graph.nodes) {
    if (n.node_type !== "artifact" || !n.artifact) continue;
    const producer = n.artifact.produced_by_event_id;
    const anchor = producer && pos.get(producer);
    const key = anchor ? producer! : "__unproduced__";
    const k = stack.get(key) ?? 0;
    stack.set(key, k + 1);
    pos.set(n.node_id, { x: anchor ? anchor.x : 0, y: ART_ROW_Y + k * ART_ROW_GAP });
  }
  return pos;
}

function GraphInner({ graph, selectedId, highlight, onSelect }: Props) {
  const [showModel, setShowModel] = useState(true);
  const [showContext, setShowContext] = useState(true);
  const [showSequential, setShowSequential] = useState(false);
  const { setCenter, getZoom } = useReactFlow();

  const positions = useMemo(() => layout(graph, showModel), [graph, showModel]);

  const nodes: RFNode[] = useMemo(() => {
    return graph.nodes
      .filter((n) => positions.has(n.node_id))
      .map((n) => {
        const dim = highlight !== null && !highlight.nodes.has(n.node_id);
        const root = highlight?.rootId === n.node_id;
        const selected = n.node_id === selectedId;
        return n.node_type === "event"
          ? { id: n.node_id, type: "event", position: positions.get(n.node_id)!, data: { event: n.event!, selected, dim, root } }
          : { id: n.node_id, type: "artifact", position: positions.get(n.node_id)!, data: { artifact: n.artifact!, selected, dim, root } };
      });
  }, [graph, positions, highlight, selectedId]);

  const edges: RFEdge[] = useMemo(() => {
    return graph.edges
      .filter((e) => positions.has(e.source_node_id) && positions.has(e.target_node_id))
      .filter((e) => (e.edge_type === "SEQUENTIAL" ? showSequential : true))
      .filter((e) => (CONTEXT.includes(e.edge_type) ? showContext : true))
      .map((e) => {
        const style = EDGE_STYLE[e.edge_type];
        const inSlice = highlight?.edges.has(e.edge_id) ?? false;
        const dim = highlight !== null && !inSlice;
        const handles =
          e.edge_type === "WROTE"
            ? { sourceHandle: "b", targetHandle: "t" }
            : e.edge_type === "READ_FROM"
              ? { sourceHandle: "r", targetHandle: "bt" }
              : { sourceHandle: "r", targetHandle: "l" };
        return {
          id: e.edge_id,
          source: e.source_node_id,
          target: e.target_node_id,
          ...handles,
          animated: inSlice,
          label: inSlice ? style.label : undefined,
          labelStyle: { fontSize: 9.5, fill: style.color },
          labelBgStyle: { fill: "#fafafa" },
          markerEnd: { type: MarkerType.ArrowClosed, color: style.color, width: 14, height: 14 },
          style: {
            stroke: style.color,
            strokeWidth: inSlice ? style.width + 1.2 : style.width,
            strokeDasharray: style.dash,
            opacity: dim ? 0.12 : 1,
          },
        } satisfies RFEdge;
      });
  }, [graph, positions, highlight, showContext, showSequential]);

  useEffect(() => {
    if (!selectedId) return;
    const p = positions.get(selectedId);
    if (p) setCenter(p.x + NODE_W / 2, p.y + 25, { zoom: Math.max(getZoom(), 0.7), duration: 250 });
  }, [selectedId, positions, setCenter, getZoom]);

  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      onNodeClick={(_, n) => onSelect(n.id)}
      nodesDraggable={false}
      nodesConnectable={false}
      fitView
      fitViewOptions={{ padding: 0.15 }}
      minZoom={0.15}
      proOptions={{ hideAttribution: true }}
    >
      <Background gap={18} size={1} color="#e4e4e7" />
      <Controls showInteractive={false} position="bottom-left" />
      <Panel position="top-right" className="rounded border border-zinc-200 bg-white/95 px-2 py-1.5 text-[11.5px] shadow-sm">
        <label className="flex items-center gap-1.5">
          <input type="checkbox" checked={showModel} onChange={(e) => setShowModel(e.target.checked)} /> model calls
        </label>
        <label className="flex items-center gap-1.5">
          <input type="checkbox" checked={showContext} onChange={(e) => setShowContext(e.target.checked)} /> context edges
        </label>
        <label className="flex items-center gap-1.5">
          <input type="checkbox" checked={showSequential} onChange={(e) => setShowSequential(e.target.checked)} /> sequential
          edges
        </label>
      </Panel>
      <Panel position="bottom-right" className="rounded border border-zinc-200 bg-white/95 px-2 py-1.5 text-[10.5px] shadow-sm">
        {(["READ_FROM", "WROTE", "INVOKED", "TOOL_RESULT", "SEQUENTIAL"] as EdgeType[]).map((t) => (
          <div key={t} className="flex items-center gap-1.5">
            <svg width="22" height="6">
              <line
                x1="0"
                y1="3"
                x2="22"
                y2="3"
                stroke={EDGE_STYLE[t].color}
                strokeWidth={2}
                strokeDasharray={EDGE_STYLE[t].dash}
              />
            </svg>
            <span className="font-mono">{t}</span>
          </div>
        ))}
      </Panel>
    </ReactFlow>
  );
}

export default function GraphView(props: Props) {
  return (
    <ReactFlowProvider>
      <GraphInner {...props} />
    </ReactFlowProvider>
  );
}
