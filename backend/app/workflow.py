"""The request workflow: statuses, SLA clock, assignment, messages, labels and the
scheduled jobs (reminder after 1 silent week, auto-hold after 2, auto-close after 2 weeks on hold).

Pure business logic with an injectable `now`, so every rule is unit-testable
without waiting. Functions mutate the session but never commit; the caller
(a route or the scheduler) commits.
"""
import os
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import ASSIGNERS, DEMAND_MANAGER, MANAGER, REQUESTER, SYSTEM, SYSTEM_USER, WORKERS, User
from .chat import post_channel
from .models import Demand, Holiday, Label, RequestEvent, RequestMessage, ServiceRequest, Staff, as_utc, utcnow
from .notify import notify
from .scope import demand_manager_ids, eligible_staff_ids, in_scope, owned_demand, team_ids

INITIATION = "initiation"
EVALUATION = "evaluation"
PENDING_INPUT = "pending_input"
RE_EVALUATION = "re_evaluation"
ON_HOLD = "on_hold"
COMPLETED = "completed"
CLOSED = "closed"

# Board column order.
STATUSES = [INITIATION, EVALUATION, PENDING_INPUT, RE_EVALUATION, ON_HOLD, COMPLETED, CLOSED]
LABELS = {
    INITIATION: "Initiation",
    EVALUATION: "Evaluation",
    PENDING_INPUT: "Pending input",
    RE_EVALUATION: "Re-evaluation",
    ON_HOLD: "On hold",
    COMPLETED: "Completed",
    CLOSED: "Closed",
}
FINAL = {COMPLETED, CLOSED}

SLA_WORKING_DAYS = 3
REMINDER_AFTER = timedelta(days=7)
HOLD_AFTER = timedelta(days=14)
CLOSE_AFTER_HOLD = timedelta(days=14)  # a request that stays On hold this long is closed automatically
AT_RISK_AT = 0.75  # the "at risk" warning goes out once this share of the SLA window has passed
WEEKEND = {4, 5}  # Python weekday(): Friday=4, Saturday=5 (working week is Sunday to Thursday)
MAX_MESSAGE = 4000


class WorkflowError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# ---------- working days / SLA ----------

def work_tz() -> ZoneInfo:
    return ZoneInfo(os.getenv("WORK_TZ", "Africa/Cairo"))


def holidays(db: Session) -> set[date]:
    return set(db.scalars(select(Holiday.day)).all())


def add_working_days(start: datetime, days: int, skip: set[date] | frozenset = frozenset()) -> datetime:
    """`start` plus `days` working days (Sunday-Thursday, minus holidays), same local time of day, in UTC."""
    tz = work_tz()
    local = as_utc(start).astimezone(tz)
    d = local.date()
    added = 0
    while added < days:
        d += timedelta(days=1)
        if d.weekday() not in WEEKEND and d not in skip:
            added += 1
    due = datetime.combine(d, local.timetz().replace(tzinfo=None), tzinfo=tz)
    return due.astimezone(timezone.utc)


