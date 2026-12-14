"""Teams channel posts: the outbound-request guard, the queue, and delivery."""
import ipaddress
import socket
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.pool import StaticPool

from app import chat, workflow as wf
from app.migrate import ensure_schema
from app.models import ChatOutbox, ServiceRequest

from .test_workflow import ALICE, T0, assign_direct, submit

URL = "https://example.webhook.office.com/webhookb2/abc/IncomingWebhook/def"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("TEAMS_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("TEAMS_WEBHOOK_ALLOW_PRIVATE", raising=False)


def fake_resolver(*addresses):
    def resolve(host, port, type=0):
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]

    return resolve


# ---------- which addresses we will post to ----------

@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.1.2.3", "172.16.0.9", "192.168.1.1", "169.254.169.254",  # loopback, private, cloud metadata
    "0.0.0.0", "100.64.0.1", "224.0.0.1", "255.255.255.255",
    "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1",
    "::ffff:10.0.0.1", "::ffff:127.0.0.1",  # IPv4 hidden in IPv6
    "2002:0a00:0001::1",  # 6to4 wrapping 10.0.0.1
    "64:ff9b::0a00:0001",  # NAT64 wrapping 10.0.0.1
])
def test_internal_addresses_are_refused(address):
    assert chat.is_public(ipaddress.ip_address(address)) is False


@pytest.mark.parametrize("address", ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses_are_allowed(address):
    assert chat.is_public(ipaddress.ip_address(address)) is True


def test_every_resolved_address_must_be_public():
    ok = chat.resolve_public("hook.example", 443, fake_resolver("93.184.216.34", "2606:4700:4700::1111"))
    assert ok == ["2606:4700:4700::1111", "93.184.216.34"]
    # One private answer among public ones is enough to refuse (DNS tricks often mix them).
    with pytest.raises(chat.UnsafeTarget):
        chat.resolve_public("hook.example", 443, fake_resolver("93.184.216.34", "10.0.0.8"))
    with pytest.raises(chat.UnsafeTarget):
        chat.resolve_public("hook.example", 443, fake_resolver())  # resolves to nothing
    with pytest.raises(chat.UnsafeTarget):
        chat.resolve_public("10.0.0.8", 443)  # an IP literal is checked directly, no DNS involved
    with pytest.raises(chat.UnsafeTarget):
        chat.resolve_public("[::1]".strip("[]"), 443)


def test_a_resolver_failure_is_a_refusal_not_a_crash():
    def broken(host, port, type=0):
        raise socket.gaierror("no such host")

    with pytest.raises(chat.UnsafeTarget):
        chat.resolve_public("nope.example", 443, broken)


def test_private_targets_are_allowed_only_when_explicitly_enabled(monkeypatch):
    monkeypatch.setenv("TEAMS_WEBHOOK_ALLOW_PRIVATE", "1")
    assert chat.resolve_public("relay.corp.example", 443, fake_resolver("10.0.0.8")) == ["10.0.0.8"]


@pytest.mark.parametrize("url", [
    "http://hook.example/x",                 # not https
    "ftp://hook.example/x",
    "https://user:pass@hook.example/x",      # credentials in the URL
    "https:///no-host",
    "https://hook.example:99999/x",          # invalid port
    "//hook.example/x",
])
def test_bad_webhook_urls_are_refused(url):
    with pytest.raises(chat.UnsafeTarget):
        chat.check_url(url)


def test_check_url_returns_host_port_and_path():
    assert chat.check_url("https://hook.example/a/b?sig=1") == ("hook.example", 443, "/a/b?sig=1")
    assert chat.check_url("https://hook.example:8443") == ("hook.example", 8443, "/")


def test_send_refuses_before_any_connection_is_made(monkeypatch):
    def boom(*a, **k):  # pragma: no cover - must never be reached
        raise AssertionError("a connection was attempted")

    monkeypatch.setattr(chat.httpx, "Client", boom)
    with pytest.raises(chat.UnsafeTarget):
        chat.send("https://hook.example/x", {}, fake_resolver("127.0.0.1"))


def test_send_connects_to_the_checked_address_with_the_real_host_name(monkeypatch):
    seen = {}

    class FakeClient:
        def __init__(self, **kw):
            seen["init"] = kw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, headers=None, extensions=None):
            seen.update(url=url, headers=headers, extensions=extensions)

            class R:
                def raise_for_status(self):
                    return None

            return R()

    monkeypatch.setattr(chat.httpx, "Client", FakeClient)
    chat.send("https://hook.example/a?sig=1", {"x": 1}, fake_resolver("93.184.216.34"))
    assert seen["url"] == "https://93.184.216.34:443/a?sig=1"  # the checked IP, not a second DNS lookup
    assert seen["headers"]["Host"] == "hook.example" and seen["extensions"] == {"sni_hostname": "hook.example"}
    assert seen["init"]["follow_redirects"] is False

    chat.send("https://hook.example/a", {}, fake_resolver("2606:4700:4700::1111"))
    assert seen["url"] == "https://[2606:4700:4700::1111]:443/a"


