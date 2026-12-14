import re

import pytest

from app import attachments as store

from .conftest import bearer
from .test_workflow import ALICE, BOB, DINA, ELI, HANA, OMAR, SARA, assign_via_api, submit

IVY = bearer("ivy")
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"


@pytest.fixture(autouse=True)
def upload_root(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    return tmp_path


def upload(env, rid, name="assessment.pdf", data=PDF, headers=ALICE, kind="assessment"):
    return env.client.post(f"/api/requests/{rid}/attachments", files={"file": (name, data, "application/pdf")},
                           data={"kind": kind}, headers=headers)


def on_disk(root):
    return [p for p in root.rglob("*") if p.is_file()]


# ---------- the happy path ----------

def test_requester_uploads_lists_and_downloads(env, upload_root):
    rid = submit(env)
    r = upload(env, rid)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["original_name"] == "assessment.pdf" and body["size"] == len(PDF)
    assert body["kind"] == "assessment" and body["can_delete"] is True

    listed = env.client.get(f"/api/requests/{rid}/attachments", headers=ALICE).json()
    assert [a["id"] for a in listed] == [body["id"]]

    d = env.client.get(f"/api/requests/{rid}/attachments/{body['id']}", headers=ALICE)
    assert d.status_code == 200 and d.content == PDF
    # Always a download, never rendered in our origin.
    assert d.headers["content-type"] == "application/octet-stream"
    assert d.headers["x-content-type-options"] == "nosniff"
    assert "attachment" in d.headers["content-disposition"] and "assessment.pdf" in d.headers["content-disposition"]
    assert "sandbox" in d.headers["content-security-policy"]

    kinds = [e["kind"] for e in env.client.get(f"/api/requests/{rid}/events", headers=ALICE).json()]
    assert kinds == ["submitted", "attachment_added"]


def test_files_are_stored_under_a_random_name_never_the_clients(env, upload_root):
    rid = submit(env)
    upload(env, rid, name="../../../etc/evil.pdf")
    upload(env, rid, name="..\\..\\windows\\sneaky.pdf")
    files = on_disk(upload_root)
    assert len(files) == 2
    for f in files:
        assert re.fullmatch(r"[0-9a-f]{32}", f.name)  # nothing of the client's name
        assert upload_root in f.parents  # and nothing escaped the upload folder
    names = sorted(a["original_name"] for a in env.client.get(f"/api/requests/{rid}/attachments", headers=ALICE).json())
    assert names == ["evil.pdf", "sneaky.pdf"]  # directory parts are stripped from the display name too


def test_clean_name_removes_control_characters_and_quotes():
    assert store.clean_name('a"b\r\nc.pdf') == "abc.pdf"
    assert store.clean_name("C:\\Users\\me\\report.pdf") == "report.pdf"
    assert store.clean_name("   ") == "" and store.clean_name(None) == ""
    assert len(store.clean_name("x" * 400 + ".pdf")) <= 150 and store.clean_name("x" * 400 + ".pdf").endswith(".pdf")


# ---------- what is refused ----------

@pytest.mark.parametrize("name,data", [
    ("tool.exe", b"MZ\x90\x00"),            # type not allowed
    ("page.html", b"<script>alert(1)</script>"),
    ("vector.svg", b"<svg onload=alert(1)>"),
    ("fake.pdf", b"MZ\x90\x00 not a pdf"),   # extension says pdf, the bytes say otherwise
    ("fake.png", PDF),
    ("fake.xlsx", PDF),
    ("binary.txt", b"hello\x00world"),       # NUL byte in a "text" file
    ("empty.pdf", b""),
])
def test_bad_uploads_are_refused(env, name, data):
    rid = submit(env)
    assert upload(env, rid, name=name, data=data).status_code == 422


def test_accepted_types_with_matching_content(env):
    rid = submit(env)
    samples = {
        "mail.eml": b"From: a@b.example\r\nSubject: hi\r\n\r\nbody",
        "mail.msg": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 20,
        "shot.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 10,
        "shot.jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 10,
        "matrix.xlsx": b"PK\x03\x04" + b"\x00" * 10,
        "notes.docx": b"PK\x03\x04" + b"\x00" * 10,
        "rows.csv": b"a,b\n1,2\n",
        "notes.txt": b"plain text",
    }
    for name, data in samples.items():
        assert upload(env, rid, name=name, data=data).status_code == 201, name


def test_unknown_kind_is_refused(env):
    rid = submit(env)
    assert upload(env, rid, kind="malware").status_code == 422


def test_size_and_count_limits(env, monkeypatch):
    rid = submit(env)
    monkeypatch.setattr(store, "MAX_BYTES", 100)
    r = upload(env, rid, data=b"%PDF-" + b"x" * 200)
    assert r.status_code == 413
    monkeypatch.setattr(store, "MAX_BYTES", 10 * 1024 * 1024)
    monkeypatch.setattr(store, "MAX_FILES_PER_REQUEST", 2)
    assert upload(env, rid).status_code == 201
    assert upload(env, rid).status_code == 201
    assert upload(env, rid).status_code == 409


def test_oversized_declared_length_is_refused_before_reading(env, monkeypatch):
    rid = submit(env)
    monkeypatch.setattr(store, "MAX_BYTES", 10)
    r = env.client.post(f"/api/requests/{rid}/attachments", files={"file": ("a.pdf", PDF * 10, "application/pdf")},
                        headers=ALICE)
    assert r.status_code == 413


# ---------- who can see, add and remove ----------

def test_only_people_who_can_open_the_request_can_touch_its_files(env):
    rid = submit(env)
    att = upload(env, rid).json()["id"]
    assign_via_api(env, rid)  # Sara, under ETISALAT (Dina's team)
    url = f"/api/requests/{rid}/attachments"
    for who in (BOB, OMAR, ELI):  # another requester, a SPOC not on it, the other team's demand manager
        assert env.client.get(url, headers=who).status_code == 404
        assert env.client.get(f"{url}/{att}", headers=who).status_code == 404
        assert upload(env, rid, headers=who).status_code == 404
        assert env.client.delete(f"{url}/{att}", headers=who).status_code == 404
    for who in (ALICE, SARA, DINA, HANA, IVY):
        assert env.client.get(f"{url}/{att}", headers=who).status_code == 200


def test_the_assigned_spoc_can_add_and_remove_but_an_auditor_only_reads(env, upload_root):
    rid = submit(env)
    assign_via_api(env, rid)
    mine = upload(env, rid, name="va-report.pdf", headers=SARA, kind="va_report")
    assert mine.status_code == 201 and mine.json()["uploaded_by_name"] == "Sara Hassan"
    assert upload(env, rid, headers=IVY).status_code == 403
    assert env.client.delete(f"/api/requests/{rid}/attachments/{mine.json()['id']}", headers=IVY).status_code == 403
    listed = env.client.get(f"/api/requests/{rid}/attachments", headers=IVY).json()
    assert listed[0]["can_delete"] is False
    assert env.client.delete(f"/api/requests/{rid}/attachments/{mine.json()['id']}", headers=SARA).status_code == 204
    assert on_disk(upload_root) == []  # the file is gone from disk as well


def test_a_file_id_from_another_request_is_not_found(env):
    one, two = submit(env), submit(env)
    att = upload(env, one).json()["id"]
    assert env.client.get(f"/api/requests/{two}/attachments/{att}", headers=ALICE).status_code == 404
    assert env.client.delete(f"/api/requests/{two}/attachments/{att}", headers=ALICE).status_code == 404


def test_removing_is_logged_and_the_assigned_spoc_can_remove_the_requesters_file(env):
    rid = submit(env)
    att = upload(env, rid).json()["id"]
    assign_via_api(env, rid)
    assert env.client.delete(f"/api/requests/{rid}/attachments/{att}", headers=SARA).status_code == 204
    kinds = [e["kind"] for e in env.client.get(f"/api/requests/{rid}/events", headers=ALICE).json()]
    assert kinds == ["submitted", "attachment_added", "assigned", "project_updated", "attachment_removed"]


def test_requester_cannot_add_or_remove_files_once_the_request_is_finished(env):
    rid = submit(env)
    att = upload(env, rid).json()["id"]
    assign_via_api(env, rid)
    done = env.client.patch(f"/api/requests/{rid}/status", json={"to_status": "completed", "note": "Implemented"}, headers=SARA)
    assert done.status_code == 200, done.text
    assert upload(env, rid).status_code == 409
    assert env.client.delete(f"/api/requests/{rid}/attachments/{att}", headers=ALICE).status_code == 403
    # The team can still attach evidence, and everyone can still read.
    assert upload(env, rid, name="evidence.pdf", headers=SARA).status_code == 201
    assert env.client.get(f"/api/requests/{rid}/attachments/{att}", headers=ALICE).status_code == 200


def test_a_missing_file_on_disk_is_a_clean_404(env, upload_root):
    rid = submit(env)
    att = upload(env, rid).json()["id"]
    for f in on_disk(upload_root):
        f.unlink()
    assert env.client.get(f"/api/requests/{rid}/attachments/{att}", headers=ALICE).status_code == 404


def test_uploads_need_a_session(env):
    from fastapi.testclient import TestClient
    from app.main import app

    c = TestClient(app)
    rid = submit(env)
    assert c.get(f"/api/requests/{rid}/attachments").status_code == 401
    assert c.post(f"/api/requests/{rid}/attachments", files={"file": ("a.pdf", PDF)}).status_code == 401
