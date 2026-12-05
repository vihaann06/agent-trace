"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";

/** Where a just-created key waits for the agent page to show it once (never in the URL). */
export const NEW_KEY_STORAGE = (agentId: string) => `agentrace.newKey.${agentId}`;

export default function NewAgentDialog({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const create = async () => {
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const created = await api.createAgent(name.trim(), description.trim());
      const id = created.summary.agent.agent_id;
      try {
        window.sessionStorage.setItem(NEW_KEY_STORAGE(id), created.api_key);
      } catch {
        /* storage unavailable: the agent page offers to regenerate the key */
      }
      router.push(`/agents/${id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center bg-zinc-900/15 pt-[12vh] backdrop-blur-[2px]" onMouseDown={onClose}>
      <div
        className="w-[460px] max-w-[calc(100vw-32px)] rounded-lg border border-zinc-200 bg-white p-5 shadow-xl"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <h2 className="text-[15px] font-semibold">New agent</h2>
        <p className="mt-1 text-[12.5px] text-zinc-500">
          You&apos;ll get an API key and instructions to connect your agent with the SDK. Its runs will show up in this
          agent&apos;s workspace.
        </p>
        <label className="mt-4 block text-[12px] font-medium text-zinc-700">
          Name
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && create()}
            placeholder="e.g. Support triage bot"
            maxLength={80}
            className="mt-1 block w-full rounded-md border border-zinc-200 px-2.5 py-1.5 text-[13px] font-normal placeholder:text-zinc-400 focus:border-indigo-300 focus:outline-none focus:ring-2 focus:ring-indigo-500/15"
          />
        </label>
        <label className="mt-3 block text-[12px] font-medium text-zinc-700">
          Description <span className="font-normal text-zinc-400">(optional)</span>
          <textarea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={2}
            maxLength={500}
            placeholder="What does this agent do?"
            className="mt-1 block w-full rounded-md border border-zinc-200 px-2.5 py-1.5 text-[13px] font-normal placeholder:text-zinc-400 focus:border-indigo-300 focus:outline-none focus:ring-2 focus:ring-indigo-500/15"
          />
        </label>
        {error && <div className="mt-2 text-[12px] text-red-700">{error}</div>}
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} className="rounded px-3 py-1.5 text-[12.5px] text-zinc-600 hover:bg-zinc-100">
            Cancel
          </button>
          <button
            onClick={create}
            disabled={busy || !name.trim()}
            className="rounded bg-zinc-900 px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-zinc-700 disabled:opacity-40"
          >
            {busy ? "Creating…" : "Create agent"}
          </button>
        </div>
      </div>
    </div>
  );
}
