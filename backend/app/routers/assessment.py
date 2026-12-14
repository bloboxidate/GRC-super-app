"""The initial assessment of a request (a draft from the local model) for the team. Logic: `app/assessment.py`."""
import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import assessment as ai, serialize, workflow as wf
from ..auth import User, get_current_user
from ..db import get_db
from ..models import Assessment, utcnow
from ..schemas import UtcDatetime

router = APIRouter(prefix="/api")


class DocumentNote(BaseModel):
    name: str
    kind: str
    status: str  # read | truncated | not_read
    note: str = ""


class AssessmentOut(BaseModel):
    id: int
    status: str  # queued | running | done | failed
    trigger: str
    model: str | None
    attempts: int
    created_at: UtcDatetime
    run_after: UtcDatetime
    started_at: UtcDatetime | None
    finished_at: UtcDatetime | None
    error: str | None
    result: ai.AssessmentResult | None
    documents: list[DocumentNote]


class AssessmentStateOut(BaseModel):
    enabled: bool
    assessment: AssessmentOut | None  # the latest run, whatever state it is in
    previous: AssessmentOut | None  # the latest finished one, when `assessment` is a newer run still in progress
    can_run: bool


def _out(row: Assessment) -> AssessmentOut:
    return AssessmentOut(
        id=row.id, status=row.status, trigger=row.trigger, model=row.model, attempts=row.attempts,
        created_at=row.created_at, run_after=row.run_after, started_at=row.started_at, finished_at=row.finished_at,
        error=row.error, result=ai.AssessmentResult.model_validate_json(row.result) if row.result else None,
        documents=[DocumentNote(**d) for d in json.loads(row.documents or "[]")],
    )


def _team_only(req, user: User) -> None:
    """Like internal notes: the team and auditors, never the requester (even a SPOC looking at their own request)."""
    if not serialize.sees_internal_notes(req, user):
        raise HTTPException(status_code=403, detail="Only the team can see the initial assessment.")


@router.get("/requests/{request_id}/assessment", response_model=AssessmentStateOut)
def get_assessment(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    req = serialize.get_visible(db, request_id, user)
    _team_only(req, user)
    rows = db.scalars(select(Assessment).where(Assessment.request_id == req.id).order_by(Assessment.id.desc())).all()
    latest = rows[0] if rows else None
    done = next((r for r in rows if r.status == "done"), None)
    return AssessmentStateOut(
        enabled=ai.enabled(), assessment=_out(latest) if latest else None,
        previous=_out(done) if done is not None and done is not latest else None,
        can_run=ai.enabled() and wf.can_work(db, req, user),
    )


@router.post("/requests/{request_id}/assessment/run", response_model=AssessmentStateOut, status_code=202)
def run_assessment(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Ask for a fresh assessment now (for example after reading the files yourself). Only people who work the request."""
    req = serialize.get_visible(db, request_id, user)
    _team_only(req, user)
    if not wf.can_work(db, req, user):
        raise HTTPException(status_code=403, detail="Only the people working this request can ask for a new assessment.")
    if not ai.enabled():
        raise HTTPException(status_code=409, detail="The assessment is not set up on this server (no language model is configured).")
    if ai.runs_used(db, req.id) >= ai.MAX_RUNS_PER_REQUEST and not db.scalar(
            select(Assessment.id).where(Assessment.request_id == req.id, Assessment.status == "queued")):
        raise HTTPException(status_code=409, detail="This request has used all its assessment runs.")
    busy = db.scalar(select(Assessment.id).where(Assessment.request_id == req.id, Assessment.status.in_(("queued", "running"))))
    if busy is not None:
        raise HTTPException(status_code=409, detail="An assessment is already waiting or running.")
    ai.enqueue(db, req, utcnow(), "manual", force=True)
    db.commit()
    return get_assessment(request_id, db, user)
