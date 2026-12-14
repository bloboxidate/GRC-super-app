import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../api";
import { useUser } from "../auth";
import {
  KASPERSKY_LABELS,
  type Environment,
  type FirewallAccessCreate,
  type FirewallRule,
  type KasperskyStatus,
  type Protocol,
} from "../types";
import { OptionCards, YesNoChoice } from "./Choice";
import { ArrowIcon, CheckIcon } from "./Icons";
import MatrixImport from "./MatrixImport";
import PendingFiles, { type PendingFile } from "./PendingFiles";
import RequestView from "./RequestView";

type YesNo = boolean | null;
type Step = 1 | 2 | 3;

interface FormState {
  requestName: string;
  requesterName: string;
  requesterEmail: string;
  requesterPhone: string;
  isProject: YesNo;
  assessed: YesNo;
  thread: string;
  hardening: YesNo;
  hardeningComment: string;
  kaspersky: KasperskyStatus | null;
  rules: FirewallRule[];
}

const STEPS = ["Your details", "Communication rules", "Review and submit"];
const MAX_RULES = 100;
const DRAFT_KEY = "grc-sr:draft:firewall_access";

const emptyRule = (): FirewallRule => ({
  source_ip: "",
  source_owner: "",
  destination_ip: "",
  destination_owner: "",
  port: "",
  service: "",
  protocol: "TCP",
  source_function: "",
  destination_function: "",
  business_justification: "",
  technical_justification: "",
  duration_permanent: false,
  duration_days: null,
  environment: "production",
});

const isBlankRule = (r: FirewallRule) =>
  !r.source_ip.trim() &&
  !r.destination_ip.trim() &&
  !r.port.trim() &&
  !r.service.trim() &&
  !r.source_owner.trim() &&
  !r.destination_owner.trim() &&
  !r.source_function.trim() &&
  !r.destination_function.trim() &&
  !r.business_justification.trim() &&
  !r.technical_justification.trim();

// Unsent drafts are a per-browser convenience; storage may be blocked, so every
// access is guarded and the form works without it.
function loadDraft(): Partial<FormState> | null {
  try {
    const raw = localStorage.getItem(DRAFT_KEY);
    return raw ? (JSON.parse(raw) as Partial<FormState>) : null;
  } catch {
    return null;
  }
}
function saveDraft(state: FormState | null) {
  try {
    if (state) localStorage.setItem(DRAFT_KEY, JSON.stringify(state));
    else localStorage.removeItem(DRAFT_KEY);
  } catch {
    /* ignore */
  }
}

const IPV4 = /^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}(\/([0-9]|[12]\d|3[0-2]))?$/;
const IPV6 = /^[0-9a-fA-F:]*:[0-9a-fA-F:.]*(\/\d{1,3})?$/;
const ipLooksValid = (v: string) => IPV4.test(v.trim()) || IPV6.test(v.trim());

function portProblem(v: string): string | null {
  const m = /^(\d{1,5})(?:-(\d{1,5}))?$/.exec(v.trim());
  if (!m) return "port must be a number like 443 or a range like 8000-8100";
  const lo = Number(m[1]);
  const hi = m[2] ? Number(m[2]) : lo;
  if (lo < 1 || hi > 65535 || lo > hi) return "port must be between 1 and 65535 and the range must go up";
  return null;
}

function ruleProblems(rules: FirewallRule[]): string[] {
  const out: string[] = [];
  rules.forEach((r, i) => {
    const n = `Rule ${i + 1}`;
    if (!ipLooksValid(r.source_ip)) out.push(`${n}: source IP isn't a valid address or CIDR (for example 10.0.0.5 or 10.0.0.0/24)`);
    if (!ipLooksValid(r.destination_ip)) out.push(`${n}: destination IP isn't a valid address or CIDR`);
    const p = portProblem(r.port);
    if (p) out.push(`${n}: ${p}`);
  });
  return out;
}

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <label className="field">
      <span className="label">{label}</span>
      {children}
      {hint && <span className="hint">{hint}</span>}
    </label>
  );
}

