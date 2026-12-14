from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import workflow as wf
from app.auth import User
from app.models import Demand, EmailOutbox, ServiceRequest, Staff, as_utc
from app.notify import flush_outbox

from .conftest import bearer
from .test_requests import PAYLOAD

UTC = timezone.utc
T0 = datetime(2026, 11, 15, 8, 0, tzinfo=UTC)  # Sunday 10:00 in Cairo (UTC+2)

ALICE = bearer("alice")
BOB = bearer("bob")
SARA = bearer("sara")
OMAR = bearer("omar")
DINA = bearer("dina")  # demand manager, owns ETISALAT, team: Sara, Omar, Mona
ELI = bearer("eli")  # demand manager, owns superpay, team: Zoe
ZOE = bearer("zoe")
HANA = bearer("hana")  # manager


def submit(env, headers=ALICE) -> int:
    r = env.client.post("/api/requests", json=PAYLOAD, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def staff_actor(db, user_id: str) -> User:
    s = db.scalar(select(Staff).where(Staff.user_id == user_id))
    return User(id=user_id, name=s.name, role=s.role, staff_id=s.id)


def staff_id(env, user_id: str) -> int:
    with env.Session() as db:
        return db.scalar(select(Staff.id).where(Staff.user_id == user_id))


def demand_id(env, name: str = "ETISALAT") -> int:
    with env.Session() as db:
        return db.scalar(select(Demand.id).where(Demand.name == name))


def assign_via_api(env, rid: int, spoc_user_id: str = "spoc-sara", describe: bool = True, who=HANA):
    """Assign (with a Demand) and, by default, give the project its description so it can leave Initiation."""
    with env.Session() as db:
        sid = db.scalar(select(Staff.id).where(Staff.user_id == spoc_user_id))
    demand_name = "superpay" if spoc_user_id == "spoc-zoe" else "ETISALAT"  # Zoe is on the team that owns superpay
    r = env.client.post(f"/api/requests/{rid}/assign", json={"spoc_id": sid, "demand_id": demand_id(env, demand_name)}, headers=who)
    assert r.status_code == 200, r.text
    if describe:
        d = env.client.patch(f"/api/requests/{rid}/project", json={"description": "Test project"}, headers=who)
        assert d.status_code == 200, d.text
    return r.json()


def assign_direct(db, req, spoc_user_id: str = "spoc-sara", now=T0, who: str = "mgr-hana"):
    """Assign inside a session with a fixed clock, and describe the project."""
    spoc = staff_actor(db, spoc_user_id)
    d = db.scalar(select(Demand.id).where(Demand.name == "ETISALAT"))
    wf.assign(db, req, staff_actor(db, who), spoc.staff_id, demand_id=d, now=now)
    req.project_description = "Test project"
    return spoc


# ---------- working days ----------

def test_working_days_skip_friday_and_saturday():
    thu = datetime(2026, 11, 12, 8, 0, tzinfo=UTC)  # Thursday 10:00 Cairo
    assert wf.add_working_days(thu, 3) == datetime(2026, 11, 17, 8, 0, tzinfo=UTC)  # Sun, Mon, Tue
    assert wf.add_working_days(T0, 3) == datetime(2026, 11, 18, 8, 0, tzinfo=UTC)  # Mon, Tue, Wed


def test_working_days_skip_holidays():
    thu = datetime(2026, 11, 12, 8, 0, tzinfo=UTC)
    assert wf.add_working_days(thu, 3, {date(2026, 11, 16)}) == datetime(2026, 11, 18, 8, 0, tzinfo=UTC)


# ---------- assignment ----------

def test_new_request_is_unassigned_and_managers_are_told(env):
    rid = submit(env)
    queue = env.client.get("/api/manage/queue", headers=HANA).json()
    assert [c["id"] for c in queue] == [rid]
    notes = env.client.get("/api/notifications", headers=HANA).json()
    assert notes["unread_count"] == 1 and notes["items"][0]["kind"] == "new_request"


def test_assign_starts_sla_and_notifies(env):
    rid = submit(env)
    card = assign_via_api(env, rid, describe=False)
    assert card["assigned_spoc"]["name"] == "Sara Hassan"
    assert card["status"] == "initiation"
    assert card["project_no"] == 1 and card["demand"]["name"] == "ETISALAT"
    assert card["sla"]["state"] == "running" and card["sla"]["due_at"] is not None
    assert env.client.get("/api/notifications", headers=SARA).json()["items"][0]["kind"] == "assigned"
    assert env.client.get("/api/notifications", headers=ALICE).json()["items"][0]["kind"] == "assigned"
    assert env.client.get("/api/manage/queue", headers=HANA).json() == []
    kinds = [e["kind"] for e in env.client.get(f"/api/requests/{rid}/events", headers=HANA).json()]
    assert kinds == ["submitted", "assigned"]


def test_only_assigners_can_assign_and_a_demand_is_required(env):
    rid = submit(env)
    with env.Session() as db:
        sara_id = db.scalar(select(Staff.id).where(Staff.user_id == "spoc-sara"))
    d = demand_id(env)
    url = f"/api/requests/{rid}/assign"
    for who in (ALICE, SARA):
        assert env.client.post(url, json={"spoc_id": sara_id, "demand_id": d}, headers=who).status_code in (403, 404)
    assert env.client.post(url, json={"spoc_id": 999, "demand_id": d}, headers=HANA).status_code == 422
    assert env.client.post(url, json={"spoc_id": sara_id}, headers=HANA).status_code == 422  # no Demand yet
    assert env.client.post(url, json={"spoc_id": sara_id, "demand_id": 999}, headers=HANA).status_code == 422
    # A demand manager can assign as well.
    assert env.client.post(url, json={"spoc_id": sara_id, "demand_id": d}, headers=DINA).status_code == 200


def test_reassign_keeps_sla_and_notifies_old_spoc(env):
    rid = submit(env)
    first = assign_via_api(env, rid, "spoc-sara")
    second = assign_via_api(env, rid, "spoc-omar")
    assert second["assigned_spoc"]["name"] == "Omar Khaled"
    assert second["sla"]["due_at"] == first["sla"]["due_at"]
    kinds = [n["kind"] for n in env.client.get("/api/notifications", headers=SARA).json()["items"]]
    assert "reassigned" in kinds


# ---------- visibility ----------

def test_visibility_rules(env):
    rid = submit(env)
    url = f"/api/requests/{rid}"
    assert env.client.get(url, headers=ALICE).status_code == 200
    assert env.client.get(url, headers=BOB).status_code == 404
    assert env.client.get(url, headers=SARA).status_code == 404  # not assigned to Sara yet
    assert env.client.get(url, headers=HANA).status_code == 200  # managers see everything
    assign_via_api(env, rid)
    assert env.client.get(url, headers=SARA).status_code == 200
    assert env.client.get(url, headers=OMAR).status_code == 404
    board = env.client.get("/api/spoc/board", headers=OMAR).json()
    assert all(not col for col in board["columns"].values())


def test_requester_cannot_use_staff_endpoints(env):
    submit(env)
    for path in ("/api/spoc/board", "/api/spoc/requests"):
        assert env.client.get(path, headers=ALICE).status_code == 403
    for path in ("/api/manage/queue", "/api/manage/requests", "/api/staff", "/api/holidays"):
        assert env.client.get(path, headers=SARA).status_code == 403


# ---------- board / status changes ----------

def test_board_groups_by_status_with_all_columns(env):
    rid = submit(env)
    assign_via_api(env, rid)
    board = env.client.get("/api/spoc/board", headers=SARA).json()
    assert [s["key"] for s in board["statuses"]] == [
        "initiation", "evaluation", "pending_input", "re_evaluation", "on_hold", "completed", "closed"]
    assert [c["id"] for c in board["columns"]["initiation"]] == [rid]
    assert board["columns"]["evaluation"] == []
    card = board["columns"]["initiation"][0]
    assert card["first_rule"]["source_ip"] == "10.0.0.5" and card["rule_count"] == 1


def test_status_prompts_and_rules(env):
    rid = submit(env)
    assign_via_api(env, rid)
    patch = lambda body, who=SARA: env.client.patch(f"/api/requests/{rid}/status", json=body, headers=who)

    assert patch({"to_status": "evaluation"}).json()["status"] == "evaluation"
    assert patch({"to_status": "pending_input"}).status_code == 422  # needs a message
    assert patch({"to_status": "on_hold"}).status_code == 409  # system only
    assert patch({"to_status": "nonsense"}).status_code == 422
    assert patch({"to_status": "evaluation"}).status_code == 200  # same status is a no-op

    paused = patch({"to_status": "pending_input", "message": "Please send the VA report"}).json()
    assert paused["status"] == "pending_input" and paused["sla"]["state"] == "paused"
    msgs = env.client.get(f"/api/requests/{rid}/messages", headers=ALICE).json()
    assert msgs[-1]["body"] == "Please send the VA report" and msgs[-1]["author_role"] == "spoc"
    assert env.client.get("/api/requests", headers=ALICE).json()[0]["awaiting_my_reply"] is True

    assert patch({"to_status": "completed"}).status_code == 422  # needs a note
    done = patch({"to_status": "completed", "note": "Rule implemented on FW-01"}).json()
    assert done["status"] == "completed" and done["sla"]["state"] == "stopped"
    closed_without_reason = patch({"to_status": "closed"})
    assert closed_without_reason.status_code == 422
    reopened = patch({"to_status": "re_evaluation"}).json()
    assert reopened["sla"]["state"] == "running"


def test_only_assigned_spoc_or_manager_can_change_status(env):
    rid = submit(env)
    assign_via_api(env, rid)
    body = {"to_status": "evaluation"}
    url = f"/api/requests/{rid}/status"
    assert env.client.patch(url, json=body, headers=ALICE).status_code == 403
    assert env.client.patch(url, json=body, headers=OMAR).status_code == 404
    assert env.client.patch(url, json=body, headers=HANA).status_code == 200


def test_cannot_work_an_unassigned_request(env):
    rid = submit(env)
    r = env.client.patch(f"/api/requests/{rid}/status", json={"to_status": "evaluation"}, headers=HANA)
    assert r.status_code == 409 and "Assign a SPOC" in r.json()["detail"]
    assert env.client.post(f"/api/requests/{rid}/messages", json={"body": "hi"}, headers=HANA).status_code == 409


def test_list_view_filters(env):
    rid = submit(env)
    assign_via_api(env, rid)
    ok = env.client.get("/api/spoc/requests", params={"q": "alice"}, headers=SARA).json()
    assert env.client.get("/api/spoc/requests", params={"q": "10.0.0.5"}, headers=SARA).json()[0]["id"] == rid
    assert env.client.get("/api/spoc/requests", params={"q": "zzz"}, headers=SARA).json() == []
    assert env.client.get("/api/spoc/requests", params={"status": "evaluation"}, headers=SARA).json() == []
    assert ok == [] or ok[0]["id"] == rid


# ---------- SLA clock ----------

def test_requester_reply_restarts_sla_and_leaves_pending(env):
    rid = submit(env)
    with env.Session() as db:
        req = db.get(ServiceRequest, rid)
        sara = assign_direct(db, req)
        assert as_utc(req.sla_due_at) == T0 + timedelta(days=3)
        wf.apply_status_change(db, req, sara, "pending_input", message="Need the VA report", now=T0 + timedelta(days=1))
        assert req.sla_due_at is None and as_utc(req.pending_since) == T0 + timedelta(days=1)
        wf.post_message(db, req, User(id="alice", name="alice"), "Here it is", now=T0 + timedelta(days=2))
        assert req.status == "re_evaluation"
        assert req.pending_since is None
        assert as_utc(req.sla_due_at) == T0 + timedelta(days=7)  # 3 working days from Tuesday: Wed, Thu, Sun
        db.flush()  # the session does not autoflush
        kinds = [e.kind for e in req.events]
        assert "sla_restarted" in kinds


def test_requester_reply_during_evaluation_also_restarts_sla(env):
    rid = submit(env)
    with env.Session() as db:
        req = db.get(ServiceRequest, rid)
        assign_direct(db, req)
        wf.apply_status_change(db, req, staff_actor(db, "spoc-sara"), "evaluation", now=T0)
        wf.post_message(db, req, User(id="alice", name="alice"), "One more detail", now=T0 + timedelta(days=1))
        assert req.status == "evaluation"
        assert as_utc(req.sla_due_at) == T0 + timedelta(days=4)  # Mon + 3 working days = Thu


def test_manual_move_out_of_pending_restarts_sla(env):
    rid = submit(env)
    with env.Session() as db:
        req = db.get(ServiceRequest, rid)
        sara = assign_direct(db, req)
        wf.apply_status_change(db, req, sara, "pending_input", message="?", now=T0)
        wf.apply_status_change(db, req, sara, "evaluation", now=T0 + timedelta(days=5))
        assert req.pending_since is None and req.reminder_sent_at is None
        assert as_utc(req.sla_due_at) == wf.add_working_days(T0 + timedelta(days=5), 3)


def test_overdue_flagged_once_and_notifies_spoc_and_managers(env):
    rid = submit(env)
    with env.Session() as db:
        req = db.get(ServiceRequest, rid)
        assign_direct(db, req)
        db.commit()
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=2))["overdue"] == 0
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=3, hours=1))["overdue"] == 1
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=4))["overdue"] == 0
        assert req.sla_breached_at is not None
        db.commit()
    assert any(n["kind"] == "overdue" for n in env.client.get("/api/notifications", headers=SARA).json()["items"])
    assert any(n["kind"] == "overdue" for n in env.client.get("/api/notifications", headers=HANA).json()["items"])


