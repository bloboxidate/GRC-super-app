"""Labels: team-only tags on requests, one list per demand type.

A demand manager creates, renames and deactivates the labels of their own demand type, the manager those of any type.
SPOCs (and everyone else who works requests) only choose from the labels that exist. The requester never sees labels.
Labels are never deleted: an inactive one stays on the requests that have it and cannot be added to others.
"""
import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import serialize, workflow as wf
from ..auth import MANAGER, User, require_any_capability, require_capability
from ..db import get_db
from ..models import Demand, Label, Staff, request_labels, utcnow
from ..schemas import DemandBrief, LabelIn, LabelOut, LabelPatch, ServiceRequestOut, SetLabelsIn

router = APIRouter(prefix="/api")


def _clean(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip()


def _own_type_id(db: Session, user: User) -> int | None:
    """The demand type a demand manager or SPOC works for (the manager and auditor have none: they see all types)."""
    if user.staff_id is None:
        return None
    staff = db.get(Staff, user.staff_id)
    return staff.demand_id if staff is not None else None


def _out(db: Session, label: Label) -> LabelOut:
    count = db.scalar(select(func.count()).select_from(request_labels).where(request_labels.c.label_id == label.id))
    return LabelOut(id=label.id, name=label.name, active=label.active,
                    demand=DemandBrief(id=label.demand.id, name=label.demand.name), request_count=count or 0)


def _taken(db: Session, demand_id: int, name: str, exclude_id: int | None = None) -> bool:
    q = select(Label.id).where(Label.demand_id == demand_id, Label.name_key == name.lower())
    if exclude_id is not None:
        q = q.where(Label.id != exclude_id)
    return db.scalar(q) is not None


def _manageable(db: Session, label_id: int, user: User) -> Label:
    """A label this user may change: the manager any, a demand manager only their own type's (404 for others)."""
    label = db.get(Label, label_id)
    if label is None or (user.role != MANAGER and label.demand_id != _own_type_id(db, user)):
        raise HTTPException(status_code=404, detail="Label not found")
    return label


@router.get("/labels", response_model=list[LabelOut])
def list_labels(
    demand_id: int | None = None,
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(require_any_capability("work_projects", "audit_read")),
):
    """The labels to choose from. A SPOC or demand manager gets their own demand type's labels only; the manager and
    the auditor get every type's (narrow it with `demand_id`). Inactive labels only on request and only for people who
    manage labels (the management panel); the picker never offers them."""
    stmt = select(Label).join(Demand, Label.demand_id == Demand.id).order_by(Demand.name, Label.name_key)
    if user.role == MANAGER or user.can("audit_read"):
        if demand_id is not None:
            stmt = stmt.where(Label.demand_id == demand_id)
    else:
        mine = _own_type_id(db, user)
        stmt = stmt.where(Label.demand_id == (mine if mine is not None else -1))
        if demand_id is not None and demand_id != mine:
            return []
    if not (include_inactive and user.can("manage_labels")):
        stmt = stmt.where(Label.active.is_(True))
    return [_out(db, l) for l in db.scalars(stmt).all()]


@router.post("/labels", response_model=LabelOut, status_code=201)
def create_label(body: LabelIn, db: Session = Depends(get_db), user: User = Depends(require_capability("manage_labels"))):
    name = _clean(body.name)
    if user.role == MANAGER:
        if body.demand_id is None:
            raise HTTPException(status_code=422, detail="Choose which demand type the label belongs to.")
        demand = db.get(Demand, body.demand_id)
        if demand is None or not demand.active:
            raise HTTPException(status_code=422, detail="Choose an active demand type.")
    else:
        mine = _own_type_id(db, user)
        if mine is None:
            raise HTTPException(status_code=409, detail="You are not set to a demand type yet. Ask the manager to set one for you.")
        if body.demand_id is not None and body.demand_id != mine:
            raise HTTPException(status_code=403, detail="You can only create labels for your own demand type.")
        demand = db.get(Demand, mine)
    if _taken(db, demand.id, name):
        raise HTTPException(status_code=409, detail=f'There is already a label "{name}" for {demand.name}.')
    label = Label(demand_id=demand.id, name=name, name_key=name.lower(), active=True, created_by_name=user.name)
    db.add(label)
    db.commit()
    return _out(db, label)


@router.patch("/labels/{label_id}", response_model=LabelOut)
def update_label(label_id: int, body: LabelPatch, db: Session = Depends(get_db),
                 user: User = Depends(require_capability("manage_labels"))):
    label = _manageable(db, label_id, user)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("name") is not None:
        name = _clean(changes["name"])
        if _taken(db, label.demand_id, name, exclude_id=label.id):
            raise HTTPException(status_code=409, detail=f'There is already a label "{name}" for {label.demand.name}.')
        label.name, label.name_key = name, name.lower()
    if changes.get("active") is not None:
        label.active = changes["active"]
    db.commit()
    return _out(db, label)


@router.put("/requests/{request_id}/labels", response_model=ServiceRequestOut)
def set_labels(request_id: int, body: SetLabelsIn, db: Session = Depends(get_db),
               user: User = Depends(require_any_capability("work_projects"))):
    """Replace a request's labels. Not for the requester (403), nor for someone looking at their own request."""
    req = serialize.get_visible(db, request_id, user)
    now = utcnow()
    try:
        wf.set_request_labels(db, req, user, body.label_ids, now=now)
    except wf.WorkflowError as e:
        db.rollback()
        raise HTTPException(status_code=e.status_code, detail=e.message)
    db.commit()
    return serialize.detail(req, now, user, read_only=serialize.is_read_only(req, user))