function Stepper({ step }: { step: Step }) {
  return (
    <ol className="stepper" aria-label="Progress">
      {STEPS.map((label, i) => {
        const n = (i + 1) as Step;
        const state = n < step ? "done" : n === step ? "current" : "todo";
        return (
          <li key={label} className={state === "done" ? "done" : ""} aria-current={state === "current" ? "step" : undefined}>
            <span className="step-dot">{state === "done" ? <CheckIcon /> : n}</span>
            <span className="step-label">{label}</span>
          </li>
        );
      })}
    </ol>
  );
}

export default function FirewallForm() {
  const user = useUser();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const copyFrom = params.get("from");
  const draftAtMount = useRef(loadDraft() !== null);
  const [copyNote, setCopyNote] = useState<string | null>(null);
  const [showImport, setShowImport] = useState(false);
  const [pending, setPending] = useState<PendingFile[]>([]);
  const [fileProblemText, setFileProblemText] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);

  const initial = useMemo<FormState>(
    () => ({
      requestName: "",
      requesterName: user.name,
      requesterEmail: user.email,
      requesterPhone: user.phone,
      isProject: null,
      assessed: null,
      thread: "",
      hardening: null,
      hardeningComment: "",
      kaspersky: null,
      rules: [emptyRule()],
    }),
    [user],
  );
  const initialJson = useRef(JSON.stringify(initial));

  const [restored, setRestored] = useState(false);
  const [form, setForm] = useState<FormState>(() => {
    const d = loadDraft();
    if (!d) return initial;
    const rules = Array.isArray(d.rules) && d.rules.length > 0 ? d.rules.map((r) => ({ ...emptyRule(), ...r })) : initial.rules;
    return { ...initial, ...d, rules };
  });
  const [step, setStep] = useState<Step>(1);
  const [errors, setErrors] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const firstRender = useRef(true);

  useEffect(() => {
    setRestored(JSON.stringify(form) !== initialJson.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    saveDraft(JSON.stringify(form) === initialJson.current ? null : form);
  }, [form]);

  // "Request again": start from an earlier request of yours. Files are not copied, and every answer
  // (especially the security checks and the GRC assessment) should be confirmed again before submitting.
  useEffect(() => {
    if (!copyFrom) return;
    let cancelled = false;
    api
      .getRequest(copyFrom)
      .then((r) => {
        if (cancelled) return;
        setForm({
          requestName: r.request_name,
          requesterName: r.requester_name,
          requesterEmail: r.requester_email,
          requesterPhone: r.requester_phone,
          isProject: r.is_project_related,
          assessed: r.project_assessed_by_grc,
          thread: r.assessment_thread ?? "",
          hardening: r.hardening_va_passed,
          hardeningComment: r.hardening_va_comment ?? "",
          kaspersky: r.kaspersky_status,
          rules: r.firewall_rules.map(({ id: _id, ...rule }) => ({ ...emptyRule(), ...rule })),
        });
        setRestored(false);
        setStep(1);
        setCopyNote(
          `Started from ${r.request_ref}. Check every answer before you submit, especially the security checks. ` +
            "Files are not copied." +
            (draftAtMount.current ? " Your earlier unsent draft was replaced." : ""),
        );
      })
      .catch(() => !cancelled && setCopyNote("We couldn't copy that request. You can start a new one below."))
      .finally(() => !cancelled && setParams({ type: "firewall_access" }, { replace: true }));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [copyFrom]);

  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    window.scrollTo({ top: 0 });
    headingRef.current?.focus();
  }, [step]);

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((f) => ({ ...f, [key]: value }));
  const setRule = (i: number, patch: Partial<FirewallRule>) =>
    setForm((f) => ({ ...f, rules: f.rules.map((r, idx) => (idx === i ? { ...r, ...patch } : r)) }));
  const duplicateRule = (i: number) =>
    setForm((f) => ({ ...f, rules: [...f.rules.slice(0, i + 1), { ...f.rules[i]! }, ...f.rules.slice(i + 1)] }));
  const removeRule = (i: number) =>
    setForm((f) => ({ ...f, rules: f.rules.filter((_, idx) => idx !== i) }));

  const startOver = () => {
    saveDraft(null);
    setForm(initial);
    setRestored(false);
    setCopyNote(null);
    setPending([]);
    setFileProblemText(null);
    setStep(1);
    setErrors([]);
  };

  const addImported = (imported: FirewallRule[]) => {
    setForm((f) => {
      const base = f.rules.length === 1 && isBlankRule(f.rules[0]!) ? [] : f.rules;
      return { ...f, rules: [...base, ...imported].slice(0, MAX_RULES) };
    });
    setShowImport(false);
    setErrors([]);
  };

  const payload = (): FirewallAccessCreate => ({
    request_type: "firewall_access",
    request_name: form.requestName.trim(),
    requester_name: form.requesterName.trim(),
    requester_email: form.requesterEmail.trim(),
    requester_phone: form.requesterPhone.trim(),
    is_project_related: form.isProject === true,
    project_assessed_by_grc: form.isProject ? form.assessed : null,
    assessment_thread: form.isProject && form.assessed ? form.thread.trim() : null,
    hardening_va_passed: form.hardening === true,
    hardening_va_comment: form.hardening === false ? form.hardeningComment.trim() : null,
    kaspersky_status: form.kaspersky as KasperskyStatus,
    rules: form.rules.map((r) => ({ ...r, duration_days: r.duration_permanent ? null : r.duration_days })),
  });

  const goTo = (s: Step) => {
    setErrors([]);
    setStep(s);
  };

  const fromDetails = (e: FormEvent) => {
    e.preventDefault();
    // The same rule as the server (digits with an optional +, spaces, - ( ) .; 6 to 15 digits), so a typo is caught here
    // and not only after the person has filled in every rule.
    const phone = form.requesterPhone.trim();
    const digits = phone.replace(/\D/g, "").length;
    if (!/^\+?[\d\s().-]+$/.test(phone) || digits < 6 || digits > 15) {
      setErrors(["Phone number: use 6 to 15 digits. A leading +, spaces, dashes and brackets are fine."]);
      window.scrollTo({ top: 0 });
      return;
    }
    goTo(2);
  };

  const fromRules = (e: FormEvent) => {
    e.preventDefault();
    const problems = ruleProblems(form.rules);
    if (problems.length) {
      setErrors(problems);
      window.scrollTo({ top: 0 });
      return;
    }
    goTo(3);
  };

  const submit = async () => {
    setSubmitting(true);
    setErrors([]);
    try {
      const created = await api.createFirewallRequest(payload());
      saveDraft(null);
      // The request exists now. Attach the chosen files; if some fail, say so on the request page,
      // where they can be added again, instead of losing the request.
      const failed: string[] = [];
      if (pending.length > 0) {
        setUploading(true);
        for (const p of pending) {
          try {
            await api.uploadAttachment(created.id, p.file, p.kind);
          } catch (e) {
            failed.push(`${p.file.name}: ${e instanceof ApiError ? e.messages.join(" ") : (e as Error).message}`);
          }
        }
      }
      navigate(`/requests/${created.id}`, {
        state: {
          justCreated: true,
          uploadErrors: failed.length
            ? `The request was created, but some files could not be attached. ${failed.join(" ")} You can add them under Files.`
            : undefined,
        },
      });
    } catch (e) {
      setErrors(e instanceof ApiError ? e.messages : [(e as Error).message]);
      window.scrollTo({ top: 0 });
    } finally {
      setSubmitting(false);
      setUploading(false);
    }
  };

  const errorBanner = errors.length > 0 && (
    <div className="banner error" role="alert">
      <strong>Fix these before continuing:</strong>
      <ul>
        {errors.map((m, i) => (
          <li key={i}>{m}</li>
        ))}
      </ul>
    </div>
  );

  return (
    <div>
      <div className="page-intro">
        <h2 ref={headingRef} tabIndex={-1} style={{ outline: "none" }}>
          Firewall access request
        </h2>
        <p>Takes a few minutes. We save your progress in this browser until you submit.</p>
      </div>

      {copyNote && step === 1 && (
        <div className="banner info" role="status">
          <span>{copyNote}</span>
          <button type="button" className="link-btn" onClick={startOver}>
            Start empty instead
          </button>
        </div>
      )}
      {restored && step === 1 && !copyNote && (
        <div className="banner info" role="status">
          <span>We restored your unsent draft.</span>
          <button type="button" className="link-btn" onClick={startOver}>
            Start over
          </button>
        </div>
      )}

      <Stepper step={step} />
      {errorBanner}

      {step === 1 && (
        <form onSubmit={fromDetails} className="step-body">
          <section className="panel">
            <h3>What is this request called?</h3>
            <p className="hint">A short name your SPOC and the management team will recognise.</p>
            <Field label="Request name">
              <input
                required
                maxLength={120}
                value={form.requestName}
                placeholder="For example: Payroll app to database access"
                onChange={(e) => set("requestName", e.target.value)}
              />
            </Field>
          </section>

          <section className="panel">
            <h3>Who is this request for?</h3>
            <p className="hint">
              Filled in from your sign-in. Change it if you are submitting for someone else. GRC
              uses these details to contact the requester.
            </p>
            <div className="grid">
              <Field label="Requester name">
                <input required autoComplete="name" value={form.requesterName} onChange={(e) => set("requesterName", e.target.value)} />
              </Field>
              <Field label="Company email">
                <input required type="email" autoComplete="email" value={form.requesterEmail} placeholder="name@company.com" onChange={(e) => set("requesterEmail", e.target.value)} />
              </Field>
              <Field label="Phone number">
                <input required type="tel" autoComplete="tel" value={form.requesterPhone} placeholder="+20 10 0000 0000" onChange={(e) => set("requesterPhone", e.target.value)} />
              </Field>
            </div>
          </section>

          <section className="panel">
            <h3>Project and GRC assessment</h3>
            <p className="hint">Tell us whether this access belongs to a project and whether GRC has already looked at it.</p>
            <YesNoChoice
              name="isProject"
              label="Is this request related to a project?"
              value={form.isProject}
              onChange={(v) =>
                setForm((f) => ({ ...f, isProject: v, ...(v ? {} : { assessed: null, thread: "" }) }))
              }
            />
            {form.isProject && (
              <div className="reveal">
                <YesNoChoice
                  name="assessed"
                  label="Was the project assessed by GRC?"
                  value={form.assessed}
                  onChange={(v) => setForm((f) => ({ ...f, assessed: v, ...(v ? {} : { thread: "" }) }))}
                />
              </div>
            )}
            {form.isProject && form.assessed && (
              <div className="reveal">
                <Field
                  label="GRC assessment reference"
                  hint="The assessment is usually an email thread. Give the subject, date, who took part and the GRC conclusion, or the assessment reference number."
                >
                  <textarea required rows={4} value={form.thread} onChange={(e) => set("thread", e.target.value)} />
                </Field>
              </div>
            )}
          </section>

          <section className="panel">
            <h3>Security checks</h3>
            <p className="hint">Answer for the servers listed in your communication rules.</p>
            <YesNoChoice
              name="hardening"
              label="Did every source and destination element pass hardening and vulnerability assessment?"
              value={form.hardening}
              onChange={(v) => setForm((f) => ({ ...f, hardening: v, ...(v ? { hardeningComment: "" } : {}) }))}
            />
            {form.hardening === false && (
              <div className="reveal">
                <Field label="Which elements passed and which did not?" hint="List each element and its result. If none passed, say so.">
                  <textarea
                    required
                    rows={4}
                    value={form.hardeningComment}
                    placeholder="Example: 10.0.0.5 passed. 192.168.1.10 failed the vulnerability assessment (open CVEs)."
                    onChange={(e) => set("hardeningComment", e.target.value)}
                  />
                </Field>
              </div>
            )}
            <OptionCards<KasperskyStatus>
              name="kaspersky"
              label="Kaspersky status"
              value={form.kaspersky}
              onChange={(v) => set("kaspersky", v)}
              options={(Object.keys(KASPERSKY_LABELS) as KasperskyStatus[]).map((k) => ({ value: k, label: KASPERSKY_LABELS[k] }))}
            />
          </section>

          <section className="panel">
            <h3>Supporting files</h3>
            <p className="hint">
              Attach the GRC assessment email thread and any vulnerability assessment reports, so the SPOC doesn't have to
              ask for them.
            </p>
            {fileProblemText && (
              <p className="banner error" role="alert">
                {fileProblemText}
              </p>
            )}
            <PendingFiles
              files={pending}
              onChange={setPending}
              onProblem={setFileProblemText}
              defaultKind={form.isProject && form.assessed ? "assessment" : "other"}
            />
          </section>

          <div className="actionbar">
            <span className="hint">Step 1 of 3</span>
            <div className="right">
              <button className="btn" type="submit">
                Continue
              </button>
            </div>
          </div>
        </form>
      )}

      {step === 2 && (
        <form onSubmit={fromRules} className="step-body">
          <section className="panel import-panel">
            <div>
              <h3>Already have the rules in a spreadsheet?</h3>
              <p className="hint">
                Import a CSV or Excel file instead of typing each rule. We check every row and show what needs fixing.
              </p>
            </div>
            <button type="button" className="btn secondary" onClick={() => setShowImport(true)}>
              Import from CSV or Excel
            </button>
          </section>
          {form.rules.map((r, i) => (
            <section key={i} className="rule" aria-label={`Rule ${i + 1}`}>
              <div className="rule-head">
                <div>
                  <h3>Rule {i + 1}</h3>
                  <span className="summary">
                    {r.source_ip || "source"} to {r.destination_ip || "destination"}
                    {r.port ? `, ${r.protocol} ${r.port}` : ""}
                  </span>
                </div>
                <div>
                  <button type="button" className="link-btn" onClick={() => duplicateRule(i)}>
                    Duplicate
                  </button>
                  {form.rules.length > 1 && (
                    <button type="button" className="link-btn danger" onClick={() => removeRule(i)}>
                      Remove
                    </button>
                  )}
                </div>
              </div>
              <div className="rule-body">
                <div className="endpoints">
                  <div className="endpoint">
                    <h4>Source</h4>
                    <Field label="IP address" hint="A single address or a CIDR range">
                      <input required inputMode="decimal" value={r.source_ip} placeholder="10.0.0.5 or 10.0.0.0/24" onChange={(e) => setRule(i, { source_ip: e.target.value })} />
                    </Field>
                    <Field label="Owner">
                      <input required value={r.source_owner} onChange={(e) => setRule(i, { source_owner: e.target.value })} />
                    </Field>
                    <Field label="What does this server do?">
                      <textarea required rows={2} value={r.source_function} onChange={(e) => setRule(i, { source_function: e.target.value })} />
                    </Field>
                  </div>
                  <div className="endpoint-arrow" aria-hidden="true">
                    <ArrowIcon />
                  </div>
                  <div className="endpoint">
                    <h4>Destination</h4>
                    <Field label="IP address" hint="A single address or a CIDR range">
                      <input required inputMode="decimal" value={r.destination_ip} placeholder="192.168.1.10" onChange={(e) => setRule(i, { destination_ip: e.target.value })} />
                    </Field>
                    <Field label="Owner">
                      <input required value={r.destination_owner} onChange={(e) => setRule(i, { destination_owner: e.target.value })} />
                    </Field>
                    <Field label="What does this server do?">
                      <textarea required rows={2} value={r.destination_function} onChange={(e) => setRule(i, { destination_function: e.target.value })} />
                    </Field>
                  </div>
                </div>

                <h4 className="sub">Connection</h4>
                <div className="grid">
                  <Field label="Port" hint="One port, or a range like 8000-8100">
                    <input required inputMode="numeric" value={r.port} placeholder="443" onChange={(e) => setRule(i, { port: e.target.value })} />
                  </Field>
                  <Field label="Protocol">
                    <select value={r.protocol} onChange={(e) => setRule(i, { protocol: e.target.value as Protocol })}>
                      <option>TCP</option>
                      <option>UDP</option>
                      <option>ICMP</option>
                      <option>Other</option>
                    </select>
                  </Field>
                  <Field label="Service running on the port" hint="For example HTTPS (nginx)">
                    <input required value={r.service} onChange={(e) => setRule(i, { service: e.target.value })} />
                  </Field>
                  <Field label="Server environment">
                    <select value={r.environment} onChange={(e) => setRule(i, { environment: e.target.value as Environment })}>
                      <option value="production">Production</option>
                      <option value="testing">Testing</option>
                      <option value="development">Development</option>
                    </select>
                  </Field>
                </div>

                <div className="duration">
                  <fieldset className="field">
                    <legend>How long is access needed?</legend>
                    <div className="seg">
                      {[
                        { v: false, label: "Temporary" },
                        { v: true, label: "Permanent" },
                      ].map((o) => (
                        <label key={o.label}>
                          <input
                            className="visually-hidden"
                            type="radio"
                            name={`duration-${i}`}
                            checked={r.duration_permanent === o.v}
                            onChange={() => setRule(i, { duration_permanent: o.v })}
                          />
                          <span>{o.label}</span>
                        </label>
                      ))}
                    </div>
                  </fieldset>
                  {!r.duration_permanent && (
                    <div className="reveal">
                      <Field label="Number of days">
                        <input
                          required
                          type="number"
                          min={1}
                          max={3650}
                          value={r.duration_days ?? ""}
                          onChange={(e) => setRule(i, { duration_days: e.target.value ? Number(e.target.value) : null })}
                        />
                      </Field>
                    </div>
                  )}
                </div>

                <h4 className="sub" style={{ marginTop: "1.25rem" }}>Why is this needed?</h4>
                <Field label="Business need" hint="What business outcome depends on this access?">
                  <textarea required rows={3} value={r.business_justification} onChange={(e) => setRule(i, { business_justification: e.target.value })} />
                </Field>
                <Field label="Technical need" hint="Why does it have to be this source, destination and port?">
                  <textarea required rows={3} value={r.technical_justification} onChange={(e) => setRule(i, { technical_justification: e.target.value })} />
                </Field>
              </div>
            </section>
          ))}

          <button
            type="button"
            className="btn secondary"
            disabled={form.rules.length >= MAX_RULES}
            onClick={() => setForm((f) => ({ ...f, rules: [...f.rules, emptyRule()] }))}
          >
            Add another rule
          </button>

          <div className="actionbar">
            <button type="button" className="btn secondary" onClick={() => goTo(1)}>
              Back
            </button>
            <div className="right">
              <button className="btn" type="submit">
                Continue to review
              </button>
            </div>
          </div>
        </form>
      )}

      {showImport && (
        <MatrixImport
          onClose={() => setShowImport(false)}
          onAdd={addImported}
          room={MAX_RULES - (form.rules.length === 1 && isBlankRule(form.rules[0]!) ? 0 : form.rules.length)}
        />
      )}

      {step === 3 && (
        <div className="step-body">
          <RequestView data={payload()} onEdit={(s) => goTo(s)} />
          {pending.length > 0 && (
            <section className="view-section">
              <header>
                <h3>Files to attach</h3>
                <button type="button" className="link-btn" onClick={() => goTo(1)}>
                  Edit
                </button>
              </header>
              <ul className="files">
                {pending.map((p) => (
                  <li key={`${p.file.name}-${p.file.size}`}>
                    <span className="file-name">{p.file.name}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <div className="actionbar">
            <button type="button" className="btn secondary" onClick={() => goTo(2)} disabled={submitting}>
              Back
            </button>
            <div className="right">
              <button className="btn" onClick={submit} disabled={submitting}>
                {uploading ? "Uploading files..." : submitting ? "Submitting..." : "Submit request"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
