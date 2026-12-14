from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models import Staff

from .conftest import PASSWORD
from .test_workflow import ALICE, DINA, ELI, HANA, OMAR, SARA, ZOE, assign_via_api, demand_id, staff_id, submit


def login(username: str, password: str = PASSWORD):
    c = TestClient(app)
    return c, c.post("/api/auth/login", json={"username": username, "password": password})


def new_user(env, who, **fields):
    body = {"username": "newperson", "name": "New Person", "email": "new@company.example", "role": "spoc", **fields}
    return env.client.post("/api/users", json=body, headers=who)


# ---------- accounts ----------

def test_manager_creates_an_account_with_a_one_time_temporary_password(env):
    r = new_user(env, HANA, role="demand_manager", new_demand_name="Fawry")
    assert r.status_code == 201, r.text
    pw = r.json()["temporary_password"]
    assert r.json()["user"]["role"] == "demand_manager" and r.json()["user"]["must_change_password"] is True
    _, resp = login("newperson", pw)
    assert resp.status_code == 200 and resp.json()["must_change_password"] is True
    # The password is not shown again anywhere.
    assert pw not in env.client.get("/api/users", headers=HANA).text


def test_demand_manager_can_create_spocs_and_requesters_only(env):
    assert new_user(env, DINA, username="spocnew", role="spoc").status_code == 201
    assert new_user(env, DINA, username="reqnew", role="requester").status_code == 201
    assert new_user(env, DINA, username="dmnew", role="demand_manager").status_code == 403
    assert new_user(env, DINA, username="mgrnew", role="manager").status_code == 403
    assert new_user(env, SARA, username="sneaky", role="spoc").status_code == 403
    assert new_user(env, ALICE, username="sneaky2", role="requester").status_code == 403


def test_account_validation_and_duplicates(env):
    etisalat = demand_id(env, "ETISALAT")
    assert new_user(env, HANA, demand_id=etisalat).status_code == 201
    assert new_user(env, HANA, demand_id=etisalat).status_code == 409  # same username
    assert new_user(env, HANA, username="NEWPERSON", demand_id=etisalat).status_code == 409  # case-insensitive
    assert new_user(env, HANA, username="a b", demand_id=etisalat).status_code == 422
    assert new_user(env, HANA, username="ab", demand_id=etisalat).status_code == 422
    assert new_user(env, HANA, username="okname", email="not-an-email", demand_id=etisalat).status_code == 422
    assert new_user(env, HANA, username="okname2", role="admin", demand_id=etisalat).status_code == 422


def test_new_staff_account_gets_the_role_and_becomes_assignable(env):
    new_user(env, HANA, username="carol", role="spoc", demand_id=demand_id(env, "ETISALAT"))
    with env.Session() as db:
        staff = db.scalar(select(Staff).where(Staff.name == "New Person"))
        assert staff.role == "spoc" and staff.active
    assert any(s["name"] == "New Person" for s in env.client.get("/api/staff", headers=DINA).json())


def test_user_list_is_sorted_by_role_and_scoped_for_demand_managers(env):
    users = env.client.get("/api/users", headers=HANA).json()
    roles = [u["role"] for u in users]
    assert roles == sorted(roles, key=["manager", "demand_manager", "spoc", "auditor", "requester"].index)
    assert {u["username"] for u in users} >= {"hana", "dina", "eli", "sara", "zoe", "employee"}
    mine = {u["username"] for u in env.client.get("/api/users", headers=DINA).json()}
    assert mine == {"dina", "sara", "omar", "mona"}  # their team and themselves, no other team, no requesters
    assert {u["username"] for u in env.client.get("/api/users", headers=ELI).json()} == {"eli", "zoe"}


def test_demand_manager_limits_when_editing_accounts(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}

    def url(name):
        return f"/api/users/{users[name]['id']}"

    assert env.client.patch(url("sara"), json={"active": False}, headers=DINA).json()["active"] is False
    assert env.client.patch(url("sara"), json={"active": True}, headers=DINA).json()["active"] is True
    assert env.client.patch(url("sara"), json={"role": "demand_manager"}, headers=DINA).status_code == 403
    assert env.client.patch(url("hana"), json={"name": "X"}, headers=DINA).status_code == 403
    assert env.client.patch(url("dina"), json={"name": "X"}, headers=DINA).status_code == 403
    assert env.client.patch(url("omar"), json={"name": "Omar K."}, headers=OMAR).status_code == 403  # a SPOC can't edit accounts


