"""Authentication and role-based access control.

Everything else depends only on `get_current_user` (and the `require_*` helpers),
so replacing the built-in login with Keycloak/SSO means changing "who is the
user" in `_load_user` (validate the JWT) and nothing else.

Roles are NOT read from the identity provider. The `staff` table is the source
of truth: an active `staff` row makes the account a spoc / demand_manager /
manager, everyone else is a requester.
"""
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import security
from .db import get_db
from .models import Account, AuthSession, Demand, Meta, Staff, as_utc, utcnow

log = logging.getLogger("spoc.auth")

REQUESTER = "requester"
SPOC = "spoc"
DEMAND_MANAGER = "demand_manager"
MANAGER = "manager"
AUDITOR = "auditor"  # read-only: sees every request, report and attachment, changes nothing
SYSTEM = "system"

ROLES = [REQUESTER, SPOC, DEMAND_MANAGER, MANAGER, AUDITOR]
ROLE_LABELS = {REQUESTER: "Requester", SPOC: "SPOC", DEMAND_MANAGER: "Demand manager", MANAGER: "Manager",
               AUDITOR: "Auditor"}
WORKERS = {SPOC, DEMAND_MANAGER, MANAGER}  # can be assigned and work projects
ASSIGNERS = {DEMAND_MANAGER, MANAGER}  # can see everything and assign SPOCs
READERS = ASSIGNERS | {AUDITOR}  # can open the all-requests list (an auditor sees all of it, read-only)

CAPABILITIES: dict[str, set[str]] = {
    REQUESTER: set(),
    # `view_stats` = the KPI figures for your own slice (a SPOC: their projects; a demand manager: their demand type).
    # `view_reports` = the same figures for everything (manager, auditor).
    SPOC: {"work_projects", "view_cxo", "view_stats"},
    # `manage_labels` = create, rename and deactivate labels (a demand manager for their own demand type, the manager for
    # any). Putting existing labels on a request needs only `work_projects` plus the right to work that request.
    DEMAND_MANAGER: {"work_projects", "assign", "set_demand", "manage_users", "manage_labels", "view_cxo", "view_stats"},
    MANAGER: {"work_projects", "assign", "set_demand", "manage_users", "manage_all_roles", "manage_labels",
              "view_reports", "view_cxo"},
    AUDITOR: {"audit_read", "view_reports", "view_cxo"},
}

COOKIE_NAME = "spoc_session"
SESSION_HOURS = 8
_USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,40}$")


@dataclass(frozen=True)
class User:
    id: str
    name: str
    email: str = ""
    phone: str = ""
    role: str = REQUESTER
    staff_id: int | None = None
    username: str = ""
    must_change_password: bool = False

    @property
    def capabilities(self) -> list[str]:
        return sorted(CAPABILITIES.get(self.role, set()))

    def can(self, capability: str) -> bool:
        return capability in CAPABILITIES.get(self.role, set())


# The automated actor used for scheduled jobs (reminders, auto-hold).
SYSTEM_USER = User(id="system", name="System", role=SYSTEM)


def app_env() -> str:
    return os.getenv("APP_ENV", "dev")


def auth_mode() -> str:
    """`open` = no sign-in, development only (who you are comes from the X-Dev-User header, one per browser tab).
    `local` = the built-in login. `keycloak` = sign in at Keycloak, roles from its realm roles (app/keycloak.py).
    Unset means open in APP_ENV=dev and local anywhere else."""
    explicit = os.getenv("AUTH_MODE")
    if explicit:
        return explicit
    return "open" if app_env() == "dev" else "local"


# ---------- accounts ----------

def normalize_username(username: str) -> str:
    return (username or "").strip().lower()


def create_account(db: Session, *, username: str, name: str, email: str, role: str, password: str,
                   phone: str = "", must_change: bool = True, user_id: str | None = None) -> Account:
    """Create a sign-in account and, for staff roles, its `staff` row. Does not commit."""
    username = normalize_username(username)
    if not _USERNAME_RE.match(username):
        raise ValueError("Usernames are 3-40 characters: lowercase letters, digits, dot, dash or underscore.")
    if role not in ROLES:
        raise ValueError("Unknown role.")
    security.check_password_policy(password)
    account = Account(
        user_id=user_id or uuid.uuid4().hex, username=username, name=name.strip(), email=email.strip(),
        phone=phone.strip(), password_hash=security.hash_password(password), active=True,
        must_change_password=must_change,
    )
    db.add(account)
    db.flush()
    sync_staff(db, account, role)
    return account


def sync_staff(db: Session, account: Account, role: str) -> None:
    """Make the `staff` row match the account's role (no row, or an inactive one, means requester)."""
    staff = db.scalar(select(Staff).where(Staff.user_id == account.user_id))
    if role == REQUESTER or not account.active:
        if staff is not None:
            staff.active = False
            if role != REQUESTER:
                staff.role = role
        return
    if staff is None:
        db.add(Staff(user_id=account.user_id, name=account.name, email=account.email, role=role, active=True))
    else:
        staff.name, staff.email, staff.role, staff.active = account.name, account.email, role, True


