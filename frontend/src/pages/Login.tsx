import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import HeroArt from "../components/HeroArt";
import { keycloakActive, keycloakLogin, keycloakLogout } from "../keycloak";
import type { User } from "../types";

const Art = () => (
  <aside className="login-art">
    <HeroArt swoop={false} />
    <div className="login-art-text">
      <span className="brand-mark big" aria-hidden="true">SP</span>
      <h1>Assign me a SPOC</h1>
      <p>Request access, and work with one person who sees it through.</p>
    </div>
  </aside>
);

// With Keycloak you only land here when something went wrong after signing in (the app refused you, or the
// server could not be reached): signing in is the realm's page, not a form of ours.
function KeycloakSignIn({ notice }: { notice?: string }) {
  return (
    <div className="login">
      <Art />
      <main className="login-panel">
        <div className="login-card">
          <h2>Sign in</h2>
          <p className="muted">You sign in with your company account.</p>
          {notice && (
            <p className="banner info" role="status">
              {notice}
            </p>
          )}
          <button className="btn" type="button" onClick={keycloakLogin}>
            Sign in
          </button>
          <button className="link-btn" type="button" onClick={keycloakLogout}>
            Sign out of the company account
          </button>
        </div>
      </main>
    </div>
  );
}

// The sign-in page of the built-in login (AUTH_MODE=local).
export default function Login(props: { notice?: string; onSignedIn: (user: User) => void }) {
  return keycloakActive() ? <KeycloakSignIn notice={props.notice} /> : <PasswordLogin {...props} />;
}

function PasswordLogin({ notice, onSignedIn }: { notice?: string; onSignedIn: (user: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onSignedIn(await api.login(username.trim(), password));
    } catch (err) {
      setError(err instanceof ApiError ? err.messages.join(" ") : "Could not reach the server. Try again.");
      setPassword("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login">
      <Art />
      <main className="login-panel">
        <form onSubmit={submit} className="login-card">
          <h2>Sign in</h2>
          <p className="muted">Use the account your manager created for you.</p>
          {notice && !error && (
            <p className="banner info" role="status">
              {notice}
            </p>
          )}
          {error && (
            <p className="banner error" role="alert">
              {error}
            </p>
          )}
          <label className="field">
            <span className="label">Username</span>
            <input
              autoFocus
              required
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </label>
          <label className="field">
            <span className="label">Password</span>
            <span className="password-wrap">
              <input
                required
                type={show ? "text" : "password"}
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <button type="button" className="link-btn" onClick={() => setShow((s) => !s)} aria-pressed={show}>
                {show ? "Hide" : "Show"}
              </button>
            </span>
          </label>
          <button className="btn" type="submit" disabled={busy || !username.trim() || !password}>
            {busy ? "Signing in..." : "Sign in"}
          </button>
          <p className="hint">Forgot your password? Ask a demand manager or manager to reset it.</p>
        </form>
      </main>
    </div>
  );
}
