import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth";
import { keycloakAccountUrl } from "../keycloak";

const initials = (name: string) =>
  name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join("") || "?";

export default function UserMenu() {
  const { user, signOut } = useAuth();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const accountUrl = keycloakAccountUrl(); // with Keycloak, passwords and profile live in its account page

  useEffect(() => {
    if (!open) return;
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
      </button>
      {open && (
        <div className="menu-panel" role="menu">
          <div className="menu-head">
            <strong>{user.name}</strong>
            <span className="muted small-text">{user.role_label}</span>
            <span className="muted small-text">{user.email}</span>
          </div>
          {accountUrl ? (
            <a role="menuitem" href={accountUrl}>
              Account settings
            </a>
          ) : (
            <Link role="menuitem" to="/account/password" onClick={() => setOpen(false)}>
              Change password
            </Link>
          )}
          <button type="button" role="menuitem" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}
