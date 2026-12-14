import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import LabelChips from "../components/LabelChips";
import SlaChip from "../components/SlaChip";
import StatusBadge from "../components/StatusBadge";
import { dateTime, STATUS_LABELS, STATUS_ORDER } from "../lib/format";
import type { Label, RequestSummary, StaffMember } from "../types";

export default function AllRequests() {
  const { can } = useAuth();
  const [rows, setRows] = useState<RequestSummary[] | null>(null);
  const [staff, setStaff] = useState<StaffMember[]>([]);
  const [status, setStatus] = useState("");
  const [spoc, setSpoc] = useState(""); // "", "none" (unassigned) or a staff id
  const [q, setQ] = useState("");
  const [overdue, setOverdue] = useState(false);
  const [labels, setLabels] = useState<Label[]>([]);
  const [labelId, setLabelId] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // Assigners get the full staff list; an auditor (read-only) gets the people seen in the results instead.
    if (can("assign")) api.staff().then(setStaff).catch(() => undefined);
    api.labels().then(setLabels).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const people: { id: number; name: string }[] = can("assign")
    ? staff
    : [...new Map((rows ?? []).filter((r) => r.assigned_spoc).map((r) => [r.assigned_spoc!.id, { id: r.assigned_spoc!.id, name: r.assigned_spoc!.name }])).values()];

  useEffect(() => {
    const t = window.setTimeout(() => {
      api
        .allRequests({
          status: status || undefined,
          unassigned: spoc === "none",
          spoc_id: spoc && spoc !== "none" ? Number(spoc) : undefined,
          q: q.trim() || undefined,
          overdue,
          label_id: labelId ? Number(labelId) : undefined,
        })
        .then((r) => {
          setRows(r);
          setError(null);
        })
        .catch((e: Error) => setError(e.message));
    }, 200);
    return () => window.clearTimeout(t);
  }, [status, spoc, q, overdue, labelId]);

  return (
    <main className="container wide">
      <div className="board-head">
        <div>
          <h2>All requests</h2>
          <p className="muted">{rows ? `${rows.length} request${rows.length === 1 ? "" : "s"}` : "Loading"}</p>
        </div>
        <div className="board-tools">
          <input
            type="search"
            aria-label="Search requests"
            placeholder="Search by reference, name or IP"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            {STATUS_ORDER.map((s) => (
              <option key={s} value={s}>
                {STATUS_LABELS[s]}
              </option>
            ))}
          </select>
          <select aria-label="Assigned to" value={spoc} onChange={(e) => setSpoc(e.target.value)}>
            <option value="">Everyone</option>
            <option value="none">Unassigned</option>
            {people.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
          {labels.length > 0 && (
            <select aria-label="Label" value={labelId} onChange={(e) => setLabelId(e.target.value)}>
              <option value="">All labels</option>
              {labels.map((l) => (
                <option key={l.id} value={l.id}>
                  {labels.some((o) => o.id !== l.id && o.name === l.name) ? `${l.name} (${l.demand.name})` : l.name}
                </option>
              ))}
            </select>
          )}
          <label className="toggle">
            <input type="checkbox" checked={overdue} onChange={(e) => setOverdue(e.target.checked)} />
            Overdue only
          </label>
        </div>
      </div>
      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}
      {rows && rows.length === 0 && (
        <div className="empty">
          <strong>No requests match</strong>
          <p className="muted">Try clearing a filter.</p>
        </div>
      )}
      {rows && rows.length > 0 && (
        <div className="table-wrap">
          <table className="list">
            <thead>
              <tr>
                <th>Project</th>
                <th>Request</th>
                <th>Name</th>
                <th>Demand</th>
                <th>Requester</th>
                <th>Status</th>
                <th>Assigned to</th>
                <th>SLA</th>
                <th>Updated</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className={r.sla.state === "overdue" ? "late-row" : ""}>
                  <td>{r.project_no != null ? `#${r.project_no}` : <span className="muted">-</span>}</td>
                  <td>
                    <Link className="ref" to={`/requests/${r.id}`}>
                      {r.request_ref}
                    </Link>
                  </td>
                  <td>
                    {r.request_name}
                    <LabelChips labels={r.labels} />
                  </td>
                  <td>{r.demand?.name ?? <span className="muted">-</span>}</td>
                  <td>{r.requester_name}</td>
                  <td>
                    <StatusBadge status={r.status} label={r.status_label} />
                  </td>
                  <td>{r.assigned_spoc ? r.assigned_spoc.name : <span className="muted">Unassigned</span>}</td>
                  <td>
                    <SlaChip sla={r.sla} />
                  </td>
                  <td>{r.updated_at ? dateTime.format(new Date(r.updated_at)) : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