# ---------- reminder, auto-hold, reopen ----------

def _pending(env, rid):
    with env.Session() as db:
        req = db.get(ServiceRequest, rid)
        sara = assign_direct(db, req)
        wf.apply_status_change(db, req, sara, "pending_input", message="Please confirm the ports", now=T0)
        db.commit()


def test_reminder_after_a_week_is_sent_once_to_both(env):
    rid = submit(env)
    _pending(env, rid)
    with env.Session() as db:
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=6)) == {"reminders": 0, "holds": 0, "closed": 0, "overdue": 0, "at_risk": 0}
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=7))["reminders"] == 1
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=8))["reminders"] == 0
        db.commit()
        emails = db.scalars(select(EmailOutbox).where(EmailOutbox.subject.like("%Reminder%"))).all()
        assert {e.to_address for e in emails} == {"jane.doe@company.example", "sara@company.example"}
        assert all("another week" in e.body and "new SPOC" in e.body for e in emails)
    for who in (ALICE, SARA):
        assert any(n["kind"] == "reminder" for n in env.client.get("/api/notifications", headers=who).json()["items"])
    assert env.client.get(f"/api/requests/{rid}", headers=ALICE).json()["status"] == "pending_input"


def test_auto_hold_after_two_weeks_unassigns_the_spoc(env):
    rid = submit(env)
    _pending(env, rid)
    with env.Session() as db:
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=14))["holds"] == 1
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=15))["holds"] == 0
        db.commit()
    card = env.client.get(f"/api/requests/{rid}", headers=ALICE).json()
    assert card["status"] == "on_hold" and card["assigned_spoc"] is None
    assert card["previous_spoc"]["name"] == "Sara Hassan" and card["sla"]["state"] == "stopped"
    for who in (ALICE, SARA):
        assert any(n["kind"] == "on_hold" for n in env.client.get("/api/notifications", headers=who).json()["items"])

    # It is gone from Sara's active board, but visible read-only in her On hold column.
    board = env.client.get("/api/spoc/board", headers=SARA).json()["columns"]
    assert board["pending_input"] == []
    assert [c["id"] for c in board["on_hold"]] == [rid] and board["on_hold"][0]["read_only"] is True
    assert env.client.patch(f"/api/requests/{rid}/status", json={"to_status": "evaluation"}, headers=SARA).status_code in (403, 409)
    assert env.client.post(f"/api/requests/{rid}/messages", json={"body": "hello"}, headers=SARA).status_code in (403, 409)
    assert env.client.get(f"/api/requests/{rid}", headers=SARA).json()["read_only"] is True


