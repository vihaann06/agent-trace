"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { CheckpointSummary, ForkResult } from "@/lib/types";
import { Button } from "./ui";

export default function ForkPanel({
  checkpoint,
  onForked,
}: {
  checkpoint: CheckpointSummary;
  onForked: (result: ForkResult) => void;
}) {
  const [open, setOpen] = useState(false);
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!checkpoint.resumable) {
    return (
      <div className="mt-1.5 text-[11px] text-zinc-500">
        {checkpoint.not_resumable_reason ?? "This run is not resumable."}
      </div>
    );
  }

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api.fork(checkpoint.checkpoint_id, instruction.trim());
      if (result.error) setError(`Branch created but execution failed: ${result.error}`);
      onForked(result);
      setOpen(false);
      setInstruction("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <div className="mt-2">
        <Button variant="primary" onClick={() => setOpen(true)}>
          Restore &amp; fork from here…
        </Button>
      </div>
    );
  }
  return (
    <div className="mt-2 rounded border border-indigo-200 bg-indigo-50/50 p-2">
      <div className="mb-1 text-[11px] text-zinc-600">
        Restores {checkpoint.file_count} workspace files and the agent state from immediately{" "}
        <b>{checkpoint.position}</b> #{checkpoint.sequence_number} {checkpoint.boundary_event_name} into a new isolated
        workspace, then resumes with your instruction. The pending call is re-planned. The original run is not modified.
      </div>
      <textarea
        autoFocus
        rows={3}
        value={instruction}
        onChange={(e) => setInstruction(e.target.value)}
        placeholder="Revised instruction, e.g. “Deduplicate on order_id, not customer_id.”"
        className="w-full rounded border border-zinc-300 bg-white p-1.5 text-[12px] focus:border-indigo-400 focus:outline-none"
      />
      {error && <div className="mt-1 text-[11px] text-red-700">{error}</div>}
      <div className="mt-1.5 flex gap-1.5">
        <Button variant="primary" onClick={submit} disabled={busy}>
          {busy ? "Forking…" : "Fork & resume"}
        </Button>
        <Button variant="ghost" onClick={() => setOpen(false)} disabled={busy}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
