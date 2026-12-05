import { createClient, type SupabaseClient } from "@supabase/supabase-js";

/**
 * Accounts: the dashboard signs people in with Supabase Auth and sends the session's access token
 * to the AgenTrace API, which checks it and shows each user only their own agents and runs.
 *
 * Set NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY (frontend/.env.local) to turn
 * accounts on; the API needs AGENTRACE_SUPABASE_URL for the same project. Without them the dashboard
 * is single-user, as before.
 */
const url = process.env.NEXT_PUBLIC_SUPABASE_URL ?? "";
const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ?? "";

export const authEnabled = Boolean(url && key);

export const supabase: SupabaseClient | null = authEnabled
  ? createClient(url, key, { auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true } })
  : null;
