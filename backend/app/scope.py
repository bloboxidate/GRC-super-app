"""Who may see and work which requests: the team boundaries.

A demand type (ETISALAT, superpay) is the team: its demand managers (any number) plus its SPOCs, all pointing at it
with `Staff.demand_id`.

- Manager and auditor: everything (the auditor read-only; nothing else here lets them change anything).
- Demand manager: the shared queue (requests with no demand type yet), projects of their demand type, and anything
  assigned to someone on that type's team. Every demand manager of a type sees every project of it and may assign
  any SPOC of it.
- SPOC: only what is assigned to them (handled by the callers).
- Requester: only what they submitted (handled by the callers).
"""
from sqlalchemy import false, or_, select, true
from sqlalchemy.orm import Session

from .auth import AUDITOR, DEMAND_MANAGER, MANAGER, SPOC, User
from .models import Demand, ServiceRequest, Staff


def owned_demand(db: Session, staff_id: int | None) -> Demand | None:
    """The demand type a demand manager handles (many demand managers can share a type)."""
    if staff_id is None:
        return None
    staff = db.get(Staff, staff_id)
    if staff is None or staff.role != DEMAND_MANAGER or staff.demand_id is None:
        return None
    return db.get(Demand, staff.demand_id)


def team_ids(db: Session, user: User) -> list[int]:
    """Staff ids on a demand manager's team: everyone (demand managers and SPOCs) on their demand type, themselves
    included. A demand manager with no type is a team of one."""
    if user.staff_id is None:
        return []
    mine = owned_demand(db, user.staff_id)
    if mine is None:
        return [user.staff_id]
    ids = set(db.scalars(select(Staff.id).where(
        Staff.demand_id == mine.id, Staff.role.in_((DEMAND_MANAGER, SPOC)))).all())
    ids.add(user.staff_id)
    return sorted(ids)


def demand_manager_ids(db: Session, demand_id: int) -> list[int]:
    """The active demand managers set to a demand type."""
    return list(db.scalars(select(Staff.id).where(
        Staff.role == DEMAND_MANAGER, Staff.active.is_(True), Staff.demand_id == demand_id)).all())


def eligible_staff_ids(db: Session, demand: Demand) -> set[int]:
    """Who may be assigned a project of `demand`: the people on its team (demand managers and SPOCs) and the manager(s)."""
    ids: set[int] = set(db.scalars(select(Staff.id).where(Staff.role == MANAGER, Staff.active.is_(True))).all())
    ids.update(db.scalars(select(Staff.id).where(
        Staff.demand_id == demand.id, Staff.active.is_(True), Staff.role.in_((DEMAND_MANAGER, SPOC)))).all())
    return ids


def scope_clause(db: Session, user: User):
    """SQL condition limiting `ServiceRequest` rows to what `user` (an assigner or auditor) may see."""
    if user.role in (MANAGER, AUDITOR):
        return true()
    if user.role != DEMAND_MANAGER:
        return false()
    team = team_ids(db, user)
    mine = owned_demand(db, user.staff_id)
    conditions = [
        ServiceRequest.demand_id.is_(None),  # the shared queue
        ServiceRequest.assigned_spoc_id.in_(team),
        ServiceRequest.previous_spoc_id.in_(team),
    ]
    if mine is not None:
        conditions.append(ServiceRequest.demand_id == mine.id)
    return or_(*conditions)


def stats_clause(db: Session, user: User):
    """SQL condition limiting which projects count in `user`'s KPI figures: manager and auditor everything; a demand
    manager the projects of their demand type (including held ones, which have no SPOC); a SPOC the projects assigned
    to them now. Anyone else, and a demand manager with no type yet, counts nothing."""
    if user.role in (MANAGER, AUDITOR):
        return true()
    if user.role == DEMAND_MANAGER:
        mine = owned_demand(db, user.staff_id)
        return ServiceRequest.demand_id == mine.id if mine is not None else false()
    if user.role == SPOC and user.staff_id is not None:
        return ServiceRequest.assigned_spoc_id == user.staff_id
    return false()


def in_scope(db: Session, req: ServiceRequest, user: User) -> bool:
    """Python twin of `scope_clause` for a single request."""
    if user.role in (MANAGER, AUDITOR):
        return True
    if user.role != DEMAND_MANAGER:
        return False
    team = set(team_ids(db, user))
    mine = owned_demand(db, user.staff_id)
    return (
        req.demand_id is None
        or req.assigned_spoc_id in team
        or req.previous_spoc_id in team
        or (mine is not None and req.demand_id == mine.id)
    )
