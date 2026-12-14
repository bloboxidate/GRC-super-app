"""At-risk warning, internal notes, the auditor role, search, bulk assign, trends and the Excel export."""
import io
from datetime import timedelta

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app import workflow as wf
from app.models import RequestEvent, ServiceRequest, Staff, as_utc, utcnow
from app.routers.reports import compute_trends

from .conftest import ACCOUNTS, bearer
from .test_requests import PAYLOAD, RULE
from .test_workflow import (ALICE, BOB, DINA, ELI, HANA, OMAR, SARA, T0, ZOE, assign_direct, assign_via_api,
                            demand_id, staff_id, submit)

IVY = bearer("ivy")


def notifications(env, who):
    return env.client.get("/api/notifications", headers=who).json()["items"]


def events(env, rid, who=HANA):
    return [e["kind"] for e in env.client.get(f"/api/requests/{rid}/events", headers=who).json()]


# ---------- SLA at-risk warning ----------

def test_at_risk_warning_goes_out_once_to_the_spoc_and_the_owning_demand_manager(env):
    rid = submit(env)
    with env.Session() as db:
        assign_direct(db, db.get(ServiceRequest, rid))  # Sara, ETISALAT (Dina's); window is Sun 08:00 to Wed 08:00 UTC
        db.commit()
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=2))["at_risk"] == 0  # 66% through
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=2, hours=12))["at_risk"] == 1  # past 75%
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=2, hours=18))["at_risk"] == 0  # once only
        db.commit()
    for who in (SARA, DINA, HANA):
        assert any(n["kind"] == "at_risk" for n in notifications(env, who)), who
    assert not any(n["kind"] == "at_risk" for n in notifications(env, ELI))  # the other team isn't told
    assert not any(n["kind"] == "at_risk" for n in notifications(env, ALICE))  # nor the requester
    assert events(env, rid).count("sla_at_risk") == 1


def test_at_risk_then_overdue_each_fire_once_and_a_restart_earns_a_new_warning(env):
    rid = submit(env)
    with env.Session() as db:
        req = db.get(ServiceRequest, rid)
        sara = assign_direct(db, req)
        db.commit()
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=2, hours=12)) == {"reminders": 0, "holds": 0, "closed": 0, "overdue": 0, "at_risk": 1}
        assert wf.sla_summary(req, T0 + timedelta(days=2, hours=12))["at_risk"] is True
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=3, hours=1)) == {"reminders": 0, "holds": 0, "closed": 0, "overdue": 1, "at_risk": 0}
        # The requester replies: a fresh window, and the old warning no longer counts.
        wf.post_message(db, req, wf.User(id="alice", name="alice", role="requester"), "Here is more detail",
                        now=T0 + timedelta(days=4))
        assert req.sla_warned_at is None
        assert wf.sla_summary(req, T0 + timedelta(days=4, hours=1))["at_risk"] is False
        due = as_utc(req.sla_due_at)
        late = due - timedelta(hours=2)
        assert wf.run_scheduled_jobs(db, late)["at_risk"] == 1
        db.commit()
    assert sara  # silence the unused name


def test_no_warning_for_paused_finished_or_unassigned_requests(env):
    rid = submit(env)  # unassigned
    with env.Session() as db:
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=30))["at_risk"] == 0
        req = db.get(ServiceRequest, rid)
        sara = assign_direct(db, req)
        wf.apply_status_change(db, req, sara, "pending_input", message="?", now=T0)  # clock paused
        db.commit()
        assert wf.run_scheduled_jobs(db, T0 + timedelta(days=2, hours=12))["at_risk"] == 0


def test_the_requester_never_sees_the_at_risk_event(env):
    rid = submit(env)
    with env.Session() as db:
        assign_direct(db, db.get(ServiceRequest, rid))
        db.commit()
        wf.run_scheduled_jobs(db, T0 + timedelta(days=2, hours=12))
        db.commit()
    assert "sla_at_risk" in events(env, rid, HANA)
    assert "sla_at_risk" not in events(env, rid, ALICE)
    card = env.client.get(f"/api/requests/{rid}", headers=SARA).json()
    assert "at_risk" in card["sla"]


