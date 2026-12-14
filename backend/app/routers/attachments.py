"""Upload, list, download and remove the files attached to a request. Rules and storage: `app/attachments.py`."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import assessment as ai, attachments as store, serialize, workflow as wf
from ..auth import User, get_current_user
from ..db import get_db
from ..models import Attachment, RequestEvent, ServiceRequest, utcnow
from ..schemas import AttachmentOut

router = APIRouter(prefix="/api")


def _can_add(db: Session, req: ServiceRequest, user: User) -> None:
    """The requester (until the request is finished) and the people who work it. Auditors only read."""
    if user.id == req.submitted_by_id:
        if req.status in wf.FINAL:
            raise HTTPException(status_code=409, detail="This request is already finished. Submit a new request to add files.")
        return
    if not wf.can_work(db, req, user):
        raise HTTPException(status_code=403, detail="Only the requester and the people working this request can add files.")


def _can_remove(db: Session, req: ServiceRequest, user: User, att: Attachment) -> bool:
    if att.uploaded_by_id == user.id:
        return user.id != req.submitted_by_id or req.status not in wf.FINAL
    return wf.can_work(db, req, user)


def _out(db: Session, req: ServiceRequest, user: User, att: Attachment) -> AttachmentOut:
    out = AttachmentOut.model_validate(att)
    out.can_delete = _can_remove(db, req, user, att)
    return out


def _event(db: Session, req: ServiceRequest, user: User, kind: str, note: str) -> None:
    db.add(RequestEvent(request_id=req.id, kind=kind, actor_id=user.id, actor_name=user.name, note=note,
                        created_at=utcnow()))


@router.get("/requests/{request_id}/attachments", response_model=list[AttachmentOut])
def list_attachments(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    req = serialize.get_visible(db, request_id, user)
    rows = db.scalars(select(Attachment).where(Attachment.request_id == req.id).order_by(Attachment.id)).all()
    return [_out(db, req, user, a) for a in rows]


@router.post("/requests/{request_id}/attachments", response_model=AttachmentOut, status_code=201)
def upload_attachment(
    request_id: int,
    request: Request,
    file: UploadFile = File(...),
    kind: str = Form("other"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = serialize.get_visible(db, request_id, user)  # 404 for requests this user can't see
    _can_add(db, req, user)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > store.MAX_BYTES + 64 * 1024:
        raise HTTPException(status_code=413, detail="The file is too large.")
    count = db.scalar(select(func.count()).select_from(Attachment).where(Attachment.request_id == req.id)) or 0
    if count >= store.MAX_FILES_PER_REQUEST:
        raise HTTPException(status_code=409, detail=f"A request can have at most {store.MAX_FILES_PER_REQUEST} files.")
    data = file.file.read(store.MAX_BYTES + 1)  # never read more than the limit plus one byte
    try:
        name, _ = store.validate_upload(file.filename, data, kind)
    except wf.WorkflowError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    stored, digest = store.save_bytes(req.id, data)
    att = Attachment(request_id=req.id, uploaded_by_id=user.id, uploaded_by_name=user.name, original_name=name,
                     stored_name=stored, size=len(data), sha256=digest, kind=kind)
    db.add(att)
    _event(db, req, user, "attachment_added", name)
    if user.id == req.submitted_by_id:  # the requester's documents go to the initial assessment
        db.flush()
        ai.enqueue(db, req, utcnow(), "files_changed")
    try:
        db.commit()
    except Exception:
        db.rollback()
        store.remove_file(req.id, stored)
        raise
    return _out(db, req, user, att)


def _get(db: Session, req: ServiceRequest, attachment_id: int) -> Attachment:
    att = db.get(Attachment, attachment_id)
    if att is None or att.request_id != req.id:
        raise HTTPException(status_code=404, detail="File not found")
    return att


@router.get("/requests/{request_id}/attachments/{attachment_id}")
def download_attachment(request_id: int, attachment_id: int, db: Session = Depends(get_db),
                        user: User = Depends(get_current_user)):
    req = serialize.get_visible(db, request_id, user)
    att = _get(db, req, attachment_id)
    path = store.file_path(req.id, att.stored_name)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="The file is no longer available.")
    return FileResponse(
        path, media_type="application/octet-stream", filename=att.original_name,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-store",
        },
    )


@router.delete("/requests/{request_id}/attachments/{attachment_id}", status_code=204)
def delete_attachment(request_id: int, attachment_id: int, db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    req = serialize.get_visible(db, request_id, user)
    att = _get(db, req, attachment_id)
    if not _can_remove(db, req, user, att):
        raise HTTPException(status_code=403, detail="You can't remove this file.")
    name, stored = att.original_name, att.stored_name
    db.delete(att)
    _event(db, req, user, "attachment_removed", name)
    if user.id == req.submitted_by_id:
        db.flush()
        ai.enqueue(db, req, utcnow(), "files_changed")
    db.commit()
    store.remove_file(req.id, stored)