def test_role_change_updates_capabilities_and_staff(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    r = env.client.patch(f"/api/users/{users['omar']['id']}", json={"role": "demand_manager"}, headers=HANA)
    assert r.json()["role"] == "demand_manager"
    assert "assign" in env.client.get("/api/me", headers=OMAR).json()["capabilities"]
    back = env.client.patch(f"/api/users/{users['omar']['id']}", json={"role": "requester"}, headers=HANA)
    assert back.json()["role"] == "requester"
    assert env.client.get("/api/spoc/board", headers=OMAR).status_code == 403
    with env.Session() as db:
        assert db.scalar(select(Staff.active).where(Staff.user_id == "spoc-omar")) is False


def test_deactivating_an_account_blocks_sign_in_and_kills_sessions(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    assert env.client.get("/api/me", headers=OMAR).status_code == 200
    env.client.patch(f"/api/users/{users['omar']['id']}", json={"active": False}, headers=HANA)
    assert env.client.get("/api/me", headers=OMAR).status_code == 401
    assert login("omar")[1].status_code == 401
    assert all(s["name"] != "Omar Khaled" for s in env.client.get("/api/staff", headers=HANA).json() if s["active"])


def test_you_cannot_demote_or_deactivate_yourself(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    me = users["hana"]["id"]
    assert env.client.patch(f"/api/users/{me}", json={"active": False}, headers=HANA).status_code == 409
    assert env.client.patch(f"/api/users/{me}", json={"role": "spoc"}, headers=HANA).status_code == 409
    assert env.client.patch(f"/api/users/{me}", json={"name": "Hana M."}, headers=HANA).status_code == 200


def test_reset_password_issues_a_new_temporary_password_and_signs_the_user_out(env):
    users = {u["username"]: u for u in env.client.get("/api/users", headers=HANA).json()}
    r = env.client.post(f"/api/users/{users['sara']['id']}/reset-password", headers=DINA)
    assert r.status_code == 200
    assert env.client.get("/api/me", headers=SARA).status_code == 401
    assert login("sara")[1].status_code == 401  # the old password no longer works
    _, ok = login("sara", r.json()["temporary_password"])
    assert ok.status_code == 200 and ok.json()["must_change_password"] is True
    # A demand manager cannot reset a manager's password.
    assert env.client.post(f"/api/users/{users['hana']['id']}/reset-password", headers=DINA).status_code == 403


# ---------- demands ----------

def test_demands_are_seeded_and_manageable(env):
    names = [d["name"] for d in env.client.get("/api/demands", headers=HANA).json()]
    assert names == ["ETISALAT", "superpay"]
    # A demand manager sees only their own demand type, and can't add or rename Demands.
    assert [d["name"] for d in env.client.get("/api/demands", headers=DINA).json()] == ["ETISALAT"]
    assert env.client.post("/api/demands", json={"name": "Fawry"}, headers=DINA).status_code == 403
    assert env.client.post("/api/demands", json={"name": "Fawry"}, headers=HANA).status_code == 201
    assert env.client.post("/api/demands", json={"name": "fawry"}, headers=HANA).status_code == 409  # case-insensitive
    assert env.client.post("/api/demands", json={"name": "Nope"}, headers=SARA).status_code == 403
    d = next(x for x in env.client.get("/api/demands", headers=HANA).json() if x["name"] == "Fawry")
    assert d["managers"] == []
    assert env.client.patch(f"/api/demands/{d['id']}", json={"name": "FAWRY Pay"}, headers=HANA).json()["name"] == "FAWRY Pay"
    assert env.client.patch(f"/api/demands/{d['id']}", json={"name": "ETISALAT"}, headers=HANA).status_code == 409
    assert env.client.patch(f"/api/demands/{d['id']}", json={"name": "x"}, headers=DINA).status_code == 403
    etisalat = next(x for x in env.client.get("/api/demands", headers=HANA).json() if x["name"] == "ETISALAT")
    assert [m["name"] for m in etisalat["managers"]] == ["Dina Fawzy"]


def test_inactive_demand_cannot_be_used(env):
    rid = submit(env)
    d = demand_id(env, "superpay")
    env.client.patch(f"/api/demands/{d}", json={"active": False}, headers=HANA)
    with env.Session() as db:
        sara = db.scalar(select(Staff.id).where(Staff.user_id == "spoc-sara"))
    r = env.client.post(f"/api/requests/{rid}/assign", json={"spoc_id": sara, "demand_id": d}, headers=HANA)
    assert r.status_code == 422 and "Demand" in r.json()["detail"]


# ---------- projects: number, description, demand ----------

def test_project_numbers_are_sequential_and_stable(env):
    first, second = submit(env), submit(env, ALICE)
    a = assign_via_api(env, first)
    b = assign_via_api(env, second, "spoc-omar")
    assert (a["project_no"], b["project_no"]) == (1, 2)
    again = assign_via_api(env, first, "spoc-omar", describe=False)  # reassignment keeps its number
    assert again["project_no"] == 1
    third = submit(env)
    assert env.client.get(f"/api/requests/{third}", headers=ALICE).json()["project_no"] is None  # not a project yet


def test_a_description_is_required_to_leave_initiation(env):
    rid = submit(env)
    assign_via_api(env, rid, describe=False)
    move = lambda: env.client.patch(f"/api/requests/{rid}/status", json={"to_status": "evaluation"}, headers=SARA)
    blocked = move()
    assert blocked.status_code == 422 and "description" in blocked.json()["detail"]
    assert env.client.get("/api/spoc/board", headers=SARA).json()["columns"]["initiation"][0]["has_description"] is False
    assert env.client.patch(f"/api/requests/{rid}/project", json={"description": "   "}, headers=SARA).status_code == 422
    ok = env.client.patch(f"/api/requests/{rid}/project", json={"description": "Open 443 from app to db"}, headers=SARA)
    assert ok.status_code == 200 and ok.json()["project_description"] == "Open 443 from app to db"
    assert move().status_code == 200


def test_who_may_edit_the_description_and_the_demand(env):
    rid = submit(env)
    assign_via_api(env, rid, describe=False)
    url = f"/api/requests/{rid}/project"
    assert env.client.patch(url, json={"description": "x" * 501}, headers=SARA).status_code == 422
    assert env.client.patch(url, json={"description": "ok"}, headers=OMAR).status_code == 404  # not their project
    assert env.client.patch(url, json={"description": "ok"}, headers=ALICE).status_code == 403  # the requester
    superpay = demand_id(env, "superpay")
    assert env.client.patch(url, json={"demand_id": superpay}, headers=SARA).status_code == 403  # a SPOC can't
    assert env.client.patch(url, json={"demand_id": superpay}, headers=DINA).status_code == 403  # not their Demand
    # Even the manager can't move it to a Demand whose team Sara isn't on.
    moved = env.client.patch(url, json={"demand_id": superpay}, headers=HANA)
    assert moved.status_code == 422 and "Reassign" in moved.json()["detail"]
    same = env.client.patch(url, json={"demand_id": demand_id(env, "ETISALAT")}, headers=DINA)
    assert same.status_code == 200 and same.json()["demand"]["name"] == "ETISALAT"


def test_project_details_need_an_assignment_first(env):
    rid = submit(env)
    assert env.client.patch(f"/api/requests/{rid}/project", json={"description": "ok"}, headers=HANA).status_code == 409


def test_a_demand_manager_can_be_assigned_and_work_a_project(env):
    rid = submit(env)
    with env.Session() as db:
        dina = db.scalar(select(Staff.id).where(Staff.user_id == "dm-dina"))
    r = env.client.post(f"/api/requests/{rid}/assign", json={"spoc_id": dina, "demand_id": demand_id(env)}, headers=HANA)
    assert r.status_code == 200 and r.json()["assigned_spoc"]["name"] == "Dina Fawzy"
    assert env.client.patch(f"/api/requests/{rid}/project", json={"description": "Handled by Dina"}, headers=DINA).status_code == 200
    assert env.client.patch(f"/api/requests/{rid}/status", json={"to_status": "evaluation"}, headers=DINA).status_code == 200
    board = env.client.get("/api/spoc/board", headers=DINA).json()["columns"]
    assert [c["id"] for c in board["evaluation"]] == [rid]


def test_request_name_is_visible_on_cards_and_searchable(env):
    rid = submit(env)
    assign_via_api(env, rid)
    card = env.client.get("/api/spoc/board", headers=SARA).json()["columns"]["initiation"][0]
    assert card["request_name"] == "Payroll database access"
    assert env.client.get("/api/spoc/requests", params={"q": "payroll"}, headers=SARA).json()[0]["id"] == rid
    assert env.client.get("/api/requests").json() == []  # the employee did not submit it
    assert env.client.get("/api/requests", headers=ALICE).json()[0]["request_name"] == "Payroll database access"
