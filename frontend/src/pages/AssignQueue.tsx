import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import StatusBadge from "../components/StatusBadge";
import { ruleText, timeAgo } from "../lib/format";
import { eligibleStaff, ownDemandOf, usableDemands } from "../lib/teams";
import type { BulkAssignResult, Demand, RequestSummary, StaffMember } from "../types";

const ROLE_SHORT: Record<string, string> = { spoc: "SPOC", demand_manager: "Demand manager", manager: "Manager" };

// Requests that have no SPOC: new submissions, and held requests where the requester replied.
// Assigning needs a Demand for the first assignment, and starts the SLA clock.
export default function AssignQueue() {
  const { can } = useAuth();
  const [rows, setRows] = useState<RequestSummary[] | null>(null);
  const [staff, setStaff] = useState<StaffMember[]>([]);
  const [demands, setDemands] = useState<Demand[]>([]);
  const [spocChoice, setSpocChoice] = useState<Record<number, string>>({});
  const [demandChoice, setDemandChoice] = useState<Record<number, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkSpoc, setBulkSpoc] = useState("");
  const [bulkDemand, setBulkDemand] = useState("");
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkResult, setBulkResult] = useState<BulkAssignResult | null>(null);

  const load = useCallback(() => {
    Promise.all([api.queue(), api.staff(), api.demands()])
      .then(([q, s, d]) => {
        setRows(q);
        setStaff(s.filter((m) => m.active));
        setDemands(d);
        setSelected((sel) => new Set([...sel].filter((id) => q.some((r) => r.id === id)))); // drop rows that left the queue
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    load();
    const t = window.setInterval(load, 60_000);
    return () => window.clearInterval(t);
  }, [load]);

  // A demand manager works under their own Demand; the manager picks the Demand, which decides the team.
  const ownDemand = ownDemandOf(demands, can("manage_all_roles"));
  const demandFor = (r: RequestSummary): number | null =>
    r.demand?.id ?? ownDemand?.id ?? (demandChoice[r.id] ? Number(demandChoice[r.id]) : null);

  const assign = async (r: RequestSummary) => {
    const spoc = Number(spocChoice[r.id]);
    const demand = r.demand ? undefined : (demandFor(r) ?? undefined);
    if (!spoc) return;
    setBusy(r.id);
    setError(null);
    try {
      await api.assign(r.id, spoc, demand);
      load();
    } catch (e) {
      setError(e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  // Bulk assign: the same person (and Demand) for several requests. Every request is still checked on its own
  // by the server, so the team rules apply to each one and a refusal only affects that request.
  const chosen = (rows ?? []).filter((r) => selected.has(r.id));
  const existingDemands = new Set(chosen.map((r) => r.demand?.id).filter((id): id is number => id != null));
  const demandConflict = existingDemands.size > 1;
  const bulkDemandId: number | null = ownDemand?.id ?? (existingDemands.size === 1 ? [...existingDemands][0]! : bulkDemand ? Number(bulkDemand) : null);
  const bulkPeople = eligibleStaff(staff, demands, bulkDemandId);
  const needsDemandPick = !ownDemand && existingDemands.size === 0;
  const allSelected = !!rows && rows.length > 0 && rows.every((r) => selected.has(r.id));

  const toggle = (id: number) =>
    setSelected((sel) => {
      const next = new Set(sel);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const assignSelected = async () => {
    if (!bulkSpoc || bulkDemandId === null) return;
    setBulkBusy(true);
    setError(null);
    setBulkResult(null);
    try {
      const result = await api.assignBulk(chosen.map((r) => r.id), Number(bulkSpoc), bulkDemandId);
      setBulkResult(result);
      setSelected(new Set(result.results.filter((r) => !r.ok).map((r) => r.request_id))); // keep only what failed
      setBulkSpoc("");
      load();
    } catch (e) {
      setError(e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);
    } finally {
      setBulkBusy(false);
    }
  };

  return (
    <main className="container wide">
      <div className="page-intro">
        <h2>Unassigned requests</h2>
        <p>
          Choose a SPOC and the Demand the project belongs to. Assigning starts the 3 working day SLA. Held requests
          where the requester replied are listed first.
        </p>
      </div>
      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}
      {bulkResult && (
        <div className={`banner ${bulkResult.failed ? "info" : "success"}`} role="status">
          <div>
            <strong>
              Assigned {bulkResult.assigned} request{bulkResult.assigned === 1 ? "" : "s"}
              {bulkResult.failed > 0 && `, ${bulkResult.failed} could not be assigned`}.
            </strong>
            {bulkResult.failed > 0 && (
              <ul>
                {bulkResult.results
                  .filter((r) => !r.ok)
                  .map((r) => (
                    <li key={r.request_id}>
                      {r.request_ref ?? `Request ${r.request_id}`}: {r.error}
                    </li>
                  ))}
              </ul>
            )}
          </div>
          <button type="button" className="link-btn" onClick={() => setBulkResult(null)}>
            Dismiss
          </button>
        </div>
      )}
      {!rows && !error && <div className="skeleton-row" aria-busy="true" />}
      {rows && rows.length === 0 && (
        <div className="empty">
          <strong>Nothing is waiting for a SPOC</strong>
          <p className="muted">New requests appear here as soon as they are submitted.</p>
        </div>
      )}
      {rows && rows.length > 0 && selected.size > 0 && (
        <div className="bulkbar" role="region" aria-label="Assign the selected requests">
          <strong>{selected.size} selected</strong>
          {needsDemandPick && (
            <select
              aria-label="Demand for the selected requests"
              value={bulkDemand}
              onChange={(e) => {
                setBulkDemand(e.target.value);
                setBulkSpoc(""); // the team changes with the Demand
              }}
            >
              <option value="">Choose a Demand</option>
              {usableDemands(demands).map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          )}
          <select
            aria-label="SPOC for the selected requests"
            value={bulkSpoc}
            disabled={bulkDemandId === null || demandConflict}
            onChange={(e) => setBulkSpoc(e.target.value)}
          >
            <option value="">{bulkDemandId === null ? "Choose a Demand first" : "Choose a person"}</option>
            {bulkPeople.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} · {ROLE_SHORT[s.role]} ({s.open_count} open)
              </option>
            ))}
          </select>
          <button className="btn small" onClick={assignSelected} disabled={!bulkSpoc || bulkBusy || demandConflict}>
            {bulkBusy ? "Assigning..." : `Assign ${selected.size}`}
          </button>
          <button type="button" className="link-btn" onClick={() => setSelected(new Set())}>
            Clear selection
          </button>
          {demandConflict && (
            <span className="bulk-warn" role="alert">
              The selected requests belong to different Demands. Assign them separately.
            </span>
          )}
        </div>
      )}
      {rows && rows.length > 0 && (
        <div className="table-wrap">
          <table className="list">
            <thead>
              <tr>
                <th className="check-col">
                  <input
                    type="checkbox"
                    aria-label="Select all requests"
                    checked={allSelected}
                    onChange={() => setSelected(allSelected ? new Set() : new Set(rows.map((r) => r.id)))}
                  />
                </th>
                <th>Request</th>
                <th>Name</th>
                <th>Requester</th>
                <th>Waiting</th>
                <th>Demand</th>
                <th>Assign to</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const chosenDemand = demandFor(r);
                const people = eligibleStaff(staff, demands, chosenDemand);
                const ready = !!spocChoice[r.id] && chosenDemand !== null;
                return (
                  <tr key={r.id} className={selected.has(r.id) ? "selected-row" : ""}>
                    <td className="check-col">
                      <input
                        type="checkbox"
                        aria-label={`Select ${r.request_ref}`}
                        checked={selected.has(r.id)}
                        onChange={() => toggle(r.id)}
                      />
                    </td>
                    <td>
                      <Link className="ref" to={`/requests/${r.id}`}>
                        {r.request_ref}
                      </Link>
                      {r.reopen_requested && <span className="chip reply">Asked for a new SPOC</span>}
                      {r.status === "on_hold" && !r.reopen_requested && <StatusBadge status={r.status} />}
                    </td>
                    <td>
                      {r.request_name}
                      <div className="muted small-text">{r.first_rule ? ruleText(r.first_rule) : ""}</div>
                    </td>
                    <td>
                      {r.requester_name}
                      <div className="muted small-text">{r.requester_email}</div>
                    </td>
                    <td>{timeAgo(r.created_at).replace(" ago", "")}</td>
                    <td>
                      {r.demand ? (
                        r.demand.name
                      ) : ownDemand ? (
                        ownDemand.name
                      ) : (
                        <select
                          aria-label={`Demand for ${r.request_ref}`}
                          value={demandChoice[r.id] ?? ""}
                          onChange={(e) => {
                            setDemandChoice((c) => ({ ...c, [r.id]: e.target.value }));
                            setSpocChoice((c) => ({ ...c, [r.id]: "" })); // the team changes with the Demand
                          }}
                        >
                          <option value="">Choose a Demand</option>
                          {usableDemands(demands).map((d) => (
                            <option key={d.id} value={d.id}>
                              {d.name}
                            </option>
                          ))}
                        </select>
                      )}
                    </td>
                    <td>
                      <div className="assign-row">
                        <select
                          aria-label={`SPOC for ${r.request_ref}`}
                          value={spocChoice[r.id] ?? ""}
                          disabled={chosenDemand === null}
                          onChange={(e) => setSpocChoice((c) => ({ ...c, [r.id]: e.target.value }))}
                        >
                          <option value="">{chosenDemand === null ? "Choose a Demand first" : "Choose a person"}</option>
                          {people.map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.name} · {ROLE_SHORT[s.role]} ({s.open_count} open)
                            </option>
                          ))}
                        </select>
                        <button className="btn small" onClick={() => assign(r)} disabled={!ready || busy === r.id}>
                          {busy === r.id ? "Assigning..." : "Assign"}
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