def week_bounds(day: date) -> tuple[date, date, datetime, datetime]:
    """The Sunday-to-Saturday week containing `day`, in the working time zone.

    Returns (sunday, saturday, start, end) where start/end are UTC datetimes and end is exclusive
    (the following Sunday 00:00 local). Friday and Saturday belong to the week that started on Sunday."""
    tz = work_tz()
    sunday = day - timedelta(days=(day.weekday() + 1) % 7)  # Python: Monday=0 ... Sunday=6
    start = datetime.combine(sunday, time.min, tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(sunday + timedelta(days=7), time.min, tzinfo=tz).astimezone(timezone.utc)
    return sunday, sunday + timedelta(days=6), start, end


def sla_summary(req: ServiceRequest, now: datetime) -> dict:
    """state: not_started | running | paused | overdue | stopped. `at_risk` is true while running and past 75%."""
    if req.status in FINAL or req.status == ON_HOLD:
        return {"state": "stopped", "due_at": None, "seconds_left": None}
    if req.assigned_spoc_id is None or req.sla_due_at is None and req.status != PENDING_INPUT:
        return {"state": "not_started", "due_at": None, "seconds_left": None}
    if req.status == PENDING_INPUT:
        return {"state": "paused", "due_at": None, "seconds_left": None}
    due = as_utc(req.sla_due_at)
    left = int((due - now).total_seconds())
    return {"state": "overdue" if left < 0 else "running", "due_at": due, "seconds_left": left,
            "at_risk": sla_at_risk(req, now)}


def sla_at_risk(req: ServiceRequest, now: datetime) -> bool:
    """Running (not yet overdue) and at least 75% of the window from start to due date has passed."""
    if req.sla_started_at is None or req.sla_due_at is None:
        return False
    started, due = as_utc(req.sla_started_at), as_utc(req.sla_due_at)
    window = (due - started).total_seconds()
    return window > 0 and now <= due and (now - started).total_seconds() / window >= AT_RISK_AT


def _restart_sla(db: Session, req: ServiceRequest, now: datetime) -> None:
    req.sla_started_at = now
    req.sla_due_at = add_working_days(now, SLA_WORKING_DAYS, holidays(db))
    req.sla_breached_at = None
    req.sla_warned_at = None  # a fresh window gets its own warning


# ---------- helpers ----------

def _log(db: Session, req: ServiceRequest, kind: str, actor: User, now: datetime, *,
         note: str | None = None, from_status: str | None = None, to_status: str | None = None) -> None:
    db.add(RequestEvent(
        request_id=req.id, kind=kind, from_status=from_status, to_status=to_status,
        actor_id=actor.id, actor_name=actor.name, note=note, created_at=now,
    ))


def _is_assigned_worker(req: ServiceRequest, actor: User) -> bool:
    return actor.role in WORKERS and actor.staff_id is not None and req.assigned_spoc_id == actor.staff_id


def _set_assignee(req: ServiceRequest, spoc: Staff | None) -> None:
    # Set the relationship as well as the id so an already-loaded object isn't stale.
    req.assigned_spoc = spoc
    req.assigned_spoc_id = spoc.id if spoc else None


def can_work(db: Session, req: ServiceRequest, actor: User) -> bool:
    """The assigned person, the manager, or a demand manager for work inside their team's scope."""
    if actor.role == SYSTEM or actor.role == MANAGER:
        return True
    if actor.role == DEMAND_MANAGER and in_scope(db, req, actor):
        return True
    return _is_assigned_worker(req, actor)


def _managers(db: Session) -> list[Staff]:
    """Who gets told about requests that need a SPOC: demand managers and managers."""
    return list(db.scalars(select(Staff).where(Staff.role.in_(sorted(ASSIGNERS)), Staff.active.is_(True))))


def _tell_requester(db: Session, req: ServiceRequest, kind: str, title: str, body: str, now: datetime) -> None:
    notify(db, user_id=req.submitted_by_id, email=req.requester_email, request=req,
           kind=kind, title=title, body=body, now=now)


def _tell_staff(db: Session, req: ServiceRequest, staff: Staff | None, kind: str, title: str, body: str,
                now: datetime) -> None:
    if staff is not None:
        notify(db, user_id=staff.user_id, email=staff.email, request=req, kind=kind, title=title, body=body, now=now)


def tell_assigners(db: Session, req: ServiceRequest, kind: str, title: str, body: str, now: datetime) -> None:
    for m in _managers(db):
        _tell_staff(db, req, m, kind, title, body, now)
    post_channel(db, req, title, body, now)  # one post for the team channel, whoever the recipients are


def tell_owners(db: Session, req: ServiceRequest, kind: str, title: str, body: str, now: datetime) -> None:
    """Every demand manager of the request's demand type, plus the managers. With none, every assigner."""
    lead_ids = demand_manager_ids(db, req.demand_id) if req.demand_id is not None else []
    if not lead_ids:
        tell_assigners(db, req, kind, title, body, now)  # also posts to the channel
        return
    recipients = {m.id: m for m in _managers(db) if m.role == MANAGER}
    for lead in db.scalars(select(Staff).where(Staff.id.in_(lead_ids))).all():
        recipients[lead.id] = lead
    for staff in recipients.values():
        _tell_staff(db, req, staff, kind, title, body, now)
    post_channel(db, req, title, body, now)


tell_managers = _tell_managers = tell_assigners


def _add_message(db: Session, req: ServiceRequest, author: User, role: str, body: str, now: datetime,
                 internal: bool = False) -> RequestMessage:
    msg = RequestMessage(request_id=req.id, author_id=author.id, author_name=author.name,
                         author_role=role, body=body, internal=internal, created_at=now)
    db.add(msg)
    return msg


# ---------- status changes (drag and drop on the board) ----------

PROMPTS = {
    PENDING_INPUT: ("message", "Write a message to the requester explaining what you need."),
    COMPLETED: ("note", "Add a note describing what was implemented."),
    CLOSED: ("reason", "Give a reason for closing this request."),
}


def apply_status_change(db: Session, req: ServiceRequest, actor: User, to_status: str, *,
                        message: str | None = None, note: str | None = None, reason: str | None = None,
                        now: datetime | None = None) -> ServiceRequest:
    now = now or utcnow()
    if to_status not in STATUSES:
        raise WorkflowError(422, f"Unknown status '{to_status}'.")
    if not can_work(db, req, actor):
        raise WorkflowError(403, "Only the assigned SPOC or the responsible manager can change this request.")
    if to_status == ON_HOLD:
        raise WorkflowError(409, "On hold is set automatically after two weeks without a reply from the "
                                 "requester. It can't be set by hand.")
    if req.assigned_spoc_id is None:
        raise WorkflowError(409, "Assign a SPOC to this request first.")
    if to_status == req.status:
        return req
    if req.status == INITIATION and not (req.project_description or "").strip():
        raise WorkflowError(422, "Add a short description of this project before moving it out of Initiation.")

    text = None
    if to_status in PROMPTS:
        field, problem = PROMPTS[to_status]
        text = {"message": message, "note": note, "reason": reason}[field]
        text = (text or "").strip()
        if not text:
            raise WorkflowError(422, problem)
        if len(text) > MAX_MESSAGE:
            raise WorkflowError(422, f"Keep it under {MAX_MESSAGE} characters.")

    old = req.status
    if old == PENDING_INPUT:
        req.pending_since = None
        req.reminder_sent_at = None
    if old in FINAL:
        req.resolved_at = None
        req.resolution_note = None

    req.status = to_status
    if to_status == PENDING_INPUT:
        req.sla_due_at = None  # paused until the requester replies
        req.pending_since = now
        req.reminder_sent_at = None
    elif to_status in FINAL:
        req.sla_due_at = None
        req.resolved_at = now
        req.resolution_note = text
    elif old == PENDING_INPUT or old in FINAL:
        _restart_sla(db, req, now)  # back to active work: fresh 3 working days
    req.updated_at = now

    _log(db, req, "status_changed", actor, now, from_status=old, to_status=to_status, note=text)
    if text:
        _add_message(db, req, actor, actor.role, text, now)
        titles = {PENDING_INPUT: "We need more information from you",
                  COMPLETED: "Your request was completed", CLOSED: "Your request was closed"}
        _tell_requester(db, req, "status", titles[to_status], text, now)
    return req


# ---------- messages ----------

def post_message(db: Session, req: ServiceRequest, author: User, body: str,
                 now: datetime | None = None, internal: bool = False) -> RequestMessage:
    """A message to the other side of the conversation, or (`internal`) a note for the team only.

    An internal note is visible to workers and auditors, never to the requester; it tells nobody, doesn't
    touch the SLA and isn't logged as an event (events are shown to the requester)."""
    now = now or utcnow()
    body = (body or "").strip()
    if not body:
        raise WorkflowError(422, "Write a message first.")
    if len(body) > MAX_MESSAGE:
        raise WorkflowError(422, f"Keep messages under {MAX_MESSAGE} characters.")

    if internal:
        if author.id == req.submitted_by_id or not can_work(db, req, author):
            raise WorkflowError(403, "Only the assigned SPOC or the responsible manager can write internal notes.")
        msg = _add_message(db, req, author, author.role, body, now, internal=True)
        req.updated_at = now
        return msg

    if author.id == req.submitted_by_id:
        return _requester_message(db, req, author, body, now)

    if not can_work(db, req, author):
        raise WorkflowError(403, "Only the assigned SPOC or a manager can message the requester.")
    if req.assigned_spoc_id is None:
        raise WorkflowError(409, "Assign a SPOC to this request first.")
    msg = _add_message(db, req, author, author.role, body, now)
    req.updated_at = now
    _tell_requester(db, req, "message", "New message about your request", body, now)
    return msg


def _requester_message(db: Session, req: ServiceRequest, author: User, body: str, now: datetime) -> RequestMessage:
    old = req.status
    if old in FINAL:
        raise WorkflowError(409, f"This request is already {LABELS[old].lower()}. "
                                 "Submit a new request if you need more help.")
    msg = _add_message(db, req, author, REQUESTER, body, now)
    req.updated_at = now

    if old == ON_HOLD:
        # Needs a new SPOC: surface it in the managers' queue. No SLA until someone is assigned.
        if req.reopen_requested_at is None:
            req.reopen_requested_at = now
            _log(db, req, "reopen_requested", author, now, note="Requester replied on a request that was on hold")
            tell_owners(db, req, "reopen", "A held request needs a new SPOC",
                           f"{req.requester_name} replied on {req.request_ref}, which was on hold. "
                           "Assign a new SPOC to continue.", now)
        return msg

    if old == PENDING_INPUT:
        req.status = RE_EVALUATION
        req.pending_since = None
        req.reminder_sent_at = None
        _log(db, req, "status_changed", author, now, from_status=PENDING_INPUT, to_status=RE_EVALUATION,
             note="Requester replied")
    if req.assigned_spoc_id is not None:
        _restart_sla(db, req, now)
        _log(db, req, "sla_restarted", author, now,
             note=f"Requester replied, {SLA_WORKING_DAYS} working day SLA restarted")
        _tell_staff(db, req, req.assigned_spoc, "message", "The requester replied", body, now)
    return msg


# ---------- assignment (managers) ----------

def _active_demand(db: Session, demand_id: int) -> Demand:
    demand = db.get(Demand, demand_id)
    if demand is None or not demand.active:
        raise WorkflowError(422, "Choose an active Demand.")
    return demand


def assign(db: Session, req: ServiceRequest, actor: User, staff_id: int,
           demand_id: int | None = None, now: datetime | None = None) -> ServiceRequest:
    now = now or utcnow()
    if actor.role not in ASSIGNERS:
        raise WorkflowError(403, "Only demand managers and managers can assign a SPOC.")
    if not in_scope(db, req, actor):
        raise WorkflowError(403, "This request belongs to another demand manager's team.")
    spoc = db.get(Staff, staff_id)
    if spoc is None or not spoc.active or spoc.role not in WORKERS:
        raise WorkflowError(422, "Choose an active team member to assign.")
    if req.status in FINAL:
        raise WorkflowError(409, "Completed or closed requests can't be reassigned.")

    # Which demand type the project belongs to (the type decides which demand managers' teams may take it).
    if actor.role == DEMAND_MANAGER:
        mine = owned_demand(db, actor.staff_id)
        if mine is None:
            raise WorkflowError(409, "You are not set to a demand type yet. Ask the manager to set one for you.")
        if (demand_id is not None and demand_id != mine.id) or (req.demand_id is not None and req.demand_id != mine.id):
            raise WorkflowError(403, f"You can only assign work of your own demand type ({mine.name}).")
        demand = mine
        # A demand manager assigns the people of their own team: the SPOCs and demand managers of their demand type
        # (never someone from another type, and never the manager).
        if spoc.id not in team_ids(db, actor):
            raise WorkflowError(403, "You can only assign people on your own team (your demand type), or yourself.")
    else:
        chosen = demand_id if demand_id is not None else req.demand_id
        if chosen is None:
            raise WorkflowError(422, "Choose which demand type this project belongs to.")
        # A project that already has a Demand keeps it even if that Demand was deactivated later.
        demand = req.demand if (chosen == req.demand_id and req.demand is not None) else _active_demand(db, chosen)
    if not demand_manager_ids(db, demand.id):
        raise WorkflowError(422, f"{demand.name} has no demand manager yet. Set one on the Team page first.")
    if spoc.id not in eligible_staff_ids(db, demand):
        raise WorkflowError(422, f"{spoc.name} is not on a team that handles {demand.name}. "
                                 "Move them to one of its demand managers' teams or choose someone else.")

    was_hold = req.status == ON_HOLD
    old = req.assigned_spoc
    if req.assigned_spoc_id == spoc.id and not was_hold:
        if demand.id != req.demand_id:
            req.demand, req.demand_id = demand, demand.id
            _log(db, req, "project_updated", actor, now, note=f"Demand set to {demand.name}")
            _drop_foreign_labels(db, req, actor, now)
        return req

    req.demand, req.demand_id = demand, demand.id
    _drop_foreign_labels(db, req, actor, now)
    if req.project_no is None:  # first assignment: the request becomes project number N
        req.project_no = (db.scalar(select(func.max(ServiceRequest.project_no))) or 0) + 1
        req.first_assigned_at = now
    _set_assignee(req, spoc)
    req.assigned_at = now
    if was_hold:
        old_status = req.status
        req.status = RE_EVALUATION
        req.on_hold_at = None
        req.reopen_requested_at = None
        req.pending_since = None
        req.reminder_sent_at = None
        _log(db, req, "status_changed", actor, now, from_status=old_status, to_status=RE_EVALUATION,
             note="New SPOC assigned after the request was on hold")
        _restart_sla(db, req, now)
    elif old is None:
        _restart_sla(db, req, now)  # the SLA clock starts at the first assignment
    req.updated_at = now

    note = f"Assigned to {spoc.name}" + (f" (was {old.name})" if old else "")
    note += f", Demand {demand.name}"
    _log(db, req, "assigned", actor, now, note=note)
    _tell_staff(db, req, spoc, "assigned", "A request was assigned to you",
                f"{req.request_ref} from {req.requester_name} ({req.requester_email}).", now)
    if old is not None:
        _tell_staff(db, req, old, "reassigned", "A request was reassigned",
                    f"{req.request_ref} is now handled by {spoc.name}.", now)
    _tell_requester(db, req, "assigned", "A SPOC was assigned to your request",
                    f"{spoc.name} ({spoc.email}) is your single point of contact for {req.request_ref}.", now)
    return req


def set_project_details(db: Session, req: ServiceRequest, actor: User, *, description: str | None = None,
                        demand_id: int | None = None, now: datetime | None = None) -> ServiceRequest:
    """The small description (the assigned worker or an assigner) and the Demand (assigners only)."""
    now = now or utcnow()
    if req.project_no is None:
        raise WorkflowError(409, "Assign a SPOC first. A request becomes a project when it is assigned.")
    if description is not None:
        if not can_work(db, req, actor):
            raise WorkflowError(403, "Only the assigned SPOC or the responsible manager can write the description.")
        text = description.strip()
        if not text:
            raise WorkflowError(422, "Write a short description of the project.")
        if len(text) > 500:
            raise WorkflowError(422, "Keep the description under 500 characters.")
        if text != (req.project_description or ""):
            req.project_description = text
            _log(db, req, "project_updated", actor, now, note="Description updated")
    if demand_id is not None:
        if actor.role not in ASSIGNERS:
            raise WorkflowError(403, "Only demand managers and managers can set the Demand.")
        demand = _active_demand(db, demand_id)
        if actor.role == DEMAND_MANAGER:
            mine = owned_demand(db, actor.staff_id)
            if mine is None or demand.id != mine.id:
                raise WorkflowError(403, "You can only use your own demand type.")
        if not demand_manager_ids(db, demand.id):
            raise WorkflowError(422, f"{demand.name} has no demand manager yet.")
        if req.assigned_spoc_id is not None and req.assigned_spoc_id not in eligible_staff_ids(db, demand):
            raise WorkflowError(422, f"The assigned person is not on a team that handles {demand.name}. "
                                     "Reassign the project first.")
        if demand.id != req.demand_id:
            req.demand, req.demand_id = demand, demand.id
            _log(db, req, "project_updated", actor, now, note=f"Demand set to {demand.name}")
            _drop_foreign_labels(db, req, actor, now)
    req.updated_at = now
    return req


# ---------- labels ----------

def _names(labels) -> str:
    return ", ".join(sorted((l.name for l in labels), key=str.lower))


def set_request_labels(db: Session, req: ServiceRequest, actor: User, label_ids: list[int],
                       now: datetime | None = None) -> ServiceRequest:
    """Replace the request's labels with exactly `label_ids` (any number of them).

    Who: the people who work the request (the assigned SPOC, the demand managers whose scope it is in, the manager),
    never the requester, and not someone looking at their own request (they are its requester there, as with internal
    notes). Which: labels of the request's demand type only (so the request needs a demand type, which it gets at its
    first assignment). Inactive labels can stay on a request but cannot be newly added."""
    now = now or utcnow()
    if actor.role not in WORKERS or actor.id == req.submitted_by_id or not can_work(db, req, actor):
        raise WorkflowError(403, "Only the SPOC or demand manager working this request can set its labels.")
    if req.demand_id is None:
        raise WorkflowError(409, "Assign the request to a demand type first. Labels belong to a demand type.")
    wanted = list(dict.fromkeys(label_ids))
    found = {l.id: l for l in db.scalars(select(Label).where(Label.id.in_(wanted))).all()} if wanted else {}
    current = {l.id for l in req.labels}
    for label_id in wanted:
        label = found.get(label_id)
        if label is None or label.demand_id != req.demand_id:
            raise WorkflowError(422, "Choose labels of this request's demand type.")
        if not label.active and label_id not in current:
            raise WorkflowError(422, f'The label "{label.name}" is no longer in use.')
    added = [found[i] for i in wanted if i not in current]
    removed = [l for l in req.labels if l.id not in found]
    if not added and not removed:
        return req
    req.labels = sorted((found[i] for i in wanted), key=lambda l: l.name_key)
    parts = ([f"Added: {_names(added)}."] if added else []) + ([f"Removed: {_names(removed)}."] if removed else [])
    _log(db, req, "labels_changed", actor, now, note=" ".join(parts))
    return req


def _drop_foreign_labels(db: Session, req: ServiceRequest, actor: User, now: datetime) -> None:
    """Labels belong to a demand type, so when the request moves to another type the old type's labels come off."""
    stale = [l for l in req.labels if l.demand_id != req.demand_id]
    if stale:
        req.labels = [l for l in req.labels if l.demand_id == req.demand_id]
        _log(db, req, "labels_changed", actor, now, note=f"Removed: {_names(stale)} (the demand type changed).")


# ---------- scheduled jobs ----------

def run_scheduled_jobs(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Reminder at 7 silent days, auto-hold at 14, auto-close after 14 more days on hold, at-risk and overdue
    flags. Idempotent."""
    now = now or utcnow()
    counts = {"reminders": 0, "holds": 0, "closed": 0, "overdue": 0, "at_risk": 0}
    db.flush()  # the queries below must see changes made earlier in this session

    pending = db.scalars(select(ServiceRequest).where(
        ServiceRequest.status == PENDING_INPUT,
        ServiceRequest.pending_since.is_not(None),
        ServiceRequest.assigned_spoc_id.is_not(None),
    )).all()
    for req in pending:
        since = as_utc(req.pending_since)
        if now >= since + HOLD_AFTER:
            spoc = req.assigned_spoc
            req.previous_spoc = spoc
            req.previous_spoc_id = spoc.id if spoc else None
            _set_assignee(req, None)
            req.status = ON_HOLD
            req.on_hold_at = now
            req.pending_since = None
            req.sla_due_at = None
            req.updated_at = now
            _log(db, req, "auto_hold", SYSTEM_USER, now, from_status=PENDING_INPUT, to_status=ON_HOLD,
                 note="No reply from the requester for two weeks. SPOC unassigned.")
            body = (f"{req.request_ref} has been placed on hold because there was no reply for two weeks. "
                    "Reply on the request to ask for a new SPOC. Any further communication needs a new SPOC "
                    "to be assigned. If it stays on hold for two more weeks it will be closed automatically.")
            _tell_requester(db, req, "on_hold", "Your request was placed on hold", body, now)
            _tell_staff(db, req, spoc, "on_hold", "A request was placed on hold",
                        f"{req.request_ref} had no reply from the requester for two weeks. It was placed on hold "
                        "and removed from your assignments.", now)
            counts["holds"] += 1
        elif now >= since + REMINDER_AFTER and req.reminder_sent_at is None:
            req.reminder_sent_at = now
            _log(db, req, "reminder_sent", SYSTEM_USER, now, note="One week without a reply from the requester")
            body = (f"There has been no reply on {req.request_ref} for a week. If another week passes without "
                    "a reply the request will be placed on hold, and any further communication will need a "
                    "new SPOC to be assigned.")
            _tell_requester(db, req, "reminder", "Reminder: your request is waiting for your reply", body, now)
            _tell_staff(db, req, req.assigned_spoc, "reminder", "Reminder: waiting on the requester", body, now)
            counts["reminders"] += 1

    db.flush()  # holds above change status and assignment; the queries below must see that

    # A request that stays On hold for two weeks is closed. One whose requester has already replied asking for a
    # new SPOC (`reopen_requested_at`) is waiting for the team, not for the requester, so it is never closed here.
    stale = db.scalars(select(ServiceRequest).where(
        ServiceRequest.status == ON_HOLD,
        ServiceRequest.on_hold_at.is_not(None),
        ServiceRequest.reopen_requested_at.is_(None),
    )).all()
    for req in stale:
        if now >= as_utc(req.on_hold_at) + CLOSE_AFTER_HOLD:
            req.status = CLOSED
            req.resolved_at = now
            req.resolution_note = "Closed automatically: the request stayed on hold for two weeks."
            req.updated_at = now
            _log(db, req, "auto_close", SYSTEM_USER, now, from_status=ON_HOLD, to_status=CLOSED,
                 note="On hold for two weeks. Closed automatically.")
            _tell_requester(db, req, "closed", "Your request was closed",
                            f"{req.request_ref} stayed on hold for two weeks without a new SPOC being requested, "
                            "so it was closed. If you still need this access, submit a new request "
                            "(\"Request again\" copies your answers).", now)
            _tell_staff(db, req, req.previous_spoc, "closed", "A request you held was closed",
                        f"{req.request_ref} stayed on hold for two weeks and was closed automatically.", now)
            tell_owners(db, req, "closed", "A request was closed automatically",
                        f"{req.request_ref} stayed on hold for two weeks and was closed automatically.", now)
            counts["closed"] += 1

    db.flush()
    risky = db.scalars(select(ServiceRequest).where(
        ServiceRequest.status.in_([INITIATION, EVALUATION, RE_EVALUATION]),
        ServiceRequest.assigned_spoc_id.is_not(None),
        ServiceRequest.sla_due_at.is_not(None),
        ServiceRequest.sla_breached_at.is_(None),
        ServiceRequest.sla_warned_at.is_(None),
    )).all()
    for req in risky:
        if sla_at_risk(req, now):
            req.sla_warned_at = now  # once per SLA window
            _log(db, req, "sla_at_risk", SYSTEM_USER, now, note="Most of the SLA window has passed")
            due = as_utc(req.sla_due_at).astimezone(work_tz()).strftime("%a %d %b %H:%M")
            body = f"{req.request_ref} is at risk of missing its {SLA_WORKING_DAYS} working day SLA (due {due})."
            _tell_staff(db, req, req.assigned_spoc, "at_risk", "A request is at risk of going overdue", body, now)
            tell_owners(db, req, "at_risk", "A request is at risk of going overdue", body, now)
            counts["at_risk"] += 1

    late = db.scalars(select(ServiceRequest).where(
        ServiceRequest.status.in_([INITIATION, EVALUATION, RE_EVALUATION]),
        ServiceRequest.assigned_spoc_id.is_not(None),
        ServiceRequest.sla_due_at.is_not(None),
        ServiceRequest.sla_breached_at.is_(None),
    )).all()
    for req in late:
        if now > as_utc(req.sla_due_at):
            req.sla_breached_at = now
            _log(db, req, "sla_overdue", SYSTEM_USER, now, note=f"{SLA_WORKING_DAYS} working day SLA passed")
            body = f"{req.request_ref} is past its {SLA_WORKING_DAYS} working day SLA."
            _tell_staff(db, req, req.assigned_spoc, "overdue", "A request is overdue", body, now)
            tell_owners(db, req, "overdue", "A request is overdue", body, now)
            counts["overdue"] += 1

    db.flush()
    return counts
