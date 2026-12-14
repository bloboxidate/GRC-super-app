import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# The suite tests the real login; the no-sign-in dev mode has its own tests (test_open_mode.py).
os.environ["AUTH_MODE"] = "local"

from app import auth, security
from app.db import Base, get_db
from app.main import app
from app.models import Demand, Staff

PASSWORD = "Test-Passw0rd!"

# scrypt is deliberately slow; use a cheap setting so seeding accounts doesn't dominate test time.
security._SCRYPT_N = 2**4
security._DUMMY_HASH = security.hash_password("not-a-real-password-0")

# username -> (role, user_id, display name). The user ids match what the tests assert on.
ACCOUNTS = {
    "employee": ("requester", "dev-user", "Dev User"),
    "alice": ("requester", "alice", "alice"),
    "bob": ("requester", "bob", "bob"),
    "sara": ("spoc", "spoc-sara", "Sara Hassan"),
    "omar": ("spoc", "spoc-omar", "Omar Khaled"),
    "mona": ("spoc", "spoc-mona", "Mona Adel"),
    "zoe": ("spoc", "spoc-zoe", "Zoe Nabil"),
    "dina": ("demand_manager", "dm-dina", "Dina Fawzy"),
    "eli": ("demand_manager", "dm-eli", "Eli Samir"),
    "hana": ("manager", "mgr-hana", "Hana Mostafa"),
    "ivy": ("auditor", "aud-ivy", "Ivy Auditor"),
}

# Two demand types, each a team of demand managers and SPOCs (a type can have more than one demand manager):
#   ETISALAT: demand manager Dina, SPOCs Sara, Omar and Mona; superpay: demand manager Eli, SPOC Zoe.
TEAMS = {"dm-dina": ("ETISALAT", ["spoc-sara", "spoc-omar", "spoc-mona"]), "dm-eli": ("superpay", ["spoc-zoe"])}


def bearer(username: str) -> dict[str, str]:
    """Authorization header for a seeded account (its session token is `t-<username>`)."""
    return {"Authorization": f"Bearer t-{username}"}


def seed_teams_for_tests(db) -> None:
    by_user = {s.user_id: s for s in db.scalars(select(Staff)).all()}
    for lead_uid, (demand_name, members) in TEAMS.items():
        lead = by_user[lead_uid]
        type_id = db.scalar(select(Demand).where(Demand.name == demand_name)).id
        lead.demand_id = type_id
        for uid in members:
            by_user[uid].demand_id = type_id  # a SPOC works for the demand type, not for one demand manager
    db.commit()


@pytest.fixture()
def env():
    security.throttle.reset()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        auth.seed_demands(db)
        for username, (role, user_id, name) in ACCOUNTS.items():
            auth.create_account(db, username=username, name=name, email=f"{username}@company.example",
                                role=role, password=PASSWORD, must_change=False, user_id=user_id)
        db.commit()
        seed_teams_for_tests(db)
        for username, (_, user_id, _) in ACCOUNTS.items():
            auth.create_session(db, user_id, token=f"t-{username}")

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    # The default client acts as the plain employee; pass headers=bearer("sara") etc. to act as someone else.
    client = TestClient(app, headers=bearer("employee"))
    yield SimpleNamespace(client=client, Session=Session)
    app.dependency_overrides.clear()


@pytest.fixture()
def client(env):
    return env.client
