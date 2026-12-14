import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import Assessment from "../components/Assessment";
import Attachments from "../components/Attachments";
import HeroArt from "../components/HeroArt";
import LabelPanel from "../components/LabelPanel";
import RequestView from "../components/RequestView";
import SlaChip from "../components/SlaChip";
import StatusBadge from "../components/StatusBadge";
import { dateTime, STATUS_LABELS, STATUS_ORDER, timeAgo } from "../lib/format";
import { eligibleStaff, ownDemandOf, usableDemands } from "../lib/teams";
import { useStatusMover } from "../lib/useStatusMover";
import { typeLabel } from "./RequestList";
import type { Demand, Message, RequestDetail, RequestEvent, StaffMember, StatusKey } from "../types";

function eventText(e: RequestEvent): string {
  const label = (s: StatusKey | null) => (s ? STATUS_LABELS[s] : "");
  switch (e.kind) {
    case "submitted":
      return "Request submitted";
    case "assigned":
      return e.note ?? "SPOC assigned";
    case "status_changed":
      return `Moved from ${label(e.from_status)} to ${label(e.to_status)}${e.note ? `: ${e.note}` : ""}`;
    case "sla_restarted":
      return e.note ?? "SLA restarted";
    case "reminder_sent":
      return "Reminder sent: one week without a reply from the requester";
    case "auto_hold":
      return "Placed on hold automatically after two weeks without a reply. SPOC unassigned. It closes after two more weeks on hold.";
    case "auto_close":
      return "Closed automatically after two weeks on hold.";
    case "labels_changed":
      return `Labels: ${e.note ?? "changed"}`;
    case "reopen_requested":
      return "Requester asked for a new SPOC";
    case "sla_overdue":
      return "The 3 working day SLA passed";
    case "sla_at_risk":
      return "At risk: most of the 3 working day SLA window has passed";
    case "project_updated":
      return e.note ?? "Project details updated";
    case "attachment_added":
      return `File added: ${e.note ?? ""}`;
    case "attachment_removed":
      return `File removed: ${e.note ?? ""}`;
    default:
      return e.kind;
  }
}

const errText = (e: unknown) => (e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);

