# Assign me a SPOC: API & Functions Reference

> Every API endpoint and function, and what it does. Keep this file current: update it whenever an endpoint, schema, validation rule or function is added, changed or removed.
> See also: [handoff.md](handoff.md) and [Integration.md](Integration.md).

_Last updated: 2026-12-14 (**section 1h: labels (4 new endpoints, `label_id` filters, `labels` on cards, `labels_changed` and `auto_close` events), the auto-close job (`closed` in the job counts), 53 operations, 422 tests**; earlier the same day: full re-sync: **49 operations** across 9 routers checked against the route decorators in `backend/app/routers/`, 391 tests with the real per-file counts in section 5, the stale "Keycloak not implemented" and "add the bearer token here" notes removed; earlier: 2026-11-30 deactivating a person in Keycloak mode (1f), the Team page hides deactivated people (4a); 2026-11-25 initial assessment (1g) and Keycloak mode (1f); 2026-11-18 role-scoped KPIs (1b), a demand type IS the team (1c, 3, 5); 1d files, matrix import, search, bulk assign, trends, Excel export, auditor, internal notes, at-risk)_

**Endpoint map by router file (53 operations):** `requests.py` 5 (me, request-types, create/list/get request) · `workflow.py` 19 (board, SPOC list, status, messages x2, events, manage queue/requests, assign, assign-bulk, project, staff, holidays x3, notifications x3, dev run-jobs) · `admin.py` 8 (users x4, teams, demands x3) · `reports.py` 3 (kpis, trends, cxo) · `attachments.py` 4 · `assessment.py` 2 · `labels.py` 4 (list, create, rename/deactivate, set a request's labels) · `matrix.py` 2 · `search.py` 1 · `auth.py` 5 (auth config, dev personas, login, logout, change-password). `/docs` on the running backend is the machine-generated truth for shapes; `backend/app/schemas.py` holds the models.

Base URL (dev): `http://localhost:8000` directly, or `http://localhost:5173` through the Vite proxy. All endpoints are under `/api`. Interactive docs: `/docs` on the backend.
Every endpoint except `POST /api/auth/login` needs a signed-in user: the HttpOnly session cookie, or `Authorization: Bearer <session token>`. Unauthenticated calls get 401. A user who still has a temporary password gets 403 on everything except `GET /api/me`, change-password and logout.

## 1. HTTP endpoints (`backend/app/routers/requests.py`)

### `GET /api/me`: `me()`
Returns the currently signed-in user. The frontend calls it at startup to learn who is logged in, and uses `email` / `phone` to prefill the request form (the requester can edit them).
- **Response 200:** `{id, username, name, email, phone, role, role_label, staff_id, capabilities[], must_change_password, auth_mode}`. Works with a temporary password so the UI can show the change screen. `auth_mode` is `open` (dev, no sign-in) or `local`.

### `GET /api/request-types`: `request_types()`
Returns the request types available to create. The UI uses it to build the "New request" picker.
- **Response 200:** `[ { "key": "firewall_access", "label": "Firewall Access Request", "description": "..." } ]`

### `POST /api/requests`: `create_request(body, db, user)`
Creates a service request and all of its firewall rules in one transaction.
- The submitting account (`submitted_by_id`, `submitted_by_name`) is taken from the authenticated user, never from the client. The **requester** (`requester_name`, `requester_email`, `requester_phone`) comes from the body, because the requester may be someone other than the logged-in user.
- `request_ref` is generated as `SR-<year>-<count+1, 4 digits>` `status` is set to `initiation`, the managers are notified, and a `submitted` event is logged. The response is the full request (see section 1a for the extra workflow fields).
- **Body** (`FirewallAccessCreate`):
  | Field | Type | Rules |
  |---|---|---|
  | `request_type` | `"firewall_access"` | Must be exactly this value |
  | `requester_name` | string | 1–200 chars, trimmed |
  | `requester_email` | string | Basic email format (`x@y.z`), max 254. Not restricted to a domain |
  | `requester_phone` | string | Digits with optional leading `+`, spaces, `-`, `()`, `.`; 6–15 digits |
  | `is_project_related` | bool | required |
  | `project_assessed_by_grc` | bool or null | Required when `is_project_related` is true. Forced to null when not project related |
  | `assessment_thread` | string or null | Free text, usually a summary of the GRC email thread or a reference number. Required (non-blank) when assessed is true. Cleared otherwise. Max 4000 chars |
  | `hardening_va_passed` | bool | required |
  | `hardening_va_comment` | string or null | **Required (non-blank) when `hardening_va_passed` is false** (which elements passed or failed, or that none passed). Cleared to null when true. Max 4000 chars |
  | `kaspersky_status` | `installed_functional` / `not_installed` / `installed_not_functional` | required enum |
  | `rules` | array of rule | 1 to 100 items |
- **Rule** (`FirewallRuleIn`):
  | Field | Type | Rules |
  |---|---|---|
  | `source_ip`, `destination_ip` | string | Valid IPv4/IPv6 address or CIDR (CIDR host bits allowed) |
  | `source_owner`, `destination_owner`, `service` | string | 1–200 chars, trimmed |
  | `port` | string | `"443"` or a range `"8000-8100"`; 1–65535; range must be ascending |
  | `protocol` | `TCP` / `UDP` / `ICMP` / `Other` | enum |
  | `source_function`, `destination_function`, `business_justification`, `technical_justification` | string | 1–4000 chars, trimmed, non-empty |
  | `duration_permanent` | bool | required |
  | `duration_days` | int or null | 1–3650. Required when not permanent. Set to null when permanent |
  | `environment` | `production` / `testing` / `development` | enum |
- **Response 201:** `ServiceRequestOut` (see section 2).
- **Errors:** `422` with FastAPI's `detail` array (one entry per failing field).

### `GET /api/requests`: `list_requests(db, user)`
Lists the requests **submitted by the current account** (`submitted_by_id`), newest first. Used by the My Requests page.
- **Response 200:** array of `ServiceRequestSummary` (see section 2).

### `GET /api/requests/{request_id}`: `get_request(request_id, db, user)`
Returns one request with all its rules. Used by the detail page.
- **Response 200:** `ServiceRequestOut`.
- **Errors:** `404` when the id doesn't exist **or belongs to another user** (deliberately the same response, so ids can't be probed).

### Auth-related error
- `501` with `AUTH_MODE '<mode>' is not implemented yet` when `AUTH_MODE` is none of `local`, `open` or `keycloak` (a typo in the variable).
- `X-Dev-User` is honoured only in `AUTH_MODE=open` (dev, section 1e); with the real login on it is ignored.

## 1a. Workflow endpoints (`backend/app/routers/workflow.py`, added 2026-11-15)
Roles: **R** = any signed-in user who may view the request (owner, the assigned worker, a worker it was taken from, or any demand manager / manager); **S** = SPOC, demand manager or manager (`require_worker`); **assigner** = demand manager or manager (`require_assigner`); **manager** = manager only. Errors use `{"detail": "..."}`; workflow rule failures are 403/409/422 with a plain sentence.