# ---------- internal notes ----------

def test_internal_notes_are_invisible_to_the_requester_and_tell_nobody(env):
    rid = submit(env)
    assign_via_api(env, rid)
    before = len(notifications(env, ALICE))
    r = env.client.post(f"/api/requests/{rid}/messages", json={"body": "Looks like a duplicate of SR-2025-0099", "internal": True}, headers=SARA)
    assert r.status_code == 201 and r.json()["internal"] is True
    env.client.post(f"/api/requests/{rid}/messages", json={"body": "Hello, reviewing your request"}, headers=SARA)

    team_view = env.client.get(f"/api/requests/{rid}/messages", headers=SARA).json()
    assert [m["internal"] for m in team_view] == [True, False]
    assert [m["internal"] for m in env.client.get(f"/api/requests/{rid}/messages", headers=DINA).json()] == [True, False]
    assert [m["internal"] for m in env.client.get(f"/api/requests/{rid}/messages", headers=IVY).json()] == [True, False]
    requester_view = env.client.get(f"/api/requests/{rid}/messages", headers=ALICE).json()
    assert [m["body"] for m in requester_view] == ["Hello, reviewing your request"]

    assert len(notifications(env, ALICE)) == before + 1  # only the real message notified them
    assert "message" not in [e for e in events(env, rid, ALICE)]  # and no event leaks the note


def test_internal_notes_do_not_count_as_the_conversation(env):
    rid = submit(env)
    assign_via_api(env, rid)
    env.client.post(f"/api/requests/{rid}/messages", json={"body": "private", "internal": True}, headers=SARA)
    card = env.client.get(f"/api/requests/{rid}", headers=SARA).json()
    assert card["message_count"] == 0 and card["last_message_role"] is None


def test_internal_notes_do_not_touch_the_sla_or_the_status(env):
    rid = submit(env)
    assign_via_api(env, rid)
    due = env.client.get(f"/api/requests/{rid}", headers=ALICE).json()["sla"]["due_at"]
    env.client.post(f"/api/requests/{rid}/messages", json={"body": "private", "internal": True}, headers=SARA)
    card = env.client.get(f"/api/requests/{rid}", headers=ALICE).json()
    assert card["sla"]["due_at"] == due and card["status"] == "initiation"


def test_only_the_team_can_write_internal_notes(env):
    rid = submit(env)
    assign_via_api(env, rid)
    note = {"body": "sneaky", "internal": True}
    assert env.client.post(f"/api/requests/{rid}/messages", json=note, headers=ALICE).status_code == 403  # the requester
    assert env.client.post(f"/api/requests/{rid}/messages", json=note, headers=IVY).status_code == 403  # an auditor reads only
    assert env.client.post(f"/api/requests/{rid}/messages", json=note, headers=OMAR).status_code == 404  # can't see it at all
    assert env.client.post(f"/api/requests/{rid}/messages", json=note, headers=ELI).status_code == 404
    assert env.client.post(f"/api/requests/{rid}/messages", json=note, headers=DINA).status_code == 201
    assert env.client.post(f"/api/requests/{rid}/messages", json=note, headers=HANA).status_code == 201


def test_a_spoc_looking_at_their_own_request_is_a_requester_there(env):
    rid = submit(env, headers=SARA)  # Sara files a request of her own...
    assign_via_api(env, rid, spoc_user_id="spoc-omar")  # ...and Omar works it
    env.client.post(f"/api/requests/{rid}/messages", json={"body": "internal for the team", "internal": True}, headers=OMAR)
    assert env.client.get(f"/api/requests/{rid}/messages", headers=SARA).json() == []  # she must not see it
    assert env.client.post(f"/api/requests/{rid}/messages", json={"body": "x", "internal": True}, headers=SARA).status_code == 403


# ---------- the auditor ----------