export default function RequestWorkspace() {
  const { id } = useParams();
  const { user: me, can } = useAuth();
  const location = useLocation();
  const navState = location.state as { justCreated?: boolean; uploadErrors?: string } | null;
  const justCreated = Boolean(navState?.justCreated);

  const [req, setReq] = useState<RequestDetail | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [events, setEvents] = useState<RequestEvent[]>([]);
  const [staff, setStaff] = useState<StaffMember[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [copied, setCopied] = useState(false);
  const [asNote, setAsNote] = useState(false); // writing an internal note instead of a message to the requester
  const [spocChoice, setSpocChoice] = useState("");
  const [demands, setDemands] = useState<Demand[]>([]);
  const [demandChoice, setDemandChoice] = useState("");
  const [description, setDescription] = useState<string | null>(null); // null = not edited yet
  const [savingProject, setSavingProject] = useState(false);
  const composer = useRef<HTMLTextAreaElement>(null);

  const loadAll = useCallback(async () => {
    try {
      const rid = Number(id);
      const [r, m, ev] = await Promise.all([api.getRequest(rid), api.messages(rid), api.events(rid)]);
      setReq(r);
      setMessages(m);
      setEvents(ev);
      setError(null);
    } catch (e) {
      setError(errText(e));
    }
  }, [id]);

  const mover = useStatusMover({ onUpdated: () => void loadAll() });

  useEffect(() => {
    void loadAll();
    const t = window.setInterval(() => void loadAll(), 30_000);
    return () => window.clearInterval(t);
  }, [loadAll]);

  useEffect(() => {
    if (can("assign")) {
      api.staff().then(setStaff).catch(() => undefined);
      api.demands().then(setDemands).catch(() => undefined);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me.id]);

  if (error && !req)
    return (
      <main className="container">
        <p className="banner error">
          {error}. <Link to="/">Back to the start</Link>
        </p>
      </main>
    );
  if (!req)
    return (
      <main className="container" aria-busy="true">
        <div className="skeleton-row" />
        <div className="skeleton-row" />
      </main>
    );

  const isOwner = req.viewer_is_owner;
  const final = req.status === "completed" || req.status === "closed";
  const isAssignedWorker = me.staff_id != null && req.assigned_spoc?.id === me.staff_id;
  const canWork = !!req.assigned_spoc && (can("assign") || isAssignedWorker);
  const canMessage = isOwner ? !final : canWork;
  const activeDemands = usableDemands(demands);
  // A demand manager works under their own Demand; the manager picks it, which decides the team.
  const ownDemand = ownDemandOf(demands, can("manage_all_roles"));
  const pickedDemandId = req.demand?.id ?? ownDemand?.id ?? (demandChoice ? Number(demandChoice) : null);
  const spocs = eligibleStaff(staff, demands, pickedDemandId);

  const isAuditor = me.role === "auditor";
  const canNote = canWork && !isOwner; // the team can leave notes the requester never sees
  // Labels: the people working the request choose from the labels of its demand type; the requester never sees them.
  const showLabels = !isOwner && (can("work_projects") || isAuditor);
  const canLabel = !isOwner && !isAuditor && !!req.demand && (can("assign") || isAssignedWorker);
  const writingNote = canNote && asNote;
  const canAddFiles = isOwner ? !final : canWork;

  const send = async (e: FormEvent) => {
    e.preventDefault();
    if (!draft.trim()) return;
    setSending(true);
    setActionError(null);
    try {
      await api.sendMessage(req.id, draft.trim(), writingNote);
      setDraft("");
      await loadAll();
    } catch (err) {
      setActionError(errText(err));
    } finally {
      setSending(false);
    }
  };

  const assign = async () => {
    if (!spocChoice) return;
    setActionError(null);
    try {
      await api.assign(req.id, Number(spocChoice), req.demand ? undefined : (pickedDemandId ?? undefined));
      setSpocChoice("");
      setDemandChoice("");
      await loadAll();
    } catch (err) {
      setActionError(errText(err));
    }
  };

  const saveProject = async (patch: { description?: string; demand_id?: number }) => {
    setSavingProject(true);
    setActionError(null);
    try {
      await api.updateProject(req.id, patch);
      setDescription(null);
      await loadAll();
    } catch (err) {
      setActionError(errText(err));
    } finally {
      setSavingProject(false);
    }
  };

  const copyRef = async () => {
    try {
      await navigator.clipboard.writeText(req.request_ref);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard unavailable: the reference is still on screen */
    }
  };

  const composerHint = writingNote
    ? "Only your team and auditors can see this. The requester is not told."
    : isOwner
    ? req.status === "on_hold"
      ? "Replying asks a manager to assign you a new SPOC."
      : req.status === "pending_input"
        ? "Replying restarts the SLA clock."
        : "Your SPOC is notified."
    : "The requester is notified by email and in the tool.";

  const lockedReason = isOwner
    ? `This request is ${STATUS_LABELS[req.status].toLowerCase()}. Submit a new request if you need more help.`
    : isAuditor
      ? "You have read-only access, so you can read the conversation but not write in it."
      : req.assigned_spoc
        ? "Only the assigned SPOC or a manager can write here."
      : "Assign a SPOC to start the conversation.";

  return (
    <>
      <section className="detail-head">
        <HeroArt />
        <div className="container">
          <Link
            to={isOwner ? "/my" : can("assign") ? "/manage" : isAuditor ? "/manage/all" : can("work_projects") ? "/spoc" : "/my"}
            className="crumb"
          >
            {isOwner
              ? "My requests"
              : can("assign")
                ? "Unassigned requests"
                : isAuditor
                  ? "All requests"
                  : can("work_projects")
                    ? "My assignments"
                    : "My requests"}
          </Link>
          <h1>
            {req.request_ref} <StatusBadge status={req.status} label={req.status_label} />
            <SlaChip sla={req.sla} />
          </h1>
          <p className="detail-name">
            {req.request_name}
            {req.project_no != null && (
              <span>
                {" "}
                · Project #{req.project_no}
                {req.demand ? ` · ${req.demand.name}` : ""}
              </span>
            )}
          </p>
          <div className="detail-facts">
            <span>
              <b>{typeLabel(req.request_type)}</b>
            </span>
            <span>
              Requester <b>{req.requester_name}</b>
              {req.submitted_by_name !== req.requester_name && ` (submitted by ${req.submitted_by_name})`}
            </span>
            <span>
              <a href={`mailto:${req.requester_email}`}>{req.requester_email}</a> · {req.requester_phone}
            </span>
            <span>
              SPOC{" "}
              {req.assigned_spoc ? (
                <b>
                  {req.assigned_spoc.name} (<a href={`mailto:${req.assigned_spoc.email}`}>{req.assigned_spoc.email}</a>)
                </b>
              ) : (
                <b>not assigned yet</b>
              )}
            </span>
            <span>Submitted {dateTime.format(new Date(req.created_at))}</span>
          </div>
          <div className="detail-actions">
            <button className="btn ghost small" onClick={copyRef}>
              {copied ? "Copied" : "Copy reference"}
            </button>
            {isOwner && (
              <Link className="btn ghost small" to={`/new?type=${req.request_type}&from=${req.id}`}>
                Request again
              </Link>
            )}
            {canWork && !req.read_only && (
              <label className="inline-control">
                <span>Move to</span>
                <select
                  className="status-select on-red"
                  value={req.status}
                  onChange={(e) => mover.move(req, e.target.value as StatusKey)}
                >
                  {STATUS_ORDER.map((s) => (
                    <option key={s} value={s} disabled={s === "on_hold" && req.status !== "on_hold"}>
                      {STATUS_LABELS[s]}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {can("assign") && !final && (
              <span className="inline-control">
                <select
                  className="status-select on-red"
                  aria-label="Assign a SPOC"
                  value={spocChoice}
                  onChange={(e) => setSpocChoice(e.target.value)}
                >
                  <option value="">{req.assigned_spoc ? "Reassign to..." : "Assign to..."}</option>
                  {spocs.map((s) => (
                    <option key={s.id} value={s.id} disabled={s.id === req.assigned_spoc?.id}>
                      {s.name} ({s.open_count} open)
                    </option>
                  ))}
                </select>
                {!req.demand && !ownDemand && (
                  <select
                    className="status-select on-red"
                    aria-label="Demand"
                    value={demandChoice}
                    onChange={(e) => {
                      setDemandChoice(e.target.value);
                      setSpocChoice(""); // the team changes with the Demand
                    }}
                  >
                    <option value="">Demand...</option>
                    {activeDemands.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                )}
                <button className="btn ghost small" onClick={assign} disabled={!spocChoice || pickedDemandId === null}>
                  {req.assigned_spoc ? "Reassign" : "Assign"}
                </button>
              </span>
            )}
          </div>
        </div>
      </section>

      <main className="container wide-ish">
        {justCreated && (
          <p className="banner success" role="status">
            Request submitted. Keep the reference {req.request_ref} to follow up. A manager will assign a SPOC.
          </p>
        )}
        {(actionError || mover.error) && (
          <p className="banner error" role="alert">
            {actionError ?? mover.error}
          </p>
        )}
        {isOwner && req.awaiting_my_reply && (
          <div className="banner info" role="status">
            <span>Your SPOC is waiting for your reply before they can continue.</span>
            <button type="button" className="link-btn" onClick={() => composer.current?.focus()}>
              Write a reply
            </button>
          </div>
        )}
        {isOwner && req.status === "on_hold" && (
          <p className="banner info" role="status">
            {req.reopen_requested
              ? "You asked for a new SPOC. A manager will assign one soon."
              : "This request was placed on hold because there was no reply for two weeks. Write a message below to ask for a new SPOC."}
          </p>
        )}
        {req.read_only && (
          <p className="banner info" role="status">
            {isAuditor
              ? "You have read-only access as an auditor. You can read everything on this request but not change it."
              : "This request is no longer assigned to you. You can still read it."}
          </p>
        )}
        {navState?.uploadErrors && (
          <p className="banner error" role="alert">
            {navState.uploadErrors}
          </p>
        )}
        {final && req.resolution_note && (
          <p className={`banner ${req.status === "completed" ? "success" : "info"}`}>
            <strong>{STATUS_LABELS[req.status]}:</strong> {req.resolution_note}
          </p>
        )}

        <div className="workspace">
          <div className="workspace-main">
            {req.project_no != null && (canWork || can("assign") || isAuditor) && (
              <section className="panel project-panel">
                <h3>Project details</h3>
                <p className="hint">Project #{req.project_no}. The description and Demand appear in the CXO update.</p>
                {can("set_demand") && (
                  <label className="field">
                    <span className="label">Demand</span>
                    <select
                      value={req.demand?.id ?? ""}
                      disabled={savingProject}
                      onChange={(e) => e.target.value && saveProject({ demand_id: Number(e.target.value) })}
                    >
                      {!req.demand && <option value="">Choose a Demand</option>}
                      {demands
                        .filter((d) => d.active || d.id === req.demand?.id)
                        .map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.name}
                          </option>
                        ))}
                    </select>
                  </label>
                )}
                <label className="field">
                  <span className="label">Small description</span>
                  <textarea
                    rows={3}
                    maxLength={500}
                    disabled={!canWork}
                    value={description ?? req.project_description ?? ""}
                    onChange={(e) => setDescription(e.target.value)}
                  />
                  <span className="hint">
                    One or two sentences. {(description ?? req.project_description ?? "").length}/500
                    {!req.project_description && req.status === "initiation"
                      ? " Needed before the project can leave Initiation."
                      : ""}
                  </span>
                </label>
                {canWork && (
                  <button
                    className="btn small"
                    disabled={savingProject || description === null || !description.trim()}
                    onClick={() => saveProject({ description: description ?? "" })}
                  >
                    {savingProject ? "Saving..." : "Save description"}
                  </button>
                )}
              </section>
            )}
            {showLabels && <LabelPanel req={req} canEdit={canLabel} onSaved={() => void loadAll()} />}
            {!isOwner && (can("work_projects") || isAuditor) && <Assessment requestId={req.id} />}
            <RequestView data={{ ...req, rules: req.firewall_rules }} />
            <Attachments
              requestId={req.id}
              canAdd={canAddFiles}
              readOnlyReason={
                isAuditor
                  ? "You have read-only access, so you can download files but not add them."
                  : isOwner && final
                    ? "This request is finished, so files can no longer be added."
                    : undefined
              }
              onChanged={() => void loadAll()}
            />
          </div>

          <aside className="workspace-side" aria-label="Conversation and activity">
            <section className="panel">
              <h3>Conversation</h3>
              <ol className="messages">
                {messages.length === 0 && <li className="muted">No messages yet.</li>}
                {messages.map((m) => (
                  <li
                    key={m.id}
                    className={`msg ${m.author_role === "requester" ? "from-requester" : "from-staff"}${m.internal ? " internal" : ""}`}
                  >
                    <div className="msg-meta">
                      <strong>{m.author_name}</strong>
                      <span className="chip cap">{m.author_role.replace("_", " ")}</span>
                      {m.internal && <span className="chip warn">Internal note</span>}
                      <span className="muted" title={dateTime.format(new Date(m.created_at))}>
                        {timeAgo(m.created_at)}
                      </span>
                    </div>
                    <p className="pre">{m.body}</p>
                  </li>
                ))}
              </ol>
              {canMessage ? (
                <form onSubmit={send} className="composer">
                  {canNote && (
                    <div className="seg" role="group" aria-label="Who is this for?" style={{ marginBottom: "0.75rem" }}>
                      {[
                        { v: false, label: "Message the requester" },
                        { v: true, label: "Internal note" },
                      ].map((o) => (
                        <label key={o.label}>
                          <input
                            className="visually-hidden"
                            type="radio"
                            name="compose-mode"
                            checked={asNote === o.v}
                            onChange={() => setAsNote(o.v)}
                          />
                          <span>{o.label}</span>
                        </label>
                      ))}
                    </div>
                  )}
                  <label className="field">
                    <span className="label">{isOwner ? "Reply" : writingNote ? "Internal note" : "Message the requester"}</span>
                    <textarea
                      ref={composer}
                      rows={3}
                      value={draft}
                      onChange={(e) => setDraft(e.target.value)}
                      maxLength={4000}
                    />
                    <span className="hint">{composerHint}</span>
                  </label>
                  <button className="btn small" type="submit" disabled={sending || !draft.trim()}>
                    {sending ? "Sending..." : writingNote ? "Save note" : "Send"}
                  </button>
                </form>
              ) : (
                <p className="hint">{lockedReason}</p>
              )}
            </section>

            <section className="panel">
              <h3>Activity</h3>
              <ol className="timeline">
                {[...events].reverse().map((e) => (
                  <li key={e.id}>
                    <span className="timeline-text">{eventText(e)}</span>
                    <span className="muted">
                      {e.actor_name} · {dateTime.format(new Date(e.created_at))}
                    </span>
                  </li>
                ))}
              </ol>
            </section>
          </aside>
        </div>
      </main>
      {mover.dialog}
    </>
  );
}
