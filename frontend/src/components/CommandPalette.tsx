import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import type { SearchHit } from "../types";
import StatusBadge from "./StatusBadge";

const isTyping = (el: EventTarget | null) => {
  const node = el as HTMLElement | null;
  if (!node) return false;
  const tag = node.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || node.isContentEditable;
};

// Ctrl+K (or Cmd+K, or "/" outside a text field) opens a search over the requests this person may open.
// The server applies the same visibility rule as the request page, so results never show what a click would refuse.
export default function CommandPalette() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [active, setActive] = useState(0);
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");
  const opener = useRef<Element | null>(null);
  const latest = useRef(0);

  const close = useCallback(() => {
    setOpen(false);
    setQ("");
    setHits([]);
    setState("idle");
    (opener.current as HTMLElement | null)?.focus?.();
  }, []);

  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        opener.current = document.activeElement;
        setOpen((o) => !o);
      } else if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey && !isTyping(e.target)) {
        e.preventDefault();
        opener.current = document.activeElement;
        setOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!open) return;
    const term = q.trim();
    if (term.length < 2) {
      setHits([]);
      setState("idle");
      return;
    }
    const id = ++latest.current;
    setState("loading");
    const t = window.setTimeout(() => {
      api
        .search(term)
        .then((r) => {
          if (id !== latest.current) return; // a newer search is already under way
          setHits(r.hits);
          setActive(0);
          setState("idle");
        })
        .catch(() => id === latest.current && setState("error"));
    }, 180);
    return () => window.clearTimeout(t);
  }, [q, open]);

  const go = (hit: SearchHit) => {
    close();
    navigate(`/requests/${hit.id}`);
  };

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      close();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => Math.min(a + 1, Math.max(hits.length - 1, 0)));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter" && hits[active]) {
      e.preventDefault();
      go(hits[active]);
    } else if (e.key === "Tab") {
      e.preventDefault(); // the input is the only stop inside the palette
    }
  };

  const message =
    q.trim().length < 2
      ? "Type at least 2 characters. Search by reference, name, requester, project number, IP address or service."
      : state === "loading"
        ? "Searching..."
        : state === "error"
          ? "Search isn't available right now."
          : hits.length === 0
            ? "No requests match."
            : null;

  return (
    <>
      <button
        type="button"
        className="search-btn"
        aria-label="Search requests (Ctrl+K)"
        onClick={() => {
          opener.current = document.activeElement;
          setOpen(true);
        }}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <circle cx="11" cy="11" r="7" />
          <path d="M21 21l-4.3-4.3" />
        </svg>
        <span className="search-label">Search</span>
        <kbd>Ctrl K</kbd>
      </button>

      {open && (
        <div className="modal-backdrop palette-backdrop" onMouseDown={close}>
          <div className="palette" role="dialog" aria-modal="true" aria-label="Search requests" onMouseDown={(e) => e.stopPropagation()}>
            <input
              autoFocus
              role="combobox"
              aria-expanded={hits.length > 0}
              aria-controls="palette-results"
              aria-activedescendant={hits[active] ? `palette-hit-${hits[active].id}` : undefined}
              aria-autocomplete="list"
              placeholder="Search requests..."
              value={q}
              maxLength={100}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={onKeyDown}
            />
            <ul id="palette-results" role="listbox" aria-label="Results">
              {hits.map((h, i) => (
                <li
                  key={h.id}
                  id={`palette-hit-${h.id}`}
                  role="option"
                  aria-selected={i === active}
                  className={i === active ? "active" : ""}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => go(h)}
                >
                  <div className="hit-top">
                    <strong>{h.request_ref}</strong>
                    <StatusBadge status={h.status} label={h.status_label} />
                    {h.project_no != null && <span className="chip">Project #{h.project_no}</span>}
                    {h.demand && <span className="chip">{h.demand}</span>}
                  </div>
                  <div className="hit-name">{h.request_name}</div>
                  <div className="muted small-text">
                    {h.requester_name}
                    {h.assigned_to ? ` · SPOC ${h.assigned_to}` : " · not assigned"}
                    {h.matched ? ` · matched ${h.matched}` : ""}
                  </div>
                </li>
              ))}
            </ul>
            {message && (
              <p className="palette-note" role="status">
                {message}
              </p>
            )}
            <p className="palette-foot muted small-text">
              <kbd>↑</kbd> <kbd>↓</kbd> to move, <kbd>Enter</kbd> to open, <kbd>Esc</kbd> to close
            </p>
          </div>
        </div>
      )}
    </>
  );
}