# ---------- the queue ----------

def test_nothing_is_queued_unless_a_webhook_is_configured(env):
    submit(env)
    with env.Session() as db:
        assert db.scalars(select(ChatOutbox)).all() == []


def test_a_new_request_queues_one_channel_post_without_ip_addresses(env, monkeypatch):
    monkeypatch.setenv("TEAMS_WEBHOOK_URL", URL)
    rid = submit(env)
    with env.Session() as db:
        rows = db.scalars(select(ChatOutbox)).all()
        assert len(rows) == 1  # one post for the channel, however many managers were notified
        ref = db.get(ServiceRequest, rid).request_ref
        assert ref in rows[0].title and f"/requests/{rid}" in rows[0].link
        assert "10.0.0.5" not in rows[0].body and "192.168" not in rows[0].body  # no technical details


def test_at_risk_and_overdue_each_post_to_the_channel_once(env, monkeypatch):
    monkeypatch.setenv("TEAMS_WEBHOOK_URL", URL)
    rid = submit(env)
    with env.Session() as db:
        assign_direct(db, db.get(ServiceRequest, rid))
        db.commit()
        base = len(db.scalars(select(ChatOutbox)).all())
        wf.run_scheduled_jobs(db, T0 + timedelta(days=2, hours=12))
        wf.run_scheduled_jobs(db, T0 + timedelta(days=3, hours=1))
        db.commit()
        titles = [r.title for r in db.scalars(select(ChatOutbox)).all()][base:]
        assert len(titles) == 2 and "at risk" in titles[0] and "overdue" in titles[1]


def test_flush_marks_sent_rows_and_keeps_failures_for_retry(env, monkeypatch):
    monkeypatch.setenv("TEAMS_WEBHOOK_URL", URL)
    submit(env)
    sent = []
    with env.Session() as db:
        assert chat.flush_chat(db, sender=lambda url, payload: sent.append((url, payload))) == 1
        row = db.scalar(select(ChatOutbox))
        assert row.sent_at is not None and row.attempts == 1 and row.error is None
        assert sent[0][0] == URL
        card = sent[0][1]["attachments"][0]["content"]
        assert card["type"] == "AdaptiveCard" and card["actions"][0]["title"] == "Open request"
        assert chat.flush_chat(db, sender=lambda *a: sent.append(a)) == 0  # nothing left to send


def test_a_failing_webhook_is_retried_then_given_up_on(env, monkeypatch):
    monkeypatch.setenv("TEAMS_WEBHOOK_URL", URL)
    submit(env)

    def down(url, payload):
        raise chat.UnsafeTarget("example.webhook.office.com resolves to a non-public address (10.0.0.8)")

    with env.Session() as db:
        for _ in range(chat.MAX_ATTEMPTS + 3):
            chat.flush_chat(db, sender=down)
        row = db.scalar(select(ChatOutbox))
        assert row.sent_at is None and row.attempts == chat.MAX_ATTEMPTS and "non-public" in row.error


def test_flush_does_nothing_without_a_webhook(env):
    with env.Session() as db:
        assert chat.flush_chat(db, sender=lambda *a: pytest.fail("should not send")) == 0


# ---------- upgrading the real database ----------

def test_upgrade_adds_the_new_columns_and_keeps_existing_rows():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as c:  # the schema as it was before this release (teams already in place)
        c.execute(text("CREATE TABLE staff (id INTEGER PRIMARY KEY, user_id VARCHAR(200), team_lead_id INTEGER)"))
        c.execute(text("CREATE TABLE demands (id INTEGER PRIMARY KEY, name VARCHAR(120), owner_staff_id INTEGER)"))
        c.execute(text("CREATE TABLE service_requests (id INTEGER PRIMARY KEY, request_ref VARCHAR(20), status VARCHAR(30))"))
        c.execute(text("CREATE TABLE request_messages (id INTEGER PRIMARY KEY, request_id INTEGER, body TEXT)"))
        c.execute(text("INSERT INTO service_requests VALUES (1, 'SR-2026-0001', 'evaluation')"))
        c.execute(text("INSERT INTO request_messages VALUES (1, 1, 'Please confirm the ports')"))
    changes = ensure_schema(engine)
    assert changes == ["staff.demand_id", "service_requests.sla_warned_at", "request_messages.internal"]
    assert ensure_schema(engine) == []  # idempotent
    cols = lambda t: {c["name"] for c in inspect(engine).get_columns(t)}
    assert "sla_warned_at" in cols("service_requests") and "internal" in cols("request_messages")
    with engine.connect() as c:
        assert c.execute(text("SELECT request_ref, status, sla_warned_at FROM service_requests")).all() == [
            ("SR-2026-0001", "evaluation", None)]
        # Existing messages become ordinary (not internal) messages, so nothing a requester saw disappears.
        assert c.execute(text("SELECT body, internal FROM request_messages")).all() == [("Please confirm the ports", 0)]
