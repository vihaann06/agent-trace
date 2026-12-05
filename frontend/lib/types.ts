// Mirrors the Pydantic models in src/agentrace/models.py and core/queries.py.

export type RunStatus = "running" | "completed" | "failed" | "stopped";
export type EventType = "model_call" | "tool_call" | "agent_start" | "agent_end" | "validation" | "user_message";
export type EventStatus = "running" | "succeeded" | "failed";
export type EdgeType =
  | "READ_FROM"
  | "WROTE"
  | "INVOKED"
  | "TOOL_RESULT"
  | "STEERED"
  | "SPAWNED"
  | "RETURNED"
  | "RESTORED_FROM"
  | "SEQUENTIAL";

export interface Run {
  run_id: string;
  project_id: string;
  task: string;
  status: RunStatus;
  started_at: string;
  completed_at: string | null;
  parent_run_id: string | null;
  forked_from_checkpoint_id: string | null;
  instruction: string | null;
  workspace_path: string;
  adapter_name: string | null;
  error: string | null;
}

export interface TraceEvent {
  event_id: string;
  run_id: string;
  agent_id: string;
  parent_event_id: string | null;
  sequence_number: number;
  event_type: EventType;
  name: string;
  inputs: unknown;
  outputs: unknown;
  status: EventStatus;
  started_at: string;
  completed_at: string | null;
  error: string | null;
}

export interface ArtifactVersion {
  artifact_version_id: string;
  run_id: string;
  path: string;
  content_hash: string | null;
  size_bytes: number;
  media_type: string;
  change_type: string;
  produced_by_event_id: string | null;
  restored_from_version_id: string | null;
  created_at: string;
}

