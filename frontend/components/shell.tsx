"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { Me } from "@/lib/types";

export const HEADER_H = 44;

export interface Crumb {
  label: string;
  href?: string;
  mono?: boolean;
}

export function Breadcrumbs({ crumbs }: { crumbs: Crumb[] }) {
  return (
    <>
      <Link href="/" className="font-semibold tracking-tight hover:text-zinc-600">
        AgenTrace
      </Link>
      {crumbs.map((c, i) => (
        <span key={i} className="flex min-w-0 items-center gap-3">
          <span className="text-zinc-300">/</span>
          {c.href ? (
            <Link href={c.href} className={`truncate text-zinc-700 hover:text-zinc-950 hover:underline ${c.mono ? "font-mono text-[11.5px]" : "font-medium"}`}>
              {c.label}
            </Link>
          ) : (
            <span className={`truncate ${c.mono ? "font-mono text-[11.5px] text-zinc-400" : "font-medium text-zinc-700"}`}>{c.label}</span>
          )}
        </span>
      ))}
    </>
  );
}

/** The signed-in user. Single-user for now: accounts come later. */
export function UserMenu() {
  const [me, setMe] = useState<Me | null>(null);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    api.me().then(setMe).catch(() => {});
  }, []);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [open]);
  const name = me?.name ?? "…";
  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        title={`Signed in as ${name}`}
        className="flex items-center gap-2 rounded-full py-0.5 pl-0.5 pr-2 hover:bg-zinc-100"
      >
        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-zinc-900 text-[11px] font-semibold uppercase text-white">
          {name.slice(0, 1)}
        </span>
        <span className="text-[12px] text-zinc-700">{name}</span>
      </button>
      {open && (
        <div className="absolute right-0 top-8 z-30 w-60 rounded-md border border-zinc-200 bg-white p-3 text-[12px] shadow-lg">
          <div className="font-medium">{name}</div>
          <div className="mt-0.5 text-zinc-500">Signed in on this machine</div>
          <div className="mt-2 rounded bg-zinc-50 px-2 py-1.5 text-[11px] leading-snug text-zinc-500">
            Single-user mode: everyone who can open this dashboard is you. Accounts are coming.
          </div>
        </div>
      )}
    </div>
  );
}

/** Header for pages outside a run view: breadcrumbs left, actions and the user right. */
export function AppHeader({ crumbs, actions }: { crumbs: Crumb[]; actions?: React.ReactNode }) {
  return (
    <header style={{ height: HEADER_H }} className="flex shrink-0 items-center gap-3 border-b border-zinc-200 bg-white px-3">
      <Breadcrumbs crumbs={crumbs} />
      <div className="ml-auto flex items-center gap-2">
        {actions}
        <UserMenu />
      </div>
    </header>
  );
}

export function timeAgo(iso: string | null): string {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString([], { month: "short", day: "numeric" });
}

export function AgentStatusPill({ status, liveRuns }: { status: "waiting" | "connected" | "live"; liveRuns?: number }) {
  if (status === "live")
    return (
      <span className="flex items-center gap-1.5 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-700">
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" />
        {liveRuns && liveRuns > 1 ? `${liveRuns} runs live` : "Live now"}
      </span>
    );
  if (status === "connected")
    return (
      <span className="flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" /> Connected
      </span>
    );
  return (
    <span className="flex items-center gap-1.5 rounded-full border border-dashed border-zinc-300 px-2 py-0.5 text-[11px] font-medium text-zinc-500">
      <span className="h-1.5 w-1.5 rounded-full bg-zinc-300" /> Waiting for first run
    </span>
  );
}