def test_reply_after_hold_goes_to_managers_and_new_spoc_reevaluates(env):
    rid = submit(env)
    _pending(env, rid)
    with env.Session() as db:
        wf.run_scheduled_jobs(db, T0 + timedelta(days=14))
        db.commit()
    r = env.client.post(f"/api/requests/{rid}/messages", json={"body": "Sorry, I am back"}, headers=ALICE)
    assert r.status_code == 201
    queue = env.client.get("/api/manage/queue", headers=HANA).json()
    assert [c["id"] for c in queue] == [rid] and queue[0]["reopen_requested"] is True
    assert any(n["kind"] == "reopen" for n in env.client.get("/api/notifications", headers=HANA).json()["items"])
    assert env.client.get(f"/api/requests/{rid}", headers=ALICE).json()["sla"]["state"] == "stopped"

    card = assign_via_api(env, rid, "spoc-omar")
    assert card["status"] == "re_evaluation" and card["sla"]["state"] == "running"
    assert card["reopen_requested"] is False
    assert env.client.get("/api/manage/queue", headers=HANA).json() == []


def test_requester_cannot_message_closed_or_completed_request(env):
    rid = submit(env)
    assign_via_api(env, rid)
    env.client.patch(f"/api/requests/{rid}/status", json={"to_status": "closed", "reason": "Duplicate"}, headers=SARA)
    r = env.client.post(f"/api/requests/{rid}/messages", json={"body": "wait"}, headers=ALICE)
    assert r.status_code == 409 and "new request" in r.json()["detail"]


