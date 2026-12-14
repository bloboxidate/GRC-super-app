import csv
import io
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from app import workflow as wf
from app.models import RequestEvent, ServiceRequest, Staff, utcnow
from app.routers.reports import compute_kpis

from .conftest import bearer
from .test_requests import PAYLOAD
from .test_workflow import ALICE, DINA, ELI, HANA, OMAR, SARA, ZOE, assign_via_api, demand_id, submit

UTC = timezone.utc


TOKEN_OF = {"spoc-sara": SARA, "spoc-omar": OMAR, "spoc-zoe": ZOE}


def move(env, rid, to, who=SARA, **extra):
    r = env.client.patch(f"/api/requests/{rid}/status", json={"to_status": to, **extra}, headers=who)
    assert r.status_code == 200, r.text


def make(env, name: str, spoc: str | None, demand: str = "ETISALAT", status: str = "initiation", who_token=SARA):
    """Submit a request named `name`, optionally assign it and move it to `status`."""
    r = env.client.post("/api/requests", json={**PAYLOAD, "request_name": name}, headers=ALICE)
    rid = r.json()["id"]
    if spoc:
        with env.Session() as db:
            sid = db.scalar(select(Staff.id).where(Staff.user_id == spoc))
        assert env.client.post(f"/api/requests/{rid}/assign", json={"spoc_id": sid, "demand_id": demand_id(env, demand)},
                               headers=HANA).status_code == 200
        env.client.patch(f"/api/requests/{rid}/project", json={"description": f"About {name}"}, headers=HANA)
        extra = {"completed": {"note": "Done"}, "closed": {"reason": "Duplicate"},
                 "pending_input": {"message": "Need info"}}.get(status, {})
        if status != "initiation":
            move(env, rid, status, who=TOKEN_OF[spoc], **extra)
    return rid


def dataset(env):
    """Six requests: five projects (2 completed, 1 closed, 2 open) and one still unassigned."""
    ids = {
        "p1": make(env, "Payroll access", "spoc-sara", "ETISALAT", "completed"),
        "p2": make(env, "CRM link", "spoc-zoe", "superpay", "evaluation"),
        "p3": make(env, "Billing feed", "spoc-omar", "ETISALAT", "closed"),
        "p4": make(env, "Ledger sync", "spoc-zoe", "superpay", "pending_input"),
        "p5": make(env, "Audit export", "spoc-zoe", "superpay", "completed"),
        "u1": make(env, "Waiting for a SPOC", None),
    }
    return ids


# ---------- KPIs ----------

def test_kpi_totals_and_breakdowns(env):
    dataset(env)
    k = env.client.get("/api/reports/kpis", headers=HANA).json()
    assert k["totals"] == {"projects": 5, "completed": 2, "uncompleted": 2, "closed": 1, "unassigned": 1}
    by = {d["demand"]: d for d in k["by_demand"]}
    assert by["ETISALAT"] == {"demand": "ETISALAT", "completed": 1, "uncompleted": 0, "closed": 1, "total": 2}
    assert by["superpay"] == {"demand": "superpay", "completed": 1, "uncompleted": 2, "closed": 0, "total": 3}
    counts = {s["key"]: s["count"] for s in k["statuses"]}
    assert counts == {"initiation": 0, "evaluation": 1, "pending_input": 1, "re_evaluation": 0, "on_hold": 0,
                      "completed": 2, "closed": 1}
    work = {w["name"]: w for w in k["spoc_workload"]}
    assert (work["Sara Hassan"]["open"], work["Sara Hassan"]["completed"]) == (0, 1)
    assert (work["Zoe Nabil"]["open"], work["Zoe Nabil"]["completed"]) == (2, 1)
    assert (work["Omar Khaled"]["open"], work["Omar Khaled"]["completed"]) == (0, 0)  # closed work is neither


