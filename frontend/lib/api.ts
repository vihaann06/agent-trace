import type {
  ArtifactContent,
  CheckpointSummary,
  DependencySlice,
  EventDetail,
  EventDiff,
  FileHistory,
  ForkResult,
  LauncherInfo,
  AgentDetail,
  AgentSummary,
  CreatedAgent,
  DeletedAgent,
  DiagnosisJob,
  RunComparison,
  ForkJobView,
  Me,
  Run,
  RunControl,
  RunListItem,
  RunGraph,
  RunSummary,
  TraceEvent,
} from "./types";
import { supabase } from "./supabase";

export const API_BASE = process.env.NEXT_PUBLIC_AGENTRACE_API ?? "http://127.0.0.1:8000";

/** The signed-in user's access token, kept current by AuthProvider (for URLs that cannot carry headers). */
let accessToken: string | null = null;
export function setAccessToken(token: string | null) {
  accessToken = token;
}

/** With accounts on: the session's access token (supabase-js refreshes it before it expires). */
async function authHeaders(): Promise<Record<string, string>> {
  if (!supabase) return {};
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token ?? null;
  accessToken = token;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** EventSource streams and links cannot send headers: the API accepts the token in the URL for those. */
function withToken(url: string): string {
  return accessToken ? `${url}${url.includes("?") ? "&" : "?"}access_token=${encodeURIComponent(accessToken)}` : url;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(await authHeaders()), ...(init?.headers ?? {}) },
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "unreachable", `Cannot reach the AgenTrace API at ${API_BASE}. Is \`agentrace serve\` running?`);
  }
  if (!res.ok) {
    let code = "http_error";
    let message = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      code = body?.error?.code ?? code;
      message = body?.error?.message ?? message;
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(res.status, code, message);
  }
  return (await res.json()) as T;
}

const enc = encodeURIComponent;

export const api = {
  runs: () => request<Run[]>("/runs"),
  runsOverview: (projectId?: string) =>
    request<RunListItem[]>(projectId ? `/runs/overview?project_id=${enc(projectId)}` : "/runs/overview"),
  run: (runId: string) => request<Run>(`/runs/${enc(runId)}`),
  me: () => request<Me>("/me"),
  agents: () => request<AgentSummary[]>("/agents"),
  agent: (agentId: string) => request<AgentDetail>(`/agents/${enc(agentId)}`),
  createAgent: (name: string, description: string) =>
    request<CreatedAgent>("/agents", { method: "POST", body: JSON.stringify({ name, description }) }),
  deleteAgent: (agentId: string) => request<DeletedAgent>(`/agents/${enc(agentId)}`, { method: "DELETE" }),
  regenerateKey: (agentId: string) => request<CreatedAgent>(`/agents/${enc(agentId)}/keys`, { method: "POST" }),
  forkJob: (jobId: string) => request<ForkJobView>(`/fork-jobs/${enc(jobId)}`),
  cancelForkJob: (jobId: string) => request<ForkJobView>(`/fork-jobs/${enc(jobId)}/cancel`, { method: "POST" }),
  controls: (runId: string) => request<RunControl[]>(`/runs/${enc(runId)}/controls`),
  sendMessage: (runId: string, text: string) =>
    request<RunControl>(`/runs/${enc(runId)}/messages`, { method: "POST", body: JSON.stringify({ text }) }),
  stopRun: (runId: string) => request<RunControl>(`/runs/${enc(runId)}/stop`, { method: "POST" }),
  launchers: () => request<LauncherInfo[]>("/launchers"),
  launch: (name: string) => request<{ run_id: string }>(`/launchers/${enc(name)}/runs`, { method: "POST" }),
  summary: (runId: string) => request<RunSummary>(`/runs/${enc(runId)}/summary`),
  events: (runId: string) => request<TraceEvent[]>(`/runs/${enc(runId)}/events`),
  graph: (runId: string) => request<RunGraph>(`/runs/${enc(runId)}/graph`),
  checkpoints: (runId: string) => request<CheckpointSummary[]>(`/runs/${enc(runId)}/checkpoints`),
  fileHistory: (runId: string, path: string) =>
    request<FileHistory>(`/runs/${enc(runId)}/files/history?path=${enc(path)}`),
  event: (eventId: string) => request<EventDetail>(`/events/${enc(eventId)}`),
  diff: (eventId: string) => request<EventDiff>(`/events/${enc(eventId)}/diff`),
  artifactPreview: (id: string) => request<ArtifactContent>(`/artifacts/${enc(id)}/preview`),
  artifactContentUrl: (id: string) => withToken(`${API_BASE}/artifacts/${enc(id)}/content`),
  slice: (nodeId: string, direction: "upstream" | "downstream", edgeTypes: string) =>
    request<DependencySlice>(
      `/nodes/${enc(nodeId)}/${direction === "upstream" ? "dependencies" : "dependents"}?edge_types=${enc(edgeTypes)}`,
    ),
  fork: (checkpointId: string, instruction: string) =>
    request<ForkResult>(`/checkpoints/${enc(checkpointId)}/fork`, {
      method: "POST",
      body: JSON.stringify({ instruction: instruction || null, background: true }),
    }),
  diagnosis: (runId: string) => request<DiagnosisJob | null>(`/runs/${enc(runId)}/diagnosis`),
  startDiagnosis: (runId: string) => request<DiagnosisJob>(`/runs/${enc(runId)}/diagnosis`, { method: "POST" }),
  deleteRun: (runId: string, cascade = false) =>
    request<{ run_ids: string[] }>(`/runs/${enc(runId)}${cascade ? "?cascade=true" : ""}`, { method: "DELETE" }),
  compare: (runId: string) => request<RunComparison>(`/runs/${enc(runId)}/compare`),
  startDemo: () => request<{ run_id: string }>("/demo/runs", { method: "POST" }),
  streamUrl: (runId: string) => withToken(`${API_BASE}/runs/${enc(runId)}/stream`),
};