def test_messages_validate_and_check_access(env):
    rid = submit(env)
    assign_via_api(env, rid)
    url = f"/api/requests/{rid}/messages"
    assert env.client.post(url, json={"body": "   "}, headers=ALICE).status_code == 422
    assert env.client.post(url, json={"body": "hi"}, headers=BOB).status_code == 404
    assert env.client.get(url, headers=BOB).status_code == 404
    assert env.client.post(url, json={"body": "On it"}, headers=SARA).json()["author_role"] == "spoc"
    assert [m["author_role"] for m in env.client.get(url, headers=ALICE).json()] == ["spoc"]


# ---------- notifications ----------

def test_notifications_read_flow(env):
    submit(env)
    n = env.client.get("/api/notifications", headers=HANA).json()
    assert n["unread_count"] == 1
    nid = n["items"][0]["id"]
    assert env.client.post(f"/api/notifications/{nid}/read", headers=SARA).status_code == 404
    assert env.client.post(f"/api/notifications/{nid}/read", headers=HANA).status_code == 204
    assert env.client.get("/api/notifications", headers=HANA).json()["unread_count"] == 0
    submit(env)
    assert env.client.post("/api/notifications/read-all", headers=HANA).status_code == 204
    assert env.client.get("/api/notifications", headers=HANA).json()["unread_count"] == 0


