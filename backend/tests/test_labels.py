"""Labels (team-only tags per demand type) and the automatic close of a request that stays on hold for two weeks."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import workflow as wf
from app.models import Label, ServiceRequest

from .conftest import bearer
from .test_requests import PAYLOAD
from .test_workflow import (ALICE, DINA, ELI, HANA, OMAR, SARA, T0, ZOE, assign_direct, assign_via_api, demand_id,
                            submit)

IVY = bearer("ivy")


def make_label(env, name, who=DINA, **extra) -> dict:
    r = env.client.post("/api/labels", json={"name": name, **extra}, headers=who)
    assert r.status_code == 201, r.text
    return r.json()


def put_labels(env, rid, ids, who=SARA):
    return env.client.put(f"/api/requests/{rid}/labels", json={"label_ids": ids}, headers=who)


def project(env) -> int:
    """A request assigned to Sara (ETISALAT)."""
    rid = submit(env)
    assign_via_api(env, rid)
    return rid


# ---------- creating, renaming, deactivating ----------

def test_a_demand_manager_creates_labels_for_their_own_type(env):
    label = make_label(env, "PCI")
    assert label["demand"]["name"] == "ETISALAT" and label["active"] is True and label["request_count"] == 0
    assert make_label(env, "  Vendor    access ")["name"] == "Vendor access"  # whitespace is tidied


def test_names_are_unique_per_type_ignoring_case_but_not_across_types(env):
    make_label(env, "PCI")
    assert env.client.post("/api/labels", json={"name": "pci"}, headers=DINA).status_code == 409
    assert make_label(env, "PCI", who=ELI)["demand"]["name"] == "superpay"  # another type may reuse the name


def test_only_demand_managers_and_the_manager_create_labels(env):
    for who in (SARA, IVY, ALICE):
        assert env.client.post("/api/labels", json={"name": "X"}, headers=who).status_code == 403


def test_a_demand_manager_cannot_create_for_another_type(env):
    other = demand_id(env, "superpay")
    assert env.client.post("/api/labels", json={"name": "X", "demand_id": other}, headers=DINA).status_code == 403


def test_the_manager_must_name_the_type(env):
    assert env.client.post("/api/labels", json={"name": "X"}, headers=HANA).status_code == 422
    made = make_label(env, "X", who=HANA, demand_id=demand_id(env, "superpay"))
    assert made["demand"]["name"] == "superpay"


@pytest.mark.parametrize("name", ["", "   ", "x" * 41])
def test_bad_names_are_refused(env, name):
    assert env.client.post("/api/labels", json={"name": name}, headers=DINA).status_code == 422


def test_rename_and_deactivate_stay_inside_the_type(env):
    mine, theirs = make_label(env, "PCI"), make_label(env, "Other", who=ELI)
    ok = env.client.patch(f"/api/labels/{mine['id']}", json={"name": "PCI-DSS"}, headers=DINA)
    assert ok.status_code == 200 and ok.json()["name"] == "PCI-DSS"
    assert env.client.patch(f"/api/labels/{theirs['id']}", json={"active": False}, headers=DINA).status_code == 404
    make_label(env, "Second")
    assert env.client.patch(f"/api/labels/{mine['id']}", json={"name": "second"}, headers=DINA).status_code == 409
    assert env.client.patch(f"/api/labels/{theirs['id']}", json={"active": False}, headers=HANA).status_code == 200
    assert env.client.patch(f"/api/labels/{mine['id']}", json={"active": False}, headers=SARA).status_code == 403


# ---------- listing ----------

def test_each_role_lists_the_labels_it_may_use(env):
    make_label(env, "PCI"), make_label(env, "Cloud", who=ELI)
    names = lambda who: sorted(l["name"] for l in env.client.get("/api/labels", headers=who).json())
    assert names(SARA) == ["PCI"] and names(DINA) == ["PCI"]  # their own demand type only
    assert names(ZOE) == ["Cloud"] and names(ELI) == ["Cloud"]
    assert names(HANA) == ["Cloud", "PCI"] and names(IVY) == ["Cloud", "PCI"]  # everything
    assert env.client.get("/api/labels", headers=ALICE).status_code == 403
    only = env.client.get(f"/api/labels?demand_id={demand_id(env, 'superpay')}", headers=HANA).json()
    assert [l["name"] for l in only] == ["Cloud"]
    assert env.client.get(f"/api/labels?demand_id={demand_id(env, 'superpay')}", headers=SARA).json() == []


def test_inactive_labels_are_hidden_unless_a_label_manager_asks(env):
    keep, gone = make_label(env, "Keep"), make_label(env, "Gone")
    env.client.patch(f"/api/labels/{gone['id']}", json={"active": False}, headers=DINA)
    assert [l["name"] for l in env.client.get("/api/labels", headers=SARA).json()] == ["Keep"]
    assert [l["name"] for l in env.client.get("/api/labels?include_inactive=true", headers=SARA).json()] == ["Keep"]
    both = env.client.get("/api/labels?include_inactive=true", headers=DINA).json()
    assert sorted(l["name"] for l in both) == ["Gone", "Keep"] and keep["id"] != gone["id"]


# ---------- putting labels on a request ----------

def test_a_spoc_chooses_existing_labels_with_no_limit(env):
    rid = project(env)
    ids = [make_label(env, f"Label {i:02d}")["id"] for i in range(35)]
    r = put_labels(env, rid, ids)
    assert r.status_code == 200 and len(r.json()["labels"]) == 35
    assert len(env.client.get(f"/api/requests/{rid}", headers=SARA).json()["labels"]) == 35
    assert put_labels(env, rid, []).json()["labels"] == []  # the list is replaced, so an empty one clears it


def test_card_lists_and_the_board_carry_the_labels(env):
    rid = project(env)
    a, b = make_label(env, "Bravo")["id"], make_label(env, "Alpha")["id"]
    put_labels(env, rid, [a, b])
    names = lambda cards: [l["name"] for l in cards[0]["labels"]]
    assert names(env.client.get("/api/spoc/requests", headers=SARA).json()) == ["Alpha", "Bravo"]
    assert names(env.client.get("/api/manage/requests", headers=HANA).json()) == ["Alpha", "Bravo"]
    board = env.client.get("/api/spoc/board", headers=SARA).json()["columns"]["initiation"]
    assert [l["name"] for l in board[0]["labels"]] == ["Alpha", "Bravo"]


def test_filter_by_label(env):
    first, second = project(env), project(env)
    pci = make_label(env, "PCI")["id"]
    put_labels(env, first, [pci])
    for path, who in (("/api/spoc/requests", SARA), ("/api/manage/requests", HANA)):
        got = env.client.get(f"{path}?label_id={pci}", headers=who).json()
        assert [c["id"] for c in got] == [first], path
        assert len(env.client.get(path, headers=who).json()) == 2 and second


def test_the_requester_never_sees_labels_or_the_label_events(env):
    rid = project(env)
    put_labels(env, rid, [make_label(env, "High risk")["id"]])
    assert env.client.get(f"/api/requests/{rid}", headers=ALICE).json()["labels"] == []
    assert env.client.get("/api/requests", headers=ALICE).json()[0]["labels"] == []
    assert "labels_changed" not in [e["kind"] for e in env.client.get(f"/api/requests/{rid}/events", headers=ALICE).json()]
    assert "labels_changed" in [e["kind"] for e in env.client.get(f"/api/requests/{rid}/events", headers=SARA).json()]
    assert "High risk" not in env.client.get(f"/api/search?q=High", headers=ALICE).text
    assert env.client.get(f"/api/requests/{rid}", headers=IVY).json()["labels"][0]["name"] == "High risk"  # auditors read it


def test_the_requester_cannot_set_labels(env):
    rid = project(env)
    label = make_label(env, "PCI")["id"]
    assert put_labels(env, rid, [label], who=ALICE).status_code == 403
    assert put_labels(env, rid, [label], who=IVY).status_code == 403


def test_someone_looking_at_their_own_request_is_its_requester_there(env):
    own = submit(env, headers=DINA)  # the demand manager submitted it themselves
    assign_via_api(env, own)
    label = make_label(env, "PCI")["id"]
    assert put_labels(env, own, [label], who=DINA).status_code == 403
    assert put_labels(env, own, [label], who=HANA).status_code == 200  # the manager can


def test_a_spoc_only_labels_their_own_assignments_and_other_types_cannot_see_it(env):
    rid = project(env)  # Sara's
    label = make_label(env, "PCI")["id"]
    assert put_labels(env, rid, [label], who=OMAR).status_code == 404  # not Omar's: he cannot even open it
    assert put_labels(env, rid, [label], who=ELI).status_code == 404  # another type's demand manager
    assert put_labels(env, rid, [label], who=DINA).status_code == 200  # the type's demand manager can


def test_labels_need_a_demand_type_and_must_be_of_that_type(env):
    queue = submit(env)  # still in the shared queue, no demand type yet
    label = make_label(env, "PCI")["id"]
    assert put_labels(env, queue, [label], who=DINA).status_code == 409
    rid = project(env)
    other = make_label(env, "Cloud", who=ELI)["id"]
    assert put_labels(env, rid, [other]).status_code == 422
    assert put_labels(env, rid, [999999]).status_code == 422


def test_an_inactive_label_stays_where_it_is_but_cannot_be_added(env):
    first, second = project(env), project(env)
    label = make_label(env, "Old")["id"]
    put_labels(env, first, [label])
    env.client.patch(f"/api/labels/{label}", json={"active": False}, headers=DINA)
    assert put_labels(env, first, [label]).status_code == 200  # unchanged list is fine
    assert [l["active"] for l in env.client.get(f"/api/requests/{first}", headers=SARA).json()["labels"]] == [False]
    assert put_labels(env, second, [label]).status_code == 422
    assert put_labels(env, first, []).json()["labels"] == []


def test_every_change_is_logged_and_no_change_is_not(env):
    rid = project(env)
    a, b = make_label(env, "Alpha")["id"], make_label(env, "Bravo")["id"]
    put_labels(env, rid, [a]), put_labels(env, rid, [a]), put_labels(env, rid, [b])
    notes = [e["note"] for e in env.client.get(f"/api/requests/{rid}/events", headers=SARA).json() if e["kind"] == "labels_changed"]
    assert notes == ["Added: Alpha.", "Added: Bravo. Removed: Alpha."]


def test_moving_a_request_to_another_demand_type_drops_the_old_types_labels(env):
    rid = project(env)
    put_labels(env, rid, [make_label(env, "PCI")["id"]])
    r = env.client.post(f"/api/requests/{rid}/assign", json={"spoc_id": _staff(env, "spoc-zoe"),
                                                           "demand_id": demand_id(env, "superpay")}, headers=HANA)
    assert r.status_code == 200, r.text
    assert env.client.get(f"/api/requests/{rid}", headers=HANA).json()["labels"] == []
    notes = [e["note"] for e in env.client.get(f"/api/requests/{rid}/events", headers=HANA).json() if e["kind"] == "labels_changed"]
    assert notes[-1].endswith("(the demand type changed).")


def _staff(env, user_id):
    from app.models import Staff
    with env.Session() as db:
        return db.scalar(select(Staff.id).where(Staff.user_id == user_id))


def test_a_label_change_alone_is_not_something_the_weekly_report_counts():
    from app.routers import reports
    assert "labels_changed" not in reports.ACTION_KINDS and "auto_close" in reports.ACTION_KINDS


def test_old_databases_gain_the_label_tables_and_keep_their_data(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from app.db import Base
    from app.migrate import ensure_schema
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE request_labels"))
        conn.execute(text("DROP TABLE labels"))
        conn.execute(text("INSERT INTO demands (name, active) VALUES ('ETISALAT', 1)"))
    Base.metadata.create_all(engine)  # what the app does at startup
    ensure_schema(engine)
    assert {"labels", "request_labels"} <= set(inspect(engine).get_table_names())
    with engine.connect() as conn:
        assert conn.execute(text("SELECT name FROM demands")).scalar() == "ETISALAT"


# ---------- closing a request that stays on hold ----------

def _held(env):
    """A request that the scheduler put on hold at T0 + 14 days (the requester stayed silent), and that moment."""
    rid = submit(env)
    with env.Session() as db:
        req = db.get(ServiceRequest, rid)
        sara = assign_direct(db, req)
        wf.apply_status_change(db, req, sara, "pending_input", message="Please confirm the ports", now=T0)
        db.commit()
    held_at = T0 + timedelta(days=14)
    with env.Session() as db:
        assert wf.run_scheduled_jobs(db, held_at)["holds"] == 1
        db.commit()
    return rid, held_at


def test_a_request_on_hold_for_two_weeks_is_closed_automatically(env):
    rid, held_at = _held(env)
    with env.Session() as db:
        assert wf.run_scheduled_jobs(db, held_at + timedelta(days=13, hours=23))["closed"] == 0
        db.commit()
    assert env.client.get(f"/api/requests/{rid}", headers=ALICE).json()["status"] == "on_hold"
    with env.Session() as db:
        assert wf.run_scheduled_jobs(db, held_at + timedelta(days=14))["closed"] == 1
        assert wf.run_scheduled_jobs(db, held_at + timedelta(days=20))["closed"] == 0  # once
        db.commit()
    card = env.client.get(f"/api/requests/{rid}", headers=ALICE).json()
    assert card["status"] == "closed" and card["status_label"] == "Closed" and card["assigned_spoc"] is None
    assert "closed automatically" in card["resolution_note"].lower() and card["resolved_at"] is not None
    events = env.client.get(f"/api/requests/{rid}/events", headers=ALICE).json()
    close = [e for e in events if e["kind"] == "auto_close"]
    assert len(close) == 1 and close[0]["from_status"] == "on_hold" and close[0]["to_status"] == "closed"
    assert close[0]["actor_name"] == "System"


def test_auto_close_tells_the_requester_the_previous_spoc_and_the_owners(env):
    rid, held_at = _held(env)
    with env.Session() as db:
        wf.run_scheduled_jobs(db, held_at + timedelta(days=14))
        db.commit()
    for who in (ALICE, SARA, DINA, HANA):
        kinds = [n["kind"] for n in env.client.get("/api/notifications", headers=who).json()["items"]]
        assert "closed" in kinds, who
    text = [n for n in env.client.get("/api/notifications", headers=ALICE).json()["items"] if n["kind"] == "closed"][0]
    assert "submit a new request" in text["body"]


def test_the_hold_notice_warns_that_the_request_will_close(env):
    rid, _ = _held(env)
    body = [n for n in env.client.get("/api/notifications", headers=ALICE).json()["items"] if n["kind"] == "on_hold"][0]["body"]
    assert "closed automatically" in body


def test_a_request_the_requester_replied_to_is_not_closed(env):
    """The requester asked for a new SPOC; the request now waits for the team, so the clock must not close it."""
    rid, held_at = _held(env)
    assert env.client.post(f"/api/requests/{rid}/messages", json={"body": "I am back"}, headers=ALICE).status_code == 201
    with env.Session() as db:
        assert wf.run_scheduled_jobs(db, held_at + timedelta(days=30))["closed"] == 0
        db.commit()
    assert env.client.get(f"/api/requests/{rid}", headers=ALICE).json()["status"] == "on_hold"


def test_a_closed_request_cannot_be_written_to_and_a_reassigned_one_is_not_closed(env):
    rid, held_at = _held(env)
    with env.Session() as db:
        wf.run_scheduled_jobs(db, held_at + timedelta(days=14))
        db.commit()
    assert env.client.post(f"/api/requests/{rid}/messages", json={"body": "hello?"}, headers=ALICE).status_code == 409
    other, held2 = _held(env)  # a second one, taken off hold by a new assignment before the two weeks
    sid = _staff(env, "spoc-omar")
    assert env.client.post(f"/api/requests/{other}/assign", json={"spoc_id": sid}, headers=HANA).status_code == 200
    with env.Session() as db:
        assert wf.run_scheduled_jobs(db, held2 + timedelta(days=14))["closed"] == 0
        db.commit()
    assert env.client.get(f"/api/requests/{other}", headers=ALICE).json()["status"] == "re_evaluation"


def test_the_auto_closed_project_still_appears_in_that_weeks_cxo_update(env):
    rid, held_at = _held(env)
    closed_at = held_at + timedelta(days=14)
    with env.Session() as db:
        wf.run_scheduled_jobs(db, closed_at)
        db.commit()
    rows = env.client.get("/api/reports/cxo", params={"week": closed_at.date().isoformat()}, headers=HANA).json()["rows"]
    assert [r["status"] for r in rows if r["request_id"] == rid] == ["closed"]