| Endpoint | Who | What it does |
|---|---|---|
| `GET /api/spoc/board` | S | `{statuses:[{key,label}], columns:{status:[card]}}` for requests assigned to me, plus requests a hold took from me in `on_hold` with `read_only: true`. Each column sorted by soonest SLA due date |
| `GET /api/spoc/requests?status=&q=&overdue=` | S | Same set as a flat, filtered, sorted list. `q` matches reference, requester name/email and the first rule's IPs |
| `PATCH /api/requests/{id}/status` | R (only assigned SPOC or manager succeed) | Body `{to_status, message?, note?, reason?}`. Moves a request (drag and drop). `pending_input` needs `message`, `completed` needs `note`, `closed` needs `reason` (422 otherwise). `on_hold` is refused (409). Unassigned requests refuse (409 "Assign a SPOC first"). Same status is a no-op. Returns the updated card |
| `GET /api/requests/{id}/messages` | R | Conversation, oldest first: `{id, author_name, author_role, body, created_at}` |
| `POST /api/requests/{id}/messages` | R | Body `{body}` (1-4000 chars). Requester reply rules: Pending input moves to Re-evaluation and restarts the SLA; active statuses restart the SLA; On hold records a reopen request for the managers; Completed/Closed returns 409. SPOC/manager messages need an assigned SPOC. Notifies the other side |
| `GET /api/requests/{id}/events` | R | Activity timeline: `{kind, from_status, to_status, actor_name, note, created_at}`. Kinds: `submitted`, `assigned`, `status_changed`, `sla_restarted`, `reminder_sent`, `auto_hold`, `reopen_requested`, `sla_overdue` |
| `GET /api/manage/queue` | assigner | Unassigned requests (new, and held ones), reopen requests first, then oldest first |
| `GET /api/manage/requests?status=&spoc_id=&unassigned=&q=&overdue=` | assigner | All requests with filters |
| `POST /api/requests/{id}/assign` | assigner | Body `{spoc_id}`. Assigns or reassigns an active SPOC (422 otherwise; 409 for Completed/Closed). First assignment starts the SLA; assigning a held request moves it to Re-evaluation with a fresh SLA; a reassignment keeps the SLA. Notifies the new SPOC, the requester and (on reassign) the old SPOC |
| `GET /api/staff` | assigner | Team with `open_count` (open assigned requests) |
| `GET /api/demands` | assigner | Demands with `project_count` (see 1b) |
| `PATCH /api/requests/{id}/project` | R | Body `{description?, demand_id?}`. Description: the assigned worker or any assigner (1-500 chars). Demand: assigners only, must be active. 409 until the request has been assigned. Returns the detail |
| `GET/POST /api/holidays`, `DELETE /api/holidays/{id}` | assigner | Public holidays skipped by the working-day count (`{day: "YYYY-MM-DD", name}`); 409 on a duplicate day |
| `GET /api/notifications` | any | My latest 30 in-app notifications plus `unread_count` |
| `POST /api/notifications/{id}/read`, `POST /api/notifications/read-all` | any | Mark read (204). Another user's notification is 404 |
| `POST /api/dev/run-jobs` | assigner, `APP_ENV=dev` only | Body `{now?}`. Runs the reminder / auto-hold / overdue jobs and flushes the outbox as if it were `now`. Returns counts. 404 outside dev |

Changed existing endpoints: `GET /api/me` now returns `role` (`requester|spoc|manager`) and `staff_id`; `GET /api/requests` and `GET /api/requests/{id}` return the richer card/detail shape below (status label, SPOC, SLA, `awaiting_my_reply`, `viewer_is_owner`, `reopen_requested`, `read_only`, first rule, message count). `POST /api/requests` now also notifies managers.

### Card shape (`ServiceRequestSummary`)
`id, request_ref, request_type, status, status_label, requester_name, requester_email, created_at, updated_at, assigned_spoc{id,name,email}|null, sla{state,due_at,seconds_left}, rule_count, first_rule{source_ip,destination_ip,protocol,port}|null, pending_since, reopen_requested, awaiting_my_reply, viewer_is_owner, message_count, last_message_role, read_only`. `sla.state` is `not_started | running | paused | overdue | stopped`. The detail (`ServiceRequestOut`) adds `submitted_by_name, previous_spoc, resolution_note, resolved_at, on_hold_at, requester_phone`, the questionnaire fields and `firewall_rules[]`. Every datetime is UTC with a timezone marker.

