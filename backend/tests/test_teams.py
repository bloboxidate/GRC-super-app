import csv
import io
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import auth, workflow as wf
from app.db import Base
from app.migrate import ensure_schema
from app.models import Account, Demand, Notification, RequestEvent, RequestMessage, ServiceRequest, Staff

from .conftest import bearer
from .test_requests import PAYLOAD
from .test_workflow import ALICE, DINA, ELI, HANA, OMAR, SARA, ZOE, assign_via_api, demand_id, staff_id, submit

UTC = timezone.utc


def assign(env, rid, who, spoc_user_id, demand=None):
    body = {"spoc_id": staff_id(env, spoc_user_id)}
    if demand:
        body["demand_id"] = demand_id(env, demand)
    return env.client.post(f"/api/requests/{rid}/assign", json=body, headers=who)


def queue_ids(env, who):
    r = env.client.get("/api/manage/queue", headers=who)
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()]


# ---------- eligibility: who can be assigned what ----------

def test_a_demand_manager_assigns_their_team_and_themselves(env):
    rid = submit(env)
    for who, uid in ((DINA, "spoc-sara"), (DINA, "dm-dina")):
        r = assign(env, rid, who, uid)
        assert r.status_code == 200, r.text
        assert r.json()["demand"]["name"] == "ETISALAT"  # picking a request sets the picker's own Demand
    other = submit(env)
    bad = assign(env, other, DINA, "spoc-zoe")  # Zoe is on Eli's team
    assert bad.status_code == 403 and "own team" in bad.json()["detail"]
    assert assign(env, other, ELI, "spoc-zoe").json()["demand"]["name"] == "superpay"


def test_a_demand_manager_cannot_use_someone_elses_demand(env):
    rid = submit(env)
    r = assign(env, rid, DINA, "spoc-sara", demand="superpay")
    assert r.status_code == 403 and "own demand type" in r.json()["detail"]


def test_manager_assignment_must_match_the_demands_team(env):
    rid = submit(env)
    wrong = assign(env, rid, HANA, "spoc-zoe", demand="ETISALAT")
    assert wrong.status_code == 422 and "not on a team that handles ETISALAT" in wrong.json()["detail"]
    assert assign(env, rid, HANA, "spoc-zoe", demand="superpay").status_code == 200
    # The manager can always take work themself, whatever the Demand.
    other = submit(env)
    assert assign(env, other, HANA, "mgr-hana", demand="superpay").status_code == 200
    # A demand manager is eligible for their own Demand only.
    third = submit(env)
    assert assign(env, third, HANA, "dm-eli", demand="ETISALAT").status_code == 422
    assert assign(env, third, HANA, "dm-dina", demand="ETISALAT").status_code == 200


def test_a_demand_without_an_owner_cannot_be_used(env):
    env.client.post("/api/demands", json={"name": "Fawry"}, headers=HANA)
    rid = submit(env)
    r = assign(env, rid, HANA, "spoc-sara", demand="Fawry")
    assert r.status_code == 422 and "no demand manager yet" in r.json()["detail"]


