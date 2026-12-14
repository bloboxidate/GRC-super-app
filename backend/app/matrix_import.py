"""Read a communication matrix from a CSV or Excel (.xlsx) file into firewall rules.

Firewall matrices usually already exist as spreadsheets with dozens of rows. This turns one into rule rows
for the request form. Nothing is stored here: the file is parsed, every row is validated with the same
`FirewallRuleIn` model the real submit uses, and the result (valid rules plus per-row errors) goes back to the
browser, which puts the valid rules into the form's draft. Submitting still validates everything again.

Safety: uploads are capped in size, an .xlsx is a zip so its uncompressed size is checked before it is opened
(zip bomb), only the first sheet is read, formulas are never evaluated (`data_only`), and at most
`MAX_ROWS` rows are read.
"""
import csv
import io
import re
import zipfile

from openpyxl import load_workbook
from pydantic import ValidationError

from .schemas import FirewallRuleIn

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 40 * 1024 * 1024
MAX_ROWS = 100  # a request holds at most 100 rules
MAX_CELL = 4000

# key -> (label, header names we recognise, lower-cased with everything but letters and digits removed)
FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "source_ip": ("Source IP", ("sourceip", "srcip", "source", "sourceaddress", "sourcehost", "from", "sourceipaddress")),
    "source_owner": ("Source owner", ("sourceowner", "srcowner", "sourceteam", "sourceapplicationowner", "sourceowners")),
    "destination_ip": ("Destination IP", ("destinationip", "destip", "dstip", "destination", "destinationaddress",
                                          "destinationhost", "to", "destinationipaddress")),
    "destination_owner": ("Destination owner", ("destinationowner", "destowner", "dstowner", "destinationteam",
                                                "destinationapplicationowner")),
    "port": ("Port", ("port", "ports", "destinationport", "destport", "dstport", "portrange")),
    "service": ("Service", ("service", "servicename", "application", "app", "servicerunningontheport")),
    "protocol": ("Protocol", ("protocol", "proto", "transportprotocol")),
    "source_function": ("Source function", ("sourcefunction", "srcfunction", "sourceserverfunction", "sourcerole")),
    "destination_function": ("Destination function", ("destinationfunction", "destfunction", "dstfunction",
                                                      "destinationserverfunction", "destinationrole")),
    "business_justification": ("Business justification", ("businessjustification", "businessneed", "business",
                                                          "businessreason", "businessdetailedjustification")),
    "technical_justification": ("Technical justification", ("technicaljustification", "technicalneed", "technical",
                                                             "technicalreason", "technicaldetailedjustification")),
    "duration": ("Duration", ("duration", "period", "validity", "accessduration", "durationdays")),
    "environment": ("Environment", ("environment", "env", "serverenvironment")),
}

_PERMANENT = {"permanent", "perm", "permanently", "forever", "unlimited", "always", "indefinite", "p"}
_ENVIRONMENTS = {
    "production": "production", "prod": "production", "prd": "production", "live": "production",
    "testing": "testing", "test": "testing", "uat": "testing", "qa": "testing", "stage": "testing",
    "staging": "testing", "preprod": "testing", "preproduction": "testing",
    "development": "development", "dev": "development",
}
_DURATION_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(d|day|days|w|wk|wks|week|weeks|m|mo|mos|month|months|y|yr|yrs|year|years)?$")
_UNIT_DAYS = {"d": 1, "w": 7, "m": 30, "y": 365}


