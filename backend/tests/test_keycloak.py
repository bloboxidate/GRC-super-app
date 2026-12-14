"""Sign-in through Keycloak (AUTH_MODE=keycloak): token checks, role mapping and linking to local accounts.

No Keycloak server is needed: tokens are signed here with a throwaway RSA key and `keycloak.signing_key` is
replaced by that key's public half (everything else, the signature, issuer, expiry and client checks, is the real code).
"""
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from app import keycloak
from app.main import app
from app.migrate import ensure_schema
from app.models import Account, Staff

from .conftest import bearer

ISSUER = "http://localhost:8080/realms/grc"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(sub="kc-sara", username="sara", roles=("spoc",), key=KEY, **over) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER, "sub": sub, "azp": "sr-tool", "aud": "account", "iat": now, "exp": now + 300,
        "preferred_username": username, "name": over.pop("name", "Sara Hassan"), "email": f"{username}@corp.example",
        "realm_access": {"roles": ["default-roles-grc", "offline_access", *roles]},
    }
    claims.update(over)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})


def auth_header(**kw) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(**kw)}"}


@pytest.fixture(autouse=True)
def keycloak_mode(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "keycloak")
    monkeypatch.setenv("KEYCLOAK_URL", "http://localhost:8080")
    monkeypatch.setenv("KEYCLOAK_REALM", "grc")
    monkeypatch.setenv("KEYCLOAK_CLIENT_ID", "sr-tool")
    monkeypatch.delenv("KEYCLOAK_INTERNAL_URL", raising=False)
    monkeypatch.setattr(keycloak, "signing_key", lambda _token: KEY.public_key())


def me(env, **kw):
    return env.client.get("/api/me", headers=auth_header(**kw))


def staff_of(env, user_id):
    with env.Session() as db:
        return db.scalar(select(Staff).where(Staff.user_id == user_id))


# ---------- the token ----------

def test_a_valid_token_signs_in_and_links_the_existing_account(env):
    r = me(env)
    assert r.status_code == 200, r.text
    body = r.json()
    # "sara" already existed (a SPOC), so the Keycloak user becomes that account and keeps its history.
    assert body["id"] == "spoc-sara" and body["username"] == "sara" and body["role"] == "spoc"
    assert body["auth_mode"] == "keycloak" and body["must_change_password"] is False
    with env.Session() as db:
        assert db.scalar(select(Account).where(Account.username == "sara")).keycloak_sub == "kc-sara"


def test_the_second_sign_in_finds_the_account_by_sub_not_by_username(env):
    assert me(env).status_code == 200
    again = me(env, username="sara.renamed")  # renamed in Keycloak: same `sub`, same account
    assert again.status_code == 200 and again.json()["id"] == "spoc-sara"
    with env.Session() as db:
        assert db.scalar(select(Account).where(Account.username == "sara.renamed")) is None


def test_a_new_person_gets_an_account_and_is_a_requester(env):
    r = me(env, sub="kc-new", username="newbie", roles=(), name="Nora Newbie")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == "kc-new" and body["name"] == "Nora Newbie" and body["role"] == "requester"
    assert body["capabilities"] == []
    assert staff_of(env, "kc-new") is None
    # They can use the requester pages.
    assert env.client.get("/api/requests", headers=auth_header(sub="kc-new", username="newbie", roles=())).json() == []


def test_the_same_new_person_twice_makes_one_account(env):
    for _ in range(2):
        assert me(env, sub="kc-new", username="newbie", roles=()).status_code == 200
    with env.Session() as db:
        assert len(db.scalars(select(Account).where(Account.username == "newbie")).all()) == 1


@pytest.mark.parametrize("bad", [
    {"iss": "http://evil.example/realms/grc"},            # another issuer
    {"azp": "some-other-app", "aud": "account"},          # issued to a different client
    {"exp": int(time.time()) - 10},                       # expired
])
def test_bad_claims_are_refused(env, bad):
    assert me(env, **bad).status_code == 401


def test_a_token_signed_with_another_key_is_refused(env):
    assert me(env, key=OTHER_KEY).status_code == 401


