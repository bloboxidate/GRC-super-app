import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import type { User } from "../types";

interface Props {
  user: User;
  /** True on first sign-in with a temporary password: nothing else is reachable until it is changed. */
  forced?: boolean;
  onDone: () => void | Promise<void>;
  onSignOut?: () => void;
}

export default function ChangePassword({ user, forced, onDone, onSignOut }: Props) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (next !== again) {
      setError("The new passwords don't match.");
      return;
    }
    setBusy(true);
    try {
      await api.changePassword(current, next);
      setSaved(true);
      setCurrent("");
      setNext("");
      setAgain("");
      await onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.messages.join(" ") : (err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const form = (
    <form onSubmit={submit} className="login-card">
      <h2>{forced ? "Choose your own password" : "Change password"}</h2>
      <p className="muted">
        {forced
          ? `Hi ${user.name}. You signed in with a temporary password. Set a new one to continue.`
          : "Changing it signs you out on your other devices."}
      </p>
      {saved && !forced && (
        <p className="banner success" role="status">
          Password changed.
        </p>
      )}
      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}
      <label className="field">
        <span className="label">{forced ? "Temporary password" : "Current password"}</span>
        <input required type="password" autoComplete="current-password" autoFocus value={current} onChange={(e) => setCurrent(e.target.value)} />
      </label>
      <label className="field">
        <span className="label">New password</span>
        <input required type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
        <span className="hint">At least 10 characters, with a letter and a digit.</span>
      </label>
      <label className="field">
        <span className="label">Repeat the new password</span>
        <input required type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
      </label>
      <div className="actions-row">
        <button className="btn" type="submit" disabled={busy}>
          {busy ? "Saving..." : "Save password"}
        </button>
        {forced && onSignOut && (
          <button type="button" className="link-btn" onClick={onSignOut}>
            Sign out
          </button>
        )}
      </div>
    </form>
  );

  return forced ? <main className="login-solo">{form}</main> : <main className="container narrow">{form}</main>;
}
