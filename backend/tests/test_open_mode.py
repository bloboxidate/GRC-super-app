"""AUTH_MODE=open: no sign-in, development only. Each browser tab names its account in X-Dev-User."""
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def open_client(env, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "open")
    monkeypatch.setenv("APP_ENV", "dev")
    return TestClient(app)  # no Authorization header, no cookie


def as_user(client, username, path="/api/me"):
    return client.get(path, headers={"X-Dev-User": username})


def test_header_picks_the_account(open_client):
    for username, role in [("sara", "spoc"), ("dina", "demand_manager"), ("hana", "manager"), ("alice", "requester"),
                           ("ivy", "auditor")]:
        body = as_user(open_client, username).json()
        assert body["username"] == username and body["role"] == role and body["auth_mode"] == "open"


def test_username_is_case_insensitive(open_client):
    assert as_user(open_client, "SARA").json()["username"] == "sara"


def test_no_header_defaults_to_the_manager(open_client):
    assert open_client.get("/api/me").json()["role"] == "manager"


def test_default_user_can_be_configured(open_client, monkeypatch):
    monkeypatch.setenv("DEV_DEFAULT_USER", "sara")
    assert open_client.get("/api/me").json()["username"] == "sara"


def test_unknown_and_inactive_accounts_are_refused(env, open_client):
    assert as_user(open_client, "nobody").status_code == 401
    from app.models import Account
    with env.Session() as db:
        db.query(Account).filter_by(username="bob").update({"active": False})
        db.commit()
    assert as_user(open_client, "bob").status_code == 401


def test_a_temporary_password_does_not_block_anyone(env, open_client):
    from app.models import Account
    with env.Session() as db:
        db.query(Account).filter_by(username="sara").update({"must_change_password": True})
        db.commit()
    assert as_user(open_client, "sara", "/api/spoc/board").status_code == 200
    assert as_user(open_client, "sara").json()["must_change_password"] is False


def test_roles_are_still_enforced(open_client):
    assert as_user(open_client, "alice", "/api/manage/queue").status_code == 403
    assert as_user(open_client, "alice", "/api/reports/kpis").status_code == 403
    assert as_user(open_client, "sara", "/api/reports/kpis").status_code == 200  # a SPOC's own statistics
    assert as_user(open_client, "hana", "/api/reports/kpis").status_code == 200


def test_two_tabs_see_different_things(open_client):
    alice = {"X-Dev-User": "alice"}
    assert open_client.get("/api/requests", headers={"X-Dev-User": "bob"}).json() == []
    assert open_client.get("/api/requests", headers=alice).json() == []


def test_download_links_name_the_account_in_the_address(open_client):
    # Plain <a href> downloads can't send headers, so ?dev_user= carries the account.
    assert open_client.get("/api/me?dev_user=sara").json()["username"] == "sara"
    assert open_client.get("/api/me?dev_user=sara", headers={"X-Dev-User": "dina"}).json()["username"] == "dina"


def test_personas_lists_active_accounts_by_role(env, open_client):
    rows = open_client.get("/api/dev/personas").json()
    assert [r["role"] for r in rows][:2] == ["manager", "demand_manager"]
    assert {"sara", "alice", "ivy"} <= {r["username"] for r in rows}
    assert all(set(r) == {"username", "name", "role", "role_label"} for r in rows)  # nothing sensitive


def test_personas_hidden_when_signing_in_is_on(env):
    client = TestClient(app)
    assert client.get("/api/dev/personas").status_code == 404  # the suite runs AUTH_MODE=local


def test_open_mode_refuses_to_run_outside_dev(env, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "open")
    monkeypatch.setenv("APP_ENV", "production")
    client = TestClient(app)
    assert client.get("/api/me", headers={"X-Dev-User": "hana"}).status_code == 500
    assert client.get("/api/dev/personas").status_code == 404


def test_header_is_ignored_when_signing_in_is_on(env):
    client = TestClient(app)  # AUTH_MODE=local
    assert client.get("/api/me", headers={"X-Dev-User": "hana"}).status_code == 401


def test_default_mode_follows_app_env(monkeypatch):
    from app import auth
    monkeypatch.delenv("AUTH_MODE", raising=False)
    monkeypatch.setenv("APP_ENV", "dev")
    assert auth.auth_mode() == "open"
    monkeypatch.setenv("APP_ENV", "production")
    assert auth.auth_mode() == "local"
