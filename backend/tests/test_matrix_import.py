import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app import matrix_import as mi
from app.main import app

from .test_requests import PAYLOAD
from .test_workflow import ALICE

HEADER = ["Source IP", "Source Owner", "Destination IP", "Destination Owner", "Port", "Service", "Protocol",
          "Source Function", "Destination Function", "Business Justification", "Technical Justification",
          "Duration", "Environment"]
GOOD = ["10.10.1.25", "App team", "10.20.5.40", "DB team", "1433", "SQL Server", "tcp", "App server", "Database",
        "Billing needs customer data", "App queries the SQL listener", "30 days", "Prod"]


def csv_bytes(rows, sep=","):
    return ("\r\n".join(sep.join(r) for r in rows)).encode("utf-8")


def xlsx_bytes(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def do_import(env, name, data, mapping=None, headers=ALICE):
    form = {"mapping": json.dumps(mapping)} if mapping is not None else {}
    return env.client.post("/api/matrix/import", files={"file": (name, data)}, data=form, headers=headers)


# ---------- reading files ----------

def test_csv_columns_are_matched_by_header_and_values_normalised(env):
    r = do_import(env, "matrix.csv", csv_bytes([HEADER, GOOD]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bad_rows"] == 0 and body["errors"] == [] and body["total_rows"] == 1
    rule = body["rules"][0]
    assert rule["protocol"] == "TCP" and rule["environment"] == "production"
    assert rule["duration_permanent"] is False and rule["duration_days"] == 30 and rule["port"] == "1433"
    assert body["mapping"]["source_ip"] == 0 and body["mapping"]["environment"] == 12
    assert body["headers"][0] == "Source IP" and body["preview"] == [GOOD]


def test_excel_numbers_dates_and_permanent(env):
    # Excel hands back 443 as a number, not the text "443".
    row = GOOD[:4] + [443, "HTTPS", "TCP", "Web", "Web", "Needed", "Needed", "Permanent", "Testing"]
    body = do_import(env, "matrix.xlsx", xlsx_bytes([HEADER, row])).json()
    assert body["bad_rows"] == 0, body["errors"]
    rule = body["rules"][0]
    assert rule["port"] == "443" and rule["duration_permanent"] is True and rule["duration_days"] is None
    assert rule["environment"] == "testing"


def test_semicolon_csv_with_a_legacy_encoding(env):
    rows = [HEADER, GOOD[:4] + ["8080", "Caf\xe9 portal", "TCP", "Web", "Web", "Needed", "Needed", "7", "dev"]]
    data = ";".join(rows[0]).encode("cp1252") + b"\r\n" + ";".join(rows[1]).encode("cp1252")
    body = do_import(env, "export.csv", data).json()
    assert body["bad_rows"] == 0, body["errors"]
    assert body["rules"][0]["service"] == "Caf\xe9 portal" and body["rules"][0]["duration_days"] == 7


def test_blank_rows_are_skipped_and_row_numbers_match_the_sheet(env):
    bad = list(GOOD)
    bad[0] = "not-an-ip"
    rows = [HEADER, GOOD, [""] * 13, bad]  # sheet rows: 1 header, 2 good, 3 blank, 4 bad
    body = do_import(env, "m.xlsx", xlsx_bytes(rows)).json()
    assert body["total_rows"] == 2 and len(body["rules"]) == 1 and body["bad_rows"] == 1
    assert body["errors"] == [{"row": 4, "field": "source_ip", "message": "'not-an-ip' is not a valid IP address or CIDR"}]


def test_every_problem_in_a_row_is_reported_and_good_rows_still_come_through(env):
    bad = list(GOOD)
    bad[4], bad[6], bad[11], bad[10] = "70000", "SCTP", "soon", ""
    body = do_import(env, "m.csv", csv_bytes([HEADER, GOOD, bad])).json()
    assert len(body["rules"]) == 1 and body["bad_rows"] == 1
    by_field = {e["field"]: e["message"] for e in body["errors"]}
    assert set(by_field) == {"port", "protocol", "duration", "technical_justification"}
    assert all(e["row"] == 3 for e in body["errors"])
    assert by_field["technical_justification"] == "is required"
    assert "permanent" in by_field["duration"]


def test_remapping_columns_rereads_the_same_file(env):
    swapped = [["Where from", "Source Owner", "Where to"] + HEADER[3:], ["10.0.0.1", "App team", "10.0.0.2"] + GOOD[3:]]
    first = do_import(env, "m.csv", csv_bytes(swapped)).json()
    assert first["mapping"]["source_ip"] is None and first["bad_rows"] == 1  # the IP headers weren't recognised
    mapping = dict(first["mapping"], source_ip=0, destination_ip=2)
    again = do_import(env, "m.csv", csv_bytes(swapped), mapping=mapping).json()
    assert again["bad_rows"] == 0, again["errors"]
    assert again["rules"][0]["source_ip"] == "10.0.0.1" and again["rules"][0]["destination_ip"] == "10.0.0.2"


@pytest.mark.parametrize("mapping", [{"nope": 1}, {"source_ip": 99}, {"source_ip": -1}, {"source_ip": "0"}, [1, 2]])
def test_a_bad_mapping_is_refused(env, mapping):
    assert do_import(env, "m.csv", csv_bytes([HEADER, GOOD]), mapping=mapping).status_code == 422


def test_more_than_100_rows_keeps_the_first_100(env):
    body = do_import(env, "big.csv", csv_bytes([HEADER] + [GOOD] * 120)).json()
    assert body["too_many_rows"] is True and len(body["rules"]) == 100 and body["total_rows"] == 120


# ---------- files that are refused ----------

def test_unsupported_and_broken_files(env):
    assert do_import(env, "m.exe", b"MZ").status_code == 422
    assert do_import(env, "old.xls", b"\xd0\xcf\x11\xe0").status_code == 422
    assert do_import(env, "m.csv", b"").status_code == 422
    assert do_import(env, "m.csv", b"\n\n,,\n").status_code == 422
    assert do_import(env, "fake.xlsx", b"this is not a zip").status_code == 422
    too_big = b"a,b\n" + b"x" * (mi.MAX_FILE_BYTES + 10)
    r = do_import(env, "huge.csv", too_big)
    assert r.status_code == 422 and "too large" in r.json()["detail"]


def test_a_zip_bomb_xlsx_is_not_opened(env):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"\x00" * (mi.MAX_UNCOMPRESSED_BYTES + 1024 * 1024))
    assert len(buf.getvalue()) < mi.MAX_FILE_BYTES  # tiny on the wire, huge once inflated
    r = do_import(env, "bomb.xlsx", buf.getvalue())
    assert r.status_code == 422 and "too large" in r.json()["detail"]


def test_formulas_are_never_evaluated():
    wb = Workbook()
    ws = wb.active
    ws.append(HEADER)
    ws.append(["=1+1"] + GOOD[1:])
    buf = io.BytesIO()
    wb.save(buf)
    headers, rows = mi.read_table("m.xlsx", buf.getvalue())
    assert rows[0][1][0] in ("", "=1+1")  # a cached value or nothing: never a computed 2
    with pytest.raises(mi.RowProblems):
        mi.row_to_rule(rows[0][1], mi.suggest_mapping(headers))


def test_import_needs_a_session(env):
    c = TestClient(app)
    assert c.post("/api/matrix/import", files={"file": ("m.csv", b"a")}).status_code == 401


# ---------- the template, and round trip into a real submit ----------

def test_template_round_trips_through_the_importer_and_a_real_submit(env):
    t = env.client.get("/api/matrix/template", headers=ALICE)
    assert t.status_code == 200 and "attachment" in t.headers["content-disposition"]
    body = do_import(env, "communication-matrix-template.csv", t.content).json()
    assert body["bad_rows"] == 0 and len(body["rules"]) == 1, body["errors"]
    r = env.client.post("/api/requests", json={**PAYLOAD, "rules": body["rules"]}, headers=ALICE)
    assert r.status_code == 201, r.text


# ---------- duration parsing ----------

@pytest.mark.parametrize("text,expected", [
    ("permanent", (True, None)), ("Permanent access", (True, None)), ("forever", (True, None)),
    ("30", (False, 30)), ("30 days", (False, 30)), ("30d", (False, 30)), ("2 weeks", (False, 14)),
    ("6 months", (False, 180)), ("1 year", (False, 365)), ("1.5 weeks", (False, 10)),
])
def test_parse_duration(text, expected):
    assert mi.parse_duration(text) == expected


@pytest.mark.parametrize("text", ["soon", "", "-5", "ten days", "30 fortnights"])
def test_parse_duration_rejects_nonsense(text):
    with pytest.raises(ValueError):
        mi.parse_duration(text)
