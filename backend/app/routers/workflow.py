from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import serialize, workflow as wf
from ..auth import ASSIGNERS, MANAGER, WORKERS, User, app_env, get_current_user, require_assigner, require_reader, require_worker
from ..db import get_db
from ..models import Holiday, Notification, ServiceRequest, Staff, utcnow
from ..notify import flush_outbox
from ..scope import scope_clause, team_ids
from ..schemas import (
    AssignIn,
    BoardOut,
    BulkAssignIn,
    BulkAssignItem,
    BulkAssignOut,
    EventOut,
    HolidayIn,
    HolidayOut,
    MessageIn,
    MessageOut,
    NotificationList,
    NotificationOut,
    ProjectDetailsIn,
    RunJobsIn,
    ServiceRequestOut,
    ServiceRequestSummary,
    StaffOut,
    StatusChangeIn,
    StatusOption,
)

router = APIRouter(prefix="/api")


def _http(err: wf.WorkflowError) -> HTTPException:
    return HTTPException(status_code=err.status_code, detail=err.message)


def _sort(cards: list[ServiceRequestSummary]) -> list[ServiceRequestSummary]:
    """Soonest SLA due date first, requests without a running clock after, then oldest first."""
    far = datetime.max.replace(tzinfo=timezone.utc)
    return sorted(cards, key=lambda c: (c.sla.due_at is None, c.sla.due_at or far, c.created_at))


def _filter(cards: list[ServiceRequestSummary], status: str | None, q: str | None,
            overdue: bool, label_id: int | None = None) -> list[ServiceRequestSummary]:
    if label_id is not None:  # cards carry labels only for the team, so a requester's filter matches nothing
        cards = [c for c in cards if any(l.id == label_id for l in c.labels)]
    if status:
        cards = [c for c in cards if c.status == status]
    if overdue:
        cards = [c for c in cards if c.sla.state == "overdue"]
    if q:
        needle = q.strip().lower()
        cards = [c for c in cards if needle in " ".join(
            [c.request_ref, c.request_name, c.requester_name, c.requester_email,
             c.first_rule.source_ip if c.first_rule else "", c.first_rule.destination_ip if c.first_rule else ""]
        ).lower()]
    return cards


def _my_cards(db: Session, user: User, now: datetime) -> list[ServiceRequestSummary]:
    """Requests assigned to me, plus the ones a hold took away from me (read-only)."""
    if user.staff_id is None:
        return []
    mine = db.scalars(select(ServiceRequest).options(*serialize.load_options())
                      .where(ServiceRequest.assigned_spoc_id == user.staff_id)).all()
    held = db.scalars(select(ServiceRequest).options(*serialize.load_options())
                      .where(ServiceRequest.previous_spoc_id == user.staff_id,
                             ServiceRequest.status == wf.ON_HOLD,
                             ServiceRequest.assigned_spoc_id.is_(None))).all()
    return [serialize.card(r, now, user) for r in mine] + [serialize.card(r, now, user, read_only=True) for r in held]


# ---------- SPOC board and list ----------

@router.get("/spoc/board", response_model=BoardOut)
def spoc_board(db: Session = Depends(get_db), user: User = Depends(require_worker)):
    cards = _my_cards(db, user, utcnow())
    return BoardOut(
        statuses=[StatusOption(key=s, label=wf.LABELS[s]) for s in wf.STATUSES],
        columns={s: _sort([c for c in cards if c.status == s]) for s in wf.STATUSES},
    )


@router.get("/spoc/requests", response_model=list[ServiceRequestSummary])
def spoc_requests(
    status: str | None = None,
    q: str | None = None,
    overdue: bool = False,
    label_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_worker),
):
    return _sort(_filter(_my_cards(db, user, utcnow()), status, q, overdue, label_id))


