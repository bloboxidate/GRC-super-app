import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { Label, RequestDetail } from "../types";
import LabelChips from "./LabelChips";

/** The Labels panel on a request page, for the team (the requester never gets it).
 *  People who work the request tick any number of the labels that already exist for its demand type and save;
 *  new labels are created by demand managers on the Team page, never here. */
export default function LabelPanel({
  req,
  canEdit,
  onSaved,
}: {
  req: RequestDetail;
  canEdit: boolean;
  onSaved: (updated: RequestDetail) => void;
}) {
  const [available, setAvailable] = useState<Label[] | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set(req.labels.map((l) => l.id)));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const current = req.labels.map((l) => l.id).sort().join(",");
  // Follow the request when it changes elsewhere (the 30 s refresh, another person's save).
  useEffect(() => {
    setPicked(new Set(req.labels.map((l) => l.id)));
  }, [current]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!canEdit || !req.demand) return;
    api.labels({ demand_id: req.demand.id }).then(setAvailable).catch(() => setAvailable([]));
  }, [canEdit, req.demand?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const dirty = [...picked].sort().join(",") !== current;
  // Inactive labels already on the request stay selectable (so they can be taken off), but are not offered otherwise.
  const options = [
    ...(available ?? []).map((l) => ({ id: l.id, name: l.name, active: true })),
    ...req.labels.filter((l) => !(available ?? []).some((a) => a.id === l.id)),
  ].sort((a, b) => a.name.localeCompare(b.name));

  const toggle = (id: number) =>
    setPicked((p) => {
      const next = new Set(p);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      onSaved(await api.setLabels(req.id, [...picked]));
    } catch (e) {
      setError(e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="panel label-panel" aria-label="Labels">
      <h3>Labels</h3>
      {!canEdit && (req.labels.length ? <LabelChips labels={req.labels} /> : <p className="hint">No labels on this request.</p>)}
      {canEdit && (
        <>
          <p className="hint">
            Only the team sees labels, never the requester. Choose as many as fit. New labels are created by demand managers on
            the Team page.
          </p>
          {available === null && <div className="skeleton-row" aria-busy="true" />}
          {available !== null && options.length === 0 && (
            <p className="hint">
              There are no labels for {req.demand?.name} yet. A demand manager can add some on the Team page.
            </p>
          )}
          {options.length > 0 && (
            <div className="label-picker" role="group" aria-label="Choose labels">
              {options.map((o) => (
                <button
                  key={o.id}
                  type="button"
                  className={picked.has(o.id) ? "label-toggle on" : "label-toggle"}
                  aria-pressed={picked.has(o.id)}
                  onClick={() => toggle(o.id)}
                >
                  {o.name}
                  {!o.active && " (not in use)"}
                </button>
              ))}
            </div>
          )}
          {error && (
            <p className="banner error" role="alert">
              {error}
            </p>
          )}
          <button className="btn small" disabled={saving || !dirty} onClick={save}>
            {saving ? "Saving..." : "Save labels"}
          </button>
        </>
      )}
    </section>
  );
}
