import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { api, ApiError } from "../api";
import type { FirewallRule, MatrixImportResult } from "../types";

const errText = (e: unknown) => (e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);
const SHOWN_ERRORS = 12;

// Import the communication matrix from a CSV or Excel file. The server reads the file and validates every
// row with the same rules as a real submit; only the rows that pass come back as rules. Nothing is saved here:
// the rules go into the form, and submitting validates them all again.
export default function MatrixImport({
  onClose,
  onAdd,
  room,
}: {
  onClose: () => void;
  onAdd: (rules: FirewallRule[]) => void;
  room: number; // how many more rules the request can hold
}) {
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<MatrixImportResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dialog = useRef<HTMLDivElement>(null);
  const opener = useRef<Element | null>(document.activeElement);

  useEffect(() => {
    const previous = opener.current as HTMLElement | null;
    return () => previous?.focus?.();
  }, []);

  const read = async (f: File, mapping?: Record<string, number | null>) => {
    setBusy(true);
    setError(null);
    try {
      setResult(await api.importMatrix(f, mapping));
    } catch (e) {
      setResult(null);
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const choose = (f: File | null) => {
    setFile(f);
    setResult(null);
    if (f) void read(f);
  };

  const remap = (key: string, value: string) => {
    if (!file || !result) return;
    void read(file, { ...result.mapping, [key]: value === "" ? null : Number(value) });
  };

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") onClose();
    if (e.key !== "Tab" || !dialog.current) return;
    const focusable = dialog.current.querySelectorAll<HTMLElement>("a[href], button:not([disabled]), select, input");
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last?.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first?.focus();
    }
  };

  const usable = result ? Math.min(result.rules.length, room) : 0;
  const dropped = result ? result.rules.length - usable : 0;

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div
        ref={dialog}
        className="modal wide"
        role="dialog"
        aria-modal="true"
        aria-labelledby="import-title"
        onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={onKeyDown}
      >
        <h3 id="import-title">Import communication matrix</h3>
        <p className="hint" style={{ marginTop: "0.25rem" }}>
          Upload a CSV or Excel (.xlsx) file with one row per rule. We match columns by their headers and check every
          row. Rows with problems are listed so you can fix the file and upload it again.{" "}
          <button type="button" className="link-btn" onClick={() => api.downloadMatrixTemplate().catch((e) => setError(errText(e)))}>
            Download a template
          </button>
          .
        </p>

        <label className="field" style={{ marginTop: "1rem" }}>
          <span className="label">File</span>
          <input type="file" accept=".csv,.xlsx" autoFocus onChange={(e) => choose(e.target.files?.[0] ?? null)} />
        </label>

        {busy && <p className="muted">Reading the file...</p>}
        {error && (
          <p className="banner error" role="alert">
            {error}
          </p>
        )}

        {result && (
          <>
            <p className={`banner ${result.bad_rows ? "info" : "success"}`} role="status">
              <span>
                {result.total_rows} row{result.total_rows === 1 ? "" : "s"} read: <b>{result.rules.length} ready</b>
                {result.bad_rows > 0 && (
                  <>
                    , <b>{result.bad_rows} with problems</b>
                  </>
                )}
                .{result.too_many_rows && " Only the first 100 rows are read."}
              </span>
            </p>

            {result.errors.length > 0 && (
              <div className="import-errors">
                <h4>Rows to fix</h4>
                <ul>
                  {result.errors.slice(0, SHOWN_ERRORS).map((e, i) => (
                    <li key={i}>
                      Row {e.row}: <b>{result.fields.find((f) => f.key === e.field)?.label ?? e.field}</b> {e.message}
                    </li>
                  ))}
                </ul>
                {result.errors.length > SHOWN_ERRORS && (
                  <p className="hint">...and {result.errors.length - SHOWN_ERRORS} more problems.</p>
                )}
              </div>
            )}

            <details className="import-map" open={result.rules.length === 0 || Object.values(result.mapping).some((v) => v === null)}>
              <summary>Check which column is which</summary>
              <div className="map-grid">
                {result.fields.map((f) => (
                  <label key={f.key} className="field">
                    <span className="label">{f.label}</span>
                    <select
                      value={result.mapping[f.key] ?? ""}
                      disabled={busy}
                      onChange={(e) => remap(f.key, e.target.value)}
                    >
                      <option value="">Not in the file</option>
                      {result.headers.map((h, i) => (
                        <option key={i} value={i}>
                          {h}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
              </div>
            </details>

            <details className="import-map">
              <summary>Preview of the first rows</summary>
              <div className="table-wrap flat">
                <table className="list">
                  <thead>
                    <tr>
                      {result.headers.map((h, i) => (
                        <th key={i}>{h}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {result.preview.map((row, i) => (
                      <tr key={i}>
                        {result.headers.map((_, j) => (
                          <td key={j}>{row[j] ?? ""}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
            {dropped > 0 && (
              <p className="banner info" role="status">
                A request holds up to 100 rules, so only the first {usable} of the {result.rules.length} ready rows can be added.
              </p>
            )}
          </>
        )}

        <div className="modal-actions">
          <button type="button" className="btn secondary" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn"
            disabled={!result || usable === 0 || busy}
            onClick={() => result && onAdd(result.rules.slice(0, usable))}
          >
            {usable > 0 ? `Add ${usable} rule${usable === 1 ? "" : "s"}` : "Add rules"}
          </button>
        </div>
      </div>
    </div>
  );
}
