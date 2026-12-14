# Assign me a SPOC

Service request portal for employees (formerly "GRC SR TOOL"; the project folder keeps that name).
v1 supports **Firewall Access Requests**.

- `backend/`: FastAPI + SQLAlchemy (SQLite by default)
- `frontend/`: React + TypeScript (Vite)

## Run locally

Backend (http://localhost:8000, API docs at `/docs`):

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

Frontend (http://localhost:5173, proxies `/api` to the backend):

```powershell
cd frontend
npm install
npm run dev
```

Tests: `cd backend; .\.venv\Scripts\python -m pytest` (422 tests)

Configuration is via environment variables; see `.env.example`.

## No sign-in in development, one account per tab

With `APP_ENV=dev` (the default) there is **no sign-in page**. Each browser tab acts as its own account, so you can test every role side by side:

- open `http://localhost:5173/?as=ahmed.abdelaziz` (Manager), `/?as=khaled.battah` (Demand manager), `/?as=salma.genena` (Demand manager), `/?as=hosam` (SPOC), `/?as=employee` (Requester), each in its own tab;
- or use the account menu in the top bar: click a name to switch the current tab, or the arrow to open that person in a new tab. The tab title shows who the tab is;
- no `?as=` and nothing remembered means the first manager.

Roles are still enforced on the server, so a Requester tab gets the same 403s as before. This mode only works when `APP_ENV=dev`; anywhere else the real login is used (`AUTH_MODE=local` forces it in dev too).

## Signing in and roles (real login, `AUTH_MODE=local`)

With the real login, everyone signs in with a username and password. Roles are enforced on the server:

| Role | Can do |
|---|---|
| **Requester** (everyone) | Submit firewall access requests (with a request name) and reply to their SPOC |
| **SPOC** | Work the requests assigned to them on a drag-and-drop board or in a list, choose labels for them, see their own statistics (outcomes, status, SLA, weekly trend), and pull a weekly CXO update for their own projects |
| **Demand manager** | Handles a demand type (for example ETISALAT), shared with any other demand managers of it; the type's demand managers and SPOCs are its team. Everything a SPOC can do, plus creating labels for their demand type, assigning anyone on their demand type, setting the demand type on their projects, adding SPOCs to it, the statistics of their demand type's projects and their team's workload, and the weekly CXO update for their demand type |
| **Manager** | Creates demand managers (each with a Demand) and puts SPOCs on teams; sees everything; the KPI dashboard for all projects; the weekly CXO update for all projects |
| **Auditor** | Read-only, company-wide: opens every request, its conversation (including internal notes) and files, the KPIs with weekly trends and the CXO update. Changes nothing. Created by the Manager |

**First run:** the database is seeded with the team, each with the temporary password `ChangeMe-2026` (set `INITIAL_PASSWORD` to change it) which must be replaced at first sign-in:

| Person | Role | Username |
|---|---|---|
| Ahmed Abdelaziz | Manager | `ahmed.abdelaziz` |
| Khaled Battah | Demand manager | `khaled.battah` |
| Salma Genena | Demand manager | `salma.genena` |
| Hosam | SPOC | `hosam` |

(In dev there is also an `employee` requester account with the same password, for trying the requester view. Emails are placeholders: edit them on the Team page.)

**Teams:** a demand type (ETISALAT, superpay) is the team: its demand managers (any number) and its SPOCs. The seeded layout is Khaled Battah on ETISALAT, Salma Genena on superpay and Hosam an ETISALAT SPOC; the Manager changes anyone's demand type at any time on the Team page. New requests sit in one shared queue; a demand manager picks them up and can assign anyone on their own demand type. **The CXO update is weekly** (Sunday to Saturday, pick any week) and lists only the projects that were acted on that week.

The SLA is 3 working days (Sunday to Thursday), restarts on every requester reply and starts at assignment. A requester who stays silent for a week gets a reminder; after two weeks the request goes on hold and the SPOC is removed; a request that then stays on hold for two more weeks is closed automatically (unless the requester has replied asking for a new SPOC). Emails go through SMTP (`SMTP_HOST` and friends); without it they are only logged. A background scheduler in the API process runs the jobs every 5 minutes. Full detail: `handoff.md` (sections 12 and 13) and `Integration.md` (sections 10 and 11).

**Labels:** the team can tag requests with labels (for example "PCI"). Labels belong to a demand type: a demand manager creates them for their own type on the Team page (the manager for any type), a SPOC only chooses from the existing ones, any number per request, and the requester never sees them. Rules: `handoff.md` section 22.

**Also built:** file attachments (the GRC assessment email, VA reports), importing the communication matrix from CSV or Excel, "Request again", an SLA at-risk warning, bulk assign, internal team notes, Ctrl+K search, weekly trend charts, Excel export of the CXO update and optional Teams channel posts. Details: `handoff.md` section 16.

The database is upgraded in place at startup (`backend/app/migrate.py`), so accounts and passwords are kept. **Do not delete `backend/grc_sr.db`.** For development only, deleting it recreates the seeded team with the temporary password again.

## Docker: the tool and Keycloak together

Needs Docker Desktop running. From the project folder:

```powershell
# optional, once, BEFORE the first start: put a COPY of your database into the tool's volume
.\docker\seed-data.ps1                    # copies backend\grc_sr.db (only reads it); -Db and -Uploads take other paths
docker compose up -d --build
```

| What | Where |
|---|---|
| The tool | http://localhost:8081 (sign-in goes to Keycloak) |
| Keycloak admin console | http://localhost:8080, user `admin`, password `admin-dev-password` (change with `KEYCLOAK_ADMIN_PASSWORD`) |

Four containers: `web` (nginx serving the built app and forwarding `/api`), `backend` (the API, `AUTH_MODE=keycloak`, one instance only because the scheduler runs inside it), `keycloak` and `keycloak-db` (Postgres). The tool's database and uploads live in the `sr-tool_sr-data` volume, Keycloak's in `sr-tool_keycloak-db`; **back up both**. Stop with `docker compose down` (add `-v` only to delete all data).

**People and roles are managed in Keycloak** (`keycloak/realm-grc.json` is imported the first time; after that edit in the admin console). The five realm roles are `requester`, `spoc`, `demand_manager`, `manager`, `auditor` (someone with none is a requester; with several the strongest wins). **Give people their role by adding them to a group** (since 2026-11-30): groups `Managers`, `Demand managers`, `SPOCs`, `Auditors` and `Requesters` each carry the matching realm role, so in the `grc` realm open Users, the person, Groups, Join Group. A change reaches the tool at their next sign-in or token refresh (within about 5 minutes). If you ever assign a role to a user by hand, remember the Role mapping dialog defaults to client roles: switch its filter to "Filter by realm roles". The realm comes with the five people below, each with the temporary password `ChangeMe-2026` that Keycloak makes them replace at first sign-in. **Delete or change them before real use.**

| Person | Keycloak username | Role |
|---|---|---|
| Ahmed Abdelaziz | `ahmed.abdelaziz` | manager |
| Khaled Battah | `khaled.battah` | demand_manager |
| Salma Genena | `salma.genena` | demand_manager |
| Hosam | `hosam` | spoc |
| Dev Employee | `employee` | requester |

### Keycloak groups and accounts (dummy data for development)

A Keycloak **group** gives people a role without assigning it to each person: each group carries one realm role, members inherit it, and it appears in their sign-in token. The tool reads the role from the token and never looks at the group name. With several roles the strongest wins; someone with none is a requester.

| Group | Role | What its members can do in the tool |
|---|---|---|
| **Managers** | `manager` | See everything and assign anyone; move people between demand types, manage demand types, labels and holidays; company-wide KPIs and the weekly CXO report |
| **Demand managers** | `demand_manager` | Handle one demand type (for example ETISALAT): see its projects, assign people on its team, work projects themselves, create the labels of their type, see its statistics and CXO report, manage the SPOCs of their type |
| **SPOCs** | `spoc` | Work the requests assigned to them on the board and choose labels for them; their own statistics and CXO report |
| **Auditors** | `auditor` | Read-only across the company: every request, its messages (including internal notes) and files, the KPIs and the CXO report. Change nothing |
| **Requesters** | `requester` | Submit firewall access requests and reply about their own. Also the default for anyone with no group |

Groups give only the **role**. The **demand type** (which team someone is on) is not in Keycloak: a Manager sets it on the tool's Team page, and a demand manager or SPOC cannot be assigned work until it is set.

**Accounts in the realm file** (all dummy data; each has the temporary password `ChangeMe-2026`, which Keycloak makes them change at first sign-in; Keycloak admin console: `admin` / `admin-dev-password`):

| Username | Name | Group | Role |
|---|---|---|---|
| `ahmed.abdelaziz` | Ahmed Abdelaziz | Managers | Manager |
| `khaled.battah` | Khaled Battah | Demand managers | Demand manager |
| `salma.genena` | Salma Genena | Demand managers | Demand manager |
| `hosam` | Hosam | SPOCs | SPOC |
| `employee` | Dev Employee | Requesters | Requester |

**Adding a person:** open the admin console, switch to the **`grc`** realm (it opens on `master`, the wrong one), Users, create or pick the person, Groups, Join Group. They appear in the tool at their first sign-in; a role change reaches the tool within about 5 minutes (token lifetime). Then a Manager sets their demand type on the Team page. The realm file is imported only the first time (when the realm does not exist); later changes are made in the admin console, or run `docker compose down -v` to start over. Its first import with groups has not been exercised since the groups were added.

A person appears in the tool at their first sign-in. If the database already has an account with the same username (for example from the seed copy) they are linked to it, keeping their requests and demand type; otherwise a new account is created. This link-by-username is safe only because **self-registration is off** in the realm: keep it off. The **demand type** (the team) is not in Keycloak: the Manager sets it on the Team page. The Team page no longer creates accounts, resets passwords or changes roles in this mode (Keycloak does).

Addresses and passwords are set with environment variables read by compose (`KEYCLOAK_PUBLIC_URL`, `APP_URL`, `KEYCLOAK_ADMIN_PASSWORD`, `KEYCLOAK_DB_PASSWORD`; defaults suit this computer). If you change the tool's address, add it to the `sr-tool` client's redirect URIs and web origins in Keycloak. This is a local setup (`start-dev`, plain http, ports bound to `127.0.0.1`); for a real deployment put both behind HTTPS and use `start` instead.

You can also run the backend and Vite on your machine against the Keycloak container (`AUTH_MODE=keycloak APP_ENV=production` for the backend, `docker compose up -d keycloak keycloak-db`); the realm accepts `http://localhost:5173`.

## Initial assessment by a local model (optional)

A small language model drafts a first-pass risk assessment of each request (answers, communication matrix and attached documents) for the **team only**; it is advice and never changes a request. It runs in **LM Studio on your computer**, not in a container, so nothing leaves it. Start it with `.\llm\start-llm.ps1` (loads Qwen 3.5 4B as `sr-assessor`, needs LM Studio installed and the model downloaded with `lms get`). The backend finds it through `LLM_BASE_URL` (the Docker setup sets `http://host.docker.internal:1234/v1`; for a plain local run set `LLM_BASE_URL=http://localhost:1234/v1`); leave it unset and the feature, and its panel, stay off. Details: `handoff.md` section 21 and `Integration.md` section 15.

## Documentation map

| File | What it is for |
|---|---|
| `README.md` | How to run and use it (this file) |
| `handoff.md` | **Start with its section 0.** Scope, decisions, current state, known issues, next steps, open questions, session log |
| `Integration.md` | Architecture, data flows, configuration, auth, extension points |
| `Api_functions.md` | Every endpoint and function, validation rules, tests |
| `CLAUDE.md` | Rules for Claude Code sessions (conventions, gotchas, the standing instruction to keep the docs current) |
| `.env.example` | Every environment variable (documentation only; nothing loads it) |

## Authentication

Routes depend only on `get_current_user` in `backend/app/auth.py` (and the `require_*` role guards). It has three modes (`AUTH_MODE`): `open`, the no-sign-in mode described above (the default when `APP_ENV=dev`); `local`, an HttpOnly session cookie (or a bearer token) created by `POST /api/auth/login` (the default otherwise); and `keycloak`, a Keycloak access token checked in `backend/app/keycloak.py` (signature, issuer, expiry, client), with the role taken from the token's realm roles. The browser side is `frontend/src/keycloak.ts` plus the bearer header in `frontend/src/api.ts`. Set `COOKIE_SECURE=1` behind HTTPS when using the local login.

## Adding a new request type

1. Backend: add its schema in `schemas.py` (extend `RequestCreate` into a union on `request_type`),
   its model and handling, and register it in `app/request_types/__init__.py`.
2. Frontend: add a form component and register it in `FORMS` in `src/forms.ts` (the home cards and `/new` pick it up). Details: "Adding a new request type" in `Integration.md`.
