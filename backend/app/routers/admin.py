"""Accounts, teams and the demand types.

Hierarchy: the manager creates demand managers, sets the demand type each one handles (a type such as ETISALAT
can have several demand managers) and decides which team every SPOC is on, changing either at any time.
A team is a demand manager plus their SPOCs. A demand manager manages only the SPOCs on their own team and may
add SPOCs to it.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import auth, security, workflow as wf
from ..auth import AUDITOR, DEMAND_MANAGER, MANAGER, REQUESTER, ROLE_LABELS, SPOC, User, require_assigner, require_capability, require_reader
from ..db import get_db
from ..models import Account, Demand, ServiceRequest, Staff
from ..schemas import (
    DemandBrief,
    DemandIn,
    DemandManagerBrief,
    DemandOut,
    DemandPatch,
    PasswordResetOut,
    TeamMember,
    TeamOut,
    TeamsOut,
    UserAdminOut,
    UserCreatedOut,
    UserCreateIn,
    UserPatchIn,
)
from ..scope import owned_demand, team_ids

router = APIRouter(prefix="/api")

_RANK = {MANAGER: 0, DEMAND_MANAGER: 1, SPOC: 2, AUDITOR: 3, REQUESTER: 4}


def _staff_of(db: Session, account: Account) -> Staff | None:
    return db.scalar(select(Staff).where(Staff.user_id == account.user_id))


def _role_for(db: Session, account: Account) -> tuple[str, int | None]:
    staff = _staff_of(db, account)
    if staff is not None and (staff.active or not account.active):
        return staff.role, staff.id
    return REQUESTER, None


def _open_count(db: Session, staff_id: int) -> int:
    return db.scalar(select(func.count()).select_from(ServiceRequest).where(
        ServiceRequest.assigned_spoc_id == staff_id, ServiceRequest.status.notin_(list(wf.FINAL)))) or 0


def _admin_out(db: Session, account: Account) -> UserAdminOut:
    role, staff_id = _role_for(db, account)
    staff = _staff_of(db, account) if staff_id is not None else None
    demand = db.get(Demand, staff.demand_id) if staff and staff.demand_id and role in (DEMAND_MANAGER, SPOC) else None
    return UserAdminOut(
        id=account.id, user_id=account.user_id, username=account.username, name=account.name,
        email=account.email, phone=account.phone, role=role, role_label=ROLE_LABELS[role], active=account.active,
        must_change_password=account.must_change_password, staff_id=staff_id,
        open_count=_open_count(db, staff_id) if staff_id is not None else 0,
        demand=DemandBrief(id=demand.id, name=demand.name) if demand else None,
    )


def _not_in_keycloak_mode(what: str) -> None:
    """With Keycloak, people, passwords and roles are managed in Keycloak, not here. (The demand type is still ours.)"""
    if auth.auth_mode() == "keycloak":
        raise HTTPException(status_code=409, detail=f"{what} is managed in Keycloak. Use the Keycloak admin console.")


def _get_account(db: Session, account_id: int) -> Account:
    account = db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return account


def _check_can_manage(db: Session, actor: User, account: Account, target_role: str, new_role: str | None = None) -> None:
    """Managers manage everyone. A demand manager manages only the SPOCs of their own demand type (their team)."""
    if actor.role == MANAGER:
        return
    staff = _staff_of(db, account)
    mine = owned_demand(db, actor.staff_id)
    on_my_team = staff is not None and mine is not None and staff.demand_id == mine.id
    if target_role != SPOC or not on_my_team or (new_role is not None and new_role != SPOC):
        raise HTTPException(status_code=403, detail="You can only manage the SPOCs of your own demand type.")


def _set_demand_type(db: Session, staff: Staff, demand_id: int | None, new_name: str | None) -> Demand:
    """Put `staff` (a demand manager or SPOC) on a demand type, which is their team: any active type, even one that
    already has other people, or (demand managers only, via `new_name`) a brand-new one. Moving someone off a type
    just leaves it with fewer people."""
    if (demand_id is None) == (new_name is None):
        raise HTTPException(status_code=422, detail="Choose an existing demand type or name a new one for this demand manager.")
    if new_name is not None:
        if _name_taken(db, new_name):
            raise HTTPException(status_code=409, detail="That demand type already exists.")
        demand = Demand(name=new_name, active=True)
        db.add(demand)
        db.flush()
    else:
        demand = db.get(Demand, demand_id)
        if demand is None or not demand.active:
            raise HTTPException(status_code=422, detail="Choose an active demand type.")
    staff.demand_id = demand.id
    return demand


def _last_manager_of_type(db: Session, staff: Staff) -> Demand | None:
    """The demand type `staff` handles if nobody else active handles it too (so it would be left without one)."""
    demand = owned_demand(db, staff.id)
    if demand is None or not staff.active:
        return None
    others = db.scalar(select(func.count()).select_from(Staff).where(
        Staff.role == DEMAND_MANAGER, Staff.active.is_(True), Staff.demand_id == demand.id, Staff.id != staff.id))
    return None if others else demand


# ---------- users ----------

@router.get("/users", response_model=list[UserAdminOut])
def list_users(db: Session = Depends(get_db), user: User = Depends(require_capability("manage_users"))):
    accounts = db.scalars(select(Account)).all()
    if user.role == DEMAND_MANAGER:  # their own team: everyone on their demand type (and themselves)
        mine = set(team_ids(db, user))
        accounts = [a for a in accounts if (st := _staff_of(db, a)) is not None and st.id in mine]
    rows = [_admin_out(db, a) for a in accounts]
    return sorted(rows, key=lambda u: (_RANK[u.role], u.name.lower()))


@router.post("/users", response_model=UserCreatedOut, status_code=201)
def create_user(body: UserCreateIn, db: Session = Depends(get_db),
                user: User = Depends(require_capability("manage_users"))):
    _not_in_keycloak_mode("Creating accounts")
    own_type: Demand | None = None
    if user.role == DEMAND_MANAGER:
        if body.role not in (REQUESTER, SPOC):
            raise HTTPException(status_code=403, detail="Only a manager can create demand manager and manager accounts.")
        if body.demand_id is not None or body.new_demand_name is not None:
            raise HTTPException(status_code=403, detail="Only a manager can set a demand type.")
        if body.role == SPOC:  # a SPOC they create joins their own demand type
            own_type = owned_demand(db, user.staff_id)
            if own_type is None:
                raise HTTPException(status_code=422, detail="You are not set to a demand type yet, so a new SPOC has nowhere to go. Ask the manager.")
    elif body.role == SPOC:
        if body.demand_id is None or body.new_demand_name is not None:
            raise HTTPException(status_code=422, detail="Choose the demand type this SPOC works for.")
    elif body.role == DEMAND_MANAGER and (body.demand_id is None) == (body.new_demand_name is None):
        raise HTTPException(status_code=422, detail="Choose an existing demand type or name a new one for this demand manager.")

    password = security.temporary_password()
    try:
        account = auth.create_account(db, username=body.username, name=body.name, email=body.email,
                                      phone=body.phone, role=body.role, password=password, must_change=True)
        db.flush()
        staff = _staff_of(db, account)
        if body.role == SPOC and staff is not None:
            if own_type is not None:
                staff.demand_id = own_type.id
            else:
                _set_demand_type(db, staff, body.demand_id, None)
        if body.role == DEMAND_MANAGER and staff is not None:
            _set_demand_type(db, staff, body.demand_id, body.new_demand_name)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(e))
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="That username is already taken.")
    return UserCreatedOut(user=_admin_out(db, account), temporary_password=password)


@router.patch("/users/{account_id}", response_model=UserAdminOut)
def update_user(account_id: int, body: UserPatchIn, db: Session = Depends(get_db),
                user: User = Depends(require_capability("manage_users"))):
    account = _get_account(db, account_id)
    current_role, current_staff_id = _role_for(db, account)
    changes = body.model_dump(exclude_unset=True)
    managed = set(changes) - {"demand_id"}
    if managed == {"active"} and changes["active"] is False:
        # Keycloak does not tell us when it deletes someone, so the manager must be able to take them off the team
        # here. Safe: it keeps their history, and the next valid Keycloak sign-in re-activates them (keycloak._sync).
        managed = set()
    if managed:
        _not_in_keycloak_mode("Name, email, phone, role and active status")
    new_role = changes.get("role", current_role)
    _check_can_manage(db, user, account, current_role, new_role)

    deactivating = changes.get("active") is False and account.active
    demoting = new_role != current_role
    if account.user_id == user.id and (deactivating or demoting):
        raise HTTPException(status_code=409, detail="You can't change your own role or deactivate yourself.")
    if current_role == MANAGER and account.active and (deactivating or demoting) and not db.scalar(
            select(func.count()).select_from(Staff).where(Staff.role == MANAGER, Staff.active.is_(True),
                                                          Staff.user_id != account.user_id)):
        raise HTTPException(status_code=409, detail="There must be at least one active manager.")
    # A demand manager can't leave (or be deactivated) while they are the last one of their demand type.
    if current_role == DEMAND_MANAGER and (deactivating or demoting) and current_staff_id is not None:
        last_of = _last_manager_of_type(db, db.get(Staff, current_staff_id))
        if last_of is not None:
            raise HTTPException(status_code=409, detail=f"They are the only demand manager of {last_of.name}. "
                                                        "Set another demand manager to that type first.")

    for field in ("name", "email", "phone"):
        if changes.get(field) is not None:
            setattr(account, field, changes[field])
    if changes.get("active") is not None:
        account.active = changes["active"]
    auth.sync_staff(db, account, new_role)
    db.flush()
    staff = _staff_of(db, account)

    # Team = demand type. Only the manager changes someone's demand type, at any time (a SPOC with open projects
    # keeps them; the type's demand managers keep seeing them). Only demand managers and SPOCs have a type: it is
    # kept when a demand manager becomes a SPOC and cleared when someone becomes anything else.
    has_type = new_role in (SPOC, DEMAND_MANAGER)
    if staff is not None and not has_type:
        staff.demand_id = None
    if "demand_id" in changes:
        if user.role != MANAGER:
            raise HTTPException(status_code=403, detail="Only the manager can change someone's demand type.")
        if not has_type or staff is None:
            raise HTTPException(status_code=422, detail="Only demand managers and SPOCs have a demand type.")
        if changes["demand_id"] is None:
            staff.demand_id = None  # an explicit null takes them off their type
        elif changes["demand_id"] != staff.demand_id:
            _set_demand_type(db, staff, changes["demand_id"], None)
    elif new_role == SPOC and staff is not None and staff.demand_id is None and user.role == DEMAND_MANAGER:
        mine = owned_demand(db, user.staff_id)  # a demand manager promoting someone puts them on their own type
        if mine is not None:
            staff.demand_id = mine.id
    db.commit()
    if deactivating:
        auth.revoke_user_sessions(db, account.user_id)
    return _admin_out(db, account)


@router.post("/users/{account_id}/reset-password", response_model=PasswordResetOut)
def reset_password(account_id: int, db: Session = Depends(get_db),
                   user: User = Depends(require_capability("manage_users"))):
    _not_in_keycloak_mode("Passwords")
    account = _get_account(db, account_id)
    role, _ = _role_for(db, account)
    _check_can_manage(db, user, account, role)
    password = security.temporary_password()
    account.password_hash = security.hash_password(password)
    account.must_change_password = True
    db.commit()
    auth.revoke_user_sessions(db, account.user_id)
    return PasswordResetOut(temporary_password=password)


# ---------- teams ----------

def _member(db: Session, staff: Staff) -> TeamMember:
    account = db.scalar(select(Account).where(Account.user_id == staff.user_id))
    return TeamMember(staff_id=staff.id, account_id=account.id if account else None, name=staff.name,
                      email=staff.email, role=staff.role, active=staff.active, open_count=_open_count(db, staff.id))


@router.get("/teams", response_model=TeamsOut)
def teams(db: Session = Depends(get_db), user: User = Depends(require_capability("manage_users"))):
    """One team per demand type: its demand managers and its SPOCs. The manager sees every type and the demand
    managers and SPOCs with no type yet; a demand manager sees only their own type."""
    stmt = select(Demand).order_by(Demand.name)
    if user.role != MANAGER:
        mine = owned_demand(db, user.staff_id)
        stmt = stmt.where(Demand.id == (mine.id if mine else -1))
    out = []
    for d in db.scalars(stmt).all():
        people = db.scalars(select(Staff).where(Staff.demand_id == d.id, Staff.role.in_((DEMAND_MANAGER, SPOC)))
                            .order_by(Staff.name)).all()
        count = db.scalar(select(func.count()).select_from(ServiceRequest).where(ServiceRequest.demand_id == d.id)) or 0
        out.append(TeamOut(demand=DemandBrief(id=d.id, name=d.name), active=d.active, project_count=count,
                           managers=[_member(db, s) for s in people if s.role == DEMAND_MANAGER],
                           members=[_member(db, s) for s in people if s.role == SPOC]))
    loose = []
    if user.role == MANAGER:
        loose = [_member(db, s) for s in db.scalars(select(Staff).where(
            Staff.role.in_((DEMAND_MANAGER, SPOC)), Staff.demand_id.is_(None)).order_by(Staff.name)).all()]
    return TeamsOut(teams=out, unassigned=loose)


# ---------- demands ----------

def _demand_out(db: Session, d: Demand) -> DemandOut:
    count = db.scalar(select(func.count()).select_from(ServiceRequest).where(ServiceRequest.demand_id == d.id)) or 0
    leads = db.scalars(select(Staff).where(Staff.role == DEMAND_MANAGER, Staff.active.is_(True),
                                           Staff.demand_id == d.id).order_by(Staff.name)).all()
    return DemandOut(id=d.id, name=d.name, active=d.active, project_count=count,
                     managers=[DemandManagerBrief(staff_id=s.id, name=s.name) for s in leads])


def _name_taken(db: Session, name: str, exclude_id: int | None = None) -> bool:
    q = select(Demand.id).where(func.lower(Demand.name) == name.lower())
    if exclude_id is not None:
        q = q.where(Demand.id != exclude_id)
    return db.scalar(q) is not None


@router.get("/demands", response_model=list[DemandOut])
def list_demands(db: Session = Depends(get_db), user: User = Depends(require_reader)):
    stmt = select(Demand).order_by(Demand.name)
    if user.role not in (MANAGER, AUDITOR):  # a demand manager sees only their own type (an auditor sees all)
        mine = owned_demand(db, user.staff_id)
        stmt = stmt.where(Demand.id == (mine.id if mine else -1))
    return [_demand_out(db, d) for d in db.scalars(stmt).all()]


@router.post("/demands", response_model=DemandOut, status_code=201)
def add_demand(body: DemandIn, db: Session = Depends(get_db),
               user: User = Depends(require_capability("manage_all_roles"))):
    if _name_taken(db, body.name):
        raise HTTPException(status_code=409, detail="That demand type already exists.")
    d = Demand(name=body.name, active=True)
    db.add(d)
    db.commit()
    return _demand_out(db, d)


@router.patch("/demands/{demand_id}", response_model=DemandOut)
def update_demand(demand_id: int, body: DemandPatch, db: Session = Depends(get_db),
                  user: User = Depends(require_capability("manage_all_roles"))):
    d = db.get(Demand, demand_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Demand not found")
    changes = body.model_dump(exclude_unset=True)
    if changes.get("name") is not None:
        if _name_taken(db, changes["name"], exclude_id=d.id):
            raise HTTPException(status_code=409, detail="That demand type already exists.")
        d.name = changes["name"]
    if changes.get("active") is not None:
        d.active = changes["active"]
    db.commit()
    return _demand_out(db, d)
