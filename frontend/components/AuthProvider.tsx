"use client";

import type { Session } from "@supabase/supabase-js";
import { createContext, useContext, useEffect, useState } from "react";
import { setAccessToken } from "@/lib/api";
import { authEnabled, supabase } from "@/lib/supabase";
import { Logo } from "./shell";

interface AuthState {
  enabled: boolean;
  session: Session | null;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthState>({ enabled: false, session: null, signOut: async () => {} });

export function useAuth(): AuthState {
  return useContext(AuthContext);
}

/**
 * With accounts on, shows the sign-in screen until there is a session, then the app. The page the
 * person opened stays in the address bar, so they land on it once signed in.
 */
export default function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [ready, setReady] = useState(!authEnabled);

  useEffect(() => {
    if (!supabase) return;
    supabase.auth.getSession().then(({ data }) => {
      setSession(data.session);
      setAccessToken(data.session?.access_token ?? null);
      setReady(true);
    });
    const { data } = supabase.auth.onAuthStateChange((_event, next) => {
      setSession(next);
      setAccessToken(next?.access_token ?? null);
    });
    return () => data.subscription.unsubscribe();
  }, []);

  const signOut = async () => {
    await supabase?.auth.signOut();
  };

  let body: React.ReactNode = children;
  if (!ready) body = <div className="h-screen bg-zinc-50" />;
  else if (authEnabled && !session) body = <SignIn />;
  return <AuthContext.Provider value={{ enabled: authEnabled, session, signOut }}>{body}</AuthContext.Provider>;
}

const input =
  "mt-1 block w-full rounded-md border border-zinc-200 px-2.5 py-1.5 text-[13px] font-normal placeholder:text-zinc-400 focus:border-indigo-300 focus:outline-none focus:ring-2 focus:ring-indigo-500/15";

function SignIn() {
  const [mode, setMode] = useState<"signin" | "signup">("signin");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!supabase) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (mode === "signin") {
        const { error } = await supabase.auth.signInWithPassword({ email: email.trim(), password });
        if (error) throw error;
      } else {
        const { data, error } = await supabase.auth.signUp({
          email: email.trim(),
          password,
          options: { data: { display_name: name.trim() || undefined }, emailRedirectTo: window.location.href },
        });
        if (error) throw error;
        if (!data.session) {
          setNotice(`We sent a confirmation link to ${email.trim()}. Open it to finish creating your account.`);
          setMode("signin");
        }
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const signup = mode === "signup";
  return (
    <div className="flex min-h-screen items-center justify-center bg-zinc-50 px-4">
      <div className="w-[380px] max-w-full">
        <div className="mb-6 flex items-center justify-center gap-2 text-[15px] font-semibold tracking-tight text-zinc-900">
          <Logo size={26} />
          AgenTrace
        </div>
        <form onSubmit={submit} className="rounded-lg border border-zinc-200 bg-white p-6 shadow-sm">
          <h1 className="text-[15px] font-semibold">{signup ? "Create your account" : "Sign in"}</h1>
          <p className="mt-1 text-[12.5px] text-zinc-500">
            {signup
              ? "Your agents, their runs and their logs are private to your account."
              : "See your agents, their runs and where they went wrong."}
          </p>
          {signup && (
            <label className="mt-4 block text-[12px] font-medium text-zinc-700">
              Name <span className="font-normal text-zinc-400">(optional)</span>
              <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={80} className={input} />
            </label>
          )}
          <label className="mt-4 block text-[12px] font-medium text-zinc-700">
            Email
            <input
              type="email"
              required
              autoFocus
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              placeholder="you@example.com"
              className={input}
            />
          </label>
          <label className="mt-3 block text-[12px] font-medium text-zinc-700">
            Password
            <input
              type="password"
              required
              minLength={signup ? 8 : undefined}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={signup ? "new-password" : "current-password"}
              placeholder={signup ? "At least 8 characters" : ""}
              className={input}
            />
          </label>
          {error && <div className="mt-3 rounded bg-red-50 px-2.5 py-1.5 text-[12px] text-red-700">{error}</div>}
          {notice && <div className="mt-3 rounded bg-emerald-50 px-2.5 py-1.5 text-[12px] text-emerald-800">{notice}</div>}
          <button
            type="submit"
            disabled={busy}
            className="mt-4 w-full rounded bg-zinc-900 px-3 py-2 text-[13px] font-medium text-white hover:bg-zinc-700 disabled:opacity-40"
          >
            {busy ? (signup ? "Creating account…" : "Signing in…") : signup ? "Create account" : "Sign in"}
          </button>
        </form>
        <p className="mt-4 text-center text-[12.5px] text-zinc-500">
          {signup ? "Already have an account? " : "New to AgenTrace? "}
          <button
            type="button"
            onClick={() => {
              setMode(signup ? "signin" : "signup");
              setError(null);
            }}
            className="font-medium text-zinc-900 underline-offset-2 hover:underline"
          >
            {signup ? "Sign in" : "Create an account"}
          </button>
        </p>
      </div>
    </div>
  );
}