class MatrixFileError(Exception):
    """The file itself can't be read (as opposed to a row that fails validation)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def norm(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (header or "").lower())


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # Excel stores 443 as 443.0
    return str(value).strip()[:MAX_CELL]


# ---------- reading the file ----------

def _read_csv(data: bytes) -> list[list[str]]:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - cp1252 decodes almost anything; kept as a safety net
        raise MatrixFileError("The file's text encoding isn't supported. Save it as UTF-8 CSV.")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    for row in csv.reader(io.StringIO(text), dialect):
        rows.append([_cell(c) for c in row])
        if len(rows) > MAX_ROWS + 20:
            break
    return rows


def _read_xlsx(data: bytes) -> list[list[str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNCOMPRESSED_BYTES:
                raise MatrixFileError("That spreadsheet is too large to read.")
    except zipfile.BadZipFile:
        raise MatrixFileError("That isn't a valid .xlsx file.")
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = wb.worksheets[0]
        rows = []
        for row in sheet.iter_rows(values_only=True):
            rows.append([_cell(c) for c in row])
            if len(rows) > MAX_ROWS + 20:
                break
        wb.close()
    except MatrixFileError:
        raise
    except Exception:
        raise MatrixFileError("That spreadsheet couldn't be read. Save it again as .xlsx or .csv and retry.")
    return rows


def read_table(filename: str, data: bytes) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Return (headers, [(sheet row number, cells)]) with blank rows removed. Row numbers are 1-based, as in Excel."""
    if not data:
        raise MatrixFileError("The file is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise MatrixFileError(f"The file is too large. The limit is {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        rows = _read_xlsx(data)
    elif name.endswith((".csv", ".tsv", ".txt")):
        rows = _read_csv(data)
    elif name.endswith(".xls"):
        raise MatrixFileError("Old .xls files aren't supported. Save the sheet as .xlsx or .csv.")
    else:
        raise MatrixFileError("Upload a .csv or .xlsx file.")
    numbered = [(i + 1, r) for i, r in enumerate(rows) if any(c for c in r)]
    if not numbered:
        raise MatrixFileError("The file has no rows.")
    header_row = numbered[0][1]
    width = max(len(header_row), max((len(r) for _, r in numbered[1:]), default=0))
    headers = [h or f"Column {i + 1}" for i, h in enumerate(header_row)] + [f"Column {i + 1}" for i in range(len(header_row), width)]
    return headers, numbered[1:]


# ---------- mapping ----------

def suggest_mapping(headers: list[str]) -> dict[str, int | None]:
    """Match each field to the first column whose header we recognise. Exact names win over loose ones."""
    mapping: dict[str, int | None] = {key: None for key in FIELDS}
    used: set[int] = set()
    normed = [norm(h) for h in headers]
    for key, (_, aliases) in FIELDS.items():
        for alias in aliases:  # earlier aliases are the more specific ones
            hit = next((i for i, h in enumerate(normed) if h == alias and i not in used), None)
            if hit is not None:
                mapping[key] = hit
                used.add(hit)
                break
    return mapping


def check_mapping(mapping: dict, width: int) -> dict[str, int | None]:
    clean: dict[str, int | None] = {key: None for key in FIELDS}
    for key, idx in mapping.items():
        if key not in FIELDS:
            raise MatrixFileError(f"Unknown field '{key}' in the column mapping.")
        if idx is None:
            continue
        if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < width:
            raise MatrixFileError(f"The column chosen for '{FIELDS[key][0]}' doesn't exist in this file.")
        clean[key] = idx
    return clean


# ---------- turning cells into a rule ----------

def parse_duration(text: str) -> tuple[bool, int | None]:
    """'permanent' -> (True, None); '30', '30 days', '2 weeks', '6 months', '1 year' -> (False, days)."""
    t = text.strip().lower()
    if t in _PERMANENT or t.startswith("permanent"):
        return True, None
    m = _DURATION_RE.match(t)
    if not m:
        raise ValueError("duration must be 'permanent' or a number of days (for example 30, 2 weeks or 6 months)")
    amount = float(m.group(1))
    unit = (m.group(2) or "d")[0]
    days = int(round(amount * _UNIT_DAYS[unit]))
    return False, days


def _protocol(text: str) -> str:
    t = text.strip()
    return t.upper() if t.upper() in {"TCP", "UDP", "ICMP"} else ("Other" if t.lower() == "other" else t)


def row_to_rule(cells: list[str], mapping: dict[str, int | None]) -> FirewallRuleIn:
    """Build and validate one rule. Raises `RowProblems` listing everything wrong with the row."""
    values = {key: (cells[idx] if idx is not None and idx < len(cells) else "") for key, idx in mapping.items()}
    problems: list[tuple[str, str]] = []
    data: dict = {k: v for k, v in values.items() if k not in ("duration", "environment", "protocol")}
    data["protocol"] = _protocol(values["protocol"])

    env = values["environment"].strip().lower()
    data["environment"] = _ENVIRONMENTS.get(env, values["environment"])

    try:
        if not values["duration"].strip():
            raise ValueError("duration is required")
        permanent, days = parse_duration(values["duration"])
        data["duration_permanent"], data["duration_days"] = permanent, days
    except ValueError as exc:
        problems.append(("duration", str(exc)))
        data["duration_permanent"], data["duration_days"] = False, None

    try:
        rule = FirewallRuleIn.model_validate(data)
    except ValidationError as exc:
        for err in exc.errors():
            field = str(err["loc"][0]) if err["loc"] else "row"
            if field in ("duration_days", "duration_permanent"):
                field = "duration"
            if field == "duration" and any(p[0] == "duration" for p in problems):
                continue
            message = str(err["msg"]).removeprefix("Value error, ")
            if err["type"] == "missing" or "at least 1 character" in message or message == "Input should be a valid string":
                message = "is required"
            problems.append((field, message))
        raise RowProblems(problems)
    if problems:
        raise RowProblems(problems)
    return rule


class RowProblems(Exception):
    def __init__(self, problems: list[tuple[str, str]]):
        super().__init__("; ".join(f"{f}: {m}" for f, m in problems))
        self.problems = problems


TEMPLATE_HEADER = [label for label, _ in FIELDS.values()]
TEMPLATE_EXAMPLE = ["10.10.1.25", "App team", "10.20.5.40", "Database team", "1433", "Microsoft SQL Server", "TCP",
                    "Application server", "Database server", "Needed so the billing app can read customer data",
                    "The app connects to the SQL listener to run queries", "permanent", "production"]


def clean_filename(name: str | None) -> str:
    """For echoing back to the browser: the base name only, no control characters."""
    return re.sub(r"[\x00-\x1f\x7f]", "", (name or "").replace("\\", "/").split("/")[-1])[:150]