export interface Edge {
  edge_id: string;
  run_id: string;
  source_node_id: string;
  target_node_id: string;
  edge_type: EdgeType;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface GraphNode {
  node_id: string;
  node_type: "event" | "artifact";
  label: string;
  event: TraceEvent | null;
  artifact: ArtifactVersion | null;
}

export interface RunGraph {
  run_id: string;
  nodes: GraphNode[];
  edges: Edge[];
}

export interface EventSummary {
  event_id: string;
  sequence_number: number;
  event_type: EventType;
  name: string;
  status: EventStatus;
  agent_id: string;
  error: string | null;
}

export interface ValidationSummary {
  event_id: string;
  name: string;
  status: EventStatus;
  outputs: unknown;
}

export interface RunSummary {
  run: Run;
  event_count: number;
  events_by_type: Record<string, number>;
  failed_events: EventSummary[];
  validations: ValidationSummary[];
  artifact_version_count: number;
  final_artifacts: ArtifactVersion[];
  checkpoint_count: number;
  child_run_ids: string[];
  remote: RemoteSource | null;
}

/** How a run sent by a remote agent (with an API key) arrived; null for local runs. */
export interface RemoteSource {
  key_id: string;
  key_name: string;
  first_received_at: string;
  last_received_at: string;
}

export interface EventDetail {
  event: TraceEvent;
  reads: ArtifactVersion[];
  writes: ArtifactVersion[];
  incoming: Edge[];
  outgoing: Edge[];
  checkpoint_ids: string[];
}

export interface FileChange {
  path: string;
  change_type: string;
  before_version_id: string | null;
  after_version_id: string;
  before_hash: string | null;
  after_hash: string | null;
  is_text: boolean;
  diff: string | null;
  diff_truncated: boolean;
}

export interface EventDiff {
  event_id: string;
  changes: FileChange[];
}

export interface ArtifactContent {
  version: ArtifactVersion;
  is_text: boolean;
  text: string | null;
  truncated: boolean;
}

export interface FileHistory {
  path: string;
  run_id: string | null;
  versions: { version: ArtifactVersion; producer_name: string | null; producer_sequence_number: number | null }[];
}

export interface CheckpointSummary {
  checkpoint_id: string;
  run_id: string;
  position: string;
  boundary_event_id: string;
  boundary_event_name: string | null;
  sequence_number: number;
  file_count: number;
  agent_state_keys: string[];
  resumable: boolean;
  not_resumable_reason: string | null;
  /** local: this server forks it; worker: a remote run, forked by `agentrace worker` on the agent's machine */
  fork_mode: "local" | "worker";
  worker_online: boolean | null;
}

export interface NodeRef {
  node_id: string;
  node_type: "event" | "artifact";
  run_id: string;
  label: string;
  depth: number | null;
  event_type: EventType | null;
  status: EventStatus | null;
  sequence_number: number | null;
  path: string | null;
  change_type: string | null;
  content_hash: string | null;
  produced_by_event_id: string | null;
}

export interface DependencySlice {
  root_id: string;
  direction: "upstream" | "downstream";
  edge_types: EdgeType[];
  depth_limit: number | null;
  nodes: NodeRef[];
  edges: Edge[];
  truncated: boolean;
}

export interface RunListItem {
  run: Run;
  event_count: number;
  validation: "passed" | "failed" | null;
  pending_controls: number;
  remote: RemoteSource | null;
}

export interface RunControl {
  control_id: string;
  run_id: string;
  kind: "message" | "stop";
  text: string | null;
  created_at: string;
  delivered_at: string | null;
  delivered_event_id: string | null;
}

export interface LauncherInfo {
  name: string;
  description: string;
}

export interface ForkResult {
  run_id: string;
  parent_run_id: string;
  checkpoint_id: string;
  workspace_path: string;
  instruction: string | null;
  status: RunStatus;
  error: string | null;
  mode: "local" | "worker";
  job_id: string | null;
}

// ---------------------------------------------------------------- agents

export interface Me {
  name: string;
  mode: "single-user" | "accounts";
  user_id: string | null;
  email: string | null;
}

export interface Agent {
  agent_id: string;
  name: string;
  project_id: string;
  description: string;
  created_at: string;
  owner_id: string | null;
}

export interface ApiKeyInfo {
  key_id: string;
  project_id: string;
  name: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface WorkerStatus {
  online: boolean;
  worker: string | null;
  last_seen_at: string | null;
}

export interface AgentSummary {
  agent: Agent;
  /** waiting: no run yet · connected: has runs · live: a run is in progress */
  status: "waiting" | "connected" | "live";
  run_count: number;
  live_runs: number;
  last_run_at: string | null;
  active_key: ApiKeyInfo | null;
  worker: WorkerStatus;
}

export interface CreatedAgent {
  summary: AgentSummary;
  /** the full API key: returned once, never again */
  api_key: string;
}

export interface DeletedAgent {
  agent_id: string;
  project_id: string;
  run_ids: string[];
}

export interface SetupInfo {
  project_id: string;
  /** where remote agents send runs; null if this server was started without the ingest API */
  ingest_url: string | null;
  install: { label: string; command: string }[];
  worker_command: string;
}

export interface AgentDetail {
  summary: AgentSummary;
  setup: SetupInfo;
}

export interface ForkJob {
  job_id: string;
  project_id: string;
  checkpoint_id: string;
  parent_run_id: string;
  run_id: string;
  adapter_name: string;
  instruction: string | null;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  created_at: string;
  claimed_at: string | null;
  finished_at: string | null;
  worker: string | null;
  error: string | null;
}

export interface ForkJobView {
  job: ForkJob;
  worker_online: boolean;
  run_started: boolean;
}

export interface DiagnosisJob {
  run_id: string;
  status: "running" | "done" | "failed";
  model: string;
  started_at: string;
  finished_at: string | null;
  root_cause_event_id: string | null;
  explanation: string | null;
  evidence_event_ids: string[];
  confidence: "low" | "medium" | "high" | null;
  recommended_checkpoint_id: string | null;
  suggested_instruction: string | null;
  cost_usd: number | null;
  tool_calls: number | null;
  error: string | null;
}

export interface ComparisonStep {
  event_id: string;
  sequence_number: number;
  type: string;
  name: string;
  status: string;
  summary: string;
}

export interface ComparisonOutcome {
  run_id: string;
  status: string;
  passed: boolean | null;
  validation_event_id: string | null;
  model_calls: number;
  steps: ComparisonStep[];
}

export interface RunComparison {
  run_id: string;
  parent_run_id: string;
  checkpoint_id: string;
  fork_sequence_number: number;
  instruction: string | null;
  original: ComparisonOutcome;
  fork: ComparisonOutcome;
  files: { path: string; change: "different" | "only_original" | "only_fork"; diff: string }[];
}
