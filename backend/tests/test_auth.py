from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import auth, security
from app.main import app
from app.models import Account, AuthSession, utcnow

from .conftest import ACCOUNTS, PASSWORD, bearer


def fresh_client() -> TestClient:
    """A browser-like client with no default credentials: it keeps cookies like a browser would."""
    return TestClient(app)


def login(client: TestClient, username: str, password: str = PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def add_account(env, username: str, role: str = "requester", must_change: bool = False, password: str = PASSWORD):
    with env.Session() as db:
        auth.create_account(db, username=username, name=username.title(), email=f"{username}@company.example",
                            role=role, password=password, must_change=must_change)
        db.commit()


# ---------- password handling ----------

def test_passwords_are_hashed_and_verified():
    h = security.hash_password("Correct-horse-9")
    assert h.startswith("scrypt$") and "Correct-horse-9" not in h
    assert security.verify_password("Correct-horse-9", h)
    assert not security.verify_password("Correct-horse-8", h)
    assert not security.verify_password("anything", None)  # no such account: still false, still does the work


@pytest.mark.parametrize("pw", ["short1", "alllettersnodigit", "1234567890123"])
def test_password_policy_rejects_weak_passwords(pw):
    with pytest.raises(ValueError):
        security.check_password_policy(pw)


def test_temporary_passwords_meet_the_policy():
    for _ in range(20):
        security.check_password_policy(security.temporary_password())


# ---------- login / logout ----------

def test_login_sets_an_httponly_cookie_and_returns_the_user(env):
    c = fresh_client()
    r = login(c, "sara")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["role"] == "spoc" and body["capabilities"] == ["view_cxo", "view_stats", "work_projects"] and body["username"] == "sara"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie
    assert "spoc_session=" in cookie
    assert c.get("/api/me").json()["name"] == "Sara Hassan"  # the cookie authenticates later calls


def test_username_is_case_insensitive(env):
    assert login(fresh_client(), "  SARA ").status_code == 200


def test_wrong_password_and_unknown_user_look_the_same(env):
    a = login(fresh_client(), "sara", "Wrong-Passw0rd")
    b = login(fresh_client(), "nobody", "Wrong-Passw0rd")
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json() == {"detail": "Incorrect username or password."}


def test_inactive_account_cannot_sign_in(env):
    with env.Session() as db:
        db.scalar(select(Account).where(Account.username == "sara")).active = False
        db.commit()
    assert login(fresh_client(), "sara").status_code == 401


def test_lockout_after_five_failures_then_recovers(env):
    c = fresh_client()
    for _ in range(5):
        assert login(c, "sara", "Wrong-Passw0rd").status_code == 401
    locked = login(c, "sara")  # even the right password is refused while locked
    assert locked.status_code == 429 and "Try again" in locked.json()["detail"]
    assert login(c, "omar").status_code == 200  # other accounts are unaffected
    security.throttle.reset()
    assert login(c, "sara").status_code == 200


def test_success_clears_earlier_failures(env):
    c = fresh_client()
    for _ in range(4):
        login(c, "sara", "Wrong-Passw0rd")
    assert login(c, "sara").status_code == 200
    for _ in range(4):
        assert login(c, "sara", "Wrong-Passw0rd").status_code == 401  # a fresh count, not locked


def test_logout_revokes_the_session(env):
    c = fresh_client()
    login(c, "sara")
    assert c.get("/api/me").status_code == 200
    with env.Session() as db:
        before = len(db.scalars(select(AuthSession).where(AuthSession.user_id == "spoc-sara")).all())
    assert c.post("/api/auth/logout").status_code == 204
    assert c.get("/api/me").status_code == 401
    with env.Session() as db:  # the server-side session row is deleted, not just the cookie
        assert len(db.scalars(select(AuthSession).where(AuthSession.user_id == "spoc-sara")).all()) == before - 1


def test_logout_invalidates_a_copied_token(env):
    c = fresh_client()
    login(c, "sara")
    token = c.cookies.get("spoc_session")
    c.post("/api/auth/logout")
    assert fresh_client().get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


# ---------- requests without valid credentials ----------

@pytest.mark.parametrize("path", ["/api/me", "/api/requests", "/api/spoc/board", "/api/manage/queue",
                                  "/api/users", "/api/reports/kpis", "/api/reports/trends", "/api/notifications",
                                  "/api/search?q=ab", "/api/matrix/template"])
def test_endpoints_need_a_session(env, path):
    assert fresh_client().get(path).status_code == 401


def test_bad_or_expired_tokens_are_rejected(env):
    c = fresh_client()
    assert c.get("/api/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    with env.Session() as db:
        auth.create_session(db, "spoc-sara", now=utcnow() - timedelta(hours=9), token="t-expired")
    r = c.get("/api/me", headers={"Authorization": "Bearer t-expired"})
    assert r.status_code == 401 and "expired" in r.json()["detail"]


def test_dev_impersonation_header_is_gone(env):
    # No credentials plus the old dev header: still signed out.
    assert fresh_client().get("/api/me", headers={"X-Dev-User": "mgr-hana"}).status_code == 401
    # With the employee's session the header changes nothing.
    r = env.client.get("/api/me", headers={"X-Dev-User": "mgr-hana"})
    assert r.json()["role"] == "requester"
    assert fresh_client().get("/api/dev/personas").status_code == 404


def test_sessions_slide_forward_when_half_used(env):
    with env.Session() as db:
        auth.create_session(db, "spoc-sara", now=utcnow() - timedelta(hours=6), token="t-old-ish")
    assert fresh_client().get("/api/me", headers={"Authorization": "Bearer t-old-ish"}).status_code == 200
    with env.Session() as db:
        row = db.scalar(select(AuthSession).where(AuthSession.token_hash == security.token_hash("t-old-ish")))
        assert row.expires_at.replace(tzinfo=None) > (utcnow() + timedelta(hours=7)).replace(tzinfo=None)


def test_only_the_token_hash_is_stored(env):
    with env.Session() as db:
        rows = db.scalars(select(AuthSession)).all()
        assert rows and all(len(r.token_hash) == 64 and not r.token_hash.startswith("t-") for r in rows)


# ---------- temporary password flow ----------

def test_temporary_password_must_be_changed_before_anything_else(env):
    add_account(env, "newbie", "requester", must_change=True, password="Temp-Passw0rd1")
    c = fresh_client()
    me = login(c, "newbie", "Temp-Passw0rd1").json()
    assert me["must_change_password"] is True
    assert c.get("/api/me").status_code == 200  # the UI can still see who it is
    blocked = c.get("/api/requests")
    assert blocked.status_code == 403 and "temporary password" in blocked.json()["detail"]

    assert c.post("/api/auth/change-password", json={"current_password": "wrong-Passw0rd1", "new_password": "Better-Passw0rd2"}).status_code == 403
    assert c.post("/api/auth/change-password", json={"current_password": "Temp-Passw0rd1", "new_password": "weak"}).status_code == 422
    assert c.post("/api/auth/change-password", json={"current_password": "Temp-Passw0rd1", "new_password": "Temp-Passw0rd1"}).status_code == 422
    assert c.post("/api/auth/change-password", json={"current_password": "Temp-Passw0rd1", "new_password": "Better-Passw0rd2"}).status_code == 204

    assert c.get("/api/requests").status_code == 200
    assert login(fresh_client(), "newbie", "Temp-Passw0rd1").status_code == 401
    assert login(fresh_client(), "newbie", "Better-Passw0rd2").json()["must_change_password"] is False


def test_changing_the_password_signs_out_other_devices(env):
    add_account(env, "twodevices", "requester")
    laptop, phone = fresh_client(), fresh_client()
    login(laptop, "twodevices")
    login(phone, "twodevices")
    r = laptop.post("/api/auth/change-password", json={"current_password": PASSWORD, "new_password": "Another-Passw0rd3"})
    assert r.status_code == 204
    assert laptop.get("/api/me").status_code == 200
    assert phone.get("/api/me").status_code == 401


# ---------- cross-origin protection ----------

def test_cookie_requests_from_unexpected_origins_are_blocked(env):
    c = fresh_client()
    login(c, "alice")
    evil = c.post("/api/auth/logout", headers={"Origin": "http://evil.example"})
    assert evil.status_code == 403 and "origin" in evil.json()["detail"].lower()
    assert c.post("/api/auth/logout", headers={"Origin": "http://localhost:3000"}).status_code == 204
    # Bearer-token API clients are not cookie sessions, so they are not subject to the check.
    assert env.client.post("/api/auth/logout", headers={"Origin": "http://evil.example", **bearer("bob")}).status_code == 204


# ---------- RBAC matrix ----------

ROLE_OF = {name: spec[0] for name, spec in ACCOUNTS.items()}

# endpoint -> roles that may call it (everyone else must get 403)
MATRIX = [
    ("GET", "/api/spoc/board", {"spoc", "demand_manager", "manager"}),
    ("GET", "/api/spoc/requests", {"spoc", "demand_manager", "manager"}),
    ("GET", "/api/manage/queue", {"demand_manager", "manager"}),
    ("GET", "/api/manage/requests", {"demand_manager", "manager", "auditor"}),
    ("GET", "/api/staff", {"demand_manager", "manager"}),
    ("GET", "/api/holidays", {"demand_manager", "manager"}),
    ("GET", "/api/users", {"demand_manager", "manager"}),
    ("GET", "/api/demands", {"demand_manager", "manager", "auditor"}),
    ("GET", "/api/reports/kpis", {"spoc", "demand_manager", "manager", "auditor"}),  # each sees their own slice
    ("GET", "/api/reports/trends", {"spoc", "demand_manager", "manager", "auditor"}),
    ("GET", "/api/reports/cxo", {"spoc", "demand_manager", "manager", "auditor"}),
    ("GET", "/api/labels", {"spoc", "demand_manager", "manager", "auditor"}),
    ("GET", "/api/search?q=ab", {"requester", "spoc", "demand_manager", "manager", "auditor"}),
    ("GET", "/api/matrix/template", {"requester", "spoc", "demand_manager", "manager", "auditor"}),
]


@pytest.mark.parametrize("method,path,allowed", MATRIX)
def test_rbac_matrix(env, method, path, allowed):
    for username, role in ROLE_OF.items():
        r = env.client.request(method, path, headers=bearer(username))
        expected = 200 if role in allowed else 403
        assert r.status_code == expected, f"{username} ({role}) {method} {path}: got {r.status_code}, expected {expected}"


def test_capabilities_by_role(env):
    caps = {n: env.client.get("/api/me", headers=bearer(n)).json()["capabilities"] for n in ("employee", "sara", "dina", "hana", "ivy")}
    assert caps["employee"] == []
    assert caps["sara"] == ["view_cxo", "view_stats", "work_projects"]
    assert caps["dina"] == ["assign", "manage_labels", "manage_users", "set_demand", "view_cxo", "view_stats", "work_projects"]
    assert caps["ivy"] == ["audit_read", "view_cxo", "view_reports"]
    assert caps["hana"] == ["assign", "manage_all_roles", "manage_labels", "manage_users", "set_demand", "view_cxo", "view_reports", "work_projects"]