## 1b. Sign-in, accounts, demands and reports (added 2026-11-15)
| Endpoint | Who | What it does |
|---|---|---|
| `POST /api/auth/login` | anyone | Body `{username, password}` (username is case-insensitive). 200 returns the user and sets the HttpOnly, SameSite=Lax `spoc_session` cookie. 401 `Incorrect username or password.` (same for unknown user, wrong password, inactive account). 429 after 5 failures for 15 minutes |
| `POST /api/auth/logout` | signed in | Deletes the server-side session and the cookie (204) |
| `POST /api/auth/change-password` | signed in (even with a temporary password) | Body `{current_password, new_password}`. 403 wrong current password, 422 policy (10+ chars, a letter and a digit) or same password. Signs out the user's other sessions (204) |
| `GET /api/users` | `manage_users` | Accounts with role, status, `must_change_password`, open count. Sorted manager, demand manager, spoc, requester |
| `POST /api/users` | `manage_users` | Body `{username, name, email, phone?, role}`. Returns `{user, temporary_password}` (shown once; the user must change it). Demand managers may create requester and spoc only (403 otherwise); 409 duplicate username; 422 bad username/email/role |
| `PATCH /api/users/{id}` | `manage_users` | Change name, email, phone, role, active. Demand managers can only touch requester/spoc accounts. 409 if you change your own role/active, or would leave no active manager. Deactivating signs the user out |
| `POST /api/users/{id}/reset-password` | `manage_users` | New one-time temporary password; the user is signed out and must change it |
| `GET /api/demands` | assigner, auditor | `{id, name, active, project_count, managers[{staff_id, name}]}`: the demand types and their active demand managers (any number). A demand manager sees only their own type. (Until 2026-11-18 this returned `owner_staff_id`/`owner_name`.) |
| `POST /api/demands` | manager | `{name}`; 409 if the name exists (case-insensitive). Demand managers are attached to a type with `demand_id` on `/api/users` |
| `PATCH /api/demands/{id}` | manager | Rename or activate/deactivate. Inactive types can't be chosen for new assignments |
| `GET /api/reports/kpis?from=&to=` | `view_reports` (manager, auditor) or `view_stats` (demand manager, SPOC); requesters 403 | `{scope, scope_label, totals{projects,completed,uncompleted,closed,unassigned}, by_demand[], statuses[], sla{overdue_now,completed_total,completed_within_sla,within_sla_pct,avg_days_to_complete}, spoc_workload[]}`. Projects are requests assigned at least once; `from`/`to` filter on creation date. **Role-scoped (2026-11-18)** by `scope.stats_clause`: manager and auditor `scope: "all"` (everything); a demand manager `scope: "demand"`, `scope_label` = their demand type, covering that type's projects (held ones included), `unassigned` = the shared queue, `by_demand` just their type, `spoc_workload` = the type's team (demand managers and SPOCs); a SPOC `scope: "self"`, `scope_label` = their name, covering the projects assigned to them now (not ones a hold took from them), `unassigned: null`, `spoc_workload: []`. A demand manager with no demand type gets `scope_label: "No demand type yet"` and zeros |
| `GET /api/reports/cxo?week=&demand_id=&scope=&format=` | `view_cxo` (SPOC, demand manager, manager) | **Weekly**: projects acted on during the Sunday-Saturday week containing `week` (default this week), limited to the caller's slice: manager all, demand manager their Demand's projects and team's assignments, SPOC their own. `scope` = `all` / `completed` / `uncompleted`. JSON: `{generated_at, week_start, week_end, week_label, scope, demand, rows[{request_id, project_no, demand, request_name, description, status, status_label}]}` sorted by project number. CSV: attachment `cxo-update-week-of-<Sunday>.csv`, UTF-8 BOM, columns Project ID, DEMAND, Request name, Description, Status; cells starting with `=`, `+`, `-`, `@` get a leading `'` |

`POST /api/requests` now requires `request_name` (1-120 chars). Cards and details gain `request_name`, `project_no`, `demand{id,name}`, `has_description`; the detail adds `project_description`. `POST /api/requests/{id}/assign` takes `{spoc_id, demand_id?}`; the Demand is required the first time (422 otherwise), any active staff member can be assigned, and the first assignment sets `project_no`. Leaving Initiation needs a description (422 "Add a short description...").

## 1c. Teams and scoped access (added 2026-11-15)
| Endpoint | Who | What it does |
|---|---|---|
**Since 2026-11-18 a demand type IS the team** (its demand managers and its SPOCs, all with `staff.demand_id`); `team_lead_id` no longer exists in any request or response.
| `GET /api/teams` | `manage_users` | `{teams[{demand{id,name}, active, project_count, managers[member], members[member]}], unassigned[member]}` where a member is `{staff_id, account_id, name, email, role, active, open_count}`. One entry per demand type (`managers` = its demand managers, `members` = its SPOCs). `unassigned` = demand managers and SPOCs with no type (manager only). A demand manager gets only their own type |
| `POST /api/users` | `manage_users` | For a **SPOC** the manager must give `demand_id` (an existing active type; 422 otherwise, also for `new_demand_name`); a demand manager caller's SPOC joins their own type (422 if they have none; 403 if they send `demand_id` or `new_demand_name`). For a new **demand manager** (manager only) exactly one of `demand_id` (any active type, even one that already has people) or `new_demand_name`. 403/422 messages are plain sentences |
| `PATCH /api/users/{id}` | `manage_users` | `demand_id` (**manager only**, 403 for others; demand managers and SPOCs only, 422 for anyone else; `null` takes them off their type; 422 for an inactive or unknown type): the person's demand type, changeable at any time, also with open projects (they stay with the SPOC). Also valid when promoting a requester to SPOC in the same call. A demand manager can't leave or be deactivated while they are the **last active** demand manager of their type (409). A demand manager turned SPOC keeps the type; any other role clears it; renaming/deactivating/reactivating never touches it. `UserAdminOut.demand` shows the type of a demand manager or SPOC |
| `GET /api/users`, `POST /api/users/{id}/reset-password`, `PATCH` | `manage_users` | A demand manager lists everyone on their type (themselves, the other demand managers, the SPOCs) but manages (reset password, deactivate) only the **SPOCs of their own type** (403 otherwise) |
| `GET /api/staff` | assigner | Who can be assigned: everyone for the manager; for a demand manager everyone on their demand type (the team, themselves included). Rows include `demand_id` (was `team_lead_id`) |
| `GET /api/manage/queue`, `GET /api/manage/requests` | assigner | A demand manager sees the shared queue (no demand type yet), their demand type's projects and anything assigned to their type's people; the manager sees all |
| `POST /api/requests/{id}/assign` | assigner | A demand manager: only their own demand type's project and only people of that type (its SPOCs and demand managers, themselves included): 403 for another type's person and for the manager. The manager picks a demand type and then one of its demand managers or SPOCs, or a manager (422 otherwise). A type with no active demand manager can't take work (422). Picking a queue request as a demand manager sets their own type |
| `PATCH /api/requests/{id}/project` | R | A demand manager may only set their own demand type; changing it is refused (422) if the assigned person isn't on the new type's team |
| any request endpoint | R | A request outside a demand manager's scope returns 404 |

## 1e. Open mode, no sign-in (added 2026-11-18, `APP_ENV=dev` only)
With `AUTH_MODE=open` (the default in dev) the "signed-in user" is named by the `X-Dev-User: <username>` header, or `?dev_user=<username>` on a plain link, or `DEV_DEFAULT_USER`, or the first active manager when nothing is sent. Unknown or inactive names get 401. All the endpoints above then behave exactly as for that account (roles and scopes unchanged); the temporary-password block does not apply. With the real login (`AUTH_MODE=local`) the header and parameter are ignored.
| Endpoint | Who | What it does |
|---|---|---|
| `GET /api/dev/personas` | anyone, open mode only (404 otherwise) | `[{username, name, role, role_label}]` of active accounts, ordered manager, demand manager, SPOC, auditor, requester. Feeds the top-bar switcher; no emails, ids or hashes |
| `GET /api/me` | signed-in / open | Now also returns `auth_mode` (`open` or `local`), which makes the UI show the switcher instead of the user menu |
Open mode raises 500 ("only allowed with APP_ENV=dev") when `APP_ENV` is anything else. Functions: `auth.auth_mode()`, `auth._open_user(request, db)`. Frontend: `src/devUser.ts` (`getDevUser`, `setDevUser`, `adoptUserFromAddress`, `withDevUser`, `tabLink`), `components/DevSwitcher.tsx`, `api.devPersonas()`; `api.matrixTemplateUrl` is now a function. Tests: `tests/test_open_mode.py` (14): header picks the account (all roles), case-insensitive, default manager, `DEV_DEFAULT_USER`, unknown and inactive refused, temporary password ignored, roles still enforced, `?dev_user=`, personas list and its 404, refused outside dev, header ignored with the login on, default follows `APP_ENV`. `conftest.py` sets `AUTH_MODE=local` so the rest of the suite (305 tests) tests the real login.

## 1f. Keycloak mode (added 2026-11-25, `AUTH_MODE=keycloak`)
The "signed-in user" is the holder of a valid Keycloak access token sent as `Authorization: Bearer <jwt>` (no cookie, no `X-Dev-User`). 401 for a missing, malformed, expired, wrongly signed, wrong-issuer or other-client token (a local session token is not one); 503 when Keycloak's keys can't be fetched. The role is the strongest realm role in the token (`manager`, `demand_manager`, `spoc`, `auditor`, `requester`; none = requester).
| Endpoint | Who | What it does |
|---|---|---|
| `GET /api/auth/config` | anyone (no sign-in) | `{mode}`; with Keycloak also `{url, realm, client_id}` so the browser can start the login. Works in every mode |
| `GET /api/me` | signed in | Same shape; `auth_mode` is `keycloak`, `must_change_password` always false |
| `POST /api/auth/login`, `POST /api/auth/change-password` | | 501 (Keycloak does it) |
| `POST /api/users`, `POST /api/users/{id}/reset-password` | `manage_users` | 409 "... is managed in Keycloak. Use the Keycloak admin console." |
| `PATCH /api/users/{id}` | `manage_users` | 409 if the body has `name`, `email`, `phone`, `role` or `active: true` (or `active: false` together with another field); `{demand_id}` alone still works (manager only, as before). **`{active: false}` alone works (2026-11-30)**: Keycloak never tells us it deleted someone, so this is how a manager (or a demand manager, for the SPOCs of their type) takes a person off the team. Same guards as in the other modes (not yourself, not the last manager, not the last demand manager of a type); history is kept; the next valid Keycloak sign-in re-activates the person, so there is no "activate" |
Everything else behaves as for any signed-in user. Backend functions (`app/keycloak.py`): `settings()` (env), `signing_key(token)` (cached JWKS lookup, replaced in tests), `decode_token(token)` (verification, raises 401/503), `role_from_claims(claims)`, `user_from_claims(claims, db)` (find by `keycloak_sub`, else link by username, else create; `_sync` copies name/email/active/role to `accounts` and `staff` and writes only on a difference; never clears `demand_id` for a SPOC or demand manager; handles two first requests racing), `auth._keycloak_user`. Schema: `accounts.keycloak_sub` (nullable, unique index `ix_accounts_keycloak_sub`, added by `migrate.ensure_schema`; `migrate.INDEXES` is now `(table, statement)` pairs). Frontend: `src/keycloak.ts` (`startAuth`, `accessToken`, `keycloakLogin`, `keycloakLogout`, `keycloakAccountUrl`, `keycloakActive`), `api.ts` `authHeaders()` (async: bearer, else `X-Dev-User`), `downloadFile(path, fallbackName)`, `api.downloadCxo(filter, "csv" | "xlsx")`, `api.downloadAttachment(id, attachmentId, name)`, `api.downloadMatrixTemplate()` (these replace `cxoCsvUrl`, `cxoXlsxUrl`, `attachmentUrl`, `matrixTemplateUrl` and `withDevUser`). Tests: `tests/test_keycloak.py` (36).

## 1g. Initial assessment by the local model (added 2026-11-25)
Team only: the same audience as internal notes (`serialize.sees_internal_notes`: SPOCs, demand managers, managers and auditors, never the requester, not even a SPOC looking at their own request). Both endpoints open the request through `serialize.get_visible` first (404 for requests you can't see), then 403 "Only the team can see the initial assessment."
| Endpoint | Who | What it does |
|---|---|---|
| `GET /api/requests/{id}/assessment` | team + auditor | `{enabled, assessment, previous, can_run}`. `assessment` = the latest run `{id, status (queued/running/done/failed), trigger, model, attempts, created_at, run_after, started_at, finished_at, error, result, documents[{name, kind, status (read/truncated/not_read), note}]}`; `result` = `{summary, risk_level low/medium/high, recommendation proceed/needs_info/escalate, findings[{severity,title,detail}], missing_information[], questions_for_requester[]}`. `previous` = the latest finished run while a newer one is queued or running. `enabled` is false when `LLM_BASE_URL` is unset. `can_run` = enabled and `wf.can_work` |
| `POST /api/requests/{id}/assessment/run` | people who can work it (not auditors: 403) | Queues a fresh run that starts at the next scheduler tick (202, same body as the GET). 409 when the feature is off, a run is already queued or running, or the request has used its 10 runs |
Runs are queued by `assessment.enqueue` when a request is created (trigger `submitted`) and when the requester adds or removes a file (`files_changed`); a run already waiting just has its start pushed back (`ASSESSMENT_DELAY_SECONDS`, default 20), so a batch of uploads is one run. Nothing is queued when the inputs (answers + file hashes + model name) equal the last finished run, or after 10 runs per request. Functions: `app/assessment.py` `enabled`, `answers_text`, `input_hash`, `load_documents` (reads each file through `attachments.file_path`, shares the character budget fairly with `_shares`, escapes `</document`), `build_messages`, `_chat` (httpx POST to `{LLM_BASE_URL}/chat/completions` with a JSON-schema `response_format`), `parse_result` (drops `<think>` blocks, clips over-long strings and lists), `ask` (one retry on a malformed answer), `enqueue`, `recover` (running rows back to queued at startup), `process_queue` (one run; a model server that can't be reached re-queues with 60 s then 300 s back-off, three attempts, then `failed`; a bad answer is `failed` at once; never raises), `runs_used`. `app/doc_text.py` `read_text(name, ext, data)`: PDF (pypdf, first 30 pages, scans give "no text"), docx, xlsx (values only, 3 sheets, 200 rows), csv, txt, eml (headers, body, attachment names); `.msg` and images are "not read" with the reason; never raises. `scheduler.run_assessments` (every 10 s, `max_instances=1`). Env: `LLM_BASE_URL`, `LLM_MODEL` (default `sr-assessor`), `LLM_API_KEY`, `LLM_TIMEOUT` (300), `LLM_MAX_INPUT_CHARS` (30000), `ASSESSMENT_DELAY_SECONDS` (20). Table `assessments` (created by `create_all`, additive). Frontend: `components/Assessment.tsx` (panel on the request page for non-owners with `work_projects` or the auditor; polls every 5 s while queued or running; hidden when `enabled` is false), `api.assessment`, `api.runAssessment`, types `AssessmentState` / `AssessmentRun`. Tests: `tests/test_assessment.py` (36).

## 1h. Labels and the automatic close (added 2026-12-14)
Labels are team-only tags on requests, one list per demand type (rules: `handoff.md` section 22). **Requesters never see them**: `labels` is `[]` on every card and detail for the requester (and for a SPOC or demand manager looking at their own request), and `labels_changed` events are hidden from them.
| Endpoint | Who | What it does |
|---|---|---|
| `GET /api/labels?demand_id=&include_inactive=` | `work_projects` or `audit_read` (requesters 403) | `[{id, name, active, demand{id,name}, request_count}]` ordered by demand type then name. A SPOC or demand manager gets only their own demand type's labels (a different `demand_id` gives `[]`); the manager and auditor get every type's. Inactive labels are left out unless `include_inactive=true` **and** the caller has `manage_labels` |
| `POST /api/labels` | `manage_labels` (demand manager, manager) | Body `{name (1-40, trimmed, inner whitespace collapsed), demand_id?}`. A demand manager's own type is used (403 for a different `demand_id`, 409 if they have no type); the manager must give an active `demand_id` (422 otherwise). 409 when the type already has that name, ignoring case. 201 with the label. SPOC, auditor, requester: 403 |
| `PATCH /api/labels/{id}` | `manage_labels` | Body `{name?, active?}`. Rename (409 on a duplicate within the type) or deactivate/reactivate. A demand manager reaches only their own type's labels (404 for others). There is **no delete** |
| `PUT /api/requests/{id}/labels` | `work_projects`, and the person must be able to work this request and not be its requester | Body `{label_ids: []}` (any number; duplicates dropped): the request's complete new label set, so `[]` clears it. Opens the request through `serialize.get_visible` first (404). 403 for the requester, an auditor, someone looking at their own request, or a SPOC who is not assigned. 409 when the request has no demand type yet. 422 for an unknown id, a label of another demand type, or an inactive label that is not already on the request. Logs one `labels_changed` event ("Added: A, B. Removed: C.") only when the set changed. Returns the request detail |
Other changes: every card and detail (`ServiceRequestSummary`, `ServiceRequestOut`) has `labels: [{id, name, active}]` (team only); `GET /api/spoc/requests` and `GET /api/manage/requests` take `label_id` (a card matches when it carries that label); a request that changes demand type loses the old type's labels (event `labels_changed`, "(the demand type changed)"). New event kinds in `GET /api/requests/{id}/events`: `labels_changed` (hidden from the requester) and `auto_close`. `reports.ACTION_KINDS` now contains `auto_close` (the closed project shows in that week's CXO update) and deliberately not `labels_changed`.
**Automatic close:** `workflow.run_scheduled_jobs` (every 5 minutes and at startup) closes a request that has been On hold for `CLOSE_AFTER_HOLD` (14 days) unless the requester has already replied (`reopen_requested_at` set). It sets status Closed, `resolved_at`, `resolution_note` "Closed automatically: the request stayed on hold for two weeks.", logs `auto_close` (System, On hold to Closed) and notifies the requester, the previous SPOC and the owning demand managers and managers (kind `closed`). It returns `{reminders, holds, closed, overdue, at_risk}`; `POST /api/dev/run-jobs` returns the same counts. The auto-hold notification now says the request closes after two more weeks on hold.
Functions: `workflow.set_request_labels(db, req, actor, label_ids, now)`, `workflow._drop_foreign_labels`, `workflow._names` (one-line label list for the event note), `routers/labels.py` (`list_labels`, `create_label`, `update_label`, `set_labels`, `_manageable`, `_own_type_id`, `_taken`, `_out`). Models: `Label`, `request_labels` in `models.py`. Capability `manage_labels` in `auth.CAPABILITIES` (demand manager, manager). Frontend: `api.labels`, `api.createLabel`, `api.updateLabel`, `api.setLabels`, types `Label` / `LabelBrief`, components `LabelChips`, `LabelPanel`, `LabelsAdmin`. Tests: `tests/test_labels.py` (30); `tests/test_auth.py` adds `/api/labels` to the RBAC matrix and `manage_labels` to the capability lists.

## 2. Response shapes (`backend/app/schemas.py`)
These are the original v1 shapes; the current card and detail shapes (with status label, SPOC, SLA, project and Demand fields, `read_only`, attachments count and so on) are described in sections 1a, 1b and 1d, and `schemas.py` is the source of truth.
- **`ServiceRequestSummary`:** `id`, `request_ref`, `request_type`, `status`, `requester_name`, `created_at`.
- **`ServiceRequestOut`** (extends Summary): `updated_at`, `submitted_by_name`, `requester_email`, `requester_phone`, `is_project_related`, `project_assessed_by_grc`, `assessment_thread`, `hardening_va_passed`, `hardening_va_comment`, `kaspersky_status`, `firewall_rules[]`.
- **`FirewallRuleOut`:** all rule fields above plus `id`.
- **`RequestTypeOut`:** `key`, `label`, `description`.
- **`UserOut`:** `id`, `name`, `email`, `phone`.
- **`KasperskyStatus`** (enum): `installed_functional`, `not_installed`, `installed_not_functional`.

## 3. Backend functions
| Function | File | What it does |
|---|---|---|
| `team_ids`, `owned_demand`, `demand_manager_ids`, `eligible_staff_ids`, `scope_clause`, `in_scope` | `app/scope.py` | Team boundaries: shared queue, own demand type (`staff.demand_id`, shared with other demand managers), and the team = everyone (demand managers and SPOCs) on that type; the SQL and per-request forms of the same rule |
| `_set_demand_type`, `_last_manager_of_type` | `app/routers/admin.py` | Set the demand type a demand manager handles (existing or new); detect the last active demand manager of a type (blocks deactivating or demoting them) |
| `_run_once(conn, flag, sql, applicable)` | `app/migrate.py` | Runs one of the two one-time copies (old `demands.owner_staff_id` and then SPOCs' `team_lead_id` into `staff.demand_id`), each guarded by its own `app_meta` flag (`demand_owners_copied`, `spoc_types_copied`); never inspects the schema (see Integration.md 12.5) |
| `ensure_schema(engine)` | `app/migrate.py` | Adds missing columns/indexes to an existing database at startup (idempotent); returns what changed |
| `seed_teams(db)` | `app/auth.py` | One-time default layout (Khaled handles ETISALAT, Salma handles superpay, Hosam is an ETISALAT SPOC) guarded by an `app_meta` flag |
| `week_bounds(day)`, `tell_owners(...)` | `app/workflow.py` | Sunday-Saturday week in `WORK_TZ` as UTC bounds; notify every active demand manager of the request's type plus managers |
| `acted_on_ids`, `cxo_rows`, `_week_label` | `app/routers/reports.py` | Weekly "acted on" detection and the role-scoped CXO rows |
| `get_current_user`, `get_session_user`, `require_capability`, `require_worker`, `require_assigner`, `require_manager`, `create_account`, `sync_staff`, `create_session`, `seed_demands`, `seed_accounts` | `app/auth.py` | Sessions and RBAC: resolve the cookie/bearer session to a `User` with role and capabilities; `get_current_user` also blocks users with a temporary password; account creation keeps `staff` in step; first-run seeding of the Demands and the named team |
| `get_db()` | `app/db.py` | Yields a SQLAlchemy session per request and always closes it |
| `_next_ref(db)` | `app/routers/requests.py` | Builds the next `SR-<year>-<nnnn>` by counting this year's requests. Not concurrency-safe (see handoff.md) |
| `_check_ip(value)` | `app/schemas.py` | Validates an IP address or CIDR with the `ipaddress` module, returning the trimmed value or raising |
| `FirewallRuleIn._ips` / `_port` / `_duration` | `app/schemas.py` | Validators for IPs, port/range, and the permanent-vs-days rule |
| `FirewallAccessCreate._assessment` | `app/schemas.py` | Enforces and normalizes the project/assessment/thread rules |
| `FirewallAccessCreate._hardening` | `app/schemas.py` | Requires `hardening_va_comment` when hardening/VA is No, clears it when Yes |
| `FirewallAccessCreate._email` / `_phone` | `app/schemas.py` | Validate the requester's email format and phone number |
| `utcnow()` | `app/models.py` | Timezone-aware UTC timestamp default for `created_at` / `updated_at` |
| `REQUEST_TYPES` | `app/request_types/__init__.py` | The registry list returned by `/api/request-types` |
| `Base.metadata.create_all(engine)` | `app/main.py` | Creates tables at startup |

### 3a. Workflow backend functions (added 2026-11-15)
| Function | File | What it does |
|---|---|---|
| `add_working_days(start, days, skip)` | `app/workflow.py` | `start` plus N working days (Sun-Thu, minus `skip` dates), same local time, returned in UTC |
| `sla_summary(req, now)` | `app/workflow.py` | `{state, due_at, seconds_left}` for a request |
| `apply_status_change(db, req, actor, to_status, message/note/reason, now)` | `app/workflow.py` | Validates and applies a manual move, updates the SLA and timers, logs the event, posts the message, notifies the requester. Raises `WorkflowError(status, message)` |
| `post_message(db, req, author, body, now)` | `app/workflow.py` | Adds a message; implements the requester-reply rules (restart SLA, leave Pending input, reopen request on hold, block on Completed/Closed) |
| `assign(db, req, actor, staff_id, now)` | `app/workflow.py` | Manager assignment and reassignment, including the held-request reopen path |
| `run_scheduled_jobs(db, now)` | `app/workflow.py` | Reminder at 7 silent days, auto-hold at 14, overdue flag. Idempotent. Returns counts |
| `tell_managers`, `_tell_requester`, `_tell_staff`, `_set_assignee`, `can_work`, `_restart_sla`, `_log` | `app/workflow.py` | Helpers (notify, keep relationship and FK in step, permissions, SLA restart, event log) |
| `notify(...)`, `flush_outbox(db, now)`, `request_link(id)` | `app/notify.py` | Queue an in-app notification and an email; send queued emails over SMTP or log them |
| `start()`, `run_workflow_jobs()`, `flush_emails()` | `app/scheduler.py` | Background scheduler (5 min jobs, 1 min outbox) |
| `can_view`, `get_visible`, `is_read_only`, `card`, `detail`, `load_options` | `app/serialize.py` | Visibility rule, 404-for-others lookup, ORM to API shapes with SLA and flags, eager loading |
| `hash_password`, `verify_password`, `check_password_policy`, `temporary_password`, `LoginThrottle` | `app/security.py` | scrypt hashing with constant-time compare, password rules, readable one-time passwords, in-memory login lockout |

### 3b. Functions added 2026-11-17 and 2026-11-18
| Function | File | What it does |
|---|---|---|
| `auth_mode()`, `_open_user(request, db)` | `app/auth.py` | Dev no-sign-in mode: `open` by default when `APP_ENV=dev`; resolves `X-Dev-User` / `?dev_user=` / `DEV_DEFAULT_USER` / first manager to a `User`; 500 outside dev |
| `dev_personas` | `app/routers/auth.py` | `GET /api/dev/personas` for the top-bar switcher (open mode only) |
| `upload_dir`, `clean_name`, `extension`, `sniff_matches`, `validate_upload`, `save_bytes`, `file_path`, `remove_file` | `app/attachments.py` | Allow-list, size and content checks; random stored names; private storage under `UPLOAD_DIR` |
| `read_table`, `suggest_mapping`, `check_mapping`, `parse_duration`, `row_to_rule`, `norm`, `clean_filename` | `app/matrix_import.py` | Parse CSV/Excel (formulas never evaluated, zip-bomb check), guess the column mapping, normalise values, validate each row with `FirewallRuleIn` |
| `webhook_url`, `check_url`, `is_public`, `resolve_public`, `card`, `send`, `post_channel`, `flush_chat` | `app/chat.py` | Teams channel posts with the SSRF guard (https only, public addresses, pinned connection, no redirects) and the `chat_outbox` |
| `visible_clause`, `visible_messages`, `sees_internal_notes` | `app/serialize.py` | SQL twin of `can_view`; the internal-note filter (never return `req.messages` directly) |
| `sla_at_risk`, `tell_assigners`, `set_project_details`, `work_tz`, `holidays` | `app/workflow.py` | 75% warning test, notify assigners (and queue the channel post), project description/Demand edit, time zone and holiday helpers |
| `compute_trends`, `_cxo_xlsx` | `app/routers/reports.py` | Weekly created/completed/overdue trend and the Excel CXO export. `compute_kpis(db, now, from, to, user)` and `compute_trends(db, today, weeks, user)` take the user and count only that role's slice (`user=None` = everything) |
| `stats_clause(db, user)` | `app/scope.py` | SQL condition for whose projects count in a user's statistics: manager/auditor all, demand manager their demand type's projects, SPOC projects assigned to them, anyone else none. The one place this is decided |
| `require_any_capability(*caps)` | `app/auth.py` | Route guard: one of several capabilities is enough (`view_reports` or `view_stats` on the KPIs and trends) |
| `_waiting_count` | `app/routers/reports.py` | Requests with no project number yet (the shared queue), for a demand manager's "waiting for a SPOC" figure |
| `import_matrix`, `matrix_template`, `search` | `app/routers/matrix.py`, `search.py` | The import and template endpoints; scoped search |
| `assign_bulk` | `app/routers/workflow.py` | Bulk assign, each request through `workflow.assign` |
| `flush_channel` | `app/scheduler.py` | Delivers queued Teams posts every minute |

## 4. Frontend functions
**`frontend/src/api.ts`**
| Function | Calls | Purpose |
|---|---|---|
| `api.me()` | `GET /api/me` | Current user |
| `api.requestTypes()` | `GET /api/request-types` | Available request types |
| `api.listRequests()` | `GET /api/requests` | My requests |
| `api.getRequest(id)` | `GET /api/requests/{id}` | One request with rules |
| `api.createFirewallRequest(body)` | `POST /api/requests` | Submit a firewall request |
| `request(path, init)` (internal) | any | fetch wrapper: JSON headers, adds `authHeaders()`, converts error responses into `ApiError` with readable messages (flattens 422 details) |
| `authHeaders()` (internal) | none | Async. Returns `Authorization: Bearer <Keycloak token>` when Keycloak is active (the token is refreshed first), else `X-Dev-User` when this tab has a dev account (open mode), else nothing (local mode uses the cookie). See section 1f |

**Components and pages**
| Name | File | Purpose |
|---|---|---|
| `AuthProvider`, `useUser()` | `src/auth.tsx` | Loads `/api/me`, blocks the UI until signed in, gives pages the user |
| `App` | `src/App.tsx` | Sticky top bar (brand, role-aware nav, search, bell, New request, `DevSwitcher` or `UserMenu`; the header gets class `topbar--many` when the role has 5 or more nav links so it stacks into two rows below 1600 px, see Integration.md 2a), the tab title in dev, and the routes: `/`, `/my`, `/new`, `/requests/:id`, `/spoc`, `/manage`, `/manage/all`, `/manage/team`, `/reports/kpis`, `/reports/cxo`, `/account/password`, each guarded by capability (`Gate`) |
| `RequestList` (`typeLabel`) | `src/pages/RequestList.tsx` | Home page: dark hero with `TypeCards`, then the My Requests table (loading skeleton, empty state, error). `typeLabel` maps a type key to its display name |
| `NewRequest` | `src/pages/NewRequest.tsx` | `/new`: shows the form for `?type=` from `FORMS`, otherwise `TypeCards` |
| `FORMS` | `src/forms.ts` | Map of request-type key to form component |
| `TypeCards` | `src/components/TypeCards.tsx` | Fetches request types and renders a card link per type that has a form |
| `FirewallForm` | `src/components/FirewallForm.tsx` | 3-step wizard. State in one `FormState` object. Requester name/email/phone prefilled from `useUser()` but editable. Hardening comment box when hardening/VA is No. Kaspersky as option cards (`KASPERSKY_LABELS` in `types.ts`). Rules: duplicate, remove, add. Helpers: `ipLooksValid`, `portProblem`, `ruleProblems` (client-side checks before review), `loadDraft` / `saveDraft` (`localStorage` draft, key `grc-sr:draft:firewall_access`), `startOver` (clears the draft) |
| `YesNoChoice`, `OptionCards` | `src/components/Choice.tsx` | Accessible radio-based Yes/No segmented control and card-style option group |
| `RequestView` | `src/components/RequestView.tsx` | Read-only rendering of a request, shared by the review step (with `onEdit` links to steps 1 and 2) and the detail page |
| `StatusBadge`, `Icons` | `src/components/` | Status pill (single place to style future statuses) and inline SVG icons |

### 4a. Workflow frontend (added 2026-11-15)
| Name | File | Purpose |
|---|---|---|
| `api.*` | `src/api.ts` | One method per endpoint in sections 1a and 1b (login, logout, changePassword, me, users, createUser, updateUser, resetPassword, demands, addDemand, updateDemand, updateProject, kpis, cxo, cxoCsvUrl, queue, allRequests, assign(id, spoc, demand), staff, holidays, notifications, runJobs, ...). Credentials are the session cookie; `setUnauthorizedHandler` returns the app to sign-in on any 401 |
| `SpocBoard` | `src/pages/SpocBoard.tsx` | "My assignments": 7 droppable columns, draggable cards, search, Overdue-only filter, Board/List switch (remembered per browser), 60 s refresh. List view has a status select per row |
| `RequestWorkspace` | `src/pages/RequestWorkspace.tsx` | Shared request page: red header with status, SLA, SPOC and contact; role-specific banners; status control (SPOC/manager); assign control (manager); `RequestView`; conversation with composer; activity timeline. Refreshes every 30 s |
| `AssignQueue`, `AllRequests`, `Team` (hides deactivated people in its lists unless "Show deactivated people" is ticked; `shown()` filter, no API change), `Kpis`, `Cxo`, `Login`, `ChangePassword` | `src/pages/` | Unassigned queue (person + Demand pickers), all requests with filters, accounts/Demands/holidays, KPI dashboard (`Kpis.tsx`, also the SPOC's "My statistics" and a demand manager's "<type> statistics": it reads `scope` from the response and hides the panels that do not apply), CXO update (filters, DEMAND dropdown, CSV, print), sign-in page, forced/voluntary password change |
| `useStatusMover` | `src/lib/useStatusMover.tsx` | Shared move logic: refuses On hold, opens the prompt for pending/completed/closed, optimistic move with revert |
| `StatusPrompt`, `SlaChip`, `StatusBadge`, `NotificationBell`, `UserMenu`, `charts.tsx` (`StackedBars`, `HBars`, `Legend`, `TableView`, `useTooltip`), `Gate`, `RoleHome` (in `App.tsx`) | `src/components/`, `src/App.tsx` | Modal for required text; SLA pill; status pill; notification dropdown; user menu (Change password, Sign out); chart pieces; capability route guard and role landing page |
| `format.ts` | `src/lib/format.ts` | `STATUS_ORDER`, `STATUS_LABELS`, date formatters, `humanDuration`, `timeAgo`, `ruleText` |

## 5. Tests
**Inventory (2026-12-14, 422 tests, `cd backend; .\.venv\Scripts\python -m pytest`, about 35 s; counts from `pytest --collect-only`):** `test_requests` 35, `test_workflow` 26, `test_auth` 45, `test_admin` 18, `test_reports` 19, `test_labels` 30 (labels and the automatic close after two weeks on hold), `test_keycloak` 36 (signs tokens with a throwaway RSA key and stubs `keycloak.signing_key`: no Keycloak server needed), `test_assessment` 36 (model stubbed with `httpx.MockTransport`) (now also: the KPIs and trends are scoped per role: a demand manager gets only their demand type's projects, queue and team workload; a SPOC only their own, with no queue or team table; held projects stay in the demand figures and leave the SPOC; a demand manager with no type gets empty figures; the date filter and the weekly trends follow the same slice; requesters get 403; a mutation check that breaks `stats_clause` fails 5 tests), `test_teams` 38 (now also: the demand type is the team, both demand managers assign any SPOC of it but never another type's person or the manager, both see and are notified, SPOC creation needs a type, only the manager changes types, a type change with open projects, edits never wipe a SPOC's type, a demoted demand manager keeps the type only as a SPOC, the two one-time upgrade copies), `test_attachments` 22, `test_matrix_import` 32, `test_extras` 29, `test_chat` 42, `test_open_mode` 14. `conftest.py` forces `AUTH_MODE=local`, so everything except `test_open_mode` runs against the real login. The per-file descriptions below are historical: the counts quoted in them are the counts at the time, and the inventory above is current.

`test_workflow.py` (29 tests, added 2026-11-15) covers: working-day maths with weekend and holidays; unassigned start and manager notification; assignment starting the SLA and notifying; only managers assign and only to active SPOCs; reassignment keeping the SLA; visibility rules per role; staff-only endpoints; board columns; status prompts and the On hold refusal; role gating on status changes; refusing work on unassigned requests; list filters; requester reply restarting the SLA and leaving Pending input; reply during Evaluation; manual move out of Pending; overdue flagged once and notifying SPOC and managers; reminder once at 7 days to both with the right email text; auto-hold at 14 days (unassign, notify, read-only On hold column); reply after hold reaching the manager queue and the new SPOC re-evaluating; blocked replies on closed requests; message validation; notification read flow; email outbox logging; staff management and last-manager protection; roles from the staff table; holidays; dev endpoints and their hiding outside dev. Together with the later files the suite is 127 tests (see below).

### `test_requests.py` (original description)
33 tests (run `python -m pytest` in `backend/`) covering: creating a request with several rules (requester details vs submitting account), request-ref incrementing, 22 validation-failure cases (empty rules, missing thread, bad IPs, bad ports, missing days, blank justification, bad enum, wrong type, blank requester name, bad email, bad phone, hardening No without a comment, bad Kaspersky value), clearing of assessment fields for non-project requests, a not-assessed project needing no thread, the hardening comment being kept when No and cleared when Yes, all three Kaspersky statuses, isolation between users (404), and `/api/me` (incl. email/phone) plus `/api/request-types`.

### Tests added 2026-11-15
`conftest.py` seeds ten accounts (employee, alice, bob requesters; sara, omar, mona SPOCs on Dina's team; zoe SPOC on Eli's team; dina and eli demand managers; hana manager) with fixed session tokens: `bearer("sara")` gives the header. `test_auth.py` (38): password hashing and policy, login cookie flags, case-insensitive usernames, identical errors for wrong password and unknown user, inactive accounts, lockout and recovery, logout revoking the session, 401 on every protected endpoint, expired and invalid tokens, the removed dev header, sliding expiry, only token hashes stored, the temporary-password flow, other devices signed out on password change, the origin guard, a full RBAC matrix (10 endpoints x 8 accounts) and capabilities per role. `test_admin.py` (18): account creation and limits per role, validation, role changes, deactivation killing sessions, self-protection, password reset, demands, inactive demands, sequential project numbers, the description gate, who may edit what, a demand manager working an assigned project, request names on cards and in search. `test_reports.py` (10): KPI totals and breakdowns on a known dataset, SLA figures, empty data, date filter, CXO rows/columns/numbering/filters, Excel-friendly CSV, formula-injection protection, quoting and Unicode, manager-only access.

### Tests added 2026-11-15 (teams, scope, weekly CXO)
`conftest.py` now seeds two teams: Dina owns ETISALAT with Sara, Omar and Mona; Eli owns superpay with Zoe (ten accounts; `bearer("zoe")`, `bearer("eli")` too). `test_teams.py` (31): who can be assigned what (demand manager own team and self, other team 403, other Demand 403, manager must match the Demand's team, manager always eligible, Demand with no owner, demand manager without a Demand); shared queue then claimed; lists, staff and project visibility per demand manager; other team's project 404 for status and messages; held-project and overdue notifications go to the owner and manager, not the other demand manager; account and team rules (Manager creates a demand manager with a new or free Demand, exactly one Demand choice, SPOC needs a valid team, a demand manager's SPOCs join their team and the requested team is ignored, only the manager moves SPOCs, open projects block a move, a demand manager can't be removed while holding a Demand or team, moving a Demand's ownership, own-team-only password resets, `/api/teams` per role); week boundaries (Sunday start, Friday/Saturday, Sat 23:30 vs Sun 00:30 Cairo); default week and label; old projects drop out and return when their week is picked; real actions vs system noise; unassigned requests never appear; each role's slice; the scoped weekly CSV and file name; the in-place upgrade (columns added, data kept, idempotent, unique owner index) and one-time team seeding. The whole suite is 160 tests.


## 1d. Files, matrix import, search, bulk assign, trends, auditor (added 2026-11-17)
Built after reviewing the Boardly project for ideas (see `handoff.md` section 16). Every new route uses `get_current_user` and the existing visibility rules.

**Attachments** (`routers/attachments.py`, rules and storage in `app/attachments.py`)
| Endpoint | Who | Notes |
|---|---|---|
| `GET /api/requests/{id}/attachments` | anyone who can open the request (`serialize.get_visible`, else 404) | each item has `can_delete` for the caller |
| `POST /api/requests/{id}/attachments` (multipart: `file`, `kind` = `assessment` / `va_report` / `other`) | the requester (not once the request is Completed or Closed: 409) and people who can work it (`workflow.can_work`); auditors get 403 | max 10 MB per file, max 10 files per request (409), extension allow-list `.pdf .eml .msg .png .jpg .jpeg .txt .csv .xlsx .docx` (422), the first bytes must match the type (422), `Content-Length` over the limit is refused before reading (413). Logs an `attachment_added` event |
| `GET /api/requests/{id}/attachments/{aid}` | anyone who can open the request | always `application/octet-stream` as an attachment, with `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'none'; sandbox`; a file id from another request is 404 |
| `DELETE /api/requests/{id}/attachments/{aid}` | the uploader (a requester not after it is finished) or anyone who can work the request | removes the row and the file; logs `attachment_removed` |
Files are stored under `UPLOAD_DIR` (default `backend/uploads`) as `<request id>/<random 32 hex>`; the client's file name is cleaned and kept only for display.

**Matrix import** (`routers/matrix.py`, parsing in `app/matrix_import.py`; stateless, stores nothing)
- `POST /api/matrix/import` (multipart `file` plus optional `mapping`, a JSON object of field key to column index or null): reads a `.csv` (UTF-8 or Windows-1252; comma, semicolon, tab or pipe) or `.xlsx` (first sheet, formulas never evaluated, zip-bomb check). Returns `headers`, the `mapping` used (guessed from the header names when not sent), a 5-row `preview`, `total_rows`, the valid `rules` (validated with `FirewallRuleIn`, the same model the real submit uses), per-row `errors` (`row` = the row number in the file) and `bad_rows`. Normalises protocol case, environment aliases (prod, uat, dev ...) and durations (`permanent`, `30`, `30 days`, `2 weeks`, `6 months`). Limits: 2 MB, 100 rows (`too_many_rows`). 422 for an unreadable file or a bad mapping.
- `GET /api/matrix/template`: a CSV with the column names and one example row.

**Search** `GET /api/search?q=` (`routers/search.py`): any signed-in user; 2 to 100 characters; matches reference, name, requester name and email, description, project number (`12`, `#12`, `P12`) and the IPs, service and owners in the rules; up to 10 hits, newest first, each with a `matched` hint. Scoped by `serialize.visible_clause`, the SQL twin of `can_view` (a test checks, for every account, that search returns exactly what `GET /api/requests/{id}` would open). `%` and `_` are literal.

