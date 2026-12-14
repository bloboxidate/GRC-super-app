import { KASPERSKY_LABELS, type FirewallRule, type KasperskyStatus } from "../types";
import { ArrowIcon } from "./Icons";

export interface FirewallRequestData {
  request_name: string;
  project_no?: number | null;
  demand?: { id: number; name: string } | null;
  project_description?: string | null;
  requester_name: string;
  requester_email: string;
  requester_phone: string;
  is_project_related: boolean;
  project_assessed_by_grc: boolean | null;
  assessment_thread: string | null;
  hardening_va_passed: boolean;
  hardening_va_comment: string | null;
  kaspersky_status: KasperskyStatus;
  rules: FirewallRule[];
}

const yn = (v: boolean | null) => (v === null ? "Not applicable" : v ? "Yes" : "No");
const duration = (r: FirewallRule) =>
  r.duration_permanent ? "Permanent" : `${r.duration_days} day${r.duration_days === 1 ? "" : "s"}`;

// Read-only rendering shared by the review step and the request detail page.
// Pass onEdit to show "Edit" links that jump back to the matching form step.
export default function RequestView({
  data,
  onEdit,
}: {
  data: FirewallRequestData;
  onEdit?: (step: 1 | 2) => void;
}) {
  return (
    <>
      <section className="view-section">
        <header>
          <h3>Request information</h3>
          {onEdit && (
            <button type="button" className="link-btn" onClick={() => onEdit(1)}>
              Edit
            </button>
          )}
        </header>
        <dl className="kv">
          <dt>Request name</dt>
          <dd>{data.request_name}</dd>
          {data.project_no != null && (
            <>
              <dt>Project</dt>
              <dd>
                #{data.project_no}
                {data.demand ? ` · ${data.demand.name}` : ""}
              </dd>
            </>
          )}
          {data.project_description && (
            <>
              <dt>Description</dt>
              <dd className="pre">{data.project_description}</dd>
            </>
          )}
          <dt>Requester</dt>
          <dd>{data.requester_name}</dd>
          <dt>Email</dt>
          <dd>
            <a href={`mailto:${data.requester_email}`}>{data.requester_email}</a>
          </dd>
          <dt>Phone</dt>
          <dd>{data.requester_phone}</dd>
          <dt>Related to a project</dt>
          <dd>{yn(data.is_project_related)}</dd>
          {data.is_project_related && (
            <>
              <dt>Project assessed by GRC</dt>
              <dd>{yn(data.project_assessed_by_grc)}</dd>
            </>
          )}
          {data.assessment_thread && (
            <>
              <dt>GRC assessment reference</dt>
              <dd className="pre">{data.assessment_thread}</dd>
            </>
          )}
          <dt>All elements passed hardening and vulnerability assessment</dt>
          <dd>{yn(data.hardening_va_passed)}</dd>
          {data.hardening_va_comment && (
            <>
              <dt>Which elements passed or failed</dt>
              <dd className="pre">{data.hardening_va_comment}</dd>
            </>
          )}
          <dt>Kaspersky</dt>
          <dd>{KASPERSKY_LABELS[data.kaspersky_status]}</dd>
        </dl>
      </section>

      <section className="view-section">
        <header>
          <h3>
            Communication rules <span className="muted">({data.rules.length})</span>
          </h3>
          {onEdit && (
            <button type="button" className="link-btn" onClick={() => onEdit(2)}>
              Edit
            </button>
          )}
        </header>
        {data.rules.map((r, i) => (
          <article key={i} className="rule-view">
            <header>
              <span className="flow">
                {r.source_ip} <ArrowIcon /> {r.destination_ip}
              </span>
              <span className="chip">
                {r.protocol} {r.port}
              </span>
              <span className="chip cap">{r.environment}</span>
              <span className="chip">{duration(r)}</span>
            </header>
            <dl className="kv">
              <dt>Source owner</dt>
              <dd>{r.source_owner}</dd>
              <dt>Source function</dt>
              <dd className="pre">{r.source_function}</dd>
              <dt>Destination owner</dt>
              <dd>{r.destination_owner}</dd>
              <dt>Destination function</dt>
              <dd className="pre">{r.destination_function}</dd>
              <dt>Service on the port</dt>
              <dd>{r.service}</dd>
              <dt>Business need</dt>
              <dd className="pre">{r.business_justification}</dd>
              <dt>Technical need</dt>
              <dd className="pre">{r.technical_justification}</dd>
            </dl>
          </article>
        ))}
      </section>
    </>
  );
}
