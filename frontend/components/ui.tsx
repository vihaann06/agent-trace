"use client";

import type { EventStatus, EventType } from "@/lib/types";

export const TYPE_STYLE: Record<EventType, { label: string; cls: string }> = {
  model_call: { label: "MODEL", cls: "bg-violet-100 text-violet-700 border-violet-200" },
  tool_call: { label: "TOOL", cls: "bg-sky-100 text-sky-700 border-sky-200" },
  validation: { label: "CHECK", cls: "bg-emerald-100 text-emerald-700 border-emerald-200" },
  agent_start: { label: "START", cls: "bg-zinc-100 text-zinc-600 border-zinc-200" },
  agent_end: { label: "END", cls: "bg-zinc-100 text-zinc-600 border-zinc-200" },
};

export function TypePill({ type }: { type: EventType }) {
  const s = TYPE_STYLE[type];
  return (
    <span className={`inline-block rounded border px-1 py-px font-mono text-[9.5px] font-semibold tracking-wide ${s.cls}`}>
      {s.label}
    </span>
  );
}

export function StatusDot({ status }: { status: EventStatus | string }) {
  const cls =
    status === "failed" ? "bg-red-500" : status === "running" ? "bg-amber-400 animate-pulse" : "bg-emerald-500";
  return <span title={status} className={`inline-block h-2 w-2 shrink-0 rounded-full ${cls}`} />;
}

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  const cls =
    status === "failed"
      ? "bg-red-50 text-red-700 border-red-200"
      : status === "running"
        ? "bg-amber-50 text-amber-700 border-amber-200"
        : "bg-emerald-50 text-emerald-700 border-emerald-200";
  return <span className={`rounded border px-1.5 py-0.5 text-[11px] font-medium ${cls}`}>{label ?? status}</span>;
}

export function Section({
  title,
  children,
  right,
}: {
  title: string;
  children: React.ReactNode;
  right?: React.ReactNode;
}) {
  return (
    <section className="border-b border-zinc-200 px-3 py-2.5">
      <div className="mb-1.5 flex items-center justify-between">
        <h3 className="text-[10.5px] font-semibold uppercase tracking-wider text-zinc-500">{title}</h3>
        {right}
      </div>
      {children}
    </section>
  );
}

export function Json({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="text-zinc-400">—</span>;
  return (
    <pre className="code scroll-thin max-h-64 overflow-auto rounded border border-zinc-200 bg-zinc-50 p-2">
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
    default: "border-zinc-300 bg-white text-zinc-700 hover:bg-zinc-50",
    primary: "border-zinc-900 bg-zinc-900 text-white hover:bg-zinc-700",
    ghost: "border-transparent bg-transparent text-zinc-600 hover:bg-zinc-100",
  }[variant];
  return (
    <button
      type="button"
      title={title}
      disabled={disabled}
      onClick={onClick}
      className={`rounded border px-2 py-1 text-[12px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${cls}`}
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
