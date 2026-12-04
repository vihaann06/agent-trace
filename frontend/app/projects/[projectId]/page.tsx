"use client";

import { useParams } from "next/navigation";
import Dashboard from "@/components/Dashboard";

/** Runs of one project recorded on this machine (not sent by an agent with an API key). */
export default function Page() {
  const projectId = decodeURIComponent(useParams<{ projectId: string }>().projectId);
  return (
    <div className="h-screen">
      <Dashboard
        projectId={projectId}
        crumbs={[{ label: "Agents", href: "/" }, { label: "Local projects", href: "/" }, { label: projectId, mono: true }]}
      />
    </div>
  );
}