def test_sla_kpis(env):
    ids = dataset(env)
    with env.Session() as db:
        # p1 completed within SLA in 2 days; p5 completed but went overdue on the way, in 4 days.
        p1, p5 = db.get(ServiceRequest, ids["p1"]), db.get(ServiceRequest, ids["p5"])
        t0 = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
        p1.first_assigned_at, p1.resolved_at = t0, t0 + timedelta(days=2)
        p5.first_assigned_at, p5.resolved_at = t0, t0 + timedelta(days=4)
        db.add(RequestEvent(request_id=p5.id, kind="sla_overdue", actor_id="system", actor_name="System", created_at=t0))
        db.commit()
        late = compute_kpis(db, utcnow() + timedelta(days=30))  # a month on, the open work is overdue
    k = env.client.get("/api/reports/kpis", headers=HANA).json()["sla"]
    assert k["completed_total"] == 2 and k["completed_within_sla"] == 1 and k["within_sla_pct"] == 50.0
    assert k["avg_days_to_complete"] == 3.0 and k["overdue_now"] == 0
    assert late.sla.overdue_now == 1  # p2 (Evaluation) is running a clock; p4 is paused so cannot be overdue


def test_kpis_with_no_data(env):
    k = env.client.get("/api/reports/kpis", headers=HANA).json()
    assert k["totals"] == {"projects": 0, "completed": 0, "uncompleted": 0, "closed": 0, "unassigned": 0}
    assert k["sla"]["within_sla_pct"] is None and k["sla"]["avg_days_to_complete"] is None
    assert [d["demand"] for d in k["by_demand"]] == ["ETISALAT", "superpay"]


def test_kpi_date_filter(env):
    dataset(env)
    today = utcnow().date()
    inside = env.client.get("/api/reports/kpis", params={"from": today.isoformat(), "to": today.isoformat()}, headers=HANA).json()
    assert inside["totals"]["projects"] == 5
    outside = env.client.get("/api/reports/kpis", params={"to": (today - timedelta(days=1)).isoformat()}, headers=HANA).json()
    assert outside["totals"]["projects"] == 0 and outside["totals"]["unassigned"] == 0


# ---------- CXO update ----------

def test_cxo_rows_columns_and_numbering(env):
    dataset(env)
    body = env.client.get("/api/reports/cxo", headers=HANA).json()
    assert body["scope"] == "all" and body["demand"] is None
    assert [r["project_no"] for r in body["rows"]] == [1, 2, 3, 4, 5]  # the unassigned request is not a project
    assert set(body["rows"][0]) == {"request_id", "project_no", "demand", "request_name", "description", "status", "status_label"}
    first = body["rows"][0]
    assert first.pop("request_id") > 0
    assert first == {"project_no": 1, "demand": "ETISALAT", "request_name": "Payroll access",
                     "description": "About Payroll access", "status": "completed", "status_label": "Completed"}


def test_cxo_filters(env):
    dataset(env)
    done = env.client.get("/api/reports/cxo", params={"scope": "completed"}, headers=HANA).json()["rows"]
    assert [r["request_name"] for r in done] == ["Payroll access", "Audit export"]
    open_ = env.client.get("/api/reports/cxo", params={"scope": "uncompleted"}, headers=HANA).json()["rows"]
    assert [r["request_name"] for r in open_] == ["CRM link", "Ledger sync"]
    sp = env.client.get("/api/reports/cxo", params={"demand_id": demand_id(env, "superpay")}, headers=HANA).json()
    assert sp["demand"] == "superpay" and [r["project_no"] for r in sp["rows"]] == [2, 4, 5]
    both = env.client.get("/api/reports/cxo", params={"demand_id": demand_id(env, "superpay"), "scope": "completed"}, headers=HANA).json()
    assert [r["request_name"] for r in both["rows"]] == ["Audit export"]
    assert env.client.get("/api/reports/cxo", params={"scope": "bogus"}, headers=HANA).status_code == 422


def test_cxo_csv_is_excel_friendly(env):
    dataset(env)
    r = env.client.get("/api/reports/cxo", params={"format": "csv"}, headers=HANA)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"].startswith('attachment; filename="cxo-update-') and r.headers["content-disposition"].endswith('.csv"')
    assert r.content.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM so Excel opens it correctly
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0] == ["Project ID", "DEMAND", "Request name", "Description", "Status"]
    assert rows[1] == ["1", "ETISALAT", "Payroll access", "About Payroll access", "Completed"]
    assert len(rows) == 6  # header + 5 projects


