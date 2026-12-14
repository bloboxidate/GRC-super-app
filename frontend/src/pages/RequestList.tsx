import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import HeroArt from "../components/HeroArt";
import StatusBadge from "../components/StatusBadge";
import TypeCards from "../components/TypeCards";
import { dateTime } from "../lib/format";
import type { RequestSummary } from "../types";

export const typeLabel = (key: string) =>
  key === "firewall_access" ? "Firewall access" : key;

const dateFmt = dateTime;

export default function RequestList() {
  const [rows, setRows] = useState<RequestSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listRequests().then(setRows).catch((e: Error) => setError(e.message));
  }, []);

  return (
    <>
      <section className="hero">
        <HeroArt />
        <div className="container">
          <h1>What do you need today?</h1>
          <p className="lead">
            Pick a request type to get started. Everything you submit shows up below, so you can
            find it again.
          </p>
          <TypeCards />
        </div>
      </section>

      <main className="container">
        <div className="section-head">
          <h2>My requests</h2>
          {rows && rows.length > 0 && <span className="muted">{rows.length} submitted</span>}
        </div>
        {error && <p className="banner error">Could not load your requests: {error}</p>}
        {!rows && !error && (
          <div aria-busy="true">
            <div className="skeleton-row" />
            <div className="skeleton-row" />
          </div>
        )}
        {rows && rows.length === 0 && (
          <div className="empty">
            <strong>No requests yet</strong>
            <p className="muted">
              When you submit a request it will appear here. <Link to="/new">Start one now</Link>.
            </p>
          </div>
        )}
        {rows && rows.length > 0 && (
          <div className="table-wrap">
            <table className="list">
              <thead>
                <tr>
                  <th>Request</th>
                  <th>Name</th>
                  <th>Requester</th>
                  <th>Status</th>
                  <th>SPOC</th>
                  <th>Submitted</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <Link className="ref" to={`/requests/${r.id}`}>
                        {r.request_ref}
                      </Link>
                    </td>
                    <td>{r.request_name}</td>
                    <td>{r.requester_name}</td>
                    <td>
                      <StatusBadge status={r.status} label={r.status_label} />
                      {r.awaiting_my_reply && <span className="chip reply">Reply needed</span>}
                    </td>
                    <td>{r.assigned_spoc ? r.assigned_spoc.name : <span className="muted">Waiting for assignment</span>}</td>
                    <td>{dateFmt.format(new Date(r.created_at))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </main>
    </>
  );
}