def role_of(db: Session, user_id: str) -> tuple[str, int | None]:
    staff = db.scalar(select(Staff).where(Staff.user_id == user_id, Staff.active.is_(True)))
    return (staff.role, staff.id) if staff is not None else (REQUESTER, None)


# ---------- sessions ----------

def create_session(db: Session, user_id: str, now: datetime | None = None, token: str | None = None) -> str:
    """Start a session and return the raw token (only its hash is stored). `token` is for tests."""
    now = now or utcnow()
    token = token or security.new_token()
    db.add(AuthSession(token_hash=security.token_hash(token), user_id=user_id, created_at=now, last_seen=now,
                       expires_at=now + timedelta(hours=SESSION_HOURS)))
    db.commit()
    return token


def revoke_session(db: Session, token: str) -> None:
    row = db.scalar(select(AuthSession).where(AuthSession.token_hash == security.token_hash(token)))
    if row is not None:
        db.delete(row)
        db.commit()


def revoke_user_sessions(db: Session, user_id: str, keep_token: str | None = None) -> None:
    keep = security.token_hash(keep_token) if keep_token else None
    for row in db.scalars(select(AuthSession).where(AuthSession.user_id == user_id)).all():
        if row.token_hash != keep:
            db.delete(row)
    db.commit()


def token_from_request(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return request.cookies.get(COOKIE_NAME)


def _unauthorized(detail: str = "Sign in to continue.") -> HTTPException:
    return HTTPException(status_code=401, detail=detail)


DEV_HEADER = "x-dev-user"


def _open_user(request: Request, db: Session) -> User:
    """No-sign-in mode for development: the browser tab names the account in `X-Dev-User`.
    Without the header the default account is used (`DEV_DEFAULT_USER`, else the first active manager).
    It is refused outside APP_ENV=dev, so it can never be switched on by accident in production."""
    if app_env() != "dev":
        raise HTTPException(status_code=500, detail="AUTH_MODE=open is only allowed with APP_ENV=dev.")
    # Plain download links can't send headers, so the same name may come as ?dev_user=.
    username = normalize_username(request.headers.get(DEV_HEADER, "") or request.query_params.get("dev_user", "")
                                  or os.getenv("DEV_DEFAULT_USER", ""))
    if username:
        account = db.scalar(select(Account).where(Account.username == username))
    else:
        manager = db.scalar(select(Staff).where(Staff.role == MANAGER, Staff.active.is_(True)).order_by(Staff.id))
        account = db.scalar(select(Account).where(Account.user_id == manager.user_id)) if manager else None
    if account is None or not account.active:
        raise _unauthorized(f"No active account named '{username}'." if username else "No manager account to default to.")
    role, staff_id = role_of(db, account.user_id)
    return User(id=account.user_id, name=account.name, email=account.email, phone=account.phone, role=role,
                staff_id=staff_id, username=account.username, must_change_password=False)


def _keycloak_user(request: Request, db: Session) -> User:
    """Keycloak: the browser sends the access token it got from the realm as a bearer token."""
    from . import keycloak  # imported here: keycloak.py imports this module for the role names

    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if not token:
        raise _unauthorized()
    return keycloak.user_from_claims(keycloak.decode_token(token), db)


def _load_user(request: Request, db: Session) -> User:
    if auth_mode() == "open":
        return _open_user(request, db)
    if auth_mode() == "keycloak":
        return _keycloak_user(request, db)
    if auth_mode() != "local":
        raise HTTPException(status_code=501, detail=f"AUTH_MODE '{auth_mode()}' is not implemented yet")
    token = token_from_request(request)
    if not token:
        raise _unauthorized()
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == security.token_hash(token)))
    now = utcnow()
    if session is None or as_utc(session.expires_at) <= now:
        raise _unauthorized("Your session has expired. Sign in again.")
    account = db.scalar(select(Account).where(Account.user_id == session.user_id))
    if account is None or not account.active:
        raise _unauthorized("This account is not active.")
    # Sliding expiry: extend once less than half the lifetime is left.
    if as_utc(session.expires_at) - now < timedelta(hours=SESSION_HOURS / 2):
        session.expires_at = now + timedelta(hours=SESSION_HOURS)
        session.last_seen = now
        db.commit()
    role, staff_id = role_of(db, account.user_id)
    return User(id=account.user_id, name=account.name, email=account.email, phone=account.phone, role=role,
                staff_id=staff_id, username=account.username, must_change_password=account.must_change_password)


def get_session_user(request: Request, db: Session = Depends(get_db)) -> User:
    """The signed-in user, even if they still have to change a temporary password."""
    return _load_user(request, db)


def get_current_user(user: User = Depends(get_session_user)) -> User:
    if user.must_change_password:
        raise HTTPException(status_code=403, detail="Change your temporary password to continue.")
    return user


# ---------- RBAC guards ----------

def require_capability(capability: str):
    def guard(user: User = Depends(get_current_user)) -> User:
        if not user.can(capability):
            raise HTTPException(status_code=403, detail="You don't have access to this.")
        return user

    return guard


