import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useAuth } from "../auth";
import { setDevUser, tabLink } from "../devUser";

interface Persona {
  username: string;
  name: string;
  role: string;
  role_label: string;
}

const initials = (name: string) =>
  name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join("") || "?";

// Replaces the user menu while the backend has no sign-in (AUTH_MODE=open, development only).
// Each browser tab acts as its own account: pick "Use in this tab", or open someone in a new tab.
export default function DevSwitcher() {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [people, setPeople] = useState<Persona[]>([]);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    api.devPersonas().then(setPeople).catch(() => setPeople([]));
    const outside = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  const useHere = (username: string) => {
    setDevUser(username);
    window.location.assign("/"); // a clean reload so no screen keeps the previous account's data
  };

  return (
    <div className="usermenu" ref={root}>
      <button
        type="button"
        className="user-chip user-btn"
        aria-haspopup="true"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="avatar" aria-hidden="true">
          {initials(user.name)}
        </span>
        <span className="name">{user.name}</span>
        <span className="dev-tag">{user.role_label}</span>
      </button>
      {open && (
        <div className="menu-panel dev-panel" role="menu">
          <div className="menu-head">
            <strong>Test as another person</strong>
            <span className="muted small-text">
              No sign-in in development. Every tab acts as its own account, so open each role in its own tab.
            </span>
          </div>
          {people.map((p) => (
            <div key={p.username} className={`dev-row${p.username === user.username ? " current" : ""}`}>
              <button type="button" role="menuitem" onClick={() => useHere(p.username)}>
                <strong>{p.name}</strong>
                <span className="muted small-text">{p.role_label}</span>
              </button>
              <a href={tabLink(p.username)} target="_blank" rel="noopener" aria-label={`Open ${p.name} in a new tab`} title="Open in a new tab">
                ↗
              </a>
            </div>
          ))}
          {people.length === 0 && <p className="muted small-text pad-sm">Loading accounts...</p>}
        </div>
      )}
    </div>
  );
}
