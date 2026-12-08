import { FormEvent, useState } from "react";
import type { WorkspaceDTO } from "@connect/shared-types";
import { apiClient, ApiError } from "../lib/api";
import { useAppStore, type ThemeMode } from "../stores/appStore";

interface AuthScreenProps {
  workspaces: WorkspaceDTO[];
  workspacesLoading: boolean;
  workspacesError: string | null;
  onRetryWorkspaces: () => void;
}

const DEMO_ACCOUNTS = [
  { label: "Alice (Owner · acme)", slug: "acme", email: "alice@connect.local", password: "password123!" },
  { label: "Bob (Admin · acme)", slug: "acme", email: "bob@connect.local", password: "password123!" },
  { label: "Carol (Member · acme)", slug: "acme", email: "carol@connect.local", password: "password123!" },
  { label: "Dave (Guest · acme)", slug: "acme", email: "dave@connect.local", password: "password123!" },
  { label: "Bob (Owner · globex)", slug: "globex", email: "bob@connect.local", password: "password123!" },
  { label: "Carol (Admin · globex)", slug: "globex", email: "carol@connect.local", password: "password123!" },
  { label: "Alice (Member · globex)", slug: "globex", email: "alice@connect.local", password: "password123!" },
  { label: "Dave (Guest · globex)", slug: "globex", email: "dave@connect.local", password: "password123!" },
] as const;

export function AuthScreen({
  workspaces,
  workspacesLoading,
  workspacesError,
  onRetryWorkspaces,
}: AuthScreenProps) {
  const { setSession, theme, setTheme } = useAppStore();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [slug, setSlug] = useState("acme");
  const [email, setEmail] = useState("alice@connect.local");
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("password123!");
  const [inviteCode, setInviteCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const performLogin = async (targetSlug: string, targetEmail: string, targetPassword: string) => {
    setSubmitting(true);
    setError(null);
    try {
      const res = await apiClient.login(targetSlug, {
        email: targetEmail,
        password: targetPassword,
      });
      setSession({
        accessToken: res.access_token,
        workspaceSlug: targetSlug,
        workspaceId: res.membership.workspace_id,
        user: res.user,
        membership: res.membership,
      });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Unable to sign in. Check API status.");
    } finally {
      setSubmitting(false);
    }
  };

  const performDemoLogin = async (
    targetSlug: string,
    options?: { email?: string; role?: "owner" | "admin" | "member" | "guest" }
  ) => {
    setSubmitting(true);
    setError(null);
    try {
      const res = await apiClient.demoLogin(targetSlug, {
        workspace_slug: targetSlug,
        email: options?.email,
        role: options?.role,
      });
      setSession({
        accessToken: res.access_token,
        workspaceSlug: targetSlug,
        workspaceId: res.membership.workspace_id,
        user: res.user,
        membership: res.membership,
      });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Demo login failed. Check API status.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (mode === "login") {
      await performLogin(slug.trim().toLowerCase(), email.trim(), password);
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const normalizedSlug = slug.trim().toLowerCase();
      await apiClient.register(
        {
          email: email.trim(),
          username: username.trim(),
          display_name: displayName.trim(),
          password,
          invite_code: inviteCode.trim() || undefined,
        },
        normalizedSlug
      );
      if (inviteCode.trim()) {
        await performLogin(normalizedSlug, email.trim(), password);
      } else {
        setMode("login");
        setError("Account created. Enter an invite link or ask a workspace owner to invite you.");
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Registration failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="auth-topbar">
        <span className="auth-brand">Connect</span>
        <select
          className="theme-select"
          value={theme}
          onChange={(e) => setTheme(e.target.value as ThemeMode)}
          aria-label="Color theme"
        >
          <option value="system">Theme: System</option>
          <option value="light">Theme: Light</option>
          <option value="dark">Theme: Dark</option>
        </select>
      </div>

      <main id="main-content" className="auth-card" tabIndex={-1}>
        <h1 className="auth-title">
          {mode === "login" ? "Sign in to Connect" : "Create your account"}
        </h1>
        <p className="auth-subtitle">
          Multi-tenant workspace messaging with real-time Pub/Sub sync.
        </p>

        {workspacesError && (
          <div className="pane-error" role="alert">
            <span>Could not load workspaces: {workspacesError}</span>
            <button type="button" className="btn-secondary" onClick={onRetryWorkspaces}>
              Retry
            </button>
          </div>
        )}

        <div className="demo-box">
          <div className="demo-box-header">
            <span className="demo-label">Seeded Sandbox</span>
            <button
              type="button"
              className="btn-demo"
              disabled={submitting}
              onClick={() => void performDemoLogin("acme", { email: "alice@connect.local" })}
            >
              {submitting ? "Signing in..." : "Demo Login (Alice · acme)"}
            </button>
          </div>
          <div className="demo-pills" role="group" aria-label="Seeded demo accounts">
            {DEMO_ACCOUNTS.map((acct) => (
              <button
                key={`${acct.slug}-${acct.email}`}
                type="button"
                className="demo-pill"
                disabled={submitting}
                onClick={() => {
                  setMode("login");
                  setSlug(acct.slug);
                  setEmail(acct.email);
                  setPassword(acct.password);
                  void performDemoLogin(acct.slug, { email: acct.email });
                }}
              >
                {acct.label}
              </button>
            ))}
          </div>
        </div>

        <form className="auth-form" onSubmit={handleSubmit}>
          <label className="field-label">
            Workspace
            {workspacesLoading ? (
              <div className="skeleton-line skeleton-input" aria-hidden="true" />
            ) : workspaces.length > 0 ? (
              <select
                className="field-input"
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
              >
                {workspaces.map((ws) => (
                  <option key={ws.id} value={ws.slug}>
                    {ws.name} ({ws.slug})
                  </option>
                ))}
              </select>
            ) : (
              <input
                className="field-input"
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
                placeholder="acme"
                required
              />
            )}
          </label>

          <label className="field-label">
            Email
            <input
              type="email"
              className="field-input"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </label>

          {mode === "register" && (
            <>
              <label className="field-label">
                Username
                <input
                  className="field-input"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  required
                />
              </label>
              <label className="field-label">
                Display name
                <input
                  className="field-input"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  required
                />
              </label>
              <label className="field-label">
                Invite code (optional)
                <input
                  className="field-input"
                  value={inviteCode}
                  onChange={(e) => setInviteCode(e.target.value)}
                  placeholder="Paste workspace invite code"
                />
              </label>
            </>
          )}

          <label className="field-label">
            Password
            <input
              type="password"
              className="field-input"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              minLength={8}
              required
            />
          </label>

          {error && (
            <div className="pane-error" role="alert">
              {error}
            </div>
          )}

          <button type="submit" className="btn-primary" disabled={submitting}>
            {submitting
              ? "Please wait..."
              : mode === "login"
                ? "Sign In"
                : "Create Account"}
          </button>
        </form>

        <div className="auth-footer">
          {mode === "login" ? (
            <button
              type="button"
              className="link-button"
              onClick={() => {
                setMode("register");
                setError(null);
              }}
            >
              Need an account? Register with an invite
            </button>
          ) : (
            <button
              type="button"
              className="link-button"
              onClick={() => {
                setMode("login");
                setError(null);
              }}
            >
              Already have an account? Sign in
            </button>
          )}
        </div>
      </main>
    </div>
  );
}
