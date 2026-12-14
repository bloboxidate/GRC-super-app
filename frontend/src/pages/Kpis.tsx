import { useEffect, useState } from "react";
import { api } from "../api";
import { Columns, HBars, Legend, StackedBars, TableView } from "../components/charts";
import { dateTime } from "../lib/format";
import type { Kpis, TrendWeek } from "../types";

const COMPLETED = "var(--c-completed)";
const UNCOMPLETED = "var(--c-uncompleted)";
const CLOSED = "var(--c-closed)";
const CREATED = "var(--muted)"; // a neutral grey, so "created" never borrows the colour of an outcome

const LEGEND = [
  { label: "Completed", color: COMPLETED },
  { label: "Uncompleted", color: UNCOMPLETED },
  { label: "Closed", color: CLOSED },
];

function Tile({ label, value, color, note }: { label: string; value: string | number; color?: string; note?: string }) {
  return (
    <div className="tile">
      <span className="tile-label">
        {color && <span className="viz-swatch" style={{ background: color }} aria-hidden="true" />}
        {label}
      </span>
      <span className="tile-value">{value}</span>
      {note && <span className="tile-note">{note}</span>}
    </div>
  );
}

// Statistics: completed vs uncompleted projects, by Demand, by status, SLA, weekly trends and SPOC workload.
// The server decides whose projects they cover: everything for the manager and auditor, the demand type's projects
// (and its team's workload) for a demand manager, a SPOC's own projects for that SPOC.
export default function KpisPage() {
  const [kpis, setKpis] = useState<Kpis | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [trends, setTrends] = useState<TrendWeek[] | null>(null);

  useEffect(() => {
    api
      .trends(12)
      .then((r) => setTrends(r.weeks))
      .catch(() => setTrends([]));
  }, []);

  useEffect(() => {
    api
      .kpis({ from: from || undefined, to: to || undefined })
      .then((k) => {
        setKpis(k);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [from, to]);

  const t = kpis?.totals;
  const scope = kpis?.scope ?? "all";
  const pct = (n: number) => (t && t.projects ? `${Math.round((n / t.projects) * 100)}% of projects` : undefined);
  const title = scope === "self" ? "My statistics" : scope === "demand" ? `${kpis?.scope_label} statistics` : "KPIs";
  const covers =
    scope === "self"
      ? "Projects assigned to you."
      : scope === "demand"
        ? `Projects of the ${kpis?.scope_label} demand type, and the work of its team.`
        : "Projects are requests that have been assigned to a SPOC.";

  return (
    <main className="container wide viz">
      <div className="board-head">
        <div>
          <h2>{title}</h2>
          <p className="muted">
            {covers}
            {kpis && ` Updated ${dateTime.format(new Date(kpis.generated_at))}.`}
          </p>
        </div>
        <div className="board-tools">
          <label className="inline-field">
            <span>From</span>
            <input type="date" value={from} max={to || undefined} onChange={(e) => setFrom(e.target.value)} />
          </label>
          <label className="inline-field">
            <span>To</span>
            <input type="date" value={to} min={from || undefined} onChange={(e) => setTo(e.target.value)} />
          </label>
          {(from || to) && (
            <button
              type="button"
              className="link-btn"
              onClick={() => {
                setFrom("");
                setTo("");
              }}
            >
              Clear dates
            </button>
          )}
        </div>
      </div>

      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}
      {!kpis && !error && <div className="skeleton-row" aria-busy="true" />}

      {kpis && t && (
        <>
          <div className="tiles">
            <Tile label="Completed" value={t.completed} color={COMPLETED} note={pct(t.completed)} />
            <Tile label="Uncompleted" value={t.uncompleted} color={UNCOMPLETED} note={pct(t.uncompleted)} />
            <Tile label="Closed" value={t.closed} color={CLOSED} note="Ended without implementation" />
            {t.unassigned !== null && <Tile label="Waiting for a SPOC" value={t.unassigned} note="Not projects yet" />}
          </div>

          {t.projects === 0 ? (
            <div className="empty">
              <strong>No projects in this period</strong>
              <p className="muted">
                {scope === "self"
                  ? "Projects appear here once a request is assigned to you."
                  : scope === "demand" && kpis.scope_label === "No demand type yet"
                    ? "You are not on a demand type yet. Ask the manager to set yours."
                    : "Projects appear here once a request is assigned to a SPOC."}
              </p>
            </div>
          ) : (
            <>
              <section className="panel">
                <h3>Projects by outcome</h3>
                <p className="hint">
                  {t.projects} project{t.projects === 1 ? "" : "s"} in total.
                </p>
                <Legend items={LEGEND} />
                <StackedBars
                  rows={[
                    {
                      label: scope === "self" ? "My projects" : kpis.scope_label,
                      segments: [
                        { key: "c", label: "Completed", value: t.completed, color: COMPLETED },
                        { key: "u", label: "Uncompleted", value: t.uncompleted, color: UNCOMPLETED },
                        { key: "x", label: "Closed", value: t.closed, color: CLOSED },
                      ],
                    },
                  ]}
                />
              </section>

              {scope === "all" && (
                <section className="panel">
                  <h3>By Demand</h3>
                  <Legend items={LEGEND} />
                  <StackedBars
                    rows={kpis.by_demand.map((d) => ({
                      label: d.demand,
                      segments: [
                        { key: "c", label: "Completed", value: d.completed, color: COMPLETED },
                        { key: "u", label: "Uncompleted", value: d.uncompleted, color: UNCOMPLETED },
                        { key: "x", label: "Closed", value: d.closed, color: CLOSED },
                      ],
                    }))}
                  />
                  <TableView
                    columns={["Demand", "Completed", "Uncompleted", "Closed", "Total"]}
                    rows={kpis.by_demand.map((d) => [d.demand, d.completed, d.uncompleted, d.closed, d.total])}
                  />
                </section>
              )}

              <section className="panel">
                <h3>Where projects are now</h3>
                <p className="hint">Current status of every project.</p>
                <HBars rows={kpis.statuses.map((s) => ({ label: s.label, value: s.count }))} color={COMPLETED} />
                <TableView columns={["Status", "Projects"]} rows={kpis.statuses.map((s) => [s.label, s.count])} />
              </section>

              <section className="panel">
                <h3>SLA</h3>
                <p className="hint">The SLA is 3 working days and restarts every time the requester replies.</p>
                <div className="tiles">
                  <Tile
                    label="Overdue right now"
                    value={kpis.sla.overdue_now}
                    note={kpis.sla.overdue_now > 0 ? "Needs attention" : "Nothing overdue"}
                  />
                  <Tile
                    label="Completed within SLA"
                    value={kpis.sla.within_sla_pct == null ? "-" : `${kpis.sla.within_sla_pct}%`}
                    note={`${kpis.sla.completed_within_sla} of ${kpis.sla.completed_total} completed projects never went overdue`}
                  />
                  <Tile
                    label="Average time to complete"
                    value={kpis.sla.avg_days_to_complete == null ? "-" : `${kpis.sla.avg_days_to_complete} days`}
                    note="From first assignment to completion"
                  />
                </div>
              </section>

              {trends && trends.length > 0 && (
                <section className="panel">
                  <h3>Week by week</h3>
                  <p className="hint">The last {trends.length} weeks (Sunday to Saturday), the current week last.</p>
                  <h4 className="sub-title">Created and completed</h4>
                  <Legend items={[{ label: "Created", color: CREATED }, { label: "Completed", color: COMPLETED }]} />
                  <Columns
                    groups={trends.map((w) => ({
                      label: w.label,
                      tip: `Week of ${w.label}`,
                      values: [
                        { key: "created", label: "Created", value: w.created, color: CREATED },
                        { key: "completed", label: "Completed", value: w.completed, color: COMPLETED },
                      ],
                    }))}
                  />
                  <h4 className="sub-title">Completed without going overdue</h4>
                  <p className="hint">
                    Of the projects completed that week, the share that never went past the 3 working day SLA. A week with
                    no completed projects has no bar.
                  </p>
                  <Columns
                    max={100}
                    unit="%"
                    height={140}
                    groups={trends.map((w) => ({
                      label: w.label,
                      tip: `Week of ${w.label}`,
                      values: [
                        {
                          key: "sla",
                          label: "Within SLA",
                          value: w.within_sla_pct,
                          color: COMPLETED,
                          note: `${w.completed_within_sla} of ${w.completed} completed`,
                        },
                      ],
                    }))}
                  />
                  <TableView
                    columns={["Week of", "Created", "Completed", "Went overdue", "Completed within SLA"]}
                    rows={trends.map((w) => [
                      w.label,
                      w.created,
                      w.completed,
                      w.overdue_flagged,
                      w.within_sla_pct == null ? "-" : `${w.within_sla_pct}% (${w.completed_within_sla} of ${w.completed})`,
                    ])}
                  />
                </section>
              )}

              {kpis.spoc_workload.length > 0 && (
              <section className="panel">
                <h3>{scope === "demand" ? "Team workload" : "SPOC workload"}</h3>
                <Legend items={[{ label: "Open", color: UNCOMPLETED }, { label: "Completed", color: COMPLETED }]} />
                <StackedBars
                  unit="project"
                  rows={kpis.spoc_workload.map((w) => ({
                    label: w.name,
                    segments: [
                      { key: "o", label: "Open", value: w.open, color: UNCOMPLETED },
                      { key: "c", label: "Completed", value: w.completed, color: COMPLETED },
                    ],
                  }))}
                />
                <TableView
                  columns={["Person", "Open", "Completed", "Overdue now"]}
                  rows={kpis.spoc_workload.map((w) => [w.name, w.open, w.completed, w.overdue])}
                />
              </section>
              )}
            </>
          )}
        </>
      )}
    </main>
  );
}
