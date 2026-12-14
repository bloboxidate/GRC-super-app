import { getDevUser } from "./devUser";
import { accessToken } from "./keycloak";
import type {
  AppNotification,
  AssessmentState,
  Attachment,
  AttachmentKind,
  Board,
  BulkAssignResult,
  CxoReport,
  CxoScope,
  Demand,
  FirewallAccessCreate,
  Holiday,
  Kpis,
  Label,
  MatrixImportResult,
  Message,
  RequestDetail,
  RequestEvent,
  RequestSummary,
  RequestType,
  Role,
  SearchHit,
  StaffMember,
  StatusChange,
  Teams,
  TrendWeek,
  User,
  UserAdmin,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, public messages: string[]) {
    super(messages.join("; "));
  }
}

// Who is calling, as headers. With Keycloak: its bearer token (kept in memory, refreshed before it expires).
// With the built-in login the browser sends the HttpOnly session cookie by itself, so nothing is added.
// In development with no sign-in the backend (AUTH_MODE=open) reads the account from X-Dev-User; this tab's choice.
async function authHeaders(): Promise<Record<string, string>> {
  const token = await accessToken();
  if (token) return { Authorization: `Bearer ${token}` };
  const who = getDevUser();
  return who ? { "X-Dev-User": who } : {};
}

