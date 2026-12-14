# Assign me a SPOC: Integration

> How the pieces fit together. Keep this file current: update it whenever the architecture, data flow, auth, configuration or integration points change.
> See also: [handoff.md](handoff.md) and [Api_functions.md](Api_functions.md).

_Last updated: 2026-12-14 (**section 17: handover guide for integrating with another app; section 16: labels; auto-close after two weeks on hold in 10.2 and 10.4; 17 tables, 53 endpoints, 422 tests**; earlier the same day, full re-sync against the code: section 1 now shows both deployment shapes, new section 15 for the local-model assessment, 15 tables, 49 endpoints, 391 tests; earlier: 2026-11-30 section 14.4: roles by Keycloak group, deactivating people deleted in Keycloak; 2026-11-25 section 14: Docker and Keycloak; 2026-11-18 sections 11.4 and 12: role-scoped statistics, a demand type IS the team; 2a: top bar; 7: open mode; 13: files, matrix import, search, auditor, Teams channel)_

## 1. Architecture overview
Two shapes, same code. **Development** (what you get with no variables set):
```
 Browser (React SPA, Vite dev server :5173)
    |   fetch("/api/...")        same-origin in dev
    v
 Vite dev proxy  (/api -> http://localhost:8000)
    |
    v
 FastAPI app (uvicorn :8000)
    |  routers/*.py  --depends-->  auth.get_current_user
    |                       --depends-->  db.get_db
    v
 SQLAlchemy ORM  -->  SQLite file  backend/grc_sr.db
                      (17 tables, section 3; attachments on disk under UPLOAD_DIR)
```
**Docker** (`docker compose up -d --build`, section 14): browser -> `web` (nginx :8081: the built app, `/api/` proxied to the API) -> `backend` (same FastAPI app, `AUTH_MODE=keycloak`, data in the `/data` volume); sign-in goes to `keycloak` (:8080, own Postgres). The optional language model is **outside** Docker, in LM Studio on the host (`host.docker.internal:1234`, section 15).