def test_cxo_csv_blocks_spreadsheet_formula_injection(env):
    nasty = "=HYPERLINK(\"http://evil.example\",\"click\")"
    rid = make(env, nasty, "spoc-sara")
    env.client.patch(f"/api/requests/{rid}/project", json={"description": "+SUM(A1:A9)"}, headers=HANA)
    text = env.client.get("/api/reports/cxo", params={"format": "csv"}, headers=HANA).content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[1][2].startswith("'=") and rows[1][3].startswith("'+")
    assert not any(cell.startswith(("=", "+", "-", "@")) for row in rows for cell in row)


def test_cxo_csv_keeps_commas_quotes_and_unicode(env):
    rid = make(env, 'Rule "A", then B', "spoc-sara")
    env.client.patch(f"/api/requests/{rid}/project", json={"description": "Zone Ù، café, line one"}, headers=HANA)
    rows = list(csv.reader(io.StringIO(env.client.get("/api/reports/cxo", params={"format": "csv"}, headers=HANA).content.decode("utf-8-sig"))))
    assert rows[1][2] == 'Rule "A", then B' and rows[1][3] == "Zone Ù، café, line one"


def names(env, who, **params):
    r = env.client.get("/api/reports/cxo", params=params, headers=who)
    assert r.status_code == 200, r.text
    return [row["request_name"] for row in r.json()["rows"]]


def test_kpis_need_staff_access(env):
    dataset(env)
    for who in (ALICE, bearer("employee")):  # requesters have no statistics
        assert env.client.get("/api/reports/kpis", headers=who).status_code == 403
    for who in (DINA, ELI, SARA, ZOE, OMAR, HANA):  # everyone else gets their own slice
        assert env.client.get("/api/reports/kpis", headers=who).status_code == 200


def kpis_of(env, who, **params):
    r = env.client.get("/api/reports/kpis", params=params, headers=who)
    assert r.status_code == 200, r.text
    return r.json()


def test_manager_kpis_still_cover_everything(env):
    dataset(env)
    k = kpis_of(env, HANA)
    assert k["scope"] == "all" and k["scope_label"] == "All projects" and k["totals"]["projects"] == 5


def test_demand_manager_sees_only_their_demand_type(env):
    dataset(env)
    k = kpis_of(env, DINA)  # ETISALAT: Payroll access (completed) and Billing feed (closed)
    assert k["scope"] == "demand" and k["scope_label"] == "ETISALAT"
    assert k["totals"] == {"projects": 2, "completed": 1, "uncompleted": 0, "closed": 1, "unassigned": 1}
    assert [d["demand"] for d in k["by_demand"]] == ["ETISALAT"]  # superpay's numbers never appear
    assert {s["key"]: s["count"] for s in k["statuses"]}["completed"] == 1
    # The team is the demand type: the workload lists its people and nobody from another type.
    people = {w["name"] for w in k["spoc_workload"]}
    assert "Sara Hassan" in people and "Omar Khaled" in people and "Zoe Nabil" not in people

    e = kpis_of(env, ELI)  # superpay: CRM link, Ledger sync, Audit export
    assert e["scope_label"] == "superpay"
    assert e["totals"] == {"projects": 3, "completed": 1, "uncompleted": 2, "closed": 0, "unassigned": 1}
    assert [d["demand"] for d in e["by_demand"]] == ["superpay"]
    work = {w["name"]: w for w in e["spoc_workload"]}
    assert (work["Zoe Nabil"]["open"], work["Zoe Nabil"]["completed"]) == (2, 1) and "Sara Hassan" not in work


def test_spoc_sees_only_their_own_projects(env):
    dataset(env)
    k = kpis_of(env, SARA)
    assert k["scope"] == "self" and k["scope_label"] == "Sara Hassan"
    assert k["totals"] == {"projects": 1, "completed": 1, "uncompleted": 0, "closed": 0, "unassigned": None}
    assert k["spoc_workload"] == []  # a SPOC's own figures are the totals, not a team table
    assert [d["demand"] for d in k["by_demand"]] == ["ETISALAT"]

    z = kpis_of(env, ZOE)
    assert z["totals"] == {"projects": 3, "completed": 1, "uncompleted": 2, "closed": 0, "unassigned": None}
    assert z["sla"]["completed_total"] == 1

    empty = kpis_of(env, bearer("mona"))  # a SPOC with nothing assigned
    assert empty["totals"] == {"projects": 0, "completed": 0, "uncompleted": 0, "closed": 0, "unassigned": None}
    assert empty["sla"]["within_sla_pct"] is None and empty["by_demand"] == []


