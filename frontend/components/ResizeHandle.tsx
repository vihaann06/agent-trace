"use client";

import { useCallback, useEffect, useRef, useState } from "react";

function readWidth(key: string, fallback: number, min: number, max: number): number {
  try {
    const v = Number(window.localStorage.getItem(key));
    if (Number.isFinite(v) && v > 0) return Math.min(max, Math.max(min, v));
  } catch {
    /* storage unavailable */
  }
  return fallback;
}

/** A panel width the user can drag, remembered across reloads. */
export function usePanelWidth(key: string, initial: number, min: number, max: number) {
  const [width, setWidth] = useState(initial);
  useEffect(() => setWidth(readWidth(key, initial, min, max)), [key, initial, min, max]);
  const commit = useCallback(
    (w: number) => {
      try {
        window.localStorage.setItem(key, String(Math.round(w)));
      } catch {
        /* ignore */
      }
    },
    [key],
  );
  return { width, setWidth, commit, min, max, initial };
}

/**
 * Vertical drag handle on a panel's inner edge. `edge="right"` sits on the right edge of a
 * left-hand panel (drag right = wider); `edge="left"` on the left edge of a right-hand panel.
 * Double-click restores the default width.
 */
export default function ResizeHandle({
  edge,
  panel,
  onDragStart,
  onDragEnd,
}: {
  edge: "left" | "right";
  panel: ReturnType<typeof usePanelWidth>;
  onDragStart?: () => void;
  onDragEnd?: (width: number) => void;
}) {
  const start = useRef<{ x: number; w: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const clamp = (w: number) => Math.min(panel.max, Math.max(panel.min, w));

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    onDragStart?.();
    e.currentTarget.setPointerCapture(e.pointerId);
    start.current = { x: e.clientX, w: panel.width };
    setDragging(true);
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
  };
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!start.current) return;
    const dx = e.clientX - start.current.x;
    panel.setWidth(clamp(start.current.w + (edge === "right" ? dx : -dx)));
  };
  const finish = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!start.current) return;
    const dx = e.clientX - start.current.x;
    const w = clamp(start.current.w + (edge === "right" ? dx : -dx));
    start.current = null;
    setDragging(false);
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    panel.commit(w);
    onDragEnd?.(w);
  };
  const reset = () => {
    panel.setWidth(panel.initial);
    panel.commit(panel.initial);
    onDragEnd?.(panel.initial);
  };

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      title="Drag to resize · double-click to reset"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={finish}
      onPointerCancel={finish}
      onDoubleClick={reset}
      className={`group absolute top-0 z-30 h-full w-2 cursor-col-resize ${edge === "right" ? "-right-1" : "-left-1"}`}
    >
      <div
        className={`mx-auto h-full w-[2px] transition-colors ${dragging ? "bg-sky-500" : "bg-transparent group-hover:bg-sky-300"}`}
      />
    </div>
  );
}
