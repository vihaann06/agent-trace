"use client";

import { useCallback, useState } from "react";
import type { EventStatus, EventType } from "@/lib/types";

// One quiet colour per kind of step, shown as a small dot beside a neutral label.
export const TYPE_STYLE: Record<EventType, { label: string; dot: string }> = {
  model_call: { label: "Model", dot: "bg-violet-400" },
  tool_call: { label: "Tool", dot: "bg-sky-500" },
  validation: { label: "Check", dot: "bg-emerald-500" },
  agent_start: { label: "Start", dot: "bg-zinc-300" },
  agent_end: { label: "End", dot: "bg-zinc-300" },
  user_message: { label: "You", dot: "bg-indigo-500" },
};

export function TypePill({ type }: { type: EventType }) {
  const s = TYPE_STYLE[type];
  return (
    <span className="inline-flex shrink-0 items-center gap-1 text-[10.5px] font-medium text-zinc-500">
      <span className={`h-1.5 w-1.5 rounded-full ${s.dot}`} />
      {s.label}
    </span>
  );
}

/** A dot for steps that need attention (failed, running, stopped); succeeded steps stay quiet unless `always`. */
export function StatusDot({ status, always = false }: { status: EventStatus | string; always?: boolean }) {
  if (!always && status === "succeeded") return null;
  const cls =
    status === "failed"
      ? "bg-red-500"
      : status === "running"
        ? "bg-amber-400 animate-pulse"
        : status === "stopped"
          ? "bg-zinc-400"
          : "bg-emerald-500";
  return <span title={status} className={`inline-block h-2 w-2 shrink-0 rounded-full ${cls}`} />;
}

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  const cls =
    status === "failed"
      ? "bg-red-50 text-red-700 ring-red-600/15"
      : status === "running"
        ? "bg-amber-50 text-amber-800 ring-amber-600/20"
        : status === "stopped"
          ? "bg-zinc-100 text-zinc-600 ring-zinc-500/15"
          : "bg-emerald-50 text-emerald-700 ring-emerald-600/15";
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${cls}`}>
      {label ?? status}
    </span>
  );
}

// Which collapsible sections the user has opened, remembered across nodes and reloads so that
// stepping through events keeps the same sections expanded.
const DISCLOSURE_KEY = "agentrace.sections";
let disclosureStore: Record<string, boolean> | null = null;

function loadDisclosure(): Record<string, boolean> {
  if (disclosureStore) return disclosureStore;
  disclosureStore = {};
  try {
    disclosureStore = JSON.parse(window.localStorage.getItem(DISCLOSURE_KEY) ?? "{}") ?? {};
  } catch {
    /* storage unavailable: defaults only */
  }
  return disclosureStore!;
}

export function useDisclosure(id: string, defaultOpen: boolean): [boolean, () => void] {
  const [open, setOpen] = useState(() => (typeof window === "undefined" ? defaultOpen : loadDisclosure()[id] ?? defaultOpen));
  const toggle = useCallback(() => {
    setOpen((o) => {
      const store = loadDisclosure();
      store[id] = !o;
      try {
        window.localStorage.setItem(DISCLOSURE_KEY, JSON.stringify(store));
      } catch {
        /* ignore */
      }
      return !o;
    });
  }, [id]);
  return [open, toggle];
}

/**
 * A titled block. With `collapsible`, the title becomes a disclosure toggle; while closed only the
 * title and an optional one-line `summary` preview are shown. `id` keys the remembered state.
 */
export function Section({
  title,
  children,
  right,
  collapsible = false,
  defaultOpen = true,
  summary,
  id,
}: {
  title: string;
  children: React.ReactNode;
  right?: React.ReactNode;
  collapsible?: boolean;
  defaultOpen?: boolean;
  summary?: React.ReactNode;
  id?: string;
}) {
  const [open, toggle] = useDisclosure(id ?? title, defaultOpen);
  const isOpen = !collapsible || open;
  return (
    <section className="border-b border-zinc-100 px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        {collapsible ? (
          <button
            type="button"
            onClick={toggle}
            aria-expanded={isOpen}
            className="group flex min-w-0 flex-1 items-center gap-1.5 text-left"
          >
            <svg
              aria-hidden="true"
              viewBox="0 0 16 16"
              className={`h-3 w-3 shrink-0 text-zinc-400 transition-transform group-hover:text-zinc-700 ${isOpen ? "rotate-90" : ""}`}
            >
              <path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <h3 className="shrink-0 text-[12px] font-medium text-zinc-500 group-hover:text-zinc-900">{title}</h3>
            {!isOpen && summary !== undefined && summary !== null && (
              <span className="min-w-0 truncate font-mono text-[11px] text-zinc-400">{summary}</span>
            )}
          </button>
        ) : (
          <h3 className="text-[12px] font-medium text-zinc-500">{title}</h3>
        )}
        {right}
      </div>
      {isOpen && <div className="mt-2">{children}</div>}
    </section>
  );
}

/** One-line preview of a JSON-ish value for collapsed sections. */
export function preview(value: unknown, max = 80): string {
  if (value === null || value === undefined) return "—";
  const text = (typeof value === "string" ? value : JSON.stringify(value)).replace(/\s+/g, " ").trim();
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export function Json({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="text-zinc-400">—</span>;
  return (
    <pre className="code scroll-thin max-h-64 overflow-auto rounded-md border border-zinc-200/80 bg-zinc-50/80 p-2.5 text-zinc-700">
      {typeof value === "string" ? value : JSON.stringify(value, null, 2)}
    </pre>
  );
}

export function Mono({ children, title }: { children: React.ReactNode; title?: string }) {
  return (
    <span title={title} className="font-mono text-[11px] text-zinc-500">
      {children}
    </span>
  );
}

export function shortId(id: string | null | undefined): string {
  if (!id) return "—";
  const [prefix, rest] = id.split("_");
  return rest ? `${prefix}_${rest.slice(0, 6)}` : id;
}

export function Button({
  children,
  onClick,
  variant = "default",
  disabled,
  title,
}: {
  children: React.ReactNode;
  onClick?: () => void;
  variant?: "default" | "primary" | "ghost";
  disabled?: boolean;
  title?: string;
}) {
  const cls = {
    default: "border-zinc-200 bg-white text-zinc-700 shadow-[0_1px_1px_rgb(0_0_0/0.03)] hover:border-zinc-300 hover:bg-zinc-50",
    primary: "border-zinc-900 bg-zinc-900 text-white shadow-[0_1px_1px_rgb(0_0_0/0.06)] hover:bg-zinc-800",
    ghost: "border-transparent bg-transparent text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900",
  }[variant];
  return (
    <button
      type="button"
      title={title}
      disabled={disabled}
      onClick={onClick}
      className={`inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-[12px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${cls}`}
    >
      {children}
    </button>
  );
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function durationMs(start: string, end: string | null): string {
  if (!end) return "running";
  const ms = new Date(end).getTime() - new Date(start).getTime();
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(2)} s`;
}