def test_an_auditor_can_read_everything_and_change_nothing(env):
    one, two = submit(env), submit(env, headers=BOB)
    assign_via_api(env, one)
    assign_via_api(env, two, spoc_user_id="spoc-zoe")  # the other team
    for rid in (one, two):
        r = env.client.get(f"/api/requests/{rid}", headers=IVY)
        assert r.status_code == 200 and r.json()["read_only"] is True
        assert env.client.get(f"/api/requests/{rid}/events", headers=IVY).status_code == 200
    assert {c["id"] for c in env.client.get("/api/manage/requests", headers=IVY).json()} == {one, two}

    sid = staff_id(env, "spoc-sara")
    attempts = [
        ("post", f"/api/requests/{one}/messages", {"body": "hi"}),
        ("patch", f"/api/requests/{one}/status", {"to_status": "evaluation"}),
        ("post", f"/api/requests/{one}/assign", {"spoc_id": sid, "demand_id": demand_id(env)}),
        ("patch", f"/api/requests/{one}/project", {"description": "x"}),
        ("post", "/api/manage/assign-bulk", {"request_ids": [one], "spoc_id": sid, "demand_id": demand_id(env)}),
        ("post", "/api/holidays", {"day": "2026-12-25", "name": "x"}),
        ("post", "/api/users", {"username": "zed", "name": "Zed", "email": "z@x.example"}),
    ]
    for method, url, body in attempts:
        r = getattr(env.client, method)(url, json=body, headers=IVY)
        assert r.status_code in (403, 404), f"{method} {url} -> {r.status_code}"
    assert env.client.get("/api/manage/queue", headers=IVY).status_code == 403
    assert env.client.get("/api/spoc/board", headers=IVY).status_code == 403
    assert env.client.get("/api/users", headers=IVY).status_code == 403
    assert env.client.get("/api/staff", headers=IVY).status_code == 403
    assert env.client.get("/api/reports/kpis", headers=IVY).status_code == 200


def test_an_auditor_can_still_file_their_own_request_like_anyone(env):
    rid = submit(env, headers=IVY)
    r = env.client.get(f"/api/requests/{rid}", headers=IVY).json()
    assert r["read_only"] is False and r["viewer_is_owner"] is True


def test_auditors_cannot_be_assigned_and_are_not_offered(env):
    rid = submit(env)
    ivy_staff = staff_id(env, "aud-ivy")
    r = env.client.post(f"/api/requests/{rid}/assign", json={"spoc_id": ivy_staff, "demand_id": demand_id(env)}, headers=HANA)
    assert r.status_code == 422
    offered = {s["name"] for s in env.client.get("/api/staff", headers=HANA).json()}
    assert "Ivy Auditor" not in offered and "Sara Hassan" in offered
    kpi_names = {w["name"] for w in env.client.get("/api/reports/kpis", headers=HANA).json()["spoc_workload"]}
    assert "Ivy Auditor" not in kpi_names


def test_only_a_manager_can_create_an_auditor_account(env):
    body = {"username": "newaud", "name": "New Auditor", "email": "na@x.example", "role": "auditor"}
    assert env.client.post("/api/users", json=body, headers=DINA).status_code == 403
    r = env.client.post("/api/users", json=body, headers=HANA)
    assert r.status_code == 201 and r.json()["user"]["role"] == "auditor" and r.json()["user"]["role_label"] == "Auditor"
    with env.Session() as db:
        s = db.scalar(select(Staff).where(Staff.name == "New Auditor"))
        assert s.role == "auditor" and s.demand_id is None


def test_the_auditor_sees_the_cxo_update_for_all_projects(env):
    rid = submit(env)
    assign_via_api(env, rid)
    rows = env.client.get("/api/reports/cxo", headers=IVY).json()["rows"]
    assert [r["request_id"] for r in rows] == [rid]


# ---------- search ----------