@router.patch("/requests/{request_id}/status", response_model=ServiceRequestSummary)
def change_status(
    request_id: int,
    body: StatusChangeIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = serialize.get_visible(db, request_id, user)
    now = utcnow()
    try:
        wf.apply_status_change(db, req, user, body.to_status, message=body.message,
                               note=body.note, reason=body.reason, now=now)
    except wf.WorkflowError as e:
        db.rollback()
        raise _http(e)
    db.commit()
    return serialize.card(req, now, user)


# ---------- conversation and history ----------

@router.get("/requests/{request_id}/messages", response_model=list[MessageOut])
def list_messages(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    req = serialize.get_visible(db, request_id, user)
    return serialize.visible_messages(req, user)  # internal notes only for the team and auditors


@router.post("/requests/{request_id}/messages", response_model=MessageOut, status_code=201)
def add_message(
    request_id: int,
    body: MessageIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = serialize.get_visible(db, request_id, user)
    try:
        msg = wf.post_message(db, req, user, body.body, internal=body.internal)
    except wf.WorkflowError as e:
        db.rollback()
        raise _http(e)
    db.commit()
    return msg


@router.get("/requests/{request_id}/events", response_model=list[EventOut])
def list_events(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    req = serialize.get_visible(db, request_id, user)
    if serialize.sees_internal_notes(req, user):
        return req.events
    # The requester isn't shown the SLA early-warning or label changes: they are for the team.
    return [e for e in req.events if e.kind not in ("sla_at_risk", "labels_changed")]


# ---------- managers ----------

@router.get("/manage/queue", response_model=list[ServiceRequestSummary])
def manager_queue(db: Session = Depends(get_db), user: User = Depends(require_assigner)):
    """Requests with no SPOC: new ones, and held ones where the requester replied."""
    rows = db.scalars(select(ServiceRequest).options(*serialize.load_options())
                      .where(ServiceRequest.assigned_spoc_id.is_(None),
                             ServiceRequest.status.in_([wf.INITIATION, wf.ON_HOLD]),
                             scope_clause(db, user))
                      .order_by(ServiceRequest.created_at)).all()
    now = utcnow()
    cards = [serialize.card(r, now, user) for r in rows]
    return sorted(cards, key=lambda c: (not c.reopen_requested, c.created_at))


@router.get("/manage/requests", response_model=list[ServiceRequestSummary])
def manager_requests(
    status: str | None = None,
    spoc_id: int | None = None,
    unassigned: bool = False,
    q: str | None = None,
    overdue: bool = False,
    label_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_reader),
):
    """Every request in the caller's scope (an auditor sees all of them, read-only)."""
    stmt = select(ServiceRequest).options(*serialize.load_options()).where(scope_clause(db, user))
    if spoc_id is not None:
        stmt = stmt.where(ServiceRequest.assigned_spoc_id == spoc_id)
    if unassigned:
        stmt = stmt.where(ServiceRequest.assigned_spoc_id.is_(None))
    now = utcnow()
    cards = [serialize.card(r, now, user) for r in db.scalars(stmt).all()]
    return _sort(_filter(cards, status, q, overdue, label_id))


@router.post("/requests/{request_id}/assign", response_model=ServiceRequestSummary)
def assign_spoc(
    request_id: int,
    body: AssignIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_assigner),
):
    req = serialize.get_visible(db, request_id, user)
    now = utcnow()
    try:
        wf.assign(db, req, user, body.spoc_id, demand_id=body.demand_id, now=now)
    except wf.WorkflowError as e:
        db.rollback()
        raise _http(e)
    db.commit()
    return serialize.card(req, now, user)


@router.post("/manage/assign-bulk", response_model=BulkAssignOut)
def assign_bulk(body: BulkAssignIn, db: Session = Depends(get_db), user: User = Depends(require_assigner)):
    """Assign several requests to one person. Each request goes through `workflow.assign` on its own, so the team
    and Demand rules apply to every one; what can't be assigned is reported per request and doesn't stop the rest."""
    now = utcnow()
    results: list[BulkAssignItem] = []
    for request_id in dict.fromkeys(body.request_ids):  # drop duplicates, keep the order
        try:
            req = serialize.get_visible(db, request_id, user)
        except HTTPException:
            results.append(BulkAssignItem(request_id=request_id, ok=False, error="Request not found."))
            continue
        try:
            wf.assign(db, req, user, body.spoc_id, demand_id=body.demand_id, now=now)
        except wf.WorkflowError as e:
            db.rollback()
            results.append(BulkAssignItem(request_id=request_id, request_ref=req.request_ref, ok=False, error=e.message))
            continue
        db.commit()  # one request at a time, so a later failure never undoes an earlier assignment
        results.append(BulkAssignItem(request_id=request_id, request_ref=req.request_ref, ok=True))
    done = sum(1 for r in results if r.ok)
    return BulkAssignOut(assigned=done, failed=len(results) - done, results=results)


@router.patch("/requests/{request_id}/project", response_model=ServiceRequestOut)
def update_project(
    request_id: int,
    body: ProjectDetailsIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The small description (assigned worker or assigner) and the Demand (assigners)."""
    req = serialize.get_visible(db, request_id, user)
    now = utcnow()
    try:
        wf.set_project_details(db, req, user, description=body.description, demand_id=body.demand_id, now=now)
    except wf.WorkflowError as e:
        db.rollback()
        raise _http(e)
    db.commit()
    return serialize.detail(req, now, user, read_only=serialize.is_read_only(req, user))


def _staff_out(db: Session, s: Staff) -> StaffOut:
    open_count = db.scalar(select(func.count()).select_from(ServiceRequest).where(
        ServiceRequest.assigned_spoc_id == s.id, ServiceRequest.status.notin_(list(wf.FINAL))))
    out = StaffOut.model_validate(s)
    out.open_count = open_count or 0
    return out


@router.get("/staff", response_model=list[StaffOut])
def list_staff(db: Session = Depends(get_db), user: User = Depends(require_assigner)):
    """Who can be assigned: everyone for the manager, a demand manager's own team (including themselves)."""
    stmt = select(Staff).where(Staff.role.in_(sorted(WORKERS))).order_by(Staff.role, Staff.name)
    if user.role != MANAGER:
        stmt = stmt.where(Staff.id.in_(team_ids(db, user)))
    return [_staff_out(db, s) for s in db.scalars(stmt).all()]


@router.get("/holidays", response_model=list[HolidayOut])
def list_holidays(db: Session = Depends(get_db), user: User = Depends(require_assigner)):
    return db.scalars(select(Holiday).order_by(Holiday.day)).all()


@router.post("/holidays", response_model=HolidayOut, status_code=201)
def add_holiday(body: HolidayIn, db: Session = Depends(get_db), user: User = Depends(require_assigner)):
    h = Holiday(day=body.day, name=body.name)
    db.add(h)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="That date is already a holiday.")
    return h


@router.delete("/holidays/{holiday_id}", status_code=204)
def delete_holiday(holiday_id: int, db: Session = Depends(get_db), user: User = Depends(require_assigner)):
    h = db.get(Holiday, holiday_id)
    if h is None:
        raise HTTPException(status_code=404, detail="Holiday not found")
    db.delete(h)
    db.commit()


# ---------- notifications ----------

@router.get("/notifications", response_model=NotificationList)
def list_notifications(limit: int = Query(30, ge=1, le=100), db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    items = db.scalars(select(Notification).where(Notification.user_id == user.id)
                       .order_by(Notification.id.desc()).limit(limit)).all()
    unread = db.scalar(select(func.count()).select_from(Notification).where(
        Notification.user_id == user.id, Notification.read_at.is_(None)))
    return NotificationList(items=[NotificationOut.model_validate(n) for n in items], unread_count=unread or 0)


@router.post("/notifications/read-all", status_code=204)
def read_all(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    now = utcnow()
    for n in db.scalars(select(Notification).where(Notification.user_id == user.id,
                                                   Notification.read_at.is_(None))).all():
        n.read_at = now
    db.commit()


@router.post("/notifications/{notification_id}/read", status_code=204)
def read_one(notification_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != user.id:
        raise HTTPException(status_code=404, detail="Notification not found")
    if n.read_at is None:
        n.read_at = utcnow()
        db.commit()


# ---------- dev tools (APP_ENV=dev only) ----------

def _dev_only() -> None:
    if app_env() != "dev":
        raise HTTPException(status_code=404, detail="Not found")


@router.post("/dev/run-jobs")
def dev_run_jobs(body: RunJobsIn, db: Session = Depends(get_db), user: User = Depends(require_assigner)):
    """Run the reminder / auto-hold / overdue jobs now, optionally pretending it is `now`."""
    _dev_only()
    when = body.now or utcnow()
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    counts = wf.run_scheduled_jobs(db, when)
    db.commit()
    counts["emails"] = flush_outbox(db, when)
    return counts
