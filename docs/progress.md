# AgenTrace — Implementation Progress

This file lets a fresh session resume development without prior conversation history.

## Completed milestones

| # | Milestone | Commit |
|---|-----------|--------|
| 1 | Project structure and dev configuration | 0e6a616 |
| 2 | Core data models (`models.py`) | be09f53 |
| 3 | SQLite persistence (`storage/database.py`) | c775d79 |
| 4 | Content-addressed blob store + `Store` home layout | feeff08 |
| 5 | Workspace scanning, safe paths, manifest diff (`core/artifacts.py`) | 5e11932 |
| 6 | SDK tracer: events, workspace diffs, reads/writes, context edges, subagents, checkpoints | (this commit) |

## Current milestone

7. Dependency graph + query functions.

## Remaining milestones (MVP 0)

7. Dependency graph + queries (`core/graph.py`, `core/queries.py`)
8. Checkpoint restoration + branching (`core/checkpoints.py`, `core/replay.py`)
9. Deterministic demo agent
10. Backend API
11. Frontend dashboard
12. LLM debugging tools
13. End-to-end tests + docs

## Architectural decisions

- **IDs** are prefixed (`run_`, `evt_`, `art_`, `ckpt_`, `edge_`) so the graph engine can tell node kinds apart.
- **Edges point producer → consumer** and carry `metadata.evidence` (`workspace_diff`, `declared_read`, `declared_write`, `loop_convention`, `explicit`, `checkpoint_restore`, `event_order`).
- **Writes are observed** by full workspace scans before/after each tool/validation event; **reads are declared only** (`record_read`). Changes between events are recorded with `produced_by_event_id = None` (unattributed).
- `record_read` stores the blob at read time and links the exact version read by content hash.
- `record_write` on unchanged content creates a `REWRITTEN` version (same hash, different provenance).
- **Context edges** (`INVOKED`, `TOOL_RESULT`) follow an agent-loop convention: a top-level tool is invoked by the agent's latest model call; its result is consumed by the agent's next model call. They're labelled `loop_convention`, and excluded from default slices because in accumulating-context loops they connect every event to every earlier one.
- Added edge types beyond the spec: `INVOKED` (model → tool it requested) and `RESTORED_FROM` (parent-run version → restored copy in a fork).
- **Checkpoints** (position `before`) are captured before every top-level tool call of the root agent: JSON adapter state + workspace manifest (path → hash, size, mode, artifact_version_id).
- Symlinks are never followed; default ignores cover VCS, venvs, node_modules, caches and secret-like files.
- Runtime data lives in `AGENTRACE_HOME` (default `~/.agentrace`): `agentrace.db`, `blobs/`, `workspaces/`.

## Known limitations

- Every tracked event re-hashes the whole workspace (O(bytes) per tool call).
- Context edges are a convention, not observed data flow.
- Synchronous, single-threaded, one active run per tracer.

## Test results

- Milestone 6: `pytest` → 35 passed.