def test_search_finds_by_reference_name_requester_and_ip(env):
    rid = submit(env)
    ref = env.client.get(f"/api/requests/{rid}", headers=ALICE).json()["request_ref"]
    for q in (ref, ref.lower(), "payroll", "JANE", "10.0.0.5", "nginx", "jane.doe@"):
        hits = env.client.get("/api/search", params={"q": q}, headers=ALICE).json()["hits"]
        assert [h["id"] for h in hits] == [rid], q
    ip_hit = env.client.get("/api/search", params={"q": "192.168.1"}, headers=ALICE).json()["hits"][0]
    assert ip_hit["matched"] == "IP 192.168.1.0/24"
    assert env.client.get("/api/search", params={"q": "zzzz-nothing"}, headers=ALICE).json()["hits"] == []


def test_search_finds_a_project_by_number(env):
    rid = submit(env)
    assign_via_api(env, rid)
    for q in ("#1", "P1"):
        assert [h["id"] for h in env.client.get("/api/search", params={"q": q}, headers=HANA).json()["hits"]] == [rid], q


def test_search_needs_two_characters_and_treats_wildcards_literally(env):
    submit(env)
    assert env.client.get("/api/search", params={"q": "p"}, headers=ALICE).json()["hits"] == []
    assert env.client.get("/api/search", params={"q": "%%"}, headers=ALICE).json()["hits"] == []
    assert env.client.get("/api/search", params={"q": "__"}, headers=ALICE).json()["hits"] == []
    assert env.client.get("/api/search", params={"q": "x" * 101}, headers=ALICE).status_code == 422


def test_search_is_scoped_exactly_like_the_request_page(env):
    mine = submit(env)  # Alice's, in the shared queue
    theirs = submit(env, headers=BOB)
    on_dina = submit(env)
    assign_via_api(env, on_dina)  # ETISALAT, Sara
    on_eli = submit(env)
    assign_via_api(env, on_eli, spoc_user_id="spoc-zoe")  # superpay, Zoe
    ids = [mine, theirs, on_dina, on_eli]
    # The strongest check: for every account, search returns exactly what GET /api/requests/{id} would open.
    for username in ACCOUNTS:
        who = bearer(username)
        can_open = {i for i in ids if env.client.get(f"/api/requests/{i}", headers=who).status_code == 200}
        found = {h["id"] for h in env.client.get("/api/search", params={"q": "SR-"}, headers=who).json()["hits"]}
        assert found == can_open, f"{username}: search found {found}, the request page opens {can_open}"
    # And a few explicit expectations so the above can't pass by both being empty.
    found = lambda who: {h["id"] for h in env.client.get("/api/search", params={"q": "SR-"}, headers=who).json()["hits"]}
    assert found(ALICE) == {mine, on_dina, on_eli} and found(BOB) == {theirs}
    assert found(IVY) == set(ids) and found(HANA) == set(ids)
    assert found(DINA) == {mine, theirs, on_dina}  # shared queue plus ETISALAT, not superpay
    assert found(ZOE) == {on_eli} and found(OMAR) == set()


# ---------- bulk assign ----------

def make_queue(env, n=3):
    return [submit(env) for _ in range(n)]


def bulk(env, ids, spoc="spoc-sara", who=DINA, demand=None):
    body = {"request_ids": ids, "spoc_id": staff_id(env, spoc)}
    if demand is not None:
        body["demand_id"] = demand
    return env.client.post("/api/manage/assign-bulk", json=body, headers=who)


def test_demand_manager_assigns_several_at_once(env):
    ids = make_queue(env)
    r = bulk(env, ids)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["assigned"] == 3 and body["failed"] == 0 and all(i["ok"] for i in body["results"])
    for rid in ids:
        card = env.client.get(f"/api/requests/{rid}", headers=ALICE).json()
        assert card["assigned_spoc"]["name"] == "Sara Hassan" and card["sla"]["state"] == "running"
        assert card["demand"]["name"] == "ETISALAT" and card["project_no"] is not None
    assert sorted(c["project_no"] for c in (env.client.get(f"/api/requests/{i}", headers=SARA).json() for i in ids)) == [1, 2, 3]
    assert len([n for n in notifications(env, SARA) if n["kind"] == "assigned"]) == 3
    assert env.client.get("/api/manage/queue", headers=DINA).json() == []


