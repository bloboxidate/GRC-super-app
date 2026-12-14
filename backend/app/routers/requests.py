from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import assessment as ai, serialize, workflow as wf
from ..auth import User, get_current_user, get_session_user
from .auth import user_out
from ..db import get_db
from ..models import FirewallRule, RequestEvent, ServiceRequest, utcnow
from ..request_types import REQUEST_TYPES
from ..schemas import (
    RequestCreate,
    RequestTypeOut,
    ServiceRequestOut,
    ServiceRequestSummary,
    UserOut,
)

router = APIRouter(prefix="/api")


def _next_ref(db: Session) -> str:
    year = datetime.now(timezone.utc).year
    prefix = f"SR-{year}-"
    count = db.scalar(
        select(func.count()).select_from(ServiceRequest).where(
            ServiceRequest.request_ref.like(f"{prefix}%")
        )
    )
    return f"{prefix}{count + 1:04d}"


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_session_user)):
    # Available while a temporary password is still pending, so the UI can show the change screen.
    return user_out(user)


@router.get("/request-types", response_model=list[RequestTypeOut])
def request_types():
    return REQUEST_TYPES


@router.post("/requests", response_model=ServiceRequestOut, status_code=201)
def create_request(
    body: RequestCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    now = utcnow()
    req = ServiceRequest(
        request_ref=_next_ref(db),
        request_type=body.request_type,
        request_name=body.request_name,
        status=wf.INITIATION,
        submitted_by_id=user.id,
        submitted_by_name=user.name,
        requester_name=body.requester_name,
        requester_email=body.requester_email,
        requester_phone=body.requester_phone,
        is_project_related=body.is_project_related,
        project_assessed_by_grc=body.project_assessed_by_grc,
        assessment_thread=body.assessment_thread,
        hardening_va_passed=body.hardening_va_passed,
        hardening_va_comment=body.hardening_va_comment,
        kaspersky_status=body.kaspersky_status.value,
        firewall_rules=[
            FirewallRule(**r.model_dump(mode="json")) for r in body.rules
        ],
    )
    db.add(req)
    db.flush()
    db.add(RequestEvent(
        request_id=req.id, kind="submitted", to_status=wf.INITIATION,
        actor_id=user.id, actor_name=user.name, note="Request submitted", created_at=now,
    ))
    # Assignment is manual, so tell the managers there is something to assign.
    wf.tell_assigners(db, req, "new_request", "A new request needs a SPOC",
                      f"{req.request_ref} ({req.request_name}) from {req.requester_name} is waiting to be assigned.", now)
    ai.enqueue(db, req, now, "submitted")  # a draft assessment for the team; waits a moment so the wizard's files join it
    db.commit()
    db.refresh(req)
    return serialize.detail(req, now, user)


@router.get("/requests", response_model=list[ServiceRequestSummary])
def list_requests(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Requests this account submitted (the requester's own list)."""
    stmt = (
        select(ServiceRequest)
        .options(*serialize.load_options())
        .where(ServiceRequest.submitted_by_id == user.id)
        .order_by(ServiceRequest.created_at.desc(), ServiceRequest.id.desc())
    )
    now = utcnow()
    return [serialize.card(r, now, user) for r in db.scalars(stmt).all()]


@router.get("/requests/{request_id}", response_model=ServiceRequestOut)
def get_request(
    request_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = serialize.get_visible(db, request_id, user)
    return serialize.detail(req, utcnow(), user, read_only=serialize.is_read_only(req, user))