**Bulk assign** `POST /api/manage/assign-bulk {request_ids (1-50), spoc_id, demand_id?}` (assigners): each request goes through `workflow.assign` and is committed on its own; the response lists `ok` / `error` per request (`Request not found.` for anything the caller can't see), so a refusal never stops or undoes the others. Duplicate ids are dropped.

**Reports**: `GET /api/reports/trends?weeks=2..52` (default 12; `view_reports` or `view_stats`, over the same role slice as the KPIs: a demand manager's weeks count their demand type's requests, a SPOC's their own): per Sunday-Saturday week `created`, `completed` (from the event log), `overdue_flagged`, `completed_within_sla`, `within_sla_pct`. `GET /api/reports/cxo?format=xlsx` is the same table as the CSV as an Excel file; text cells are stored as text and get the same leading-quote formula guard (`_csv_safe`). `GET /api/reports/kpis` is now open to the manager and auditors (capability `view_reports`); the SPOC workload list only includes people who can be assigned.

**Auditor role** (`auth.AUDITOR`, capabilities `audit_read`, `view_reports`, `view_cxo`): read-only and company-wide. Can open any request, its messages (including internal notes), events and files, `GET /api/manage/requests`, `GET /api/demands`, the KPIs, trends and the CXO update for all projects. Cannot message, change status, assign, edit, upload or manage anything (403), is not offered by `/api/staff`, can't be assigned (422), and only a manager can create one (`POST /api/users` with `role: "auditor"`). `ServiceRequestOut.read_only` is true for them on other people's requests.

**Internal notes**: `POST /api/requests/{id}/messages` takes `internal: true` (default false). Only people who can work the request may write one (403 for the requester, the auditor and, on their own request, a SPOC acting as the requester). Notes are returned by `GET .../messages` only to workers and auditors (`serialize.visible_messages`), tell nobody, don't touch the SLA or status, and are not counted in `message_count` / `last_message_role`.

**SLA at risk**: `Sla.at_risk` is true while running and past 75% of the window (`workflow.sla_at_risk`). The scheduler sends one warning per window (`sla_warned_at`, cleared by `_restart_sla`) to the SPOC and the owning demand manager and managers, logs a `sla_at_risk` event (hidden from the requester) and `run_scheduled_jobs` now returns `{reminders, holds, overdue, at_risk}`.

**Teams channel** (`app/chat.py`): with `TEAMS_WEBHOOK_URL` set, the new-request, at-risk, overdue, hold and reopen notices that go to the team are also queued as one Adaptive Card post (`chat_outbox`) and sent by the scheduler every minute. Posts carry the reference, a title, a short line and a link, never IP addresses. `chat.send` refuses non-https URLs, URLs with credentials, and any host that resolves to a non-public address (IPv4 and IPv6, including 0.0.0.0, mapped, 6to4, Teredo and NAT64 forms); it connects to the address it checked, with the real host name for TLS (so DNS rebinding can't redirect it) and never follows redirects. `TEAMS_WEBHOOK_ALLOW_PRIVATE=1` allows a deliberate on-premises relay.

### Frontend functions added 2026-11-17
`api.ts`: `attachments`, `uploadAttachment`, `attachmentUrl`, `deleteAttachment`, `importMatrix`, `matrixTemplateUrl`, `search`, `assignBulk`, `trends`, `cxoXlsxUrl`; `sendMessage(id, body, internal)`; FormData bodies skip the JSON content type. Components: `Attachments` (the Files panel), `PendingFiles` (files chosen in the wizard, uploaded right after the request is created, with a banner on the request page if some fail), `MatrixImport` (import dialog with column mapping, preview and per-row errors), `CommandPalette` (Ctrl+K, or `/` outside a field; ARIA combobox), `Columns` in `charts.tsx` (weekly trend chart). `FirewallForm` gained "Import from CSV or Excel", the Supporting files panel and "Request again" (`/new?type=firewall_access&from=<id>` prefills from an earlier request; files are not copied; the parameter is removed from the URL afterwards). `AssignQueue` has row checkboxes and a bulk bar. `RequestWorkspace` has the Files panel, the Message / Internal note switch and a "Request again" button. `Gate` accepts a list of capabilities (any of). `lib/files.ts` mirrors the upload limits for early feedback; the server decides.

### Tests added 2026-11-17
`test_attachments.py` (22: storage, path traversal, type and content checks, limits, who can see, add and remove, finished requests, missing file), `test_matrix_import.py` (32: CSV and Excel, encodings, mapping, row errors, zip bomb, formulas, template round trip into a real submit, duration parsing), `test_extras.py` (29: at-risk once per window, internal notes, auditor, search scoping parity, bulk assign, trends, Excel export with formula guard), `test_chat.py` (42: address guard, URL checks, pinned connection, queue and delivery, upgrade of an old database). Also the RBAC matrix now includes the auditor, trends, search and template. Total **291** passing.