def test_bulk_assign_applies_the_team_rules_to_every_request(env):
    ids = make_queue(env, 2)
    r = bulk(env, ids, spoc="spoc-zoe")  # Zoe is a superpay SPOC, not on Dina's demand type
    body = r.json()
    assert body["assigned"] == 0 and body["failed"] == 2
    assert all("own team" in i["error"] for i in body["results"])
    for rid in ids:
        assert env.client.get(f"/api/requests/{rid}", headers=ALICE).json()["assigned_spoc"] is None


def test_one_bad_request_does_not_stop_or_undo_the_others(env):
    a, b, c = make_queue(env)
    assign_via_api(env, b)  # already Sara's
    env.client.patch(f"/api/requests/{b}/status", json={"to_status": "completed", "note": "done"}, headers=SARA)
    body = bulk(env, [a, 99999, b, c, a]).json()  # a missing id, a finished request, and a duplicate
    outcome = {i["request_id"]: i for i in body["results"]}
    assert len(body["results"]) == 4  # the duplicate was dropped
    assert outcome[a]["ok"] and outcome[c]["ok"]
    assert outcome[99999]["error"] == "Request not found."
    assert not outcome[b]["ok"] and "can't be reassigned" in outcome[b]["error"]
    assert body["assigned"] == 2 and body["failed"] == 2


def test_the_manager_must_name_a_demand_and_the_person_must_fit_it(env):
    ids = make_queue(env, 2)
    no_demand = bulk(env, ids, who=HANA).json()
    assert no_demand["assigned"] == 0 and all("demand type" in i["error"] for i in no_demand["results"])
    wrong = bulk(env, ids, spoc="spoc-zoe", who=HANA, demand=demand_id(env, "ETISALAT")).json()
    assert wrong["assigned"] == 0 and all("not on a team that handles" in i["error"] for i in wrong["results"])
    ok = bulk(env, ids, spoc="spoc-zoe", who=HANA, demand=demand_id(env, "superpay")).json()
    assert ok["assigned"] == 2


def test_a_demand_manager_cannot_bulk_assign_inside_another_team(env):
    a = submit(env)
    assign_via_api(env, a, spoc_user_id="spoc-zoe")  # now Eli's project
    body = bulk(env, [a], who=DINA).json()
    assert body["assigned"] == 0 and body["results"][0]["error"] == "Request not found."  # Dina can't even see it


def test_bulk_assign_is_for_assigners_only_and_capped(env):
    ids = make_queue(env, 1)
    for who in (ALICE, SARA, IVY):
        assert bulk(env, ids, who=who).status_code == 403
    assert env.client.post("/api/manage/assign-bulk", json={"request_ids": list(range(1, 52)), "spoc_id": 1}, headers=DINA).status_code == 422
    assert env.client.post("/api/manage/assign-bulk", json={"request_ids": [], "spoc_id": 1}, headers=DINA).status_code == 422


# ---------- trends ----------

