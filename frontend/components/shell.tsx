"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useAuth } from "./AuthProvider";
import type { Me } from "@/lib/types";

export const HEADER_H = 48;

export interface Crumb {
  label: string;
  href?: string;
  mono?: boolean;
}

/** The product mark: three linked steps. */
export function Logo({ size = 22 }: { size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 32 32" className="shrink-0">
      <rect width="32" height="32" rx="8" fill="#18181b" />
      <path d="M11.5 11.5L20.5 15M11.5 20.5L20.5 17" stroke="#a1a1aa" strokeWidth="1.6" strokeLinecap="round" />
      <circle cx="9" cy="10" r="3" fill="#7dd3fc" />
      <circle cx="23" cy="16" r="3" fill="#fbbf24" />
      <circle cx="9" cy="22" r="3" fill="#c4b5fd" />
    </svg>
  );
}

function Chevron() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0 text-zinc-300">
      <path d="M6 3.5l4.5 4.5L6 12.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Breadcrumbs({ crumbs }: { crumbs: Crumb[] }) {
  return (
    <>
      <Link href="/" className="flex items-center gap-2 text-[13.5px] font-semibold tracking-tight text-zinc-900 hover:text-zinc-600">
        <Logo />
        AgenTrace
      </Link>
      {crumbs.map((c, i) => (
        <span key={i} className="flex min-w-0 items-center gap-2">
          <Chevron />
          {c.href ? (
            <Link href={c.href} className={`truncate text-zinc-500 hover:text-zinc-900 ${c.mono ? "font-mono text-[11.5px]" : "text-[13px]"}`}>
              {c.label}
            </Link>
          ) : (
            <span className={`truncate ${c.mono ? "font-mono text-[11.5px] text-zinc-400" : "text-[13px] font-medium text-zinc-900"}`}>{c.label}</span>
          )}
        </span>
      ))}
    </>
  );
}

/** The signed-in user (with accounts), or the machine's user (single-user mode). */
export function UserMenu() {
  const { enabled: accounts, session, signOut } = useAuth();
  const [me, setMe] = useState<Me | null>(null);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    api.me().then(setMe).catch(() => {});
  }, [session?.user.id]);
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
        className="flex items-center gap-2 rounded-full py-0.5 pl-0.5 pr-2.5 text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900"
      >
        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-gradient-to-br from-zinc-200 to-zinc-300 text-[11px] font-semibold uppercase text-zinc-700">
          {name.slice(0, 1)}
        </span>
        <span className="text-[12.5px]">{name}</span>
      </button>
      {open && (
        <div className="absolute right-0 top-8 z-30 w-60 rounded-md border border-zinc-200 bg-white p-3 text-[12px] shadow-lg">
          <div className="font-medium">{name}</div>
          {accounts ? (
            <>
              <div className="mt-0.5 truncate text-zinc-500">{me?.email ?? session?.user.email}</div>
              <button
                onClick={() => {
                  setOpen(false);
                  signOut();
                }}
                className="mt-2.5 w-full rounded border border-zinc-200 px-2 py-1 text-left text-[12px] text-zinc-700 hover:bg-zinc-50"
              >
                Sign out
              </button>
            </>
          ) : (
            <>
              <div className="mt-0.5 text-zinc-500">Signed in on this machine</div>
              <div className="mt-2 rounded bg-zinc-50 px-2 py-1.5 text-[11px] leading-snug text-zinc-500">
                Single-user mode: everyone who can open this dashboard is you.
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** Header for pages outside a run view: breadcrumbs left, actions and the user right. */
export function AppHeader({ crumbs, actions }: { crumbs: Crumb[]; actions?: React.ReactNode }) {
  return (
    <header style={{ height: HEADER_H }} className="flex shrink-0 items-center gap-2 border-b border-zinc-200/70 bg-white px-4">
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
      <span className="flex items-center gap-1.5 rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800 ring-1 ring-inset ring-amber-600/20">
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" />
        {liveRuns && liveRuns > 1 ? `${liveRuns} runs live` : "Live now"}
      </span>
    );
  if (status === "connected")
    return (
      <span className="flex items-center gap-1.5 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-inset ring-emerald-600/15">
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" /> Connected
      </span>
    );
  return (
    <span className="flex items-center gap-1.5 rounded-full bg-zinc-50 px-2 py-0.5 text-[11px] font-medium text-zinc-500 ring-1 ring-inset ring-zinc-500/15">
      <span className="h-1.5 w-1.5 rounded-full bg-zinc-300" /> Waiting for first run
    </span>
  );
}
