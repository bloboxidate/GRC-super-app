import { useState, type CSSProperties, type ReactNode } from "react";

// Chart building blocks (plain HTML/CSS). Colours are the validated categorical
// slots 1-3 (see `.viz` in styles.css) and always follow the same entity:
// completed = slot 1, uncompleted = slot 2, closed = slot 3.

export interface Segment {
  key: string;
  label: string;
  value: number;
  color: string; // a CSS variable such as var(--c-completed)
}

// ---------- tooltip ----------

interface Tip {
  x: number;
  y: number;
  text: ReactNode;
}

export function useTooltip() {
  const [tip, setTip] = useState<Tip | null>(null);
  // Spread on any mark: shows the tooltip on hover and on keyboard focus.
  const bind = (text: ReactNode) => ({
    tabIndex: 0,
    onMouseEnter: (e: React.MouseEvent) => setTip({ x: e.clientX, y: e.clientY, text }),
    onMouseMove: (e: React.MouseEvent) => setTip({ x: e.clientX, y: e.clientY, text }),
    onMouseLeave: () => setTip(null),
    onFocus: (e: React.FocusEvent) => {
      const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
      setTip({ x: r.left + r.width / 2, y: r.top, text });
    },
    onBlur: () => setTip(null),
  });
  const node = tip ? (
    <div className="viz-tip" role="tooltip" style={{ left: tip.x + 12, top: tip.y + 14 }}>
      {tip.text}
    </div>
  ) : null;
  return { bind, node };
}

// ---------- legend ----------

export function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <ul className="viz-legend" aria-label="Legend">
      {items.map((i) => (
        <li key={i.label}>
          <span className="viz-swatch" style={{ background: i.color }} aria-hidden="true" />
          {i.label}
        </li>
      ))}
    </ul>
  );
}

// ---------- stacked horizontal bars ----------

export interface StackRow {
  label: string;
  segments: Segment[];
}

/** One stacked bar per row on a shared scale. Value labels sit at the bar tip; segment values are in the tooltip. */
export function StackedBars({ rows, unit = "project" }: { rows: StackRow[]; unit?: string }) {
  const { bind, node } = useTooltip();
  const max = Math.max(1, ...rows.map((r) => r.segments.reduce((n, s) => n + s.value, 0)));
  return (
    <div className="viz-bars">
      {rows.map((row) => {
        const total = row.segments.reduce((n, s) => n + s.value, 0);
        const shown = row.segments.filter((s) => s.value > 0);
        return (
          <div className="viz-row" key={row.label}>
            <div className="viz-row-label">{row.label}</div>
            <div className="viz-track" role="img" aria-label={`${row.label}: ${row.segments.map((s) => `${s.value} ${s.label.toLowerCase()}`).join(", ")}`}>
              <div className="viz-stack" style={{ width: `${(total / max) * 100}%` }}>
                {shown.map((s, i) => (
                  <div
                    key={s.key}
                    className={`viz-seg ${i === shown.length - 1 ? "last" : ""}`}
                    style={{ flexGrow: s.value, background: s.color } as CSSProperties}
                    {...bind(
                      <>
                        <strong>{row.label}</strong>
                        <br />
                        {s.label}: {s.value} {unit}
                        {s.value === 1 ? "" : "s"}
                      </>,
                    )}
                  />
                ))}
              </div>
              <span className="viz-value">{total}</span>
            </div>
          </div>
        );
      })}
      {node}
    </div>
  );
}

// ---------- single-series horizontal bars ----------

export function HBars({ rows, color, unit = "project" }: { rows: { label: string; value: number }[]; color: string; unit?: string }) {
  const { bind, node } = useTooltip();
  const max = Math.max(1, ...rows.map((r) => r.value));
  return (
    <div className="viz-bars">
      {rows.map((r) => (
        <div className="viz-row" key={r.label}>
          <div className="viz-row-label">{r.label}</div>
          <div className="viz-track" role="img" aria-label={`${r.label}: ${r.value}`}>
            <div className="viz-stack" style={{ width: `${(r.value / max) * 100}%` }}>
              {r.value > 0 && (
                <div
                  className="viz-seg last"
                  style={{ flexGrow: 1, background: color }}
                  {...bind(
                    <>
                      <strong>{r.label}</strong>
                      <br />
                      {r.value} {unit}
                      {r.value === 1 ? "" : "s"}
                    </>,
                  )}
                />
              )}
            </div>
            <span className="viz-value">{r.value}</span>
          </div>
        </div>
      ))}
      {node}
    </div>
  );
}

// ---------- table view (the accessible twin of a chart) ----------

export function TableView({ columns, rows }: { columns: string[]; rows: (string | number)[][] }) {
  return (
    <details className="viz-table">
      <summary>View as a table</summary>
      <div className="table-wrap flat">
        <table className="list">
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {r.map((c, j) => (
                  <td key={j}>{c}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

// ---------- grouped columns over time (weeks) ----------

export interface ColumnGroup {
  label: string; // the x-axis label, e.g. "9 Nov"
  tip?: ReactNode; // heading for the tooltip
  values: { key: string; label: string; value: number | null; color: string; note?: string }[];
}

/** One group of columns per period, all on a shared scale. A null value means "no data" and draws no bar. */
export function Columns({
  groups,
  max,
  unit = "",
  height = 180,
}: {
  groups: ColumnGroup[];
  max?: number;
  unit?: string;
  height?: number;
}) {
  const { bind, node } = useTooltip();
  const top = Math.max(1, max ?? Math.max(1, ...groups.flatMap((g) => g.values.map((v) => v.value ?? 0))));
  return (
    <div className="viz-columns">
      <div className="viz-axis" aria-hidden="true">
        <span>
          {top}
          {unit}
        </span>
        <span>0</span>
      </div>
      <div className="viz-plot">
        <div className="viz-cols" style={{ height }}>
          {groups.map((g) => (
            <div className="viz-col-group" key={g.label}>
              <div className="viz-col-bars">
                {g.values.map((v) =>
                  v.value == null ? null : (
                    <div
                      key={v.key}
                      className="viz-col"
                      style={{ height: `${(v.value / top) * 100}%`, background: v.color, minHeight: v.value > 0 ? 3 : 0 }}
                      {...bind(
                        <>
                          <strong>{g.tip ?? g.label}</strong>
                          <br />
                          {v.label}: {v.value}
                          {unit}
                          {v.note ? <><br />{v.note}</> : null}
                        </>,
                      )}
                    />
                  ),
                )}
              </div>
            </div>
          ))}
        </div>
        <div className="viz-col-labels">
          {groups.map((g) => (
            <span key={g.label}>{g.label}</span>
          ))}
        </div>
      </div>
      {node}
    </div>
  );
}
