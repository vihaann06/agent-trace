"use client";

import { useParams } from "next/navigation";
import AgentPage from "@/components/AgentPage";

export default function Page() {
  const { agentId } = useParams<{ agentId: string }>();
  return <AgentPage agentId={agentId} />;
}
