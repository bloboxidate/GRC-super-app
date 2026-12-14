import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { dateTime } from "../lib/format";
import type { AssessmentRun, AssessmentState } from "../types";

const errText = (e: unknown) => (e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);

const RISK: Record<string, string> = { low: "Low risk", medium: "Medium risk", high: "High risk" };
const ADVICE: Record<string, string> = {
  proceed: "Looks complete and reasonable",
  needs_info: "Ask the requester for more",
  escalate: "Needs senior review",
};

function Result({ run }: { run: AssessmentRun }) {
  const r = run.result!;
  return (
    <>
      <div className="ai-badges">
        <span className={`chip ai-risk ${r.risk_level}`}>{RISK[r.risk_level]}</span>
        <span className="chip">{ADVICE[r.recommendation]}</span>
        {run.finished_at && <span className="muted small-text">{dateTime.format(new Date(run.finished_at))}</span>}
      </div>
      {/* Every string from the model is rendered as plain text by React: it can't inject markup. */}
      <p className="ai-summary">{r.summary}</p>
      {r.findings.length > 0 && (
        <>
          <h4>Findings</h4>
          <ul className="ai-findings">
            {r.findings.map((f, i) => (
              <li key={i}>
                <span className={`chip ai-risk ${f.severity}`}>{f.severity}</span> <strong>{f.title}</strong>
                <div className="muted">{f.detail}</div>
              </li>
            ))}
          </ul>
        </>
      )}
      {r.missing_information.length > 0 && (
        <>
          <h4>Missing information</h4>
          <ul>{r.missing_information.map((m, i) => <li key={i}>{m}</li>)}</ul>
        </>
      )}
      {r.questions_for_requester.length > 0 && (
        <>
          <h4>Suggested questions for the requester</h4>
          <ul>{r.questions_for_requester.map((q, i) => <li key={i}>{q}</li>)}</ul>
        </>
      )}
      {run.documents.length > 0 && (
        <>
          <h4>Documents considered</h4>
          <ul className="ai-docs">
            {run.documents.map((d, i) => (
              <li key={i}>
                <strong>{d.name}</strong>{" "}
                <span className={`chip ${d.status === "read" ? "" : "warn"}`}>
                  {d.status === "read" ? "read" : d.status === "truncated" ? "partly read" : "not read"}
                </span>
                {d.note && <div className="muted small-text">{d.note}</div>}
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}

// The first-pass assessment of the request by the local language model, for the team only (the server refuses the
// requester). It is a draft: it never changes the request, and a person decides.
export default function Assessment({ requestId }: { requestId: number }) {
  const [state, setState] = useState<AssessmentState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api.assessment(requestId).then(setState).catch((e) => setError(errText(e)));
  }, [requestId]);
  useEffect(load, [load]);

  // Keep looking while a run is waiting or in progress.
  const status = state?.assessment?.status;
  useEffect(() => {
    if (status !== "queued" && status !== "running") return;
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [status, load]);

  if (state && !state.enabled) return null; // no model configured on this server
  if (!state && !error) return null;

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      setState(await api.runAssessment(requestId));
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const latest = state?.assessment ?? null;
  const shown = latest?.result ? latest : (state?.previous ?? null);
  const waiting = latest && (latest.status === "queued" || latest.status === "running");

  return (
    <section className="panel ai-panel" aria-labelledby="ai-title">
      <header className="ai-head">
        <div>
          <h3 id="ai-title">Initial assessment</h3>
          <p className="hint">
            A draft from a language model running on this computer, based on the answers and the attached documents. It can be wrong and
            decides nothing: read the request yourself.
          </p>
        </div>
        {state?.can_run && (
          <button type="button" className="btn small secondary" onClick={run} disabled={busy || !!waiting}>
            {waiting ? "Assessing..." : "Assess again"}
          </button>
        )}
      </header>
      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}
      {!latest && state && <p className="muted">No assessment yet.</p>}
      {waiting && (
        <p className="banner info" role="status">
          {latest!.status === "running"
            ? "The model is reading this request..."
            : latest!.attempts > 0 && latest!.error
              ? `Could not reach the model, will try again. ${latest!.error}`
              : "Queued. It starts a few seconds after the last file is added."}
        </p>
      )}
      {latest?.status === "failed" && (
        <p className="banner error" role="alert">
          The assessment failed. {latest.error}
        </p>
      )}
      {shown && <Result run={shown} />}
      {shown && shown !== latest && (
        <p className="muted small-text">
          {waiting ? "This is the previous assessment; a newer one is being prepared." : "This is the last successful assessment."}
        </p>
      )}
    </section>
  );
}
