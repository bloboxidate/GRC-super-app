import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import type { Demand, Label } from "../types";

const errText = (e: unknown) => (e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);

/** Label management on the Team page: demand managers create, rename and deactivate the labels of their own demand
 *  type; the manager does it for any type. SPOCs only choose from these, on a request. Labels are never deleted:
 *  deactivating one keeps it on the requests that already have it but stops it being added to others. */
export default function LabelsAdmin() {
  const { can } = useAuth();
  const isManager = can("manage_all_roles");
  const [labels, setLabels] = useState<Label[] | null>(null);
  const [demands, setDemands] = useState<Demand[]>([]);
  const [name, setName] = useState("");
  const [demandId, setDemandId] = useState("");
  const [editing, setEditing] = useState<{ id: number; name: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api.labels({ include_inactive: true }).then(setLabels).catch((e) => setError(errText(e)));
  }, []);

  useEffect(() => {
    load();
    api.demands().then(setDemands).catch(() => undefined);
  }, [load]);

  const types = demands.filter((d) => d.active);
  // A demand manager has one type (the server decides which); the manager chooses.
  const needsType = isManager;

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      load();
      return true;
    } catch (e) {
      setError(errText(e));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const create = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    if (await run(() => api.createLabel(name, needsType ? Number(demandId) : undefined))) setName("");
  };

  const groups = new Map<string, Label[]>();
  for (const l of labels ?? []) groups.set(l.demand.name, [...(groups.get(l.demand.name) ?? []), l]);

  return (
    <section className="panel" aria-label="Labels">
      <h3>Labels</h3>
      <p className="hint">
        Team-only tags for sorting requests, one list per demand type. SPOCs choose from these; only you can add new ones. A label
        you stop using stays on the requests that have it.
      </p>
      <form className="label-form" onSubmit={create}>
        <label className="field grow">
          <span className="label">New label</span>
          <input value={name} maxLength={40} onChange={(e) => setName(e.target.value)} placeholder="For example: PCI" />
        </label>
        {needsType && (
          <label className="field">
            <span className="label">Demand type</span>
            <select value={demandId} onChange={(e) => setDemandId(e.target.value)} required>
              <option value="">Choose...</option>
              {types.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <button className="btn small" disabled={busy || !name.trim() || (needsType && !demandId)}>
          Add label
        </button>
      </form>
      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}
      {labels && labels.length === 0 && <p className="hint">No labels yet.</p>}
      {[...groups.entries()].map(([type, list]) => (
        <div key={type} className="label-group">
          <h4>{type}</h4>
          <ul className="label-admin-list">
            {list.map((l) => (
              <li key={l.id} className={l.active ? "" : "off"}>
                {editing?.id === l.id ? (
                  <form
                    className="label-form"
                    onSubmit={async (e) => {
                      e.preventDefault();
                      if (await run(() => api.updateLabel(l.id, { name: editing.name }))) setEditing(null);
                    }}
                  >
                    <input
                      aria-label={`New name for ${l.name}`}
                      value={editing.name}
                      maxLength={40}
                      autoFocus
                      onChange={(e) => setEditing({ id: l.id, name: e.target.value })}
                    />
                    <button className="btn small" disabled={busy || !editing.name.trim()}>
                      Save
                    </button>
                    <button type="button" className="btn small secondary" onClick={() => setEditing(null)}>
                      Cancel
                    </button>
                  </form>
                ) : (
                  <>
                    <span className="label-chip">{l.name}</span>
                    <span className="muted">
                      {l.request_count} request{l.request_count === 1 ? "" : "s"}
                      {l.active ? "" : " · not in use"}
                    </span>
                    <span className="label-actions">
                      <button className="btn small secondary" onClick={() => setEditing({ id: l.id, name: l.name })}>
                        Rename
                      </button>
                      <button
                        className="btn small secondary"
                        disabled={busy}
                        onClick={() => run(() => api.updateLabel(l.id, { active: !l.active }))}
                      >
                        {l.active ? "Stop using" : "Use again"}
                      </button>
                    </span>
                  </>
                )}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}