def test_trends_count_created_completed_and_overdue_per_week(env):
    r1, r2 = submit(env), submit(env)
    with env.Session() as db:
        today = utcnow().astimezone(wf.work_tz()).date()
        this_start = wf.week_bounds(today)[2]
        prev = this_start - timedelta(hours=1)  # the last hour of the previous week
        db.add_all([
            RequestEvent(request_id=r1, kind="sla_overdue", actor_id="system", actor_name="System", created_at=prev),
            RequestEvent(request_id=r1, kind="status_changed", to_status="completed", actor_id="x", actor_name="x", created_at=prev),
            RequestEvent(request_id=r2, kind="status_changed", to_status="completed", actor_id="x", actor_name="x", created_at=this_start),
            RequestEvent(request_id=r2, kind="status_changed", to_status="evaluation", actor_id="x", actor_name="x", created_at=this_start),
        ])
        db.commit()
        weeks = compute_trends(db, today, 4).weeks
    assert len(weeks) == 4 and weeks[-1].week_start == wf.week_bounds(today)[0]
    assert [w.week_start for w in weeks] == sorted(w.week_start for w in weeks)  # oldest first
    now_week, last_week = weeks[-1], weeks[-2]
    assert now_week.created == 2 and now_week.completed == 1 and now_week.completed_within_sla == 1
    assert now_week.within_sla_pct == 100.0 and now_week.overdue_flagged == 0
    assert last_week.created == 0 and last_week.completed == 1 and last_week.overdue_flagged == 1
    assert last_week.completed_within_sla == 0 and last_week.within_sla_pct == 0.0
    assert weeks[0].completed == 0 and weeks[0].within_sla_pct is None  # nothing completed: no percentage


def test_trends_endpoint_validates_the_range_and_the_role(env):
    ok = env.client.get("/api/reports/trends", params={"weeks": 6}, headers=HANA)
    assert ok.status_code == 200 and len(ok.json()["weeks"]) == 6
    assert len(env.client.get("/api/reports/trends", headers=IVY).json()["weeks"]) == 12
    assert env.client.get("/api/reports/trends", params={"weeks": 1}, headers=HANA).status_code == 422
    assert env.client.get("/api/reports/trends", params={"weeks": 53}, headers=HANA).status_code == 422
    assert env.client.get("/api/reports/trends", headers=ALICE).status_code == 403  # a requester has no statistics
    for who in (SARA, DINA):  # a SPOC and a demand manager get their own slice
        assert env.client.get("/api/reports/trends", headers=who).status_code == 200


# ---------- Excel export of the CXO update ----------

def sheet(response):
    assert response.status_code == 200, response.text
    return load_workbook(io.BytesIO(response.content)).active


def test_cxo_excel_export_matches_the_csv_columns(env):
    rid = submit(env)
    assign_via_api(env, rid)
    r = env.client.get("/api/reports/cxo", params={"format": "xlsx"}, headers=HANA)
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert r.headers["content-disposition"].startswith('attachment; filename="cxo-update-week-of-')
    ws = sheet(r)
    assert [c.value for c in ws[1]] == ["Project ID", "DEMAND", "Request name", "Description", "Status"]
    assert [c.value for c in ws[2]] == [1, "ETISALAT", "Payroll database access", "Test project", "Initiation"]
    assert ws.max_row == 2


def test_cxo_excel_export_never_contains_formulas(env):
    evil = {**PAYLOAD, "request_name": '=HYPERLINK("http://evil.example","click")', "rules": [RULE]}
    rid = env.client.post("/api/requests", json=evil, headers=ALICE).json()["id"]
    assign_via_api(env, rid)
    env.client.patch(f"/api/requests/{rid}/project", json={"description": "+SUM(A1:A9)"}, headers=HANA)
    ws = sheet(env.client.get("/api/reports/cxo", params={"format": "xlsx"}, headers=HANA))
    for row in ws.iter_rows():
        for cell in row:
            assert cell.data_type != "f", f"formula in {cell.coordinate}: {cell.value!r}"
    assert ws["C2"].value.startswith("'=") and ws["D2"].value.startswith("'+")  # the same guard as the CSV


def test_cxo_excel_export_follows_the_same_scoping_and_empty_week(env):
    rid = submit(env)
    assign_via_api(env, rid)
    assert sheet(env.client.get("/api/reports/cxo", params={"format": "xlsx"}, headers=SARA)).max_row == 2
    assert sheet(env.client.get("/api/reports/cxo", params={"format": "xlsx"}, headers=ELI)).max_row == 1  # header only
    assert sheet(env.client.get("/api/reports/cxo", params={"format": "xlsx"}, headers=IVY)).max_row == 2
    assert env.client.get("/api/reports/cxo", params={"format": "xlsx"}, headers=ALICE).status_code == 403