def test_email_outbox_is_logged_when_smtp_is_not_configured(env, monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    rid = submit(env)
    assign_via_api(env, rid)
    with env.Session() as db:
        pending = db.scalars(select(EmailOutbox).where(EmailOutbox.sent_at.is_(None))).all()
        assert {e.to_address for e in pending} >= {"jane.doe@company.example", "sara@company.example"}
        assert flush_outbox(db) == len(pending)
        assert db.scalars(select(EmailOutbox).where(EmailOutbox.sent_at.is_(None))).all() == []
        assert all(f"/requests/{rid}" in e.body for e in db.scalars(select(EmailOutbox)).all())


# ---------- staff, holidays, dev tools ----------


def test_holidays_affect_new_sla_clocks(env):
    h = env.client.post("/api/holidays", json={"day": "2026-11-16", "name": "Test holiday"}, headers=HANA)
    assert h.status_code == 201
    assert env.client.post("/api/holidays", json={"day": "2026-11-16", "name": "Again"}, headers=HANA).status_code == 409
    with env.Session() as db:
        assert wf.add_working_days(T0, 3, wf.holidays(db)) == datetime(2026, 11, 19, 8, 0, tzinfo=UTC)
    assert env.client.delete(f"/api/holidays/{h.json()['id']}", headers=HANA).status_code == 204
    assert env.client.get("/api/holidays", headers=HANA).json() == []




def test_dev_run_jobs_is_for_assigners_in_dev_only(env, monkeypatch):
    assert env.client.post("/api/dev/run-jobs", json={}, headers=ALICE).status_code == 403
    assert env.client.post("/api/dev/run-jobs", json={}, headers=SARA).status_code == 403
    rid = submit(env)
    _pending(env, rid)
    when = (T0 + timedelta(days=20)).isoformat()
    counts = env.client.post("/api/dev/run-jobs", json={"now": when}, headers=DINA).json()
    assert counts["holds"] == 1 and "emails" in counts
    monkeypatch.setenv("APP_ENV", "production")
    assert env.client.post("/api/dev/run-jobs", json={}, headers=HANA).status_code == 404
