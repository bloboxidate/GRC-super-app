import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import StatusBadge from "../components/StatusBadge";
import { dateTime } from "../lib/format";
import type { CxoReport, CxoScope, Demand } from "../types";

const SCOPES: { value: CxoScope; label: string }[] = [
  { value: "all", label: "All projects" },
  { value: "uncompleted", label: "Uncompleted" },
  { value: "completed", label: "Completed" },
];

const addDays = (iso: string, days: number) => {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
};
const todayIso = () => new Date().toISOString().slice(0, 10);

// The weekly CXO update: one row per project that was acted on during the chosen Sunday-Saturday week.
// A manager sees every project, a demand manager the projects of their demand type, a SPOC only their own projects.
export default function Cxo() {
  const { can } = useAuth();
  const isManager = can("manage_all_roles") || can("audit_read"); // both see every project
  const [report, setReport] = useState<CxoReport | null>(null);
  const [demands, setDemands] = useState<Demand[]>([]);
  const [week, setWeek] = useState(""); // any date inside the week; empty = this week
  const [demandId, setDemandId] = useState("");
  const [scope, setScope] = useState<CxoScope>("all");
  const [error, setError] = useState<string | null>(null);

  const filter = { week: week || undefined, demand_id: demandId ? Number(demandId) : undefined, scope };

  const load = useCallback(() => {
    api
      .cxo({ week: week || undefined, demand_id: demandId ? Number(demandId) : undefined, scope })
      .then((r) => {
        setReport(r);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [week, demandId, scope]);

  useEffect(() => {
    // Only people who may see the Demand list ask for it. A SPOC may not, and used to get a 403 on every visit.
    if (can("assign") || can("audit_read")) api.demands().then(setDemands).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(load, [load]);

  const setDemand = async (requestId: number, id: string) => {
    if (!id) return;
    try {
      await api.updateProject(requestId, { demand_id: Number(id) });
      load();
    } catch (e) {
      setError(e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);
    }
  };

  const scopeLabel = SCOPES.find((s) => s.value === scope)!.label;
  const demandLabel = demands.find((d) => String(d.id) === demandId)?.name;
  const who = isManager
    ? "Every project"
    : can("assign")
      ? demands[0]
        ? `${demands[0].name} projects`
        : "Your team's projects"
      : "Your projects";
  const thisWeek = report ? report.week_end >= todayIso() && report.week_start <= todayIso() : true;

  return (
    <main className="container wide cxo">
      <div className="board-head no-print">
        <div>
          <h2>CXO update</h2>
          <p className="muted">
            {who} that were acted on during the week. Older projects are left out.
          </p>
        </div>
        <div className="board-tools">
          {isManager && (
            <select aria-label="Demand" value={demandId} onChange={(e) => setDemandId(e.target.value)}>
              <option value="">All Demands</option>
              {demands.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          )}
          <select aria-label="Which projects" value={scope} onChange={(e) => setScope(e.target.value as CxoScope)}>
            {SCOPES.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
              </option>
            ))}
          </select>
          {(["xlsx", "csv"] as const).map((format) => (
            <button
              key={format}
              type="button"
              className={`btn small${format === "csv" ? " secondary" : ""}`}
              onClick={() =>
                api
                  .downloadCxo(filter, format)
                  .catch((e) => setError(e instanceof ApiError ? e.messages.join(" ") : (e as Error).message))
              }
            >
              {format === "xlsx" ? "Export Excel" : "Export CSV"}
            </button>
          ))}
          <button type="button" className="btn small secondary" onClick={() => window.print()}>
            Print or save as PDF
          </button>
        </div>
      </div>

      <div className="weekbar no-print" role="group" aria-label="Week">
        <button type="button" className="btn small secondary" disabled={!report} onClick={() => report && setWeek(addDays(report.week_start, -7))}>
          Previous week
        </button>
        <div className="weeklabel" aria-live="polite">
          <strong>{report ? report.week_label : "Loading"}</strong>
          <span className="muted small-text">{thisWeek ? "This week so far" : "Sunday to Saturday"}</span>
        </div>
        <button
          type="button"
          className="btn small secondary"
          disabled={!report || thisWeek}
          onClick={() => report && setWeek(addDays(report.week_start, 7))}
        >
          Next week
        </button>
        <label className="inline-field">
          <span>Jump to</span>
          <input
            type="date"
            value={report?.week_start ?? ""}
            max={todayIso()}
            onChange={(e) => e.target.value && setWeek(e.target.value)}
          />
        </label>
        {!thisWeek && (
          <button type="button" className="link-btn" onClick={() => setWeek("")}>
            Back to this week
          </button>
        )}
      </div>

      <div className="print-only cxo-print-head">
        <h2>CXO update</h2>
        <p>
          {report?.week_label} · {isManager ? (demandLabel ?? "All Demands") : who} · {scopeLabel}
          {report && ` · Generated ${dateTime.format(new Date(report.generated_at))}`}
        </p>
      </div>

      {error && (
        <p className="banner error no-print" role="alert">
          {error}
        </p>
      )}
      {!report && !error && <div className="skeleton-row" aria-busy="true" />}

      {report && report.rows.length === 0 && (
        <div className="empty">
          <strong>Nothing was acted on during this week</strong>
          <p className="muted">
            A project appears here when it was assigned, moved to another status, updated or discussed during the week.
            {!thisWeek && " Try another week."}
          </p>
        </div>
      )}

      {report && report.rows.length > 0 && (
        <div className="table-wrap cxo-table">
          <table className="list">
            <caption className="visually-hidden">
              CXO update for {report.week_label}, {report.rows.length} projects. {scopeLabel}.
            </caption>
            <thead>
              <tr>
                <th>Project ID</th>
                <th>DEMAND</th>
                <th>Request name</th>
                <th>Description</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {report.rows.map((r) => (
                <tr key={r.request_id}>
                  <td className="num">{r.project_no}</td>
                  <td>
                    {can("set_demand") && demands.length > 0 ? (
                      <>
                        <select
                          className="status-select no-print"
                          aria-label={`Demand of project ${r.project_no}`}
                          value={demands.find((d) => d.name === r.demand)?.id ?? ""}
                          onChange={(e) => setDemand(r.request_id, e.target.value)}
                        >
                          {!r.demand && <option value="">Choose</option>}
                          {demands
                            .filter((d) => d.active || d.name === r.demand)
                            .map((d) => (
                              <option key={d.id} value={d.id}>
                                {d.name}
                              </option>
                            ))}
                        </select>
                        <span className="print-only">{r.demand ?? ""}</span>
                      </>
                    ) : (
                      (r.demand ?? "")
                    )}
                  </td>
                  <td>
                    <Link className="ref no-print-link" to={`/requests/${r.request_id}`}>
                      {r.request_name}
                    </Link>
                  </td>
                  <td className="pre">{r.description ?? <span className="muted">No description yet</span>}</td>
                  <td>
                    <StatusBadge status={r.status} label={r.status_label} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {report && report.rows.length > 0 && (
        <p className="hint no-print" style={{ marginTop: "0.75rem" }}>
          {report.rows.length} project{report.rows.length === 1 ? "" : "s"}. The status shown is the current one.
          {can("set_demand") && " Change a Demand here and it is saved straight away."} The CSV and the printout cover
          this week only.
        </p>
      )}
    </main>
  );
}