Identity: the single function `auth.get_current_user` decides who the caller is, by `AUTH_MODE`: `open` (dev only; the tab's account in an `X-Dev-User` header), `local` (session cookie or bearer session token) or `keycloak` (bearer JWT from Keycloak, verified in `app/keycloak.py`). Everything after that (roles, capabilities, scopes, visibility) is the same in all three. A background scheduler runs inside the API process (workflow jobs every 5 min, email and Teams outboxes every minute, assessments every 10 s) and is why the API must be a single replica.

**Reading map for a new contributor:** auth in `auth.py` (+ `keycloak.py`, `security.py`); who sees what in `scope.py` and `serialize.py`; every business rule in `workflow.py`; the main path of a request = `routers/requests.py` (create) -> `workflow.assign` -> `workflow.apply_status_change` / `post_message` -> `scheduler` jobs; reports in `routers/reports.py`; schema upgrades in `migrate.py`; frontend entry `App.tsx` (nav, guards) and `api.ts` (the only place that calls the backend).

## 2. Components and responsibilities
| Layer | File(s) | Responsibility |
|---|---|---|
| App entry | `backend/app/main.py` | Creates the FastAPI app; at startup creates tables, runs `ensure_schema`, seeds Demands, accounts and teams, starts the scheduler; CORS and the origin guard; mounts the routers |
| DB | `backend/app/db.py` | Engine from `DATABASE_URL`, session factory, `get_db` dependency |
| Models | `backend/app/models.py` | The 17 tables (section 3): `ServiceRequest` (1) to `FirewallRule` (many), accounts and staff, messages, events, attachments, assessments, labels, outboxes |
| Schemas | `backend/app/schemas.py` | Request validation and response shapes |
| Auth | `backend/app/auth.py` (+ `keycloak.py`, `security.py`) | `get_current_user`, the single identity boundary; roles and capabilities; seeding |
| Assessment | `backend/app/assessment.py`, `doc_text.py`, `routers/assessment.py` | Optional first-pass draft by a local model (section 15) |
| Labels | `backend/app/routers/labels.py`, `workflow.set_request_labels` | Team-only tags per demand type (section 16) |
| Registry | `backend/app/request_types/__init__.py` | List of available request types, served to the UI |
| API | `backend/app/routers/*.py` | `requests` (submit, list, read, `/me`), `workflow` (board, status, messages, assign, bulk assign, staff, holidays, notifications, dev tools), `admin` (users, teams, Demands), `reports` (KPIs, trends, weekly CXO), `attachments`, `matrix`, `search`, `auth` (login, logout, password, dev personas). All endpoints are in Api_functions.md |
| Business rules | `workflow.py`, `scope.py`, `serialize.py` | Status, SLA and assignment rules; team scope; visibility and API shapes. Routes call these, they never edit status columns themselves |
| Support modules | `security.py`, `attachments.py`, `matrix_import.py`, `notify.py`, `chat.py`, `scheduler.py`, `migrate.py` | Passwords and lockout; private file storage and checks; CSV/Excel import; notifications and email; Teams posts; background jobs; in-place schema upgrade |
| API client | `frontend/src/api.ts` | The only place that calls the backend, and the future place for the bearer token |
| Auth context | `frontend/src/auth.tsx`, `frontend/src/devUser.ts` | Loads the user from `/api/me`, shows sign-in or the forced password change when needed, exposes `useAuth()` / `useUser()`; `devUser.ts` holds this tab's account in dev (no sign-in) |
| Pages | `frontend/src/pages/*` | `RequestList` is the home page (hero with request-type cards plus the My Requests table), `NewRequest` (type picker or the chosen form), `RequestWorkspace` (shared request page for all roles) |
| Form registry | `frontend/src/forms.ts` | `FORMS`: request-type key to form component. Used by `NewRequest` and `TypeCards` |
| Type cards | `frontend/src/components/TypeCards.tsx` | Loads `/api/request-types` and shows a card for each type that has a form |
| Form | `frontend/src/components/FirewallForm.tsx` | 3-step wizard (details, communication rules, review), draft autosave, client-side checks, submit |
| Form controls | `frontend/src/components/Choice.tsx` | `YesNoChoice` (segmented control) and `OptionCards`, both built on native radios |
| Read-only view | `frontend/src/components/RequestView.tsx` | Shared by the review step (with Edit links) and the detail page |
| Small UI parts | `Icons.tsx`, `StatusBadge.tsx` | Inline SVG icons; one place to style request statuses |
| Design system | `frontend/src/styles.css`, font via `@fontsource-variable/hanken-grotesk` (imported in `main.tsx`) | CSS variables for colors, radii, shadow; light and dark themes via `prefers-color-scheme` |

## 2a. Frontend design system
- **Look (user-directed, 2026-11-13):** the current etisalat Egypt identity as seen on `eand.com.eg/portal`: bright red `#E30613` and white, soft grey `#F5F5F7` panels, plum `#2A032A` headings, `#6A6A6F` muted text, very rounded shapes (24px panels, 12px inputs, pill buttons, circular icons and avatars), a red hero band with a curved swoop (`HeroArt.tsx`). The earlier indigo/e& look was rejected. Font: self-hosted Hanken Grotesk (the live site uses the licensed Suisse).
- **Not copied:** the logo, name and assets. The mark is a plain round red "SP" tile.
- **Tokens:** `--red`, `--red-deep`, `--red-link`, `--red-tint`, `--ink`, `--heading`, `--page`, `--panel`, `--field`, `--line`, `--muted`, `--ok/--warn/--bad` (+ tints), `--r-sm/md/lg`, `--pill`, `--raise` at the top of `styles.css`. Dark mode overrides them in a `prefers-color-scheme: dark` block. Change colours there, not in components.
- **Layout pattern:** a red hero band (`.hero`, `.detail-head`) over a white page; content in soft panels; a sticky top bar and, in the wizard, a sticky action bar (hence `scroll-padding` on `html`).
- **Top bar and screen width (2026-11-18):** the page must never be wider than the viewport. The top bar is the widest thing on every page, so it stacks: below 1100 px (and below 1600 px for roles with 5 or more nav links, class `topbar--many` set in `App.tsx`) the nav moves to its own row under the brand, search, bell, New request and account chip; on phones this is the same layout as before. The nav has `min-width: 0` and scrolls inside itself as a last resort, and the account chip name is ellipsised at 12 rem. When adding a nav link or a top-bar control, re-check overflow at 1280, 1024 and 768 px for the manager role (the longest bar) before finishing.
- **Motion:** one entrance on the home hero plus short reveals; all disabled under `prefers-reduced-motion`.
- **Accessibility floor:** visible focus rings, native form controls (radios are visually hidden with `visually-hidden`, never `display:none`), labels on every field, responsive to phone width.
- **Drafts:** `FirewallForm` saves unsent input to `localStorage` key `grc-sr:draft:firewall_access` (per browser, try/catch guarded, cleared on submit or "Start over"). Files chosen in the wizard are not kept in the draft.
- **Dev switcher:** `DevSwitcher` (styles `.dev-*`) replaces the user menu in open mode.

## 3. Data model
```
service_requests (1) ----< firewall_rules (many, cascade delete)
```
- **Added 2026-11-15:** `service_requests` also holds the workflow columns (`assigned_spoc_id`, `previous_spoc_id`, `assigned_at`, `sla_started_at`, `sla_due_at`, `sla_breached_at`, `pending_since`, `reminder_sent_at`, `on_hold_at`, `reopen_requested_at`, `resolution_note`, `resolved_at`), and there are new tables `staff`, `request_messages`, `request_events`, `notifications`, `email_outbox`, `holidays` (see section 10).
- `service_requests` holds the common and questionnaire fields: `request_ref` (unique), `request_type`, `status`, timestamps; **the account that submitted it** (`submitted_by_id`, `submitted_by_name`, used for visibility and audit); **the person it is for** (`requester_name`, `requester_email`, `requester_phone`, entered on the form and possibly different from the account); and the questionnaire: `is_project_related`, `project_assessed_by_grc`, `assessment_thread` (free text, usually a summary of an email thread), `hardening_va_passed`, `hardening_va_comment` (required when passed is false), `kaspersky_status` (`installed_functional` / `not_installed` / `installed_not_functional`).
- `firewall_rules` holds the communication matrix rows: IPs and owners, `port`, `service`, `protocol`, server functions, both justifications, `duration_permanent` / `duration_days`, `environment`.
- All 17 tables: `accounts`, `sessions`, `staff`, `demands`, `service_requests`, `firewall_rules`, `request_messages`, `request_events`, `attachments`, `assessments`, `labels`, `request_labels`, `notifications`, `email_outbox`, `chat_outbox`, `holidays`, `app_meta`. Who owns what: `accounts` = identity (name, email, phone, password hash or Keycloak `keycloak_sub`, active); `staff` = role and `demand_id` (the team); `demands` = demand types; `app_meta` = one-time flags (data copies, seeding).
- Tables are created at startup (`create_all`) and new columns and indexes are added in place by `app/migrate.py` `ensure_schema` (additive only, idempotent). There is no Alembic yet: add it before any destructive change. Never delete the real `grc_sr.db`.

## 4. Key flows

### 4.1 Startup / sign-in
1. `main.tsx` runs `adoptUserFromAddress()`: a `?as=<username>` in the address becomes this tab's account (dev only) and is removed from the URL.
2. `AuthProvider` (frontend) calls `GET /api/me` (with `X-Dev-User` in dev).
3. The backend `get_current_user` returns the user: id, name, role, capabilities, email/phone for prefilling, `auth_mode`.
4. In open mode (dev) the user is simply that account; the UI shows `DevSwitcher`. With the real login a 401 shows the sign-in page, and a temporary password shows the forced password change. On success `useAuth()` / `useUser()` are available to all pages.

### 4.2 Creating a firewall request
1. User clicks a request-type card on the home page (or opens `/new`). `TypeCards` calls `GET /api/request-types` and shows only types that have a form in `FORMS`.
2. The card links to `/new?type=firewall_access` and `FirewallForm` renders as a 3-step wizard (progress bar: Your details, Communication rules, Review and submit).
3. Step 1 collects the request information, step 2 the communication rules (one or more, each as source and destination panels plus connection and justification fields; rules can be duplicated or removed). **Continue** on step 2 first runs client-side checks (IP/CIDR shape, port or range) and only then moves to review. Step 1 starts with requester name, company email and phone, prefilled from `/api/me` but editable. Conditional questions: assessed-by-GRC appears when project related; the assessment reference appears when assessed; a required "which elements passed or failed" comment appears when hardening/VA is **No**. Kaspersky is a three-option choice.
4. The review step renders `RequestView` from the payload, with Edit links back to steps 1 and 2. **Submit request** calls `api.createFirewallRequest` (`POST /api/requests`). The draft is cleared on success.
5. Backend validates with `FirewallAccessCreate`. On success it generates `request_ref`, takes `submitted_by_id` / `submitted_by_name` from `get_current_user` (never from the client), stores the requester name/email/phone from the form, and saves the request plus its rules in one transaction.
6. The UI navigates to `/requests/{id}` and shows a success banner.
7. On a 422 the backend returns field-level errors. `api.ts` flattens them into messages and the form shows them in an error banner at the top of the review step so the person can go back and fix them.

### 4.3 Viewing
- `GET /api/requests` (only rows where `submitted_by_id` is the caller) feeds My Requests.
- `GET /api/requests/{id}` feeds the detail page. Requests submitted by someone else return 404. The detail page shows "(submitted by X)" when the requester differs from the account.

## 5. Validation boundaries
- **Server (authoritative):** IP/CIDR format, port 1–65535 or an ascending range, at least one rule (max 100), non-empty justifications, enum values (including `kaspersky_status`), duration rule (days required unless permanent), assessment-thread rule (required when project related and assessed), requester name required, email format, phone (6–15 digits), hardening comment (required when hardening/VA is No). Fields that don't apply are cleared server-side (assessment fields when not project related; the hardening comment when hardening/VA is Yes).
- **Client (convenience):** HTML `required` attributes, conditional field visibility, number limits, and on the rules step a check that IPs look like an IPv4/IPv6 address or CIDR and that the port is 1–65535 or an ascending range. The UI never relies on these for correctness; the server repeats every check.

## 6. Configuration
Set as environment variables in the shell (`.env.example` documents them, but nothing loads it automatically).
| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./grc_sr.db` | DB connection (relative to the backend working directory) |
| `APP_ENV` | `dev` | `dev` seeds the named team and an `employee` account and enables `POST /api/dev/run-jobs`; `production` seeds nothing unless `INITIAL_PASSWORD` or `BOOTSTRAP_MANAGER_*` is set |
| `AUTH_MODE` | `open` when `APP_ENV=dev`, else `local` | `open` = no sign-in, dev only (one account per browser tab, section 7). `local` = built-in sign-in. `keycloak` = sign in at Keycloak, roles from its realm roles (section 14). Anything else returns 501 |
| `KEYCLOAK_URL` | `http://localhost:8080` | Keycloak as the **browser** reaches it. Also the token issuer (`<url>/realms/<realm>`), which is what gets verified |
| `KEYCLOAK_INTERNAL_URL` | = `KEYCLOAK_URL` | How the backend fetches the realm's keys when that differs (Docker: `http://keycloak:8080`) |
| `KEYCLOAK_REALM`, `KEYCLOAK_CLIENT_ID` | `grc`, `sr-tool` | The realm and the public client the web app signs in with |
| `DEV_DEFAULT_USER` | first active manager | Account used in open mode when a request names nobody |
| `INITIAL_PASSWORD` | `ChangeMe-2026` in dev | Temporary password for the seeded team (must be changed at first sign-in) |
| `BOOTSTRAP_MANAGER_USERNAME` / `_PASSWORD` | unset | Creates just the first manager when there are no accounts |
| `COOKIE_SECURE` | unset | `1` marks the session cookie Secure (use behind HTTPS) |
| `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_TLS` (1) | unset | Email delivery. With `SMTP_HOST` unset emails are logged and marked sent |
| `APP_BASE_URL` | `http://localhost:3000` | Base for the request links inside emails |
| `WORK_TZ` | `Africa/Cairo` | Time zone for working-day (SLA) maths |
| `UPLOAD_DIR` | `backend/uploads` | Where attachments are stored. Keep it outside anything served statically; back it up with the database |
| `TEAMS_WEBHOOK_URL` | unset | A Teams Workflows (incoming webhook) URL. Unset = no channel posts. https only |
| `TEAMS_WEBHOOK_ALLOW_PRIVATE` | unset | `1` allows a webhook that resolves to a private address (an on-premises relay) |
| `DISABLE_SCHEDULER` | unset | `1` stops the background jobs (tests use it implicitly because the lifespan does not run) |
| `LLM_BASE_URL` | unset (feature off) | OpenAI-compatible server for the initial assessment, e.g. `http://localhost:1234/v1` (Docker: `http://host.docker.internal:1234/v1`, set in compose). `off`/`none` also disable it |
| `LLM_MODEL`, `LLM_API_KEY` | `sr-assessor`, unset | Model identifier the tool asks for (what `llm\start-llm.ps1` loads); key only if the server requires one |
| `LLM_TIMEOUT`, `LLM_MAX_INPUT_CHARS`, `ASSESSMENT_DELAY_SECONDS` | 300, 30000, 20 | Seconds to wait for one answer; characters of answers + document text sent; wait after the last upload before a run starts |
| `KEYCLOAK_PUBLIC_URL`, `APP_URL`, `KEYCLOAK_ADMIN`, `KEYCLOAK_ADMIN_PASSWORD`, `KEYCLOAK_DB_PASSWORD` | `http://localhost:8080`, `http://localhost:8081`, `admin`, `admin-dev-password`, `keycloak-dev-db-password` | Read by `docker-compose.yml` only (not by the app); placeholders, change them for any real use |
| `CORS_ORIGINS` | `http://localhost:3000,http://localhost:5173` | Comma-separated allowed origins |
| `VITE_API_TARGET` (frontend dev server) | `http://localhost:8000` | Where Vite proxies `/api`; point a test frontend at a test backend |

Frontend: `frontend/vite.config.ts` sets port 5173 and the `/api` proxy to `http://localhost:8000`. For production, serve the built `dist/` behind the same host as the API (or set CORS accordingly).

## 7. Authentication integration (current and planned)
- **Development default (since 2026-11-18): `AUTH_MODE=open`, no sign-in.** `auth.auth_mode()` returns `open` when `AUTH_MODE` is unset and `APP_ENV=dev`, otherwise `local`. In `_load_user`, open mode calls `_open_user`: the account is named by the `X-Dev-User` header (or `?dev_user=` for plain download links, or `DEV_DEFAULT_USER`, or the first active manager), looked up in `accounts` and turned into the same `User` (role from `staff`, `must_change_password` forced false). Everything downstream (`require_*`, `scope.py`, serializers) is unchanged. It raises 500 when `APP_ENV` isn't `dev`. Frontend: `src/devUser.ts` keeps the name in `sessionStorage` (per tab), `adoptUserFromAddress` reads `?as=` at load, `api.ts` adds the header, `withDevUser` decorates download links, `DevSwitcher` replaces `UserMenu` when `/api/me` says `auth_mode: "open"`, and `App.tsx` puts the person in the tab title. `GET /api/dev/personas` feeds the switcher. Set `AUTH_MODE=local` to use the real login below.
- **Now (`AUTH_MODE=local`):** `POST /api/auth/login` checks the scrypt-hashed password and starts a server-side session. The browser receives an HttpOnly, SameSite=Lax cookie; API clients may send `Authorization: Bearer <token>`. `get_current_user` (in `app/auth.py`) resolves the session to a `User` (id, name, email, role, `staff_id`, capabilities). The frontend `AuthProvider` loads `/api/me`, shows the sign-in page on 401 and the forced change-password screen when `must_change_password` is true.
- **Roles are not in the identity.** The `staff` table decides spoc / demand_manager / manager (see section 11); everyone else is a requester.
- **Keycloak (`AUTH_MODE=keycloak`, built 2026-11-25, section 14):** the browser signs in at Keycloak (`keycloak-js`, code + PKCE) and sends the access token as a bearer; `_load_user` calls `keycloak.decode_token` and `keycloak.user_from_claims`. **Roles come from the token's realm roles**, not from the `staff` table by hand: the `staff` row is created and kept in step at every sign-in, but its `demand_id` (the team) stays ours. `accounts` is kept (requests point at `user_id`); `sessions` and the login/change-password endpoints are unused in this mode. Nothing else changed, because everything depends on `get_current_user` and capabilities.

## 8. Adding a new request type (extension points)
1. **Backend schema:** add a create model with `request_type: Literal["<key>"]` in `schemas.py`, and turn `RequestCreate` into a discriminated union (`Field(discriminator="request_type")`).
2. **Backend storage:** add a model (child table of `service_requests`) in `models.py` and handle it in `create_request` in `routers/requests.py`. Extend `ServiceRequestOut` or add a per-type output.
3. **Registry:** add an entry to `REQUEST_TYPES` in `request_types/__init__.py`.
4. **Frontend:** add the form component, register it in `FORMS` in `src/forms.ts` (the home cards and `/new` pick it up automatically), add API/types in `api.ts` and `types.ts`, and extend `typeLabel` (in `pages/RequestList.tsx`) and `RequestView` / the detail page for display.

## 10. Workflow, roles and notifications (added 2026-11-15)

### 10.1 Roles and who sees what (superseded by section 11, kept for the original SPOC/manager design)
| Role | How it is decided | Sees | Can do |
|---|---|---|---|
| requester | default for everyone | requests their account submitted | submit, read, reply; blocked on Completed/Closed; on On hold a reply asks for a new SPOC |
| SPOC | active `staff` row, role `spoc` | requests assigned to them; requests a hold took from them (read-only) | move status (drag and drop / select), message the requester |
| manager | active `staff` row, role `manager` | everything | assign and reassign SPOCs, manage staff and holidays, everything a SPOC can do on assigned requests |
Anyone else asking for a request gets 404. `serialize.can_view` is the single visibility rule; `workflow.can_work` decides who may change a request.

### 10.2 Request lifecycle
```
submit -> Initiation (unassigned) --manager assigns--> Initiation (SLA starts: 3 working days)
SPOC moves freely: Initiation / Evaluation / Pending input / Re-evaluation / Completed / Closed
Pending input: SLA paused, silent timer starts
   requester replies -> Re-evaluation, SLA restarts
   7 days silent    -> reminder to requester and SPOC (once)
   14 days silent   -> On hold, SPOC unassigned, both notified
On hold: 14 more days (and no reply from the requester asking for a new SPOC) -> Closed automatically (note, event `auto_close`, notifications)
On hold: requester replies -> manager queue ("asked for a new SPOC") -> manager assigns -> Re-evaluation, new SLA
```
On hold cannot be set by hand (409). Status changes that need text: Pending input (message to requester), Completed (note), Closed (reason); the text is also posted into the conversation. Every step writes a `request_events` row (the Activity timeline).

### 10.3 Time rules (`workflow.py`)
Working week Sunday-Thursday (Friday and Saturday skipped, as are `holidays` rows), time zone `WORK_TZ` (default `Africa/Cairo`), due time = same local time of day N working days later. The reminder and hold timers use calendar days. All timestamps are stored in UTC; API output marks them UTC (`UtcDatetime`).

### 10.4 Scheduler and notifications
- `scheduler.py` runs `run_scheduled_jobs` every 5 minutes (and once at startup; it reminds at 7 silent days, holds at 14, **closes a request after 14 days On hold**, warns at-risk and flags overdue) and `flush_outbox` every minute, inside the API process. Single instance by design; jobs are idempotent.
- `notify.notify` writes an in-app `notifications` row (for the submitting account or the SPOC) and an `email_outbox` row (to the requester's form email or the SPOC's staff email). Nothing is sent until the route commits.
- `flush_outbox` sends over SMTP (`SMTP_*` env vars); with no `SMTP_HOST` it only logs the email and marks it sent. Failures are kept and retried (max 5 attempts).
- Triggers: new request (managers), assignment (SPOC, requester, old SPOC on reassign), SPOC message / pending input / completed / closed (requester), requester reply (SPOC), reply on hold (managers), reminder and hold (both), overdue (SPOC and managers).

### 10.5 Frontend structure for this area
`App.tsx` builds role-aware nav and guards routes with `Gate`. `SpocBoard.tsx` uses `@dnd-kit/core` (pointer with a 6px threshold, touch with a long press, keyboard sensor); each card is draggable except read-only ones; each column is a droppable (On hold accepts the drop only to explain the refusal). `useStatusMover` (lib) is shared by the board, the list view and the request page: it opens `StatusPrompt` for the statuses that need text, moves the card optimistically for the others, and reverts on error. The board polls every 60 s; the request page every 30 s; the bell every 60 s.

### 10.6 Dev tooling
Time simulation: `POST /api/dev/run-jobs {now}` (demand manager or manager, only when `APP_ENV=dev`) runs the reminder, auto-hold and overdue jobs as if it were `now`. The earlier persona switcher and `X-Dev-User` impersonation were removed (section 11).

## 9. Planned integrations (not built)
- (Built 2026-11-17: attachments for the GRC assessment email thread, see section 13.)
- (Built 2026-11-15: SPOC board, manager assignment, statuses, SLA, reminders, notifications. See section 10.)
- (Built: in-app and email notifications on submit, assignment and status changes, and optional Teams channel posts, sections 10.4 and 13.6.)
- Hand-off of approved requests to an external system (ticketing or firewall change tool). Target system still to be decided. **Options and cautions for this are written up in section 17.**
- Production database (PostgreSQL) plus Alembic migrations.

## 11. Sign-in, roles, projects, KPIs and the CXO update (added 2026-11-15)

### 11.1 Hierarchy
requester < SPOC < demand manager < manager. `auth.CAPABILITIES` maps each role to capabilities (`work_projects`, `assign`, `set_demand`, `manage_users`, `manage_all_roles`, `manage_labels`, `view_reports`, `view_stats`, `view_cxo`, `audit_read`). Routes use `require_capability(...)`, `require_any_capability(...)` (one of several), `require_worker` (SPOC and above), `require_assigner` (demand manager and above) or `require_manager`. `workflow.can_work` lets any assigner work any assigned request, and the assigned worker only their own. `serialize.can_view`: owner, any assigner, or a worker the request is/was assigned to.

### 11.2 Data flow for a project
1. Requester submits with a **Request name**. Assigners are notified.
2. A demand manager or manager assigns a person and, the first time, a **Demand**. The request gets a sequential **project number**, `first_assigned_at`, and the SLA starts.
3. The assigned person writes the small description (required before leaving Initiation; the board asks when a card is dragged).
4. Status moves, messages, reminders, holds and reopening work as in section 10.
5. Statistics are computed live from `service_requests` and `request_events`, for each role's own slice (11.4): the manager and auditor read everything, a demand manager the projects of their demand type, a SPOC their own. Everyone with `view_cxo` pulls the weekly CXO update for their own slice (section 12).

### 11.3 Accounts
`accounts` (credentials, name, email, phone, active, must_change_password) and `staff` (role) are linked by `user_id`. Creating an account with a staff role also creates the staff row; changing the role or deactivating keeps `staff` in step (`auth.sync_staff`). The Team page (`/manage/team`) uses `/api/users`. A one-time temporary password is returned only in the create/reset response.

### 11.4 Reports
`routers/reports.py`: `compute_kpis`, `compute_trends` and `cxo_rows`. **Statistics are role-scoped (2026-11-18):** `GET /api/reports/kpis` and `/api/reports/trends` accept `view_reports` (manager, auditor: everything) or `view_stats` (demand manager and SPOC), and the slice comes from one place, `scope.stats_clause(db, user)`: manager and auditor all projects; a demand manager the projects whose `demand_id` is their demand type (held ones too, they have no SPOC); a SPOC the projects assigned to them now; anyone else nothing. `KpiOut` says whose figures these are (`scope` = `all` / `demand` / `self`, `scope_label`). Per scope: the "waiting for a SPOC" count is the shared queue for a demand manager and `null` for a SPOC; `by_demand` lists only the types in the slice; `spoc_workload` is the demand type's team for a demand manager and empty for a SPOC (their own totals are the figures). The frontend page `Kpis.tsx` is one page for all three (title KPIs / "<type> statistics" / My statistics, nav label KPIs or Statistics) and hides the panels that do not apply. A SPOC does not see projects an automatic hold took from them. KPI "within SLA" uses the `sla_overdue` events (a project that ever went overdue does not count). The CXO CSV is written server-side with the `csv` module, a UTF-8 BOM and formula-injection protection. The CXO screen reuses `/api/requests/{id}/project` to change a Demand inline.

### 11.5 Frontend structure
`App.tsx` builds nav and guards from `useAuth().can(...)` and sends each role to its landing page (`RoleHome`). `auth.tsx` owns the signed-out/forced-change/signed-in phases. `api.ts` has no credentials logic beyond the cookie; a 401 anywhere returns the app to sign-in via `setUnauthorizedHandler`. Charts are plain HTML/CSS in `components/charts.tsx` with colours as CSS variables on `.viz`.

## 12. Teams, scoped access and the weekly CXO (added 2026-11-15)

### 12.1 Model
`staff.demand_id` points a demand manager **or a SPOC** at a demand type (ETISALAT, superpay), and **a demand type is the team**: its demand managers (any number) plus its SPOCs. There is no per-demand-manager team: every demand manager of a type works with all of its SPOCs. A demand manager or SPOC belongs to one type. So: Manager > demand types > their demand managers and SPOCs. The manager changes anyone's type at any time through `PATCH /api/users/{id}` (`demand_id`; `null` takes them off it); everything is shown by `/api/teams` (one entry per type: `managers[]`, `members[]`, plus `unassigned[]`), `/api/demands` (each type lists its `managers`) and `/api/users`. History: until 2026-11-18 a Demand had one owner (`demands.owner_staff_id`) and a SPOC reported to one demand manager (`staff.team_lead_id`); both columns are legacy, unused, and kept in old databases (12.5).

### 12.2 One place for the boundaries: `app/scope.py`
`team_ids` (everyone on a demand manager's demand type: its demand managers and SPOCs, themselves included), `owned_demand` (the demand type a demand manager handles), `demand_manager_ids(demand_id)` (the active demand managers of a type), `eligible_staff_ids(demand)` (the type's demand managers and SPOCs + the manager), `scope_clause(db, user)` (SQL for list endpoints) and `in_scope(db, req, user)` (one request). Used by `serialize.can_view` / `get_visible`, `workflow.can_work` and `assign`, the assigner lists in `routers/workflow.py` (`/manage/queue`, `/manage/requests`, `/staff`) and the CXO. A demand manager's scope = requests with no demand type yet (the shared queue) OR of their demand type (so every demand manager of a type sees all its projects) OR assigned (now or before) to their team. Notifications for held/overdue work go to every active demand manager of the request's type and the managers (`workflow.tell_owners`); a new request still notifies every assigner.

### 12.3 Assignment rule (server and UI)
Demand manager: only projects of their own demand type, and only people of that type (its SPOCs and demand managers, themselves included): an explicit `team_ids` check in `workflow.assign`, because `eligible_staff_ids` also contains the manager, who is not on the team. Manager: choose the demand type, then the person must be one of that type's demand managers or SPOCs, or a manager. `lib/teams.ts` (`eligibleStaff`, `ownDemandOf`, `usableDemands`) mirrors this so the pickers only offer valid choices; the server's 403/422 messages are shown unchanged if something slips through.

### 12.4 The weekly CXO
`GET /api/reports/cxo?week=` finds the Sunday-Saturday week (`workflow.week_bounds`, `WORK_TZ`), collects request ids with a real action in that window (`request_events` kinds `status_changed`, `auto_hold`, `assigned`, `project_updated`, `reopen_requested`, plus any `request_messages`), then applies the role's scope (manager all; demand manager Demand + team; SPOC own) and the optional Demand/scope filters. The frontend `Cxo.tsx` keeps the chosen date and navigates by +/- 7 days from the returned `week_start`.

### 12.5 Upgrading an existing database
No migration tool yet. `app/migrate.py` `ensure_schema(engine)` runs at startup after `create_all`: it adds missing columns (`ALTER TABLE ... ADD COLUMN`) and `CREATE ... INDEX IF NOT EXISTS`, and returns what it changed. Only additive changes belong there. `auth.seed_teams` sets the default layout once (flag `teams_seeded` in `app_meta`). Move to Alembic before any destructive schema change. **2026-11-18:** `staff.demand_id` was added, and `ensure_schema` copies each old `demands.owner_staff_id` into it exactly once (flag `demand_owners_copied` in `app_meta`; without the flag a demand manager the manager later takes off a type would come back at every restart). The old column and its unique index stay in old databases but nothing reads or writes them; fresh databases don't have them. **Later the same day** SPOCs also got `staff.demand_id` (the type of the demand manager they reported to) in a second one-time copy with **its own flag**, `spoc_types_copied` (the real database already had `demand_owners_copied`, so reusing it would never have run); it runs after the owner copy in the same pass, and `staff.team_lead_id` is no longer added, indexed or read. `ensure_schema` collects every inspector result before its first write because the inspector can share the connection and roll back earlier writes.


## 13. Files, matrix import, search, auditor and the Teams channel (added 2026-11-17)

### 13.1 Attachments
`attachments` table (request, uploader, display name, random `stored_name`, size, sha256, kind). The bytes live under `UPLOAD_DIR/<request id>/<stored_name>`. Nothing is served statically: the browser downloads through `GET /api/requests/{id}/attachments/{aid}`, which runs `serialize.get_visible` first. Validation (extension allow-list, size and count caps, magic bytes, cleaned name) is in `app/attachments.py`. In the wizard the chosen files stay in memory (a browser can't keep them in a saved draft) and are uploaded right after `POST /api/requests`; if an upload fails the request still exists and the request page shows what to retry. **Back up `UPLOAD_DIR` together with `grc_sr.db`.** When the database moves to PostgreSQL, keep the files on a mounted volume or object storage behind the same `store.save_bytes` / `file_path` functions.

### 13.2 Matrix import
Stateless: the browser posts the file to `POST /api/matrix/import`, gets back validated rules and per-row errors, and puts the valid rules into the wizard draft. Submitting validates everything again, so the import is a convenience, not a trust boundary. Extension point: new column aliases go in `matrix_import.FIELDS`.

### 13.3 One visibility rule for lists and search
`serialize.can_view` (one request) has a SQL twin, `serialize.visible_clause`, used by search. Any new endpoint that lists or searches requests must use one of them (or `scope.scope_clause` for assigner and auditor lists); never write a new rule.

### 13.4 Auditor
A fifth role (`staff.role = "auditor"`): sees everything read-only. It is not in `WORKERS` (can't be assigned or work) and not in `ASSIGNERS` (can't assign); `READERS` = assigners plus auditors is what opens the all-requests list. `scope_clause` / `in_scope` treat it like the manager for visibility only; every write path still checks `can_work` or `ASSIGNERS`, so it can't change anything. Reports use the `view_reports` capability.

### 13.5 SLA early warning
`workflow.run_scheduled_jobs` also sets `sla_warned_at` once per SLA window when 75% has passed (`AT_RISK_AT`), notifies the SPOC, the demand managers of the request's type and the managers, and logs `sla_at_risk`. `sla_summary` returns `at_risk` so cards can show it without waiting for the job.

### 13.6 Teams channel
`notify`-style outbox: `workflow.tell_assigners` and `tell_owners` call `chat.post_channel`, which only writes a `chat_outbox` row when `TEAMS_WEBHOOK_URL` is set; `scheduler.flush_channel` delivers them every minute with retries (max 5). The guard in `chat.py` is the important part: https only, no credentials, every resolved address must be public, connect to the checked address with SNI and Host set to the real name, no redirects.

## 14. Docker and Keycloak (added 2026-11-25)

### 14.1 Containers and how they connect
```
 Browser ──http://localhost:8081──▶ web (nginx: built app; /api/ ──▶ backend:8000)
    │                                         │ bearer token (JWT)
    │ login redirect (code + PKCE)            ▼
    └──http://localhost:8080──▶ keycloak ◀── backend  (fetches the realm keys: http://keycloak:8080/…/certs)
                                   │
                              keycloak-db (Postgres)         backend volume /data: grc_sr.db + uploads/
```
The page and the API share one address, so no CORS is needed for `/api`. Keycloak is cross-origin for the browser: the client's Web Origins allow it.

### 14.2 Sign-in flow
1. `main.tsx` mounts `AuthProvider`, which calls `startAuth()` (`src/keycloak.ts`): it reads `GET /api/auth/config`; if `mode` is `keycloak` it starts `keycloak-js` with `onLoad: login-required` + PKCE S256, which redirects to Keycloak's login (and the forced password change for temporary passwords), and comes back with a code that it exchanges for tokens kept **in memory**.
2. Every API call (`api.ts`) first gets a token valid for 30 more seconds (`updateToken`, which refreshes in the background) and sends `Authorization: Bearer`. A lost Keycloak session sends the browser back to the login.
3. The backend (`app/keycloak.py`) verifies the token (RS256 only; signature from `KEYCLOAK_INTERNAL_URL`/realms/<realm>/protocol/openid-connect/certs, cached; `iss` = `KEYCLOAK_URL`/realms/<realm>; `exp`; `azp` or `aud` = the client id) and maps it to a user: realm roles to the app role (manager > demand_manager > spoc > auditor > requester, unknown roles ignored, none = requester); account by `keycloak_sub`, else linked by username, else created; `staff` row created, updated or deactivated to match. A Keycloak that cannot be reached is a 503, a bad token a 401.
4. Downloads fetch with the same headers and save the bytes (`downloadFile`).

### 14.3 What lives where
| | Keycloak | The app |
|---|---|---|
| Passwords, sign-in, MFA, lockout | yes | no |
| Name, email, active, role | yes (copied at each sign-in) | copy only |
| Demand type (team) | no | `staff.demand_id`, edited on the Team page |
| Requests, messages, assignments | no | yes, tied to `accounts.user_id` |

### 14.4 Extension points and cautions
- Another role or a rename: roles are the `ROLES` list in `auth.py` and `ROLE_PRIORITY` in `keycloak.py`, and the realm roles must match them.
- Real deployment: HTTPS in front of both, `start` (not `start-dev`), real `KEYCLOAK_PUBLIC_URL`/`APP_URL`, matching redirect URIs and web origins in the client, real passwords, remove the five dev users from `realm-grc.json`, `COOKIE_SECURE` irrelevant (no cookie).
- **Roles are given by group (2026-11-30).** The `grc` realm has five groups (`Managers`, `Demand managers`, `SPOCs`, `Auditors`, `Requesters`), each with the matching realm role mapped on the group; people are added to the group instead of getting a role directly. No code change was needed: a group's roles are inherited by its members and appear in the token's `realm_access.roles`, which is all `keycloak.role_from_claims` reads (the `sr-tool` client's scope mapping lists the five roles, so `fullScopeAllowed: false` does not filter them out). Checked on the live realm with Keycloak's "generate example access token" for each user. A role change reaches the app when the browser's next token is issued (access tokens last 5 minutes, `accessTokenLifespan` in the realm file) and then `_sync` copies it into `staff`. `keycloak/realm-grc.json` has the same groups and puts the seeded users in them (the import itself has not been exercised since this change: it only runs when the realm does not exist).
- **Deleting or disabling someone in Keycloak does not reach the app** (2026-11-30): the app copies people only at their sign-in, and Keycloak sends no event, so the person stays in `accounts`/`staff` and on the Team page. The manager (or a demand manager, for their SPOCs) presses **Deactivate** on the Team page (`PATCH /api/users/{id} {active: false}`, the only account edit still allowed in this mode). The history stays and a deleted person can never get a token, so they stay off; someone who is only disabled and later signs in again is re-activated by `keycloak._sync`. The Team page hides deactivated people by default (client-side filter in `Team.tsx`; `/api/teams` and `/api/users` still return them) with a "Show deactivated people (n)" checkbox. A possible later step is a reconcile job using Keycloak's Admin API (a service-account client) that deactivates everyone missing from the realm; not built.
- Never turn on self-registration: first-sign-in linking by username would let a stranger take an existing person's history.
- The backend must stay a single replica (scheduler). PostgreSQL for the app database is still a later step.
- Realm changes after the first start are made in the admin console (the import runs only when the realm does not exist); to start over, `docker compose down -v`, then `docker\seed-data.ps1`, then `up`.

## 15. Initial assessment by a local model (built 2026-11-25, documented 2026-12-14)

### 15.1 Flow
```
 submit request / requester adds or removes a file
        |  assessment.enqueue  (skips if inputs unchanged, or 10 runs used; pushes a waiting run back by ASSESSMENT_DELAY_SECONDS)
        v
 assessments row: status queued, run_after = now + delay
        |  scheduler job run_assessments, every 10 s, max_instances=1, up to 5 runs per tick
        v
 assessment.process_queue -> load_documents (doc_text.read_text per attachment, via attachments.file_path)
        -> build_messages (answers + matrix + <document> blocks, fixed instructions)
        -> _chat: POST {LLM_BASE_URL}/chat/completions, JSON-schema response_format   [LM Studio on the HOST]
        -> parse_result (clip, drop <think>) -> status done | failed
        v
 GET /api/requests/{id}/assessment  ->  components/Assessment.tsx (team and auditor only), polls every 5 s while waiting
```
### 15.2 Where it runs and how the pieces connect
The model is served by **LM Studio on the host**, not by a container (the laptop has a 4 GB GPU; a container would only get the Docker VM's share). `llm/start-llm.ps1` starts the LM Studio server and loads the model (default match `qwen3.5-4b`, 16384-token context, identifier `sr-assessor`). In Docker the backend reaches it through `host.docker.internal` (`extra_hosts: host.docker.internal:host-gateway` and `LLM_BASE_URL` in `docker-compose.yml`). Without Docker, set `LLM_BASE_URL=http://localhost:1234/v1`. No data leaves the computer. The run is its own scheduler job so a slow model (one answer can take minutes) never delays the SLA and reminder job.
### 15.3 Trust boundary (the important part)
- The requester wrote the answers and the documents, so they are **untrusted input to a model**. They go in as quoted data inside `<document>` blocks with the closing tag escaped, the system instructions say they are data, and the structured reply is validated (`AssessmentResult`) with strings and lists clipped.
- The output is **advice for the team**, shown only where `serialize.sees_internal_notes` allows (never the requester). It never changes status, assignment, messages or the SLA. **Any new feature that acts on the model's output needs an explicit decision by the user**; none exists.
- Every model string is rendered as plain text in the UI (no markdown or HTML).
### 15.4 Extension points
Prompt and result schema: `assessment.build_messages`, `AssessmentResult` and `SCHEMA` (keep the pydantic model and the JSON schema in step). A new document type: add a reader to `doc_text.read_text`. A different model server: any OpenAI-compatible `/chat/completions` works through `LLM_BASE_URL`. Tests stub the server with `httpx.MockTransport` (`assessment._TRANSPORT`).

## 16. Labels (built 2026-12-14)
Team-only tags on requests, one list per demand type. Rules and decisions are in `handoff.md` section 22; this is how the parts connect.
- **Data:** `labels` (`demand_id`, `name`, `name_key` lower-case, `active`, unique per `(demand_id, name_key)`) and the association table `request_labels` (`request_id`, `label_id`). `ServiceRequest.labels` is the relationship (ordered by name). Both tables are new, so `create_all` adds them at startup and no existing column changes. Labels are never deleted: `active` is the off switch.
- **Flow:** `GET /api/labels` (the picker and the admin panel) -> a person who may work the request ticks labels in `LabelPanel` -> `PUT /api/requests/{id}/labels` -> `serialize.get_visible` (404 if they cannot see it) -> `workflow.set_request_labels` (permission, demand type, active checks, replaces the set, logs `labels_changed`) -> the route commits and returns the detail. Creating, renaming and deactivating go through `POST/PATCH /api/labels` with capability `manage_labels`.
- **Authorisation:** `manage_labels` (demand manager for their own type, manager for any) to change the label list; `work_projects` plus `workflow.can_work` and "not the requester of this request" to put labels on a request. The auditor reads only.
- **Visibility:** `serialize._extras` fills `labels` on every card and detail, but only for viewers `sees_internal_notes` allows; `list_events` hides `labels_changed` from everyone else. Labels are not part of search, and they are not in the CXO "acted on" set (`reports.ACTION_KINDS`).
- **Demand type changes:** `workflow.assign` and `set_project_details` call `_drop_foreign_labels` whenever a request's demand type changes, so a request never carries another type's labels.
- **Extension points:** colours or descriptions go on the `labels` table (additive columns via `migrate.NEW_COLUMNS`); a label filter on another list goes through `routers/workflow._filter` (cards already carry their labels); showing labels in the CXO update means adding a column in `reports.cxo_rows` and the CSV/Excel writers (keep the formula guard `_csv_safe`).

## 17. Handover guide: integrating with another app (written 2026-12-14)
For the next developer (and their Claude Code). Nothing in this section is built yet: it records what the code allows today, verified by reading it, and the options. Nothing here was tested against a second app; test before relying on it. Which app, and in which direction, is an **open question for the new owner** (see `handoff.md` section 10).
**Facts that decide the design**
- The backend is a plain REST API under `/api` (FastAPI; interactive docs at `/docs` and the schema at `/openapi.json` on a running backend; every endpoint is listed in `Api_functions.md`). JSON in and out, ISO-8601 UTC datetimes, errors as `{"detail": ...}` with 401/403/404/409/422.
- **Every call is made as a person.** `get_current_user` builds the user; the requester of a request is always that user, never a field the caller supplies, and visibility follows the role. There is no "system" or API-key caller. An integration therefore has to be (a) a real signed-in user, or (b) a Keycloak service account that is given a role.
- **Auth to the API in Docker (`AUTH_MODE=keycloak`):** `Authorization: Bearer <access token>`, RS256, issuer `KEYCLOAK_URL/realms/grc`, and the token's `azp` must equal `KEYCLOAK_CLIENT_ID` (`sr-tool`) **or** that id must be in `aud` (`keycloak.decode_token`). So a token issued to the other app's own client is **rejected** unless you either reuse the `sr-tool` client, or add an Audience mapper on the other client that puts `sr-tool` in `aud`. Roles come from the token's realm roles (`requester`, `spoc`, `demand_manager`, `manager`, `auditor`; none = requester) and the person is created or updated in `accounts`/`staff` at the first call.
- `sr-tool` in `keycloak/realm-grc.json` is a **public** client (browser, PKCE), `serviceAccountsEnabled: false`, `directAccessGrantsEnabled: false`, `fullScopeAllowed: false`. Machine-to-machine access (client-credentials) needs a **new confidential client** with service accounts on, the realm role(s) it should act with, and an audience mapper for `sr-tool`; its token's `preferred_username` (`service-account-<client>`) becomes the account username. Untested.
- **Dev (`AUTH_MODE=open`):** send `X-Dev-User: <username>`; fine for local experiments, refused outside `APP_ENV=dev`. **`local` mode:** `POST /api/auth/login`, then the cookie or `Authorization: Bearer <session token>`.
- **Browser apps on another origin:** add the origin to `CORS_ORIGINS` (comma-separated, read at startup; default `http://localhost:3000,http://localhost:5173`; compose sets its own), and, for Keycloak, to the client's `redirectUris` and `webOrigins`. `keycloak-js` against the same realm gives single sign-on between the two apps for free.
- **No outbound integration exists.** Nothing is sent to other systems except email (SMTP) and the optional Teams channel post. There are no webhooks, no API keys, no public endpoint for another system to create requests without a user.
**Options, simplest first**
1. **The other app calls our API as a signed-in user** (same Keycloak realm `grc`, audience mapper as above). Use the existing endpoints (`POST /api/requests`, `GET /api/requests/{id}`, ...). No backend change. Good for "show our requests inside the other app" and "let the other app's users file a request".
2. **A service account for system-to-system calls** (new confidential client, section above), given the narrowest role that works (a `requester` can only file and read its own requests; do not give it `manager` just to see more). Add the account's demand type in the Team page if it must be assigned.
3. **We push events out** (the other app needs to know when a request is approved or closed). Follow the existing **outbox pattern**: write a row in the same transaction as the change (`workflow.tell_assigners` / `tell_owners` do this for `chat_outbox`; `email_outbox` likewise), and let a scheduler job in `scheduler.py` deliver it with retries (`attempts`, `sent_at`). Hook point: `workflow.apply_status_change` (status), `workflow.assign`, `workflow.post_message`; every change is also a row in `request_events`. Copy `chat.py`'s address guard (https only, public addresses only, no redirects, no request contents in the post) before sending anywhere; add `webhook_outbox` as a new table (additive, `create_all` makes it) rather than reusing the others.
4. **Shared database: do not.** SQLite, a single writer, the scheduler lives in the API process, and the rules live in code (`workflow.py`, `scope.py`). Go through the API.
**Cautions for whoever builds it**
- Never let a client choose the requester, role, demand type or status except through the existing endpoints; the server rules in `workflow.py` are the only place status, assignment and messages change.
- Anything that lists or searches requests must use `serialize.visible_clause` / `scope.scope_clause`; labels, internal notes and assessments are team-only (`serialize.sees_internal_notes`).
- Request IDs (`SR-<year>-<nnnn>`) are generated by counting and are not safe under concurrent writers; the backend must stay a **single replica**. Fix the ID generation (a counter row or a sequence) before an integration creates requests in bulk.
- A new request type is a registry entry plus a form (section 8), not a new API.
- Keep the docs in step (`CLAUDE.md` rule): a new endpoint goes in `Api_functions.md`, a new flow in this file, state and decisions in `handoff.md`.
**Handover checklist (what the new owner needs that is not in the repository)**
- The real data: `backend/grc_sr.db` and `backend/uploads/` (or the Docker volume `sr-tool_sr-data`) are gitignored. Without them a fresh checkout starts with a seeded dev database (dev accounts, password `ChangeMe-2026`; Keycloak admin `admin` / `admin-dev-password`). Hand these over separately and safely, with a copy of any `.env` values; do not put them in the repository.
- A clone runs in dev with no setup beyond the commands in `README.md` (backend venv, `npm install`). The Docker/Keycloak path is documented in `README.md` but was not tested from a fresh clone. The language-model assessment is optional and needs LM Studio on the machine.
- Real colleague names and dummy passwords are in the repository (`keycloak/realm-grc.json`, seed data, docs). Replace them before any real deployment, as section 14.4 says.

### 13.7 Upgrading the real database
`migrate.ensure_schema` adds `service_requests.sla_warned_at` and `request_messages.internal` (default 0, so every existing message stays visible to the requester); `create_all` adds `attachments` and `chat_outbox`. Rehearsed on a copy of the real database on 2026-11-17: all rows and password hashes unchanged, second run does nothing. Restart the backend once after deploying so the upgrade runs.
