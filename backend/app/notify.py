"""Notifications: in-app rows plus an email outbox.

`notify` only adds rows (the caller commits, so a failed request never sends
anything). `flush_outbox` delivers the queued emails over SMTP, or just logs them
when SMTP_HOST is not set, which keeps development and tests free of a mail server.
"""
import logging
import os
import smtplib
from datetime import datetime
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import EmailOutbox, Notification, ServiceRequest, utcnow

log = logging.getLogger("spoc.notify")
MAX_ATTEMPTS = 5


def request_link(request_id: int) -> str:
    base = os.getenv("APP_BASE_URL", "http://localhost:3000").rstrip("/")
    return f"{base}/requests/{request_id}"


def notify(
    db: Session,
    *,
    user_id: str | None,
    email: str | None,
    request: ServiceRequest,
    kind: str,
    title: str,
    body: str,
    now: datetime | None = None,
) -> None:
    now = now or utcnow()
    if user_id:
        db.add(
            Notification(
                user_id=user_id, request_id=request.id, kind=kind, title=title, body=body, created_at=now
            )
        )
    if email:
        db.add(
            EmailOutbox(
                to_address=email,
                subject=f"[{request.request_ref}] {title}",
                body=f"{body}\n\nOpen the request: {request_link(request.id)}",
                created_at=now,
            )
        )


def _send(row: EmailOutbox) -> None:
    msg = EmailMessage()
    msg["From"] = os.getenv("SMTP_FROM", "no-reply@company.example")
    msg["To"] = row.to_address
    msg["Subject"] = row.subject
    msg.set_content(row.body)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), timeout=20) as smtp:
        if os.getenv("SMTP_TLS", "1") == "1":
            smtp.starttls()
        user = os.getenv("SMTP_USER")
        if user:
            smtp.login(user, os.getenv("SMTP_PASSWORD", ""))
        smtp.send_message(msg)


def flush_outbox(db: Session, now: datetime | None = None, limit: int = 50) -> int:
    """Send queued emails. Returns how many were delivered (or logged)."""
    now = now or utcnow()
    rows = db.scalars(
        select(EmailOutbox)
        .where(EmailOutbox.sent_at.is_(None), EmailOutbox.attempts < MAX_ATTEMPTS)
        .order_by(EmailOutbox.id)
        .limit(limit)
    ).all()
    done = 0
    smtp_configured = bool(os.getenv("SMTP_HOST"))
    for row in rows:
        row.attempts += 1
        if not smtp_configured:
            log.info("EMAIL (SMTP not configured, logged only) to=%s subject=%s\n%s", row.to_address, row.subject, row.body)
            row.sent_at = now
            row.error = "logged only (SMTP_HOST is not set)"
            done += 1
            continue
        try:
            _send(row)
            row.sent_at = now
            row.error = None
            done += 1
        except Exception as exc:  # network/auth errors: keep the row and retry next run
            row.error = str(exc)[:500]
            log.warning("email to %s failed (attempt %s): %s", row.to_address, row.attempts, exc)
    db.commit()
    return done