def test_held_projects_stay_in_the_demand_figures_but_leave_the_spoc(env):
    ids = dataset(env)
    with env.Session() as db:  # what the auto-hold does: unassign the SPOC, status On hold
        p4 = db.get(ServiceRequest, ids["p4"])
        p4.assigned_spoc_id, p4.status = None, wf.ON_HOLD
        db.commit()
    assert kpis_of(env, ELI)["totals"]["projects"] == 3  # still a superpay project
    assert kpis_of(env, ZOE)["totals"]["projects"] == 2  # no longer assigned to Zoe


def test_demand_manager_without_a_type_has_empty_figures(env):
    dataset(env)
    with env.Session() as db:
        db.query(Staff).filter(Staff.user_id == "dm-dina").update({"demand_id": None})
        db.commit()
    k = kpis_of(env, DINA)
    assert k["scope_label"] == "No demand type yet" and k["totals"]["projects"] == 0 and k["by_demand"] == []


def test_stats_date_filter_applies_to_each_slice(env):
    dataset(env)
    long_ago = (utcnow().date() - timedelta(days=1)).isoformat()
    assert kpis_of(env, DINA, to=long_ago)["totals"] == {"projects": 0, "completed": 0, "uncompleted": 0, "closed": 0, "unassigned": 0}
    assert kpis_of(env, SARA, to=long_ago)["totals"]["projects"] == 0


def test_trends_follow_the_same_slice(env):
    dataset(env)

    def this_week(who):
        r = env.client.get("/api/reports/trends", params={"weeks": 4}, headers=who)
        assert r.status_code == 200, r.text
        return r.json()["weeks"][-1]

    assert (this_week(HANA)["created"], this_week(HANA)["completed"]) == (6, 2)  # everything, incl. the unassigned one
    assert (this_week(DINA)["created"], this_week(DINA)["completed"]) == (2, 1)  # ETISALAT only
    assert (this_week(ELI)["created"], this_week(ELI)["completed"]) == (3, 1)  # superpay only
    assert (this_week(SARA)["created"], this_week(SARA)["completed"]) == (1, 1)  # Sara's own
    assert (this_week(bearer("mona"))["created"], this_week(bearer("mona"))["completed"]) == (0, 0)


def test_cxo_is_scoped_to_each_role(env):
    dataset(env)
    everything = ["Payroll access", "CRM link", "Billing feed", "Ledger sync", "Audit export"]
    assert names(env, HANA) == everything
    # A demand manager sees their own Demand's projects (their team's work).
    assert names(env, DINA) == ["Payroll access", "Billing feed"]
    assert names(env, ELI) == ["CRM link", "Ledger sync", "Audit export"]
    # A SPOC sees only what is assigned to them.
    assert names(env, SARA) == ["Payroll access"]
    assert names(env, OMAR) == ["Billing feed"]
    assert names(env, ZOE) == ["CRM link", "Ledger sync", "Audit export"]
    assert names(env, bearer("mona")) == []
    # Requesters have no CXO; signed-out callers are refused.
    assert env.client.get("/api/reports/cxo", headers=bearer("employee")).status_code == 403
    assert env.client.get("/api/reports/cxo", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_cxo_csv_is_scoped_too(env):
    dataset(env)
    rows = list(csv.reader(io.StringIO(env.client.get("/api/reports/cxo", params={"format": "csv"}, headers=SARA).content.decode("utf-8-sig"))))
    assert [r[2] for r in rows[1:]] == ["Payroll access"]
    assert len(list(csv.reader(io.StringIO(env.client.get("/api/reports/cxo", params={"format": "csv"}, headers=HANA).content.decode("utf-8-sig"))))) == 6
