"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { AgentDetail } from "@/lib/types";
import Dashboard from "./Dashboard";
import { NEW_KEY_STORAGE } from "./NewAgentDialog";
import SetupGuide from "./SetupGuide";
import { AgentStatusPill, AppHeader } from "./shell";
import { Button } from "./ui";

const POLL_MS = 2000;

/** Read the just-created key once, and forget it (it must not outlive this page view). */
function takeNewKey(agentId: string): string | null {
  try {
    const key = window.sessionStorage.getItem(NEW_KEY_STORAGE(agentId));
    window.sessionStorage.removeItem(NEW_KEY_STORAGE(agentId));
    return key;
  } catch {
    return null;
  }
}

export default function AgentPage({ agentId }: { agentId: string }) {
  const [detail, setDetail] = useState<AgentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [revealedKey, setRevealedKey] = useState<string | null>(null);
  // null: follow the agent's status (setup until the first run, then the workspace)
  const [showSetup, setShowSetup] = useState<boolean | null>(null);
  const [firstRunNotice, setFirstRunNotice] = useState(false);
  const lastStatus = useRef<string | null>(null);

  useEffect(() => {
    // the key is removed from storage when read, so a second run of this effect (React dev mode,
    // or a remount) finds nothing: never let that clear a key already shown
    const key = takeNewKey(agentId);
    if (key) setRevealedKey(key);
  }, [agentId]);

  const load = useCallback(async () => {
    try {
      const d = await api.agent(agentId);
      if (lastStatus.current === "waiting" && d.summary.status !== "waiting") setFirstRunNotice(true);
      lastStatus.current = d.summary.status;
      setDetail(d);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [agentId]);

  useEffect(() => {
    load();
    const t = window.setInterval(load, POLL_MS);
    return () => window.clearInterval(t);
  }, [load]);

  const regenerate = useCallback(async () => {
    const created = await api.regenerateKey(agentId);
    setRevealedKey(created.api_key);
    await load();
  }, [agentId, load]);

  if (!detail) {
    return (
      <div className="flex h-screen flex-col">
        <AppHeader crumbs={[{ label: "Agents", href: "/" }]} />
        <div className="p-6 text-zinc-500">
          {error ? (
            <>
              {error} <Link href="/" className="underline">Back to agents</Link>
            </>
          ) : (
            "Loading…"
          )}
        </div>
      </div>
    );
  }

  const { summary } = detail;
  const crumbs = [{ label: "Agents", href: "/" }, { label: summary.agent.name }];
  const setupView = showSetup ?? summary.status === "waiting";

  if (setupView) {
    return (
      <div className="flex h-screen flex-col">
        <AppHeader
          crumbs={crumbs}
          actions={
            summary.status !== "waiting" && (
              <Button variant="primary" onClick={() => setShowSetup(false)}>
                Open workspace ({summary.run_count} run{summary.run_count === 1 ? "" : "s"})
              </Button>
            )
          }
        />
        <div className="min-h-0 flex-1">
          <SetupGuide detail={detail} revealedKey={revealedKey} onDismissKey={() => setRevealedKey(null)} onRegenerate={regenerate} />
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen flex-col">
      {firstRunNotice && (
        <div className="flex items-center justify-between border-b border-emerald-200 bg-emerald-50 px-3 py-1.5 text-emerald-800">
          <span>
            <b>{summary.agent.name} is connected.</b> Its first run arrived; every run it sends will appear here.
          </span>
          <button className="text-[11px] underline" onClick={() => setFirstRunNotice(false)}>
            dismiss
          </button>
        </div>
      )}
      <div className="min-h-0 flex-1">
        <Dashboard
          key={summary.agent.project_id}
          projectId={summary.agent.project_id}
          crumbs={crumbs}
          canLaunch={false}
          markRemote={false}
          actions={
            <>
              <AgentStatusPill status={summary.status} liveRuns={summary.live_runs} />
              <Button onClick={() => setShowSetup(true)} title="API key, setup instructions and fork worker">
                Setup &amp; key
              </Button>
            </>
          }
          emptyState={<>No runs from {summary.agent.name} yet.</>}
        />
      </div>
    </div>
  );
}