// Downloads can't be plain links any more (a link can't carry a bearer token), so fetch the file with the same
// headers and hand the bytes to the browser to save.
export async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const res = await fetch(path, { credentials: "same-origin", headers: await authHeaders() });
  if (!res.ok) {
    let message = res.statusText || `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      /* not JSON */
    }
    if (res.status === 401) onUnauthorized?.();
    throw new ApiError(res.status, [message]);
  }
  const named = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "");
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = named?.[1] ?? fallbackName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

// Called when the server says the session is gone (expired, signed out elsewhere, deactivated),
// so the app can show the sign-in page.
let onUnauthorized: (() => void) | null = null;
export const setUnauthorizedHandler = (fn: (() => void) | null) => {
  onUnauthorized = fn;
};

async function request<T>(path: string, init: RequestInit = {}, opts: { quiet401?: boolean } = {}): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    credentials: "same-origin",
    // A FormData body (file upload) needs the browser to set its own multipart Content-Type.
    headers: {
      ...(init.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(await authHeaders()),
      ...init.headers,
    },
  });
  if (!res.ok) {
    let messages = [res.statusText || `HTTP ${res.status}`];
    try {
      const body = await res.json();
      if (typeof body.detail === "string") messages = [body.detail];
      else if (Array.isArray(body.detail))
        messages = body.detail.map(
          (d: { loc: (string | number)[]; msg: string }) =>
            `${d.loc.filter((p) => p !== "body").join(" › ")}: ${d.msg.replace(/^Value error, /, "")}`,
        );
    } catch {
      /* non-JSON error body */
    }
    if (res.status === 401 && !opts.quiet401) onUnauthorized?.();
    throw new ApiError(res.status, messages);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

const post = <T>(path: string, body?: unknown, opts?: { quiet401?: boolean }) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }, opts);
const put = <T>(path: string, body: unknown) => request<T>(path, { method: "PUT", body: JSON.stringify(body) });
const patch = <T>(path: string, body: unknown) => request<T>(path, { method: "PATCH", body: JSON.stringify(body) });

const qs = (params: Record<string, string | number | boolean | undefined>) => {
  const p = Object.entries(params).filter(([, v]) => v !== undefined && v !== "" && v !== false);
  return p.length ? "?" + p.map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&") : "";
};

export const api = {
  // Sign-in
  login: (username: string, password: string) => post<User>("/auth/login", { username, password }, { quiet401: true }),
  logout: () => post<void>("/auth/logout", undefined, { quiet401: true }),
  changePassword: (current_password: string, new_password: string) =>
    post<void>("/auth/change-password", { current_password, new_password }),
  me: () => request<User>("/me", {}, { quiet401: true }),
  devPersonas: () => request<{ username: string; name: string; role: string; role_label: string }[]>("/dev/personas"),

  // Requests
  requestTypes: () => request<RequestType[]>("/request-types"),
  listRequests: () => request<RequestSummary[]>("/requests"),
  getRequest: (id: string | number) => request<RequestDetail>(`/requests/${id}`),
  createFirewallRequest: (body: FirewallAccessCreate) => post<RequestDetail>("/requests", body),

  // Working a project (SPOC, demand manager, manager)
  board: () => request<Board>("/spoc/board"),
  spocRequests: (f: { status?: string; q?: string; overdue?: boolean; label_id?: number } = {}) =>
    request<RequestSummary[]>(`/spoc/requests${qs(f)}`),
  changeStatus: (id: number, body: StatusChange) => patch<RequestSummary>(`/requests/${id}/status`, body),
  updateProject: (id: number, body: { description?: string; demand_id?: number }) =>
    patch<RequestDetail>(`/requests/${id}/project`, body),
  messages: (id: number) => request<Message[]>(`/requests/${id}/messages`),
  sendMessage: (id: number, body: string, internal = false) =>
    post<Message>(`/requests/${id}/messages`, { body, internal }),
  events: (id: number) => request<RequestEvent[]>(`/requests/${id}/events`),

  // Labels (team only). Anyone who works requests lists and picks; demand managers and the manager manage them.
  labels: (f: { demand_id?: number; include_inactive?: boolean } = {}) => request<Label[]>(`/labels${qs(f)}`),
  createLabel: (name: string, demand_id?: number) => post<Label>("/labels", { name, demand_id }),
  updateLabel: (id: number, body: { name?: string; active?: boolean }) => patch<Label>(`/labels/${id}`, body),
  setLabels: (requestId: number, label_ids: number[]) => put<RequestDetail>(`/requests/${requestId}/labels`, { label_ids }),

  // Assigning (demand manager, manager)
  queue: () => request<RequestSummary[]>("/manage/queue"),
  allRequests: (
    f: { status?: string; spoc_id?: number; unassigned?: boolean; q?: string; overdue?: boolean; label_id?: number } = {},
  ) =>
    request<RequestSummary[]>(`/manage/requests${qs(f)}`),
  assign: (id: number, spoc_id: number, demand_id?: number) =>
    post<RequestSummary>(`/requests/${id}/assign`, { spoc_id, demand_id }),
  assignBulk: (request_ids: number[], spoc_id: number, demand_id?: number) =>
    post<BulkAssignResult>("/manage/assign-bulk", { request_ids, spoc_id, demand_id }),
  staff: () => request<StaffMember[]>("/staff"),
  demands: () => request<Demand[]>("/demands"),
  addDemand: (name: string) => post<Demand>("/demands", { name }),
  updateDemand: (id: number, body: { name?: string; active?: boolean }) => patch<Demand>(`/demands/${id}`, body),
  teams: () => request<Teams>("/teams"),
  holidays: () => request<Holiday[]>("/holidays"),
  addHoliday: (day: string, name: string) => post<Holiday>("/holidays", { day, name }),
  deleteHoliday: (id: number) => request<void>(`/holidays/${id}`, { method: "DELETE" }),

  // Accounts
  users: () => request<UserAdmin[]>("/users"),
  createUser: (body: {
    username: string;
    name: string;
    email: string;
    phone?: string;
    role: Role;
    demand_id?: number;
    new_demand_name?: string;
  }) => post<{ user: UserAdmin; temporary_password: string }>("/users", body),
  updateUser: (
    id: number,
    body: Partial<Pick<UserAdmin, "name" | "email" | "phone" | "role" | "active">> & {
      demand_id?: number | null;
    },
  ) => patch<UserAdmin>(`/users/${id}`, body),
  resetPassword: (id: number) => post<{ temporary_password: string }>(`/users/${id}/reset-password`),

  // Reports (manager)
  kpis: (f: { from?: string; to?: string } = {}) => request<Kpis>(`/reports/kpis${qs(f)}`),
  cxo: (f: { week?: string; demand_id?: number; scope: CxoScope }) => request<CxoReport>(`/reports/cxo${qs(f)}`),
  downloadCxo: (f: { week?: string; demand_id?: number; scope: CxoScope }, format: "csv" | "xlsx") =>
    downloadFile(`/api/reports/cxo${qs({ ...f, format })}`, `cxo-update.${format}`),
  trends: (weeks = 12) => request<{ weeks: TrendWeek[] }>(`/reports/trends${qs({ weeks })}`),

  // Files on a request, and the matrix importer
  attachments: (id: number) => request<Attachment[]>(`/requests/${id}/attachments`),
  uploadAttachment: (id: number, file: File, kind: AttachmentKind) => {
    const form = new FormData();
    form.append("file", file);
    form.append("kind", kind);
    return request<Attachment>(`/requests/${id}/attachments`, { method: "POST", body: form });
  },
  downloadAttachment: (id: number, attachmentId: number, name: string) =>
    downloadFile(`/api/requests/${id}/attachments/${attachmentId}`, name),
  deleteAttachment: (id: number, attachmentId: number) =>
    request<void>(`/requests/${id}/attachments/${attachmentId}`, { method: "DELETE" }),
  assessment: (id: number) => request<AssessmentState>(`/requests/${id}/assessment`),
  runAssessment: (id: number) => post<AssessmentState>(`/requests/${id}/assessment/run`),
  importMatrix: (file: File, mapping?: Record<string, number | null>) => {
    const form = new FormData();
    form.append("file", file);
    if (mapping) form.append("mapping", JSON.stringify(mapping));
    return request<MatrixImportResult>("/matrix/import", { method: "POST", body: form });
  },
  downloadMatrixTemplate: () => downloadFile("/api/matrix/template", "communication-matrix-template.csv"),

  // Search (the Ctrl+K palette): only requests this user may open
  search: (q: string) => request<{ query: string; hits: SearchHit[] }>(`/search${qs({ q })}`),

  // Notifications
  notifications: () => request<{ items: AppNotification[]; unread_count: number }>("/notifications"),
  markRead: (id: number) => post<void>(`/notifications/${id}/read`),
  markAllRead: () => post<void>("/notifications/read-all"),

  // Development only (APP_ENV=dev): pretend it is a later time to see reminders and holds.
  runJobs: (now?: string) => post<Record<string, number>>("/dev/run-jobs", { now }),
};
