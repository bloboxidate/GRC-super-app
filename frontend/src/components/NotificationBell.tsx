import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { timeAgo } from "../lib/format";
import type { AppNotification } from "../types";

export default function NotificationBell() {
  const [data, setData] = useState<{ items: AppNotification[]; unread_count: number } | null>(null);
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();

  const load = useCallback(() => {
    api.notifications().then(setData).catch(() => undefined);
  }, []);

  useEffect(() => {
    load();
    const t = window.setInterval(load, 60_000);
    return () => window.clearInterval(t);
  }, [load]);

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

  const unread = data?.unread_count ?? 0;

  const openOne = async (n: AppNotification) => {
    setOpen(false);
    if (!n.read_at) await api.markRead(n.id).catch(() => undefined);
    load();
    if (n.request_id) navigate(`/requests/${n.request_id}`);
  };

  const readAll = async () => {
    await api.markAllRead().catch(() => undefined);
    load();
  };

  return (
    <div className="bell" ref={root}>
      <button
        type="button"
        className="bell-btn"
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        aria-haspopup="true"
        onClick={() => {
          setOpen((o) => !o);
          load();
        }}
      >
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M6 9a6 6 0 0 1 12 0c0 6 2.5 7.5 2.5 7.5h-17S6 15 6 9z" />
          <path d="M10 20a2 2 0 0 0 4 0" />
        </svg>
        {unread > 0 && <span className="bell-count">{unread > 9 ? "9+" : unread}</span>}
      </button>
      {open && (
        <div className="bell-panel" role="region" aria-label="Notifications">
          <div className="bell-head">
            <strong>Notifications</strong>
            {unread > 0 && (
              <button type="button" className="link-btn" onClick={readAll}>
                Mark all read
              </button>
            )}
          </div>
          <ul>
            {data?.items.length === 0 && <li className="bell-empty">You are all caught up.</li>}
            {data?.items.map((n) => (
              <li key={n.id}>
                <button type="button" className={`bell-item ${n.read_at ? "" : "unread"}`} onClick={() => openOne(n)}>
                  <span className="bell-title">{n.title}</span>
                  <span className="bell-body">{n.body}</span>
                  <span className="muted small-text">{timeAgo(n.created_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
