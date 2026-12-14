import copy

import pytest

from .conftest import bearer

RULE = {
    "source_ip": "10.0.0.5",
    "source_owner": "Alice",
    "destination_ip": "192.168.1.0/24",
    "destination_owner": "Bob",
    "port": "443",
    "service": "nginx",
    "protocol": "TCP",
    "source_function": "App server",
    "destination_function": "Database",
    "business_justification": "Payroll integration",
    "technical_justification": "HTTPS API calls",
    "duration_permanent": False,
    "duration_days": 30,
    "environment": "production",
}

PAYLOAD = {
    "request_type": "firewall_access",
    "request_name": "Payroll database access",
    "requester_name": "Jane Doe",
    "requester_email": "jane.doe@company.example",
    "requester_phone": "+966 50 123 4567",
    "is_project_related": True,
    "project_assessed_by_grc": True,
    "assessment_thread": "RE: Project Falcon security assessment, 2026-10-02, GRC approved",
    "hardening_va_passed": True,
    "hardening_va_comment": None,
    "kaspersky_status": "installed_functional",
    "rules": [RULE],
}


def payload(**changes):
    p = copy.deepcopy(PAYLOAD)
    p.update(changes)
    return p


def test_create_and_fetch_with_multiple_rules(client):
    second = {**RULE, "port": "8000-8100", "protocol": "UDP", "duration_permanent": True, "duration_days": None}
    r = client.post("/api/requests", json=payload(rules=[RULE, second]))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["request_ref"].startswith("SR-") and body["request_ref"].endswith("0001")
    assert body["request_name"] == "Payroll database access"
    assert body["project_no"] is None and body["demand"] is None and body["has_description"] is False
    assert body["status"] == "initiation" and body["status_label"] == "Initiation"
    assert body["assigned_spoc"] is None and body["sla"]["state"] == "not_started"
    assert body["created_at"].endswith(("Z", "+00:00"))
    # Requester details come from the form; the logged-in account is recorded separately.
    assert body["requester_name"] == "Jane Doe"
    assert body["requester_email"] == "jane.doe@company.example"
    assert body["requester_phone"] == "+966 50 123 4567"
    assert body["submitted_by_name"] == "Dev User"
    assert body["kaspersky_status"] == "installed_functional"
    assert len(body["firewall_rules"]) == 2
    assert body["firewall_rules"][1]["duration_days"] is None

    got = client.get(f"/api/requests/{body['id']}")
    assert got.status_code == 200 and got.json()["assessment_thread"].startswith("RE: Project Falcon")

    assert [x["id"] for x in client.get("/api/requests").json()] == [body["id"]]


def test_request_refs_increment(client):
    a = client.post("/api/requests", json=payload()).json()
    b = client.post("/api/requests", json=payload()).json()
    assert a["request_ref"] != b["request_ref"] and b["request_ref"].endswith("0002")


@pytest.mark.parametrize(
    "changes",
    [
        {"rules": []},
        {"assessment_thread": ""},
        {"assessment_thread": None},
        {"project_assessed_by_grc": None},
        {"rules": [{**RULE, "source_ip": "999.1.1.1"}]},
        {"rules": [{**RULE, "destination_ip": "not-an-ip"}]},
        {"rules": [{**RULE, "port": "70000"}]},
        {"rules": [{**RULE, "port": "9000-8000"}]},
        {"rules": [{**RULE, "port": "abc"}]},
        {"rules": [{**RULE, "duration_permanent": False, "duration_days": None}]},
        {"rules": [{**RULE, "business_justification": "  "}]},
        {"rules": [{**RULE, "environment": "staging"}]},
        {"request_type": "something_else"},
        {"requester_name": "  "},
        {"request_name": "  "},
        {"request_name": "x" * 121},
        {"requester_email": "not-an-email"},
        {"requester_email": "a@b"},
        {"requester_phone": "abc"},
        {"requester_phone": "123"},
        {"hardening_va_passed": False, "hardening_va_comment": None},
        {"hardening_va_passed": False, "hardening_va_comment": "   "},
        {"kaspersky_status": "maybe"},
        {"kaspersky_installed_functional": True, "kaspersky_status": None},
    ],
)
def test_validation_failures(client, changes):
    assert client.post("/api/requests", json=payload(**changes)).status_code == 422


def test_non_project_request_ignores_assessment_fields(client):
    r = client.post(
        "/api/requests",
        json=payload(is_project_related=False, project_assessed_by_grc=True, assessment_thread="x"),
    )
    assert r.status_code == 201
    assert r.json()["project_assessed_by_grc"] is None and r.json()["assessment_thread"] is None


def test_project_not_assessed_needs_no_thread(client):
    r = client.post(
        "/api/requests",
        json=payload(project_assessed_by_grc=False, assessment_thread=None),
    )
    assert r.status_code == 201


def test_user_cannot_read_other_users_request(client):
    created = client.post("/api/requests", json=payload(), headers=bearer("alice")).json()
    assert client.get(f"/api/requests/{created['id']}", headers=bearer("bob")).status_code == 404
    assert client.get("/api/requests", headers=bearer("bob")).json() == []
    assert client.get(f"/api/requests/{created['id']}", headers=bearer("alice")).status_code == 200


def test_hardening_failure_requires_and_keeps_comment(client):
    comment = "Server A passed; server B failed VA (open CVEs)."
    r = client.post(
        "/api/requests",
        json=payload(hardening_va_passed=False, hardening_va_comment=comment),
    )
    assert r.status_code == 201
    assert r.json()["hardening_va_passed"] is False
    assert r.json()["hardening_va_comment"] == comment


def test_hardening_comment_cleared_when_passed(client):
    r = client.post("/api/requests", json=payload(hardening_va_comment="stale text"))
    assert r.status_code == 201 and r.json()["hardening_va_comment"] is None


@pytest.mark.parametrize("status", ["installed_functional", "not_installed", "installed_not_functional"])
def test_kaspersky_statuses(client, status):
    r = client.post("/api/requests", json=payload(kaspersky_status=status))
    assert r.status_code == 201 and r.json()["kaspersky_status"] == status


def test_me_and_request_types(client):
    me = client.get("/api/me").json()
    assert me["name"] == "Dev User" and "email" in me and "phone" in me
    assert me["role"] == "requester" and me["capabilities"] == [] and me["must_change_password"] is False
    assert [t["key"] for t in client.get("/api/request-types").json()] == ["firewall_access"]