def test_a_symmetric_token_cannot_pass_for_an_rsa_one(env):
    forged = jwt.encode({"iss": ISSUER, "sub": "x", "azp": "sr-tool", "exp": int(time.time()) + 300,
                         "preferred_username": "ahmed.abdelaziz", "realm_access": {"roles": ["manager"]}},
                        "secret" * 8, algorithm="HS256")
    assert env.client.get("/api/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_the_client_can_also_be_named_in_aud(env):
    assert me(env, azp="other", aud=["account", "sr-tool"]).status_code == 200


def test_no_token_or_junk_is_401_and_other_ways_in_are_ignored(env):
    anon = TestClient(app)
    assert anon.get("/api/me").status_code == 401
    assert anon.get("/api/me", headers={"Authorization": "Bearer junk"}).status_code == 401
    assert anon.get("/api/me", headers={"X-Dev-User": "ahmed"}).status_code == 401
    assert anon.get("/api/me?dev_user=hana").status_code == 401
    # A local session token (what the built-in login hands out) is not a Keycloak token.
    assert env.client.get("/api/me", headers=bearer("hana")).status_code == 401


def test_keycloak_down_is_a_503_not_a_401(env, monkeypatch):
    def unreachable(_token):
        raise jwt.PyJWKClientConnectionError("down")
    monkeypatch.setattr(keycloak, "signing_key", unreachable)
    assert me(env).status_code == 503


# ---------- roles ----------

@pytest.mark.parametrize("roles,expected", [
    ((), "requester"),
    (("requester",), "requester"),
    (("spoc",), "spoc"),
    (("demand_manager",), "demand_manager"),
    (("manager",), "manager"),
    (("auditor",), "auditor"),
    (("spoc", "manager"), "manager"),            # the strongest wins
    (("spoc", "demand_manager"), "demand_manager"),
    (("some-other-role",), "requester"),         # unknown roles grant nothing
])
def test_realm_roles_decide_the_role(env, roles, expected):
    r = me(env, sub="kc-x", username="somebody", roles=roles)
    assert r.json()["role"] == expected


def test_a_role_given_in_keycloak_overrides_the_staff_table_at_the_next_sign_in(env):
    # Sara is a SPOC in the app. Keycloak now says she is only a requester: she loses the SPOC pages at once.
    r = me(env, roles=())
    assert r.json()["role"] == "requester"
    assert env.client.get("/api/spoc/board", headers=auth_header(roles=())).status_code == 403
    assert staff_of(env, "spoc-sara").active is False


def test_a_promotion_in_keycloak_takes_effect(env):
    r = me(env, roles=("manager",))
    assert r.json()["role"] == "manager" and "manage_all_roles" in r.json()["capabilities"]
    assert env.client.get("/api/reports/kpis", headers=auth_header(roles=("manager",))).status_code == 200


def test_syncing_a_role_never_clears_the_demand_type_of_a_spoc_or_demand_manager(env):
    before = staff_of(env, "spoc-sara").demand_id
    assert before is not None
    me(env)  # SPOC in Keycloak, SPOC here: nothing to change
    assert staff_of(env, "spoc-sara").demand_id == before
    me(env, roles=("demand_manager",))  # still a role that has a type
    assert staff_of(env, "spoc-sara").demand_id == before
    me(env, roles=("spoc",))
    assert staff_of(env, "spoc-sara").demand_id == before
    me(env, roles=("manager",))  # a role without one: cleared
    assert staff_of(env, "spoc-sara").demand_id is None


def test_name_and_email_follow_keycloak(env):
    me(env, name="Sara H. Hassan")
    with env.Session() as db:
        a = db.scalar(select(Account).where(Account.user_id == "spoc-sara"))
        assert a.name == "Sara H. Hassan" and a.email == "sara@corp.example"
        assert db.scalar(select(Staff).where(Staff.user_id == "spoc-sara")).name == "Sara H. Hassan"


def test_a_deactivated_local_account_is_reactivated_because_keycloak_decides(env):
    with env.Session() as db:
        db.scalar(select(Account).where(Account.user_id == "alice")).active = False
        db.commit()
    assert me(env, sub="kc-alice", username="alice", roles=()).status_code == 200


def test_a_username_owned_by_another_keycloak_user_is_refused(env):
    assert me(env, sub="kc-bob", username="bob", roles=()).status_code == 200
    assert me(env, sub="someone-else", username="bob", roles=()).status_code == 401


def test_a_person_without_a_username_is_refused(env):
    assert me(env, preferred_username="").status_code == 401


# ---------- what the person can then do ----------

def test_requests_are_owned_by_the_linked_account(env):
    body = {
        "request_type": "firewall_access", "request_name": "Test", "requester_name": "Sara", "requester_email": "s@x.io",
        "requester_phone": "+201000000000", "is_project_related": False, "hardening_va_passed": True,
        "kaspersky_status": "installed_functional",
        "rules": [{"source_ip": "10.0.0.1", "source_owner": "a", "destination_ip": "10.0.0.2", "destination_owner": "b",
                   "port": "443", "service": "https", "protocol": "TCP", "source_function": "f", "destination_function": "g",
                   "business_justification": "b", "technical_justification": "t", "duration_permanent": True,
                   "environment": "production"}],
    }
    r = env.client.post("/api/requests", json=body, headers=auth_header(sub="kc-bob", username="bob", roles=()))
    assert r.status_code == 201, r.text
    assert r.json()["submitted_by_name"]
    # Bob's local account (history intact) sees it as his own, a different person does not.
    mine = env.client.get("/api/requests", headers=auth_header(sub="kc-bob", username="bob", roles=())).json()
    assert [x["id"] for x in mine] == [r.json()["id"]]
    other = env.client.get("/api/requests", headers=auth_header(sub="kc-alice", username="alice", roles=())).json()
    assert other == []


# ---------- the app's own login and account admin are off ----------

def test_public_config_tells_the_browser_where_the_realm_is(env):
    r = TestClient(app).get("/api/auth/config")
    assert r.status_code == 200
    assert r.json() == {"mode": "keycloak", "url": "http://localhost:8080", "realm": "grc", "client_id": "sr-tool"}


def test_public_config_in_the_other_modes_has_only_the_mode(env, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "local")
    assert TestClient(app).get("/api/auth/config").json() == {"mode": "local"}


def test_the_built_in_login_and_password_change_are_off(env):
    assert env.client.post("/api/auth/login", json={"username": "sara", "password": "x"}).status_code == 501
    r = env.client.post("/api/auth/change-password", headers=auth_header(),
                        json={"current_password": "a", "new_password": "b"})
    assert r.status_code == 501


def test_account_admin_is_done_in_keycloak_but_the_demand_type_is_still_ours(env):
    hana = auth_header(sub="kc-hana", username="hana", roles=("manager",), name="Hana Mostafa")
    with env.Session() as db:
        zoe = db.scalar(select(Account).where(Account.username == "zoe")).id
        etisalat_id = db.scalar(select(Staff).where(Staff.user_id == "spoc-sara")).demand_id

    created = env.client.post("/api/users", headers=hana, json={
        "username": "newperson", "name": "New Person", "email": "n@x.io", "role": "requester"})
    assert created.status_code == 409 and "Keycloak" in created.json()["detail"]
    assert env.client.post(f"/api/users/{zoe}/reset-password", headers=hana).status_code == 409
    for change in ({"role": "manager"}, {"active": True}, {"name": "Zed"}, {"email": "z@x.io"},
                   {"active": False, "name": "Zed"}):
        assert env.client.patch(f"/api/users/{zoe}", headers=hana, json=change).status_code == 409

    moved = env.client.patch(f"/api/users/{zoe}", headers=hana, json={"demand_id": etisalat_id})
    assert moved.status_code == 200 and moved.json()["demand"]["id"] == etisalat_id


def test_the_manager_can_take_someone_off_the_team_and_signing_in_again_brings_them_back(env):
    # Deleting a person in Keycloak sends us nothing, so the manager deactivates them here.
    hana = auth_header(sub="kc-hana", username="hana", roles=("manager",), name="Hana Mostafa")
    assert me(env).status_code == 200  # Sara has signed in, so she is linked to her Keycloak id
    with env.Session() as db:
        sara = db.scalar(select(Account).where(Account.user_id == "spoc-sara")).id
    r = env.client.patch(f"/api/users/{sara}", headers=hana, json={"active": False})
    assert r.status_code == 200 and r.json()["active"] is False
    assert staff_of(env, "spoc-sara").active is False
    # still a Keycloak user who can sign in: the next valid token reactivates her
    assert me(env).status_code == 200
    assert staff_of(env, "spoc-sara").active is True


def test_you_still_cannot_deactivate_yourself_or_the_last_manager_in_keycloak_mode(env):
    hana = auth_header(sub="kc-hana", username="hana", roles=("manager",), name="Hana Mostafa")
    env.client.get("/api/me", headers=hana)
    with env.Session() as db:
        me_id = db.scalar(select(Account).where(Account.username == "hana")).id
    assert env.client.patch(f"/api/users/{me_id}", headers=hana, json={"active": False}).status_code == 409


# ---------- the database upgrade ----------

def test_the_upgrade_adds_keycloak_sub_keeps_data_and_enforces_uniqueness():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as c:
        c.execute(text("CREATE TABLE accounts (id INTEGER PRIMARY KEY, user_id VARCHAR(200), username VARCHAR(60), "
                       "password_hash VARCHAR(300), name VARCHAR(200), email VARCHAR(254))"))
        c.execute(text("CREATE TABLE staff (id INTEGER PRIMARY KEY, user_id VARCHAR(200), role VARCHAR(20), demand_id INTEGER)"))
        c.execute(text("CREATE TABLE demands (id INTEGER PRIMARY KEY, name VARCHAR(120))"))
        c.execute(text("CREATE TABLE app_meta (key VARCHAR(100) PRIMARY KEY, value VARCHAR(500))"))
        c.execute(text("INSERT INTO accounts (user_id, username, password_hash, name, email) "
                       "VALUES ('u1', 'khaled.battah', 'hash', 'Khaled', 'k@x.io'), ('u2', 'hosam', 'hash2', 'Hosam', 'h@x.io')"))
    changes = ensure_schema(engine)
    assert "accounts.keycloak_sub" in changes
    assert "keycloak_sub" in {c["name"] for c in inspect(engine).get_columns("accounts")}
    with engine.begin() as c:
        rows = c.execute(text("SELECT username, password_hash, keycloak_sub FROM accounts ORDER BY id")).all()
        assert [tuple(r) for r in rows] == [("khaled.battah", "hash", None), ("hosam", "hash2", None)]
        c.execute(text("UPDATE accounts SET keycloak_sub = 'same' WHERE username = 'hosam'"))
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(text("UPDATE accounts SET keycloak_sub = 'same' WHERE username = 'khaled.battah'"))
    assert "accounts.keycloak_sub" not in ensure_schema(engine)  # idempotent