def require_any_capability(*capabilities: str):
    """Like `require_capability`, but one of several is enough."""
    def guard(user: User = Depends(get_current_user)) -> User:
        if not any(user.can(c) for c in capabilities):
            raise HTTPException(status_code=403, detail="You don't have access to this.")
        return user

    return guard


def require_worker(user: User = Depends(get_current_user)) -> User:
    if user.role not in WORKERS:
        raise HTTPException(status_code=403, detail="This area is for SPOCs and managers.")
    return user


def require_assigner(user: User = Depends(get_current_user)) -> User:
    if user.role not in ASSIGNERS:
        raise HTTPException(status_code=403, detail="Only demand managers and managers can do this.")
    return user


def require_reader(user: User = Depends(get_current_user)) -> User:
    """Demand managers, managers and auditors: the all-requests list (scoped by `scope.scope_clause`)."""
    if user.role not in READERS:
        raise HTTPException(status_code=403, detail="You don't have access to this.")
    return user


def require_manager(user: User = Depends(get_current_user)) -> User:
    if user.role != MANAGER:
        raise HTTPException(status_code=403, detail="Only managers can do this.")
    return user


# ---------- seeding ----------

DEFAULT_DEMANDS = ["ETISALAT", "superpay"]

# The initial team. Emails are placeholders: edit them on the Team page.
INITIAL_TEAM = [
    ("ahmed.abdelaziz", "Ahmed Abdelaziz", MANAGER),
    ("khaled.battah", "Khaled Battah", DEMAND_MANAGER),
    ("salma.genena", "Salma Genena", DEMAND_MANAGER),
    ("hosam", "Hosam", SPOC),
]


def seed_demands(db: Session) -> None:
    if db.scalar(select(Demand.id).limit(1)) is None:
        for name in DEFAULT_DEMANDS:
            db.add(Demand(name=name, active=True))
        db.commit()


def seed_accounts(db: Session) -> None:
    """Create the initial accounts when there are none yet.

    With INITIAL_PASSWORD set (or in APP_ENV=dev, where it defaults to a known
    value) the named team is created; every account must change that temporary
    password at first sign-in. Otherwise BOOTSTRAP_MANAGER_USERNAME/PASSWORD
    creates just the first manager."""
    if db.scalar(select(Account.id).limit(1)) is not None or auth_mode() == "keycloak":
        return  # with Keycloak people are created there and appear here at their first sign-in
    dev = app_env() == "dev"
    initial = os.getenv("INITIAL_PASSWORD") or ("ChangeMe-2026" if dev else None)
    if initial:
        for username, name, role in INITIAL_TEAM:
            create_account(db, username=username, name=name, email=f"{username}@company.example",
                           role=role, password=initial, must_change=True)
        if dev:
            create_account(db, username="employee", name="Dev Employee", email="employee@company.example",
                           role=REQUESTER, password=initial, must_change=False)
        db.commit()
        log.info("Created the initial accounts. Sign in with the temporary password and change it.")
        return
    username, password = os.getenv("BOOTSTRAP_MANAGER_USERNAME"), os.getenv("BOOTSTRAP_MANAGER_PASSWORD")
    if username and password:
        create_account(db, username=username, name=username, email=f"{username}@company.example",
                       role=MANAGER, password=password, must_change=True)
        db.commit()
        log.info("Created the bootstrap manager '%s'.", username)
    else:
        log.warning("No accounts exist and no INITIAL_PASSWORD or BOOTSTRAP_MANAGER_* is set: nobody can sign in.")


def seed_teams(db: Session) -> None:
    """One-time default layout: Khaled handles ETISALAT, Salma handles superpay (demand types), Hosam is an ETISALAT SPOC.

    Runs once (a flag in `app_meta`), and only fills in what is still unset, so the manager's later changes
    on the Team page are never overwritten. Skipped quietly when those accounts or Demands do not exist."""
    if db.get(Meta, "teams_seeded") is not None:
        return

    def staff_of(username: str) -> Staff | None:
        acct = db.scalar(select(Account).where(Account.username == username))
        return db.scalar(select(Staff).where(Staff.user_id == acct.user_id)) if acct else None

    def demand_of(name: str) -> Demand | None:
        return db.scalar(select(Demand).where(Demand.name == name))

    khaled, salma, hosam = staff_of("khaled.battah"), staff_of("salma.genena"), staff_of("hosam")
    for lead, demand_name in ((khaled, "ETISALAT"), (salma, "superpay")):
        demand = demand_of(demand_name)
        if lead is not None and demand is not None and lead.role == DEMAND_MANAGER and lead.demand_id is None:
            lead.demand_id = demand.id
    if hosam is not None and hosam.role == SPOC and hosam.demand_id is None:
        etisalat = demand_of("ETISALAT")
        if etisalat is not None:
            hosam.demand_id = etisalat.id  # a SPOC of the ETISALAT demand type, whoever manages it
    db.add(Meta(key="teams_seeded", value="1"))
    db.commit()
