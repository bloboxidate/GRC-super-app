export type Protocol = "TCP" | "UDP" | "ICMP" | "Other";
export type Environment = "production" | "testing" | "development";

export interface FirewallRule {
  source_ip: string;
  source_owner: string;
  destination_ip: string;
  destination_owner: string;
  port: string;
  service: string;
  protocol: Protocol;
  source_function: string;
  destination_function: string;
  business_justification: string;
  technical_justification: string;
  duration_permanent: boolean;
  duration_days: number | null;
  environment: Environment;
}

export type KasperskyStatus =
  | "installed_functional"
  | "not_installed"
  | "installed_not_functional";

export const KASPERSKY_LABELS: Record<KasperskyStatus, string> = {
  installed_functional: "Installed and functional",
  not_installed: "Not installed",
  installed_not_functional: "Installed but not functional",
};

export interface FirewallAccessCreate {
  request_type: "firewall_access";
  request_name: string;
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

// ---------- workflow ----------

export type StatusKey =
  | "initiation"
  | "evaluation"
  | "pending_input"
  | "re_evaluation"
  | "on_hold"
  | "completed"
  | "closed";

export type Role = "requester" | "spoc" | "demand_manager" | "manager" | "auditor";

export type Capability =
  | "work_projects"
  | "assign"
  | "set_demand"
  | "manage_users"
  | "manage_all_roles"
  | "manage_labels" // create, rename and deactivate labels (demand manager: own type; manager: any)
  | "view_reports" // KPIs for everything (manager, auditor)
  | "view_stats" // KPIs for your own slice (SPOC: own projects; demand manager: their demand type)
  | "view_cxo"
  | "audit_read"; // read-only company-wide access (auditor)

export interface StaffBrief {
  id: number;
  name: string;
  email: string;
}

export interface Sla {
  state: "not_started" | "running" | "paused" | "overdue" | "stopped";
  due_at: string | null;
  seconds_left: number | null;
  at_risk: boolean; // running and past 75% of the window
}

export interface DemandBrief {
  id: number;
  name: string;
}

/** A team-only label on a request (empty for the requester). Inactive ones stay on requests that already have them. */
export interface LabelBrief {
  id: number;
  name: string;
  active: boolean;
}

export interface Label extends LabelBrief {
  demand: DemandBrief;
  request_count: number;
}

export interface RequestSummary {
  id: number;
  request_ref: string;
  request_type: string;
  request_name: string;
  project_no: number | null;
  demand: DemandBrief | null;
  has_description: boolean;
  status: StatusKey;
  status_label: string;
  requester_name: string;
  requester_email: string;
  created_at: string;
  updated_at: string | null;
  assigned_spoc: StaffBrief | null;
  sla: Sla;
  rule_count: number;
  first_rule: { source_ip: string; destination_ip: string; protocol: string; port: string } | null;
  pending_since: string | null;
  reopen_requested: boolean;
  awaiting_my_reply: boolean;
  viewer_is_owner: boolean;
  message_count: number;
  last_message_role: string | null;
  read_only: boolean;
  labels: LabelBrief[];
}

export interface RequestDetail extends RequestSummary {
  submitted_by_name: string;
  project_description: string | null;
  previous_spoc: StaffBrief | null;
  resolution_note: string | null;
  resolved_at: string | null;
  on_hold_at: string | null;
  requester_phone: string;
  is_project_related: boolean;
  project_assessed_by_grc: boolean | null;
  assessment_thread: string | null;
  hardening_va_passed: boolean;
  hardening_va_comment: string | null;
  kaspersky_status: KasperskyStatus;
  firewall_rules: (FirewallRule & { id: number })[];
}

export interface Board {
  statuses: { key: StatusKey; label: string }[];
  columns: Record<StatusKey, RequestSummary[]>;
}

export interface StatusChange {
  to_status: StatusKey;
  message?: string;
  note?: string;
  reason?: string;
}

export interface Message {
  id: number;
  author_name: string;
  author_role: "requester" | "spoc" | "demand_manager" | "manager";
  body: string;
  internal: boolean; // an internal note: only the team and auditors see it
  created_at: string;
}

export type AttachmentKind = "assessment" | "va_report" | "other";

export const ATTACHMENT_KIND_LABELS: Record<AttachmentKind, string> = {
  assessment: "GRC assessment",
  va_report: "VA report",
  other: "Other",
};

export interface Attachment {
  id: number;
  request_id: number;
  original_name: string;
  size: number;
  kind: AttachmentKind;
  uploaded_by_name: string;
  created_at: string;
  can_delete: boolean;
}

// The initial assessment by the local language model (team only).
export interface AssessmentFinding {
  severity: "low" | "medium" | "high";
  title: string;
  detail: string;
}

export interface AssessmentRun {
  id: number;
  status: "queued" | "running" | "done" | "failed";
  trigger: string;
  model: string | null;
  attempts: number;
  created_at: string;
  finished_at: string | null;
  error: string | null;
  result: {
    summary: string;
    risk_level: "low" | "medium" | "high";
    recommendation: "proceed" | "needs_info" | "escalate";
    findings: AssessmentFinding[];
    missing_information: string[];
    questions_for_requester: string[];
  } | null;
  documents: { name: string; kind: string; status: "read" | "truncated" | "not_read"; note: string }[];
}

export interface AssessmentState {
  enabled: boolean;
  assessment: AssessmentRun | null;
  previous: AssessmentRun | null;
  can_run: boolean;
}

export interface MatrixImportResult {
  filename: string;
  headers: string[];
  fields: { key: string; label: string }[];
  mapping: Record<string, number | null>;
  preview: string[][];
  total_rows: number;
  rules: FirewallRule[]; // the rows that passed validation
  errors: { row: number; field: string; message: string }[];
  bad_rows: number;
  too_many_rows: boolean;
}

export interface SearchHit {
  id: number;
  request_ref: string;
  request_name: string;
  status: StatusKey;
  status_label: string;
  requester_name: string;
  project_no: number | null;
  demand: string | null;
  assigned_to: string | null;
  matched: string;
}

export interface BulkAssignResult {
  assigned: number;
  failed: number;
  results: { request_id: number; request_ref: string | null; ok: boolean; error: string | null }[];
}

export interface TrendWeek {
  week_start: string;
  week_end: string;
  label: string;
  created: number;
  completed: number;
  overdue_flagged: number;
  completed_within_sla: number;
  within_sla_pct: number | null;
}

export interface RequestEvent {
  id: number;
  kind: string;
  from_status: StatusKey | null;
  to_status: StatusKey | null;
  actor_name: string;
  note: string | null;
  created_at: string;
}

export interface Holiday {
  id: number;
  day: string;
  name: string;
}

export interface AppNotification {
  id: number;
  request_id: number | null;
  kind: string;
  title: string;
  body: string;
  created_at: string;
  read_at: string | null;
}

export interface RequestType {
  key: string;
  label: string;
  description: string;
}

export interface User {
  id: string;
  username: string;
  name: string;
  email: string;
  phone: string;
  role: Role;
  role_label: string;
  staff_id: number | null;
  capabilities: Capability[];
  must_change_password: boolean;
  auth_mode?: string; // "open" = no sign-in (development)
}

export interface StaffMember {
  id: number;
  user_id: string;
  name: string;
  email: string;
  role: Exclude<Role, "requester">;
  active: boolean;
  open_count: number;
  demand_id: number | null; // the demand type (team) of a demand manager or SPOC
}

export interface UserAdmin {
  id: number;
  user_id: string;
  username: string;
  name: string;
  email: string;
  phone: string;
  role: Role;
  role_label: string;
  active: boolean;
  must_change_password: boolean;
  staff_id: number | null;
  open_count: number;
  demand: DemandBrief | null; // the demand type (team) of a demand manager or SPOC
}

export interface Demand {
  id: number;
  name: string;
  active: boolean;
  project_count: number;
  // The demand managers set to this type. A type can have any number of them.
  managers: { staff_id: number; name: string }[];
}

export interface TeamMember {
  staff_id: number;
  account_id: number | null;
  name: string;
  email: string;
  role: Role;
  active: boolean;
  open_count: number;
}

// A demand type is the team: its demand managers (any number) and its SPOCs.
export interface Team {
  demand: DemandBrief;
  active: boolean;
  project_count: number;
  managers: TeamMember[];
  members: TeamMember[]; // the SPOCs
}

export interface Teams {
  teams: Team[];
  unassigned: TeamMember[]; // demand managers and SPOCs with no demand type yet (manager only)
}

export interface Kpis {
  generated_at: string;
  date_from: string | null;
  date_to: string | null;
  scope: "all" | "demand" | "self"; // whose projects the figures cover
  scope_label: string; // "All projects", the demand type, or the SPOC's name
  // `unassigned` (requests waiting for a SPOC) is null for a SPOC, who has no queue.
  totals: { projects: number; completed: number; uncompleted: number; closed: number; unassigned: number | null };
  by_demand: { demand: string; completed: number; uncompleted: number; closed: number; total: number }[];
  statuses: { key: StatusKey; label: string; count: number }[];
  sla: {
    overdue_now: number;
    completed_total: number;
    completed_within_sla: number;
    within_sla_pct: number | null;
    avg_days_to_complete: number | null;
  };
  spoc_workload: { staff_id: number; name: string; role: Role; open: number; completed: number; overdue: number }[];
}

export type CxoScope = "all" | "completed" | "uncompleted";

export interface CxoRow {
  request_id: number;
  project_no: number;
  demand: string | null;
  request_name: string;
  description: string | null;
  status: StatusKey;
  status_label: string;
}

export interface CxoReport {
  generated_at: string;
  week_start: string;
  week_end: string;
  week_label: string;
  scope: CxoScope;
  demand: string | null;
  rows: CxoRow[];
}
