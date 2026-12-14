"""Background jobs, run inside the API process.

Single-instance by design: with several API instances each would run the jobs.
The jobs are idempotent (reminder/hold/overdue are guarded by timestamps), so a
double run is harmless, but run one scheduler per deployment where possible.
Set DISABLE_SCHEDULER=1 to turn it off (tests do).
"""
import logging
import os
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from . import assessment
from .db import SessionLocal
from .chat import flush_chat
from .notify import flush_outbox
from .workflow import run_scheduled_jobs

log = logging.getLogger("spoc.scheduler")


def run_workflow_jobs() -> None:
    try:
        with SessionLocal() as db:
            counts = run_scheduled_jobs(db)
            db.commit()
        if any(counts.values()):
            log.info("workflow jobs: %s", counts)
    except Exception:
        log.exception("workflow jobs failed")


def flush_emails() -> None:
    try:
        with SessionLocal() as db:
            flush_outbox(db)
    except Exception:
        log.exception("email flush failed")


def flush_channel() -> None:
    try:
        with SessionLocal() as db:
            flush_chat(db)
    except Exception:
        log.exception("Teams channel flush failed")


def run_assessments() -> None:
    """The local model's first-pass assessments. One at a time (one GPU), and on its own job so a slow model never
    delays the SLA jobs."""
    if not assessment.enabled():
        return
    try:
        with SessionLocal() as db:
            for _ in range(5):
                if not assessment.process_queue(db):
                    break
    except Exception:
        log.exception("assessment run failed")


def start() -> BackgroundScheduler | None:
    if os.getenv("DISABLE_SCHEDULER") == "1":
        return None
    scheduler = BackgroundScheduler(timezone="UTC")
    # next_run_time=now gives a catch-up run at startup, e.g. after the server was down.
    scheduler.add_job(run_workflow_jobs, "interval", minutes=5, id="workflow",
                      next_run_time=datetime.now(timezone.utc), max_instances=1, coalesce=True)
    scheduler.add_job(flush_emails, "interval", minutes=1, id="outbox", max_instances=1, coalesce=True)
    scheduler.add_job(flush_channel, "interval", minutes=1, id="chat", max_instances=1, coalesce=True)
    scheduler.add_job(run_assessments, "interval", seconds=10, id="assessments", max_instances=1, coalesce=True)
    scheduler.start()
    return scheduler
