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
      className="h-6 rounded-md border border-zinc-200 bg-white px-2 text-[11px] font-medium text-zinc-600 shadow-[0_1px_1px_rgb(0_0_0/0.03)] hover:border-zinc-300 hover:text-zinc-900"
    >
      {copied ? "Copied" : label}
    </button>
  );
}

export function CodeBlock({ code, title }: { code: string; title?: string }) {
  return (
    <div className="overflow-hidden rounded-lg border border-zinc-200 bg-white shadow-[0_1px_2px_rgb(0_0_0/0.03)]">
      <div className="flex items-center justify-between border-b border-zinc-100 bg-zinc-50/80 py-1.5 pl-3.5 pr-2">
        <span className="text-[11px] font-medium text-zinc-400">{title ?? "shell"}</span>
        <CopyButton text={code} />
      </div>
      <pre className="code scroll-thin overflow-x-auto px-3.5 py-3 text-[11.5px] leading-relaxed text-zinc-800">{code}</pre>
    </div>
  );
}
