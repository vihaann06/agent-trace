"use client";

import { useState } from "react";

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        } catch {
          /* clipboard unavailable (e.g. insecure context): the text is selectable */
        }
      }}
      className="rounded border border-zinc-300 bg-white px-2 py-0.5 text-[11px] font-medium text-zinc-700 hover:bg-zinc-50"
    >
      {copied ? "Copied" : label}
    </button>
  );
}

export function CodeBlock({ code, title }: { code: string; title?: string }) {
  return (
    <div className="overflow-hidden rounded-md border border-zinc-200 bg-zinc-950">
      <div className="flex items-center justify-between border-b border-zinc-800 px-3 py-1">
        <span className="text-[10.5px] uppercase tracking-wider text-zinc-500">{title ?? "shell"}</span>
        <CopyButton text={code} />
      </div>
      <pre className="code scroll-thin overflow-x-auto px-3 py-2 text-zinc-100">{code}</pre>
    </div>
  );
}
