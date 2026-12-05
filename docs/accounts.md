# Accounts and Supabase persistence

With accounts on, people sign in to the dashboard (email and password, through Supabase Auth). Each user sees only their own agents, runs and logs. The data is stored in the project's Supabase Postgres database.

## How it fits together

```text
browser (Next.js)                     AgenTrace server (FastAPI)                Supabase
┌────────────────────┐  Bearer JWT   ┌───────────────────────────┐  SQL     ┌────────────────────────┐
│ sign in (supabase- ├──────────────►│ server/auth.py: verify    ├─────────►│ Postgres, schema       │
│ js) → session      │               │ server/access.py: owner   │          │ `agentrace` (RLS on)   │
│ every API call     │               │ checks on every route     │          │ auth.users (accounts)  │
└────────┬───────────┘               └─────────────┬─────────────┘          └────────────────────────┘
         │ sign-up / sign-in                       │ file contents
         └────────────► Supabase Auth              ▼
                                         $AGENTRACE_HOME/blobs (local disk)
```

- **Sign-in.** The dashboard uses `@supabase/supabase-js` and sends the session's access token to the API. `server/auth.py` verifies the token against the project's published signing keys (`/auth/v1/.well-known/jwks.json`, ES256), then checks the audience (`authenticated`), issuer and expiry. No secret is shared with the server.
- **Isolation.** Runs, agents and API keys have an `owner_id`. Every route that takes an id checks it in `server/access.py`. An id that belongs to someone else gets the same 404 as one that doesn't exist. Lists are filtered by owner.
- **Who owns a run.** A run started from the dashboard (launch, demo, fork) belongs to the signed-in user. A run sent with an agent's API key belongs to that agent's owner. A fork belongs to its parent's owner. This travels as context (`storage/ownership.py`), so the tracer and sinks stay unaware of users.
- **The database.** The Python server is the only client of the `agentrace` schema, which the Supabase Data API doesn't expose. RLS is enabled on every table with no policies, so the `anon` and `authenticated` roles can read nothing even if the schema is exposed later. The server connects as `postgres`.
- **File contents** (snapshots of workspace files) stay content-addressed on the server's disk, under `$AGENTRACE_HOME/blobs`.

## Schema

`supabase/migrations/20261205000000_agentrace_accounts.sql` (already applied to project `vpiedcoccvjgaoozvahb`):

| Table | What | Owner |
|---|---|---|
| `profiles` | email and display name for each account, created by a trigger on `auth.users` | `user_id` |
| `agents` | the user's agents (name, project id, description) | `owner_id` |
| `api_keys` | sha256 of each agent's API key, plus last used and revoked times | `owner_id` |
| `runs` | one row per execution; forks reference their parent | `owner_id` |
| `events` | model calls, tool calls, validations, steering messages (the agent logs), with inputs and outputs as `jsonb` | via `run_id` |
| `artifact_versions` | each observed version of each workspace file | via `run_id` |
| `edges` | typed dependency edges (READ_FROM, WROTE, …) with evidence | via `run_id` |
| `checkpoints` | agent state and workspace manifest before a step (for forks) | via `run_id` |
| `run_controls` | steering messages and stop requests sent to a running agent | via `run_id` |
| `run_sources` | which API key sent a run | via `run_id` |
| `fork_jobs`, `worker_heartbeats` | forks of remote runs, run by a worker on the agent's machine | via project |

Deleting a run deletes everything recorded for it (`on delete cascade`). Deleting a user in Supabase deletes everything they own.

## Setup

1. **Server** (`.env` in the directory where you run `agentrace serve`):

   ```bash
   AGENTRACE_SUPABASE_URL=https://vpiedcoccvjgaoozvahb.supabase.co
   AGENTRACE_DATABASE_URL=postgresql://postgres.vpiedcoccvjgaoozvahb:<db-password>@aws-0-<region>.pooler.supabase.com:5432/postgres
   ```

   Copy the connection string from the Supabase dashboard (**Connect** → **Session pooler**). The direct connection (`db.<ref>.supabase.co`) is IPv6-only unless the IPv4 add-on is enabled. Don't use the transaction pooler (port 6543).

   ```bash
   pip install -e ".[server,postgres]"
   agentrace serve          # prints "Accounts: on" and "Database: Postgres …"
   ```

2. **Dashboard** (`frontend/.env.local`, already created):

   ```bash
   NEXT_PUBLIC_SUPABASE_URL=https://vpiedcoccvjgaoozvahb.supabase.co
   NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=sb_publishable_...
   ```

3. **Supabase Auth settings** (dashboard → Authentication):
   - **URL Configuration:** set the Site URL to where the dashboard runs (`http://localhost:3000` locally). Add it under Redirect URLs too, so confirmation links come back to the page that started sign-up.
   - **Emails:** Supabase's built-in email service only delivers to members of your Supabase organization, with a low hourly limit. For other people to sign up, configure custom SMTP (Authentication → Emails → SMTP settings). For a private test, you can instead turn off **Confirm email** (Sign In / Providers → Email).

4. **Your existing local data:** sign up in the dashboard, then copy `~/.agentrace/agentrace.db` into your account:

   ```bash
   agentrace import-local --user you@example.com
   ```

   This copies agents, API keys (existing agents keep working), runs and their events, files, edges, checkpoints and controls. Running it again copies only what's new. File contents stay in `~/.agentrace/blobs`, which the server reads when `AGENTRACE_HOME` is unchanged.

Without `AGENTRACE_SUPABASE_URL`, nothing changes: the server is single-user over SQLite, as before. Accounts also work over SQLite (sign-in plus per-user isolation, data in the local file), but the Postgres database needs accounts.

## Notes and limits

- `agentrace gc` keeps file snapshots that runs in the Postgres database still use (it reads `AGENTRACE_DATABASE_URL`).
- CLI commands that read runs (`runs`, `delete-run`, `fork`, `keys`) still use the local SQLite store. With accounts, manage agents, keys and runs in the dashboard.
- The live-run stream and file downloads accept the token as `?access_token=`, because EventSource and links can't send headers. Only those two GET routes accept it.
- File snapshots are deduplicated across users, so the ingest API's "which of these do you already have?" check could tell a user that someone uploaded a file with exactly the same contents. To learn anything, they would have to guess the exact contents.
- Every query is a network round trip to Supabase. Recording a server-side fork, or applying a large ingest batch, takes noticeably longer than over SQLite.
- To run the test suite on Postgres, set `AGENTRACE_TEST_DATABASE_URL` to a database where you can create schemas. Each run uses a throwaway schema built from the migration (`tests/postgres_schema.py`) and drops it at the end.
