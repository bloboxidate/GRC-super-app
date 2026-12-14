"""Turns ORM rows into the API shapes, adding the workflow extras (SLA state,
labels, first rule, who is waiting on whom)."""
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import false, or_, select, true
from sqlalchemy.orm import Session, joinedload, selectinload

from . import scope, workflow as wf
from .auth import ASSIGNERS, AUDITOR, SPOC, WORKERS, User
from .models import RequestMessage, ServiceRequest, as_utc
from .schemas import LabelBrief, RuleBrief, ServiceRequestOut, ServiceRequestSummary, SlaOut


def load_options():
    """Eager-load what cards need so lists don't query per row."""
    return (
        selectinload(ServiceRequest.firewall_rules),
        selectinload(ServiceRequest.messages),
        selectinload(ServiceRequest.labels),
        joinedload(ServiceRequest.assigned_spoc),
        joinedload(ServiceRequest.previous_spoc),
        joinedload(ServiceRequest.demand),
    )


def can_view(db: Session, req: ServiceRequest, user: User) -> bool:
    """Owner; the manager; a demand manager inside their team's scope (the shared queue, their Demand,
    their team's assignments); or the worker it is, or was, assigned to (read-only once taken away)."""
    if req.submitted_by_id == user.id:
        return True
    if user.role == AUDITOR:  # read-only, company-wide
        return True
    if user.role in ASSIGNERS and scope.in_scope(db, req, user):
        return True
    if user.role in WORKERS and user.staff_id is not None:
        return user.staff_id in (req.assigned_spoc_id, req.previous_spoc_id)
    return False


def visible_clause(db: Session, user: User):
    """SQL twin of `can_view`: the condition that limits `ServiceRequest` rows to what `user` may open.
    Anything that lists or searches requests must use this (or `scope_clause`), never its own rule."""
    if user.role == AUDITOR:
        return true()
    conditions = [ServiceRequest.submitted_by_id == user.id]
    if user.role in ASSIGNERS:
        conditions.append(scope.scope_clause(db, user))
    elif user.role in WORKERS and user.staff_id is not None:
        conditions += [ServiceRequest.assigned_spoc_id == user.staff_id, ServiceRequest.previous_spoc_id == user.staff_id]
    return or_(*conditions) if conditions else false()


def sees_internal_notes(req: ServiceRequest, viewer: User | None) -> bool:
    """Internal notes are for the team and auditors. Someone looking at their OWN request is a requester there,
    whatever their role, so they never see them."""
    return bool(viewer and viewer.role in (WORKERS | {AUDITOR}) and viewer.id != req.submitted_by_id)


def visible_messages(req: ServiceRequest, viewer: User | None) -> list[RequestMessage]:
    if sees_internal_notes(req, viewer):
        return list(req.messages)
    return [m for m in req.messages if not m.internal]


def get_visible(db: Session, request_id: int, user: User) -> ServiceRequest:
    """The request if this user may see it, else 404 (not 403, so ids can't be probed)."""
    req = db.scalar(select(ServiceRequest).options(*load_options()).where(ServiceRequest.id == request_id))
    if req is None or not can_view(db, req, user):
        raise HTTPException(status_code=404, detail="Request not found")
    return req


def is_read_only(req: ServiceRequest, user: User) -> bool:
    """A SPOC looking at a request that is no longer assigned to them, or an auditor (who can only read)."""
    if user.role == AUDITOR:
        return req.submitted_by_id != user.id
    return user.role == SPOC and req.submitted_by_id != user.id and req.assigned_spoc_id != user.staff_id


def _extras(req: ServiceRequest, now: datetime, viewer: User | None, read_only: bool) -> dict:
    rules = req.firewall_rules
    conversation = [m for m in req.messages if not m.internal]  # internal notes are not part of the conversation
    last = conversation[-1] if conversation else None
    first = rules[0] if rules else None
    return {
        "status_label": wf.LABELS.get(req.status, req.status),
        "has_description": bool((req.project_description or "").strip()),
        "sla": SlaOut(**wf.sla_summary(req, now)),
        "rule_count": len(rules),
        "first_rule": RuleBrief(
            source_ip=first.source_ip, destination_ip=first.destination_ip,
            protocol=first.protocol, port=first.port,
        ) if first else None,
        "pending_since": as_utc(req.pending_since),
        "reopen_requested": req.reopen_requested_at is not None and req.status == wf.ON_HOLD,
        "awaiting_my_reply": bool(viewer and viewer.id == req.submitted_by_id and req.status == wf.PENDING_INPUT),
        "viewer_is_owner": bool(viewer and viewer.id == req.submitted_by_id),
        "message_count": len(conversation),
        "last_message_role": last.author_role if last else None,
        "read_only": read_only,
        "updated_at": as_utc(req.updated_at),
        # Labels are team-only, like internal notes. Always set here, so the row's own `labels` is never copied
        # through to a requester by `model_validate`.
        "labels": [LabelBrief.model_validate(l) for l in req.labels] if sees_internal_notes(req, viewer) else [],
    }


def card(req: ServiceRequest, now: datetime, viewer: User | None = None, read_only: bool = False) -> ServiceRequestSummary:
    return ServiceRequestSummary.model_validate(req).model_copy(update=_extras(req, now, viewer, read_only))


def detail(req: ServiceRequest, now: datetime, viewer: User | None = None, read_only: bool = False) -> ServiceRequestOut:
    return ServiceRequestOut.model_validate(req).model_copy(update=_extras(req, now, viewer, read_only))