def test_a_demand_manager_without_a_demand_type_cannot_assign(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    cleared = env.client.patch(f"/api/users/{users['dina']['id']}", json={"demand_id": None}, headers=HANA)
    assert cleared.status_code == 200 and cleared.json()["demand"] is None
    r = assign(env, submit(env), DINA, "spoc-sara")
    assert r.status_code == 409 and "not set to a demand type" in r.json()["detail"]


# ---------- a demand type with several demand managers ----------

def add_second_demand_manager(env, username="dm-two", name="Dina Two"):
    """A second demand manager on ETISALAT; returns their account."""
    r = make_user(env, HANA, username=username, name=name, role="demand_manager", demand_id=demand_id(env, "ETISALAT"))
    assert r.status_code == 201, r.text
    return r.json()["user"]


def test_a_demand_type_is_the_team_of_all_its_demand_managers_and_spocs(env):
    add_second_demand_manager(env)
    etisalat = next(d for d in env.client.get("/api/demands", headers=HANA).json() if d["name"] == "ETISALAT")
    assert sorted(m["name"] for m in etisalat["managers"]) == ["Dina Fawzy", "Dina Two"]
    teams = {t["demand"]["name"]: t for t in env.client.get("/api/teams", headers=HANA).json()["teams"]}
    # One team per demand type: both demand managers and all three SPOCs, not "Dina's team".
    assert sorted(m["name"] for m in teams["ETISALAT"]["managers"]) == ["Dina Fawzy", "Dina Two"]
    assert sorted(m["name"] for m in teams["ETISALAT"]["members"]) == ["Mona Adel", "Omar Khaled", "Sara Hassan"]
    assert [m["name"] for m in teams["superpay"]["managers"]] == ["Eli Samir"]


def test_every_demand_manager_of_a_type_works_with_all_of_its_spocs(env):
    two = auth_header_for(env, add_second_demand_manager(env)["username"])
    # Both demand managers of ETISALAT can assign any ETISALAT SPOC, and both see every ETISALAT project.
    rid, other = submit(env), submit(env)
    assert assign(env, rid, DINA, "spoc-sara").status_code == 200
    ok = env.client.post(f"/api/requests/{other}/assign", json={"spoc_id": staff_id(env, "spoc-sara")}, headers=two)
    assert ok.status_code == 200 and ok.json()["demand"]["name"] == "ETISALAT"
    listed = lambda who: sorted(c["id"] for c in env.client.get("/api/manage/requests", headers=who).json())
    assert listed(DINA) == listed(two) == sorted([rid, other])
    assert listed(ELI) == []  # superpay's demand manager sees neither
    # ...but never another demand type's SPOC, nor the manager (a manager is not on the team).
    third = submit(env)
    for target in ("spoc-zoe", "dm-eli", "mgr-hana"):
        bad = env.client.post(f"/api/requests/{third}/assign", json={"spoc_id": staff_id(env, target)}, headers=two)
        assert bad.status_code == 403 and "own team" in bad.json()["detail"], target
    # Either demand manager may take a project themselves, or give it to the other one.
    assert env.client.post(f"/api/requests/{third}/assign", json={"spoc_id": staff_id(env, "dm-dina")}, headers=two).status_code == 200
    # The manager can give an ETISALAT project to any of the type's people.
    fourth = submit(env)
    assert assign(env, fourth, HANA, "spoc-omar", demand="ETISALAT").status_code == 200


def test_every_demand_manager_of_the_type_is_told_when_a_project_is_held(env):
    lead = add_second_demand_manager(env)
    two = auth_header_for(env, lead["username"])
    rid = submit(env)
    assign_via_api(env, rid)  # Sara, ETISALAT
    t0 = datetime(2026, 11, 15, 8, 0, tzinfo=UTC)
    with env.Session() as db:
        req = db.get(ServiceRequest, rid)
        sara = db.scalar(select(Staff).where(Staff.user_id == "spoc-sara"))
        actor = auth.User(id="spoc-sara", name="Sara", role="spoc", staff_id=sara.id)
        wf.apply_status_change(db, req, actor, "pending_input", message="Need info", now=t0)
        wf.run_scheduled_jobs(db, t0 + timedelta(days=14))
        db.commit()
    env.client.post(f"/api/requests/{rid}/messages", json={"body": "Back"}, headers=ALICE)
    kinds = lambda who: [n["kind"] for n in env.client.get("/api/notifications", headers=who).json()["items"]]
    assert "reopen" in kinds(DINA) and "reopen" in kinds(two) and "reopen" in kinds(HANA) and "reopen" not in kinds(ELI)


def auth_header_for(env, username):
    """Session header for an account created during a test (the seeded ones have fixed tokens)."""
    with env.Session() as db:
        account = db.scalar(select(Account).where(Account.username == username))
        account.must_change_password = False  # created through the API, so it starts with a temporary password
        db.commit()
        auth.create_session(db, account.user_id, token=f"t-{username}")
    return bearer(username)


# ---------- visibility: the shared queue and team boundaries ----------

def test_new_requests_are_a_shared_queue_until_someone_claims_them(env):
    rid = submit(env)
    for who in (DINA, ELI, HANA):
        assert rid in queue_ids(env, who)
        assert env.client.get(f"/api/requests/{rid}", headers=who).status_code == 200
    assert assign(env, rid, DINA, "spoc-sara").status_code == 200
    assert queue_ids(env, DINA) == [] and queue_ids(env, ELI) == []
    # Now it belongs to Dina's Demand and team: Eli can't see it any more, the manager still can.
    assert env.client.get(f"/api/requests/{rid}", headers=ELI).status_code == 404
    assert env.client.get(f"/api/requests/{rid}", headers=HANA).status_code == 200
    assert env.client.get(f"/api/requests/{rid}", headers=DINA).status_code == 200


def test_demand_managers_only_list_their_own_work(env):
    mine, theirs = submit(env), submit(env, ALICE)
    assign(env, mine, DINA, "spoc-sara")
    assign(env, theirs, ELI, "spoc-zoe")
    listed = lambda who: sorted(c["id"] for c in env.client.get("/api/manage/requests", headers=who).json())
    assert listed(DINA) == [mine] and listed(ELI) == [theirs] and listed(HANA) == sorted([mine, theirs])


def test_a_demand_manager_cannot_act_on_another_teams_project(env):
    rid = submit(env)
    assign_via_api(env, rid, "spoc-zoe")  # manager assigns Zoe (superpay)
    assert env.client.patch(f"/api/requests/{rid}/status", json={"to_status": "evaluation"}, headers=DINA).status_code == 404
    assert env.client.post(f"/api/requests/{rid}/messages", json={"body": "hi"}, headers=DINA).status_code == 404
    assert env.client.patch(f"/api/requests/{rid}/status", json={"to_status": "evaluation"}, headers=ELI).status_code == 200
    assert env.client.patch(f"/api/requests/{rid}/status", json={"to_status": "evaluation"}, headers=SARA).status_code == 404


def test_staff_list_is_the_team_for_a_demand_manager(env):
    names = lambda who: sorted(s["name"] for s in env.client.get("/api/staff", headers=who).json())
    assert names(DINA) == ["Dina Fawzy", "Mona Adel", "Omar Khaled", "Sara Hassan"]
    assert names(ELI) == ["Eli Samir", "Zoe Nabil"]
    assert len(names(HANA)) == 7  # everyone on staff: 2 demand managers, 4 SPOCs and the manager


def test_held_projects_notify_the_owner_and_manager_but_not_other_demand_managers(env):
    rid = submit(env)
    assign_via_api(env, rid)  # Sara, ETISALAT (Dina)
    t0 = datetime(2026, 11, 15, 8, 0, tzinfo=UTC)
    with env.Session() as db:
        req = db.get(ServiceRequest, rid)
        sara = db.scalar(select(Staff).where(Staff.user_id == "spoc-sara"))
        actor = auth.User(id="spoc-sara", name="Sara", role="spoc", staff_id=sara.id)
        wf.apply_status_change(db, req, actor, "pending_input", message="Need info", now=t0)
        wf.run_scheduled_jobs(db, t0 + timedelta(days=14))
        db.commit()
    env.client.post(f"/api/requests/{rid}/messages", json={"body": "Back"}, headers=ALICE)
    kinds = lambda who: [n["kind"] for n in env.client.get("/api/notifications", headers=who).json()["items"]]
    assert "reopen" in kinds(DINA) and "reopen" in kinds(HANA) and "reopen" not in kinds(ELI)
    # It stays with Dina (her Demand), not in Eli's queue.
    assert rid in queue_ids(env, DINA) and rid not in queue_ids(env, ELI)


def test_overdue_notifies_the_spoc_owner_and_manager_only(env):
    rid = submit(env)
    assign_via_api(env, rid)
    with env.Session() as db:
        wf.run_scheduled_jobs(db, datetime.now(UTC) + timedelta(days=10))
        db.commit()
    kinds = lambda who: [n["kind"] for n in env.client.get("/api/notifications", headers=who).json()["items"]]
    assert "overdue" in kinds(SARA) and "overdue" in kinds(DINA) and "overdue" in kinds(HANA)
    assert "overdue" not in kinds(ELI)


# ---------- managing teams and accounts ----------

def make_user(env, who, **fields):
    body = {"username": "newperson", "name": "New Person", "email": "new@company.example", "role": "spoc", **fields}
    return env.client.post("/api/users", json=body, headers=who)


def test_manager_creates_a_demand_manager_with_a_new_demand(env):
    r = make_user(env, HANA, role="demand_manager", new_demand_name="Fawry")
    assert r.status_code == 201, r.text
    assert r.json()["user"]["demand"]["name"] == "Fawry"
    teams = env.client.get("/api/teams", headers=HANA).json()["teams"]
    assert {t["demand"]["name"] for t in teams if t["demand"]} == {"ETISALAT", "superpay", "Fawry"}


def test_a_demand_manager_needs_exactly_one_demand_choice(env):
    free = env.client.post("/api/demands", json={"name": "Spare"}, headers=HANA).json()
    assert make_user(env, HANA, role="demand_manager").status_code == 422
    assert make_user(env, HANA, role="demand_manager", demand_id=free["id"], new_demand_name="X").status_code == 422
    taken = demand_id(env, "ETISALAT")
    # A type that already has a demand manager can take another one.
    assert make_user(env, HANA, role="demand_manager", demand_id=taken).status_code == 201
    assert make_user(env, HANA, username="another", role="demand_manager", demand_id=free["id"]).status_code == 201
    assert make_user(env, HANA, username="third", role="demand_manager", demand_id=999).status_code == 422  # no such type


def test_a_spoc_created_by_the_manager_needs_a_demand_type(env):
    assert make_user(env, HANA).status_code == 422  # no demand type chosen
    assert make_user(env, HANA, demand_id=999).status_code == 422  # no such type
    assert make_user(env, HANA, new_demand_name="Fawry").status_code == 422  # a SPOC joins a type, it doesn't make one
    ok = make_user(env, HANA, demand_id=demand_id(env, "superpay"))
    assert ok.status_code == 201 and ok.json()["user"]["demand"]["name"] == "superpay"
    teams = {t["demand"]["name"]: t for t in env.client.get("/api/teams", headers=HANA).json()["teams"]}
    assert "New Person" in [m["name"] for m in teams["superpay"]["members"]]


def test_a_demand_manager_adds_spocs_to_their_own_demand_type_only(env):
    r = make_user(env, DINA, username="spoc9")
    assert r.status_code == 201 and r.json()["user"]["demand"]["name"] == "ETISALAT"
    # They can't choose another type, make one, or create managers.
    assert make_user(env, DINA, username="spoc10", demand_id=demand_id(env, "superpay")).status_code == 403
    assert make_user(env, DINA, username="dm9", role="demand_manager", new_demand_name="Z").status_code == 403
    assert make_user(env, DINA, username="spoc11", new_demand_name="Z").status_code == 403
    # With no demand type of their own there is nowhere to put a new SPOC.
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    env.client.patch(f"/api/users/{users['dina']['id']}", json={"demand_id": None}, headers=HANA)
    assert make_user(env, DINA, username="spoc12").status_code == 422


def test_only_the_manager_changes_a_persons_demand_type(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    url = f"/api/users/{users['mona']['id']}"
    superpay = demand_id(env, "superpay")
    assert env.client.patch(url, json={"demand_id": superpay}, headers=DINA).status_code == 403
    moved = env.client.patch(url, json={"demand_id": superpay}, headers=HANA)
    assert moved.status_code == 200 and moved.json()["demand"]["name"] == "superpay"
    assert "Mona Adel" in [m["name"] for t in env.client.get("/api/teams", headers=ELI).json()["teams"] for m in t["members"]]
    assert "Mona Adel" not in [m["name"] for t in env.client.get("/api/teams", headers=DINA).json()["teams"] for m in t["members"]]
    # An explicit null takes them off every team; only demand managers and SPOCs have a type at all.
    cleared = env.client.patch(url, json={"demand_id": None}, headers=HANA)
    assert cleared.status_code == 200 and cleared.json()["demand"] is None
    assert env.client.patch(f"/api/users/{users['alice']['id']}", json={"demand_id": superpay}, headers=HANA).status_code == 422


def test_the_manager_can_change_a_spocs_demand_type_even_with_open_projects(env):
    rid = submit(env)
    assign_via_api(env, rid)  # Sara now has an open project
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    r = env.client.patch(f"/api/users/{users['sara']['id']}", json={"demand_id": demand_id(env, "superpay")}, headers=HANA)
    assert r.status_code == 200 and r.json()["demand"]["name"] == "superpay"
    # Her project stays with her, and the people who handle its type still see it.
    assert env.client.get(f"/api/requests/{rid}", headers=SARA).json()["assigned_spoc"]["name"] == "Sara Hassan"
    assert env.client.get(f"/api/requests/{rid}", headers=DINA).status_code == 200
    # Moving back works too, and a requester promoted later can be put on a type in the same call.
    back = env.client.patch(f"/api/users/{users['sara']['id']}", json={"demand_id": demand_id(env, "ETISALAT")}, headers=HANA)
    assert back.status_code == 200 and back.json()["demand"]["name"] == "ETISALAT"
    promoted = env.client.patch(f"/api/users/{users['alice']['id']}", json={"role": "spoc", "demand_id": demand_id(env, "superpay")}, headers=HANA)
    assert promoted.status_code == 200 and promoted.json()["role"] == "spoc" and promoted.json()["demand"]["name"] == "superpay"


def test_other_edits_keep_a_spocs_demand_type(env):
    """Renaming, deactivating and reactivating must never wipe the type a SPOC works for."""
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    url = f"/api/users/{users['sara']['id']}"
    for body in ({"name": "Sara H"}, {"active": False}, {"active": True}, {"role": "spoc"}, {"phone": "0100000000"}):
        r = env.client.patch(url, json=body, headers=HANA)
        assert r.status_code == 200 and r.json()["demand"]["name"] == "ETISALAT", body
    assert env.client.patch(url, json={"name": "Sara Again"}, headers=DINA).json()["demand"]["name"] == "ETISALAT"


def test_a_demand_manager_cannot_be_removed_while_the_last_of_their_type(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    url = f"/api/users/{users['eli']['id']}"
    for body in ({"active": False}, {"role": "requester"}, {"role": "spoc"}):
        r = env.client.patch(url, json=body, headers=HANA)
        assert r.status_code == 409 and "only demand manager of superpay" in r.json()["detail"], body
    # With a second demand manager on superpay the type is covered, so Eli can go (a team is the type, not a person).
    other = make_user(env, HANA, username="sp2", name="Superpay Two", role="demand_manager", demand_id=demand_id(env, "superpay"))
    assert other.status_code == 201
    assert env.client.patch(url, json={"active": False}, headers=HANA).status_code == 200


def test_the_manager_can_move_a_demand_manager_to_another_type(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    spare = env.client.post("/api/demands", json={"name": "Spare"}, headers=HANA).json()
    r = env.client.patch(f"/api/users/{users['dina']['id']}", json={"demand_id": spare["id"]}, headers=HANA)
    assert r.status_code == 200 and r.json()["demand"]["name"] == "Spare"
    demands = {d["name"]: d for d in env.client.get("/api/demands", headers=HANA).json()}
    assert demands["ETISALAT"]["managers"] == [] and [m["name"] for m in demands["Spare"]["managers"]] == ["Dina Fawzy"]
    # superpay already has Eli: Dina can join him there without taking it from him (the old one-owner rule is gone).
    joined = env.client.patch(f"/api/users/{users['dina']['id']}", json={"demand_id": demands["superpay"]["id"]}, headers=HANA)
    assert joined.status_code == 200
    after = {d["name"]: d for d in env.client.get("/api/demands", headers=HANA).json()}
    assert sorted(m["name"] for m in after["superpay"]["managers"]) == ["Dina Fawzy", "Eli Samir"]
    # Only a manager can do this, only for demand managers and SPOCs, and only to an active type.
    assert env.client.patch(f"/api/users/{users['dina']['id']}", json={"demand_id": spare["id"]}, headers=DINA).status_code == 403
    assert env.client.patch(f"/api/users/{users['alice']['id']}", json={"demand_id": spare["id"]}, headers=HANA).status_code == 422
    env.client.patch(f"/api/demands/{spare['id']}", json={"active": False}, headers=HANA)
    assert env.client.patch(f"/api/users/{users['eli']['id']}", json={"demand_id": spare["id"]}, headers=HANA).status_code == 422


def test_a_demoted_demand_manager_keeps_the_type_only_as_a_spoc(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    make_user(env, HANA, username="sp2", name="Superpay Two", role="demand_manager", demand_id=demand_id(env, "superpay"))
    as_spoc = env.client.patch(f"/api/users/{users['eli']['id']}", json={"role": "spoc"}, headers=HANA)
    assert as_spoc.status_code == 200 and as_spoc.json()["demand"]["name"] == "superpay"  # now a superpay SPOC
    gone = env.client.patch(f"/api/users/{users['eli']['id']}", json={"role": "requester"}, headers=HANA)
    assert gone.status_code == 200 and gone.json()["demand"] is None
    with env.Session() as db:
        assert db.scalar(select(Staff.demand_id).where(Staff.user_id == "dm-eli")) is None


def test_demand_managers_manage_only_their_own_teams_accounts(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    assert env.client.post(f"/api/users/{users['sara']['id']}/reset-password", headers=DINA).status_code == 200
    assert env.client.post(f"/api/users/{users['zoe']['id']}/reset-password", headers=DINA).status_code == 403
    assert env.client.patch(f"/api/users/{users['zoe']['id']}", json={"active": False}, headers=DINA).status_code == 403
    assert env.client.patch(f"/api/users/{users['omar']['id']}", json={"active": False}, headers=DINA).status_code == 200


def test_teams_endpoint_by_role(env):
    mgr = env.client.get("/api/teams", headers=HANA).json()
    assert [t["demand"]["name"] for t in mgr["teams"]] == ["ETISALAT", "superpay"]  # one team per demand type
    etisalat = mgr["teams"][0]
    assert [m["name"] for m in etisalat["managers"]] == ["Dina Fawzy"]
    assert [m["name"] for m in etisalat["members"]] == ["Mona Adel", "Omar Khaled", "Sara Hassan"]
    assert etisalat["active"] is True and etisalat["project_count"] == 0
    make_user(env, HANA, username="loose", demand_id=demand_id(env, "ETISALAT"))  # then take them off the type via the DB
    with env.Session() as db:
        db.scalar(select(Staff).where(Staff.name == "New Person")).demand_id = None
        db.commit()
    assert [m["name"] for m in env.client.get("/api/teams", headers=HANA).json()["unassigned"]] == ["New Person"]
    mine = env.client.get("/api/teams", headers=DINA).json()
    assert [t["demand"]["name"] for t in mine["teams"]] == ["ETISALAT"] and mine["unassigned"] == []
    assert env.client.get("/api/teams", headers=SARA).status_code == 403


# ---------- the weekly CXO update ----------

def test_week_bounds_run_sunday_to_saturday_in_cairo():
    for day in (date(2026, 11, 15), date(2026, 11, 18), date(2026, 11, 20), date(2026, 11, 21)):  # Sun, Wed, Fri, Sat
        sunday, saturday, start, end = wf.week_bounds(day)
        assert sunday == date(2026, 11, 15) and saturday == date(2026, 11, 21)
        assert start == datetime(2026, 11, 14, 22, 0, tzinfo=UTC)  # Sunday 00:00 Cairo (UTC+2)
        assert end == datetime(2026, 11, 21, 22, 0, tzinfo=UTC)
    assert wf.week_bounds(date(2026, 11, 22))[0] == date(2026, 11, 22)  # the next Sunday starts a new week


def retime(env, rid, when, kinds=None):
    """Move this request's events (optionally only some kinds) and messages to `when`."""
    with env.Session() as db:
        for e in db.scalars(select(RequestEvent).where(RequestEvent.request_id == rid)).all():
            if kinds is None or e.kind in kinds:
                e.created_at = when
        for m in db.scalars(select(RequestMessage).where(RequestMessage.request_id == rid)).all():
            m.created_at = when
        db.commit()


def weekly(env, who, week=None, **params):
    if week:
        params["week"] = week
    r = env.client.get("/api/reports/cxo", params=params, headers=who)
    assert r.status_code == 200, r.text
    return r.json()


def test_default_week_is_this_week_and_has_a_readable_label(env):
    rid = submit(env)
    assign_via_api(env, rid)
    body = weekly(env, HANA)
    assert [r["request_name"] for r in body["rows"]] == ["Payroll database access"]
    start, end = date.fromisoformat(body["week_start"]), date.fromisoformat(body["week_end"])
    assert start.weekday() == 6 and (end - start).days == 6  # a Sunday to the following Saturday
    assert body["week_label"].startswith("Sun ") and " - Sat " in body["week_label"] and str(end.year) in body["week_label"]


def test_old_projects_drop_out_and_return_when_their_week_is_picked(env):
    rid = submit(env)
    assign_via_api(env, rid)
    retime(env, rid, datetime(2026, 11, 3, 9, 0, tzinfo=UTC))  # everything happened in an earlier week
    assert weekly(env, HANA)["rows"] == []
    old = weekly(env, HANA, week="2026-11-04")  # any date inside that Sunday-Saturday week selects it
    assert old["week_start"] == "2026-11-01" and old["week_end"] == "2026-11-07"
    assert [r["request_name"] for r in old["rows"]] == ["Payroll database access"]
    assert weekly(env, HANA, week="2026-11-08")["rows"] == []  # the week after


def test_friday_and_saturday_belong_to_the_week_that_began_on_sunday(env):
    rid = submit(env)
    assign_via_api(env, rid)
    retime(env, rid, datetime(2026, 11, 20, 10, 0, tzinfo=UTC))  # a Friday
    assert len(weekly(env, HANA, week="2026-11-15")["rows"]) == 1
    retime(env, rid, datetime(2026, 11, 21, 21, 30, tzinfo=UTC))  # Saturday 23:30 in Cairo
    assert len(weekly(env, HANA, week="2026-11-15")["rows"]) == 1 and weekly(env, HANA, week="2026-11-22")["rows"] == []
    retime(env, rid, datetime(2026, 11, 21, 22, 30, tzinfo=UTC))  # Sunday 00:30 in Cairo: next week
    assert weekly(env, HANA, week="2026-11-15")["rows"] == [] and len(weekly(env, HANA, week="2026-11-22")["rows"]) == 1


def test_only_real_actions_count_as_acted_on(env):
    rid = submit(env)
    assign_via_api(env, rid)
    long_ago = datetime(2026, 10, 1, 9, 0, tzinfo=UTC)
    retime(env, rid, long_ago)
    week = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
    # Only system noise this week: reminders, overdue flags, SLA restarts.
    with env.Session() as db:
        for kind in ("reminder_sent", "sla_overdue", "sla_restarted"):
            db.add(RequestEvent(request_id=rid, kind=kind, actor_id="system", actor_name="System", created_at=week))
        db.commit()
    assert weekly(env, HANA, week="2026-11-18")["rows"] == []
    # Each real action, on its own, brings the project back.
    for kind in ("status_changed", "auto_hold", "assigned", "project_updated", "reopen_requested"):
        with env.Session() as db:
            ev = RequestEvent(request_id=rid, kind=kind, actor_id="x", actor_name="X", created_at=week)
            db.add(ev)
            db.commit()
            ev_id = ev.id
        assert len(weekly(env, HANA, week="2026-11-18")["rows"]) == 1, kind
        with env.Session() as db:
            db.delete(db.get(RequestEvent, ev_id))
            db.commit()
        assert weekly(env, HANA, week="2026-11-18")["rows"] == []
    # A message from either side counts.
    with env.Session() as db:
        db.add(RequestMessage(request_id=rid, author_id="alice", author_name="alice", author_role="requester",
                              body="Any news?", created_at=week))
        db.commit()
    assert len(weekly(env, HANA, week="2026-11-18")["rows"]) == 1


def test_unassigned_requests_never_appear(env):
    rid = submit(env)  # not a project yet
    retime(env, rid, datetime.now(UTC))
    assert weekly(env, HANA)["rows"] == []


def test_each_role_gets_only_its_own_slice_of_the_week(env):
    a, b, c = submit(env), submit(env, ALICE), submit(env)
    assign_via_api(env, a, "spoc-sara")
    assign_via_api(env, b, "spoc-omar")
    assign_via_api(env, c, "spoc-zoe")
    names = lambda who, **kw: sorted(r["project_no"] for r in weekly(env, who, **kw)["rows"])
    assert names(HANA) == [1, 2, 3] and names(DINA) == [1, 2] and names(ELI) == [3]
    assert names(SARA) == [1] and names(OMAR) == [2] and names(ZOE) == [3] and names(bearer("mona")) == []
    # Last week nothing happened to project 2 (retimed), so it drops out for everyone, including its SPOC.
    retime(env, b, datetime(2026, 10, 4, 9, 0, tzinfo=UTC))
    assert names(HANA) == [1, 3] and names(DINA) == [1] and names(OMAR) == []


def test_weekly_csv_and_filename_carry_the_week(env):
    rid = submit(env)
    assign_via_api(env, rid)
    retime(env, rid, datetime(2026, 11, 3, 9, 0, tzinfo=UTC))
    r = env.client.get("/api/reports/cxo", params={"format": "csv", "week": "2026-11-04"}, headers=HANA)
    assert 'filename="cxo-update-week-of-2026-11-01.csv"' in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0] == ["Project ID", "DEMAND", "Request name", "Description", "Status"] and len(rows) == 2
    empty = env.client.get("/api/reports/cxo", params={"format": "csv"}, headers=HANA).content.decode("utf-8-sig")
    assert len(list(csv.reader(io.StringIO(empty)))) == 1  # header only: nothing acted on this week


# ---------- upgrading an existing database in place ----------

def test_upgrade_adds_the_team_columns_and_keeps_every_row():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as c:  # the schema as it was before teams existed
        c.execute(text("CREATE TABLE staff (id INTEGER PRIMARY KEY, user_id VARCHAR(200) UNIQUE, name VARCHAR(200), "
                       "email VARCHAR(254), role VARCHAR(20), active BOOLEAN, created_at DATETIME)"))
        c.execute(text("CREATE TABLE demands (id INTEGER PRIMARY KEY, name VARCHAR(120) UNIQUE, active BOOLEAN)"))
        c.execute(text("INSERT INTO staff VALUES (1, 'u1', 'Khaled', 'k@x.example', 'demand_manager', 1, '2026-11-14 10:00:00')"))
        c.execute(text("INSERT INTO staff VALUES (2, 'u2', 'Hosam', 'h@x.example', 'spoc', 1, '2026-11-14 10:00:00')"))
        c.execute(text("INSERT INTO demands VALUES (1, 'ETISALAT', 1)"))
    assert ensure_schema(engine) == ["staff.demand_id"]  # teams are demand types now: no team_lead_id column is added
    assert ensure_schema(engine) == []  # idempotent
    cols = lambda t: {c["name"] for c in inspect(engine).get_columns(t)}
    assert "demand_id" in cols("staff") and "team_lead_id" not in cols("staff") and "owner_staff_id" not in cols("demands")
    with engine.connect() as c:
        assert c.execute(text("SELECT name, role, demand_id FROM staff ORDER BY id")).all() == [
            ("Khaled", "demand_manager", None), ("Hosam", "spoc", None)]
        assert c.execute(text("SELECT name FROM demands")).all() == [("ETISALAT",)]


def old_owner_database(engine):
    """A database from before demand types: each Demand has one owner in `demands.owner_staff_id`."""
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(text("DROP TABLE staff"))
        c.execute(text("DROP TABLE demands"))
        c.execute(text("CREATE TABLE demands (id INTEGER PRIMARY KEY, name VARCHAR(120) UNIQUE, active BOOLEAN, "
                       "owner_staff_id INTEGER)"))
        c.execute(text("CREATE UNIQUE INDEX ux_demands_owner_staff_id ON demands (owner_staff_id)"))
        c.execute(text("CREATE TABLE staff (id INTEGER PRIMARY KEY, user_id VARCHAR(200) UNIQUE, name VARCHAR(200), "
                       "email VARCHAR(254), role VARCHAR(20), active BOOLEAN, team_lead_id INTEGER, created_at DATETIME)"))
        c.execute(text("INSERT INTO staff VALUES (1, 'u1', 'Khaled', 'k@x.example', 'demand_manager', 1, NULL, '2026-11-14')"))
        c.execute(text("INSERT INTO staff VALUES (2, 'u2', 'Salma', 's@x.example', 'demand_manager', 1, NULL, '2026-11-14')"))
        c.execute(text("INSERT INTO staff VALUES (3, 'u3', 'Hosam', 'h@x.example', 'spoc', 1, 1, '2026-11-14')"))
        c.execute(text("INSERT INTO demands VALUES (1, 'ETISALAT', 1, 1)"))
        c.execute(text("INSERT INTO demands VALUES (2, 'superpay', 1, 2)"))


def test_upgrade_gives_owners_and_their_spocs_a_demand_type_once():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    old_owner_database(engine)
    changes = ensure_schema(engine)
    assert "staff.demand_id" in changes and "demand owners copied to staff.demand_id" in changes
    assert "spoc teams copied to staff.demand_id" in changes
    with engine.connect() as c:
        # Each owner takes their Demand; Hosam, who reported to Khaled, takes Khaled's type (the order matters).
        assert c.execute(text("SELECT name, demand_id FROM staff ORDER BY id")).all() == [
            ("Khaled", 1), ("Salma", 2), ("Hosam", 1)]
    # The manager later puts Salma on ETISALAT too, takes Khaled off it and moves Hosam: a restart must not undo that.
    with engine.begin() as c:
        c.execute(text("UPDATE staff SET demand_id = 1 WHERE name = 'Salma'"))
        c.execute(text("UPDATE staff SET demand_id = NULL WHERE name = 'Khaled'"))
        c.execute(text("UPDATE staff SET demand_id = 2 WHERE name = 'Hosam'"))
    assert ensure_schema(engine) == []
    with engine.connect() as c:
        assert c.execute(text("SELECT name, demand_id FROM staff ORDER BY id")).all() == [
            ("Khaled", None), ("Salma", 1), ("Hosam", 2)]
        # The old columns are kept, untouched, but nothing uses them.
        assert c.execute(text("SELECT name, owner_staff_id FROM demands ORDER BY id")).all() == [("ETISALAT", 1), ("superpay", 2)]
        assert c.execute(text("SELECT team_lead_id FROM staff WHERE name = 'Hosam'")).scalar() == 1
    # The upgraded database works with the application code.
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        assert {s.name: s.demand_id for s in db.scalars(select(Staff)).all()}["Salma"] == 1


def test_a_database_that_already_copied_the_owners_still_gets_its_spocs_a_type():
    """The real database was upgraded to `staff.demand_id` (owners copied, flag set) before SPOCs got a type."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    old_owner_database(engine)
    with engine.begin() as c:
        c.execute(text("ALTER TABLE staff ADD COLUMN demand_id INTEGER REFERENCES demands(id)"))
        c.execute(text("UPDATE staff SET demand_id = 1 WHERE name = 'Khaled'"))
        c.execute(text("UPDATE staff SET demand_id = 1 WHERE name = 'Salma'"))  # moved to ETISALAT by the manager
        c.execute(text("INSERT INTO app_meta (key, value) VALUES ('demand_owners_copied', '1')"))
    assert ensure_schema(engine) == ["spoc teams copied to staff.demand_id"]
    with engine.connect() as c:
        assert c.execute(text("SELECT name, demand_id FROM staff ORDER BY id")).all() == [
            ("Khaled", 1), ("Salma", 1), ("Hosam", 1)]  # Salma's own change is kept
    assert ensure_schema(engine) == []


def test_default_teams_are_seeded_once_and_never_overwrite_later_changes():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        auth.seed_demands(db)
        for username, name, role in auth.INITIAL_TEAM:
            auth.create_account(db, username=username, name=name, email=f"{username}@x.example", role=role,
                                password="Seed-Passw0rd1", must_change=True)
        db.commit()
        auth.seed_teams(db)
        types = {s.name: db.get(Demand, s.demand_id).name for s in db.scalars(select(Staff).where(Staff.role == "demand_manager")).all()}
        assert types == {"Khaled Battah": "ETISALAT", "Salma Genena": "superpay"}
        hosam = db.scalar(select(Staff).where(Staff.name == "Hosam"))
        assert db.get(Demand, hosam.demand_id).name == "ETISALAT"  # an ETISALAT SPOC, not "Khaled's SPOC"
        # The manager later takes Hosam off his demand type and takes Salma off hers...
        hosam.demand_id = None
        db.scalar(select(Staff).where(Staff.name == "Salma Genena")).demand_id = None
        db.commit()
        auth.seed_teams(db)  # ...and a restart must not undo that.
        assert db.scalar(select(Staff).where(Staff.name == "Hosam")).demand_id is None
        assert db.scalar(select(Staff).where(Staff.name == "Salma Genena")).demand_id is None
