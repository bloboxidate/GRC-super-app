"""Plain text out of the files a requester attaches, for the initial assessment (`app/assessment.py`).

Everything here treats the file as hostile: it was written by the requester. Nothing is executed or evaluated
(spreadsheet formulas are read as stored values, never calculated; PDFs are only read for text), every reader has
a size limit, and a file that can't be read gives a short reason instead of an error. Images and Outlook .msg
files are not read (there is no OCR here); the assessment says so rather than pretending.
"""
import csv
import io
import zipfile
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser

from defusedxml import ElementTree as ET

MAX_PDF_PAGES = 30
MAX_SHEET_ROWS = 200
MAX_SHEETS = 3
MAX_XML_BYTES = 8 * 1024 * 1024  # a docx whose document.xml expands beyond this is not read (zip bomb)

READ, NOT_READ = "read", "not_read"


@dataclass
class DocText:
    status: str  # "read" | "not_read"
    text: str = ""
    note: str = ""  # why it was not read, or a caveat (for example "scanned PDF: no text found")


def _pdf(data: bytes) -> DocText:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        return DocText(NOT_READ, note="The PDF is password protected.")
    parts = []
    for page in reader.pages[:MAX_PDF_PAGES]:
        parts.append(page.extract_text() or "")
    text = "\n".join(parts).strip()
    if not text:
        return DocText(NOT_READ, note="No text found in the PDF (a scan or images only; there is no OCR).")
    note = f"Only the first {MAX_PDF_PAGES} pages were read." if len(reader.pages) > MAX_PDF_PAGES else ""
    return DocText(READ, text, note)


def _docx(data: bytes) -> DocText:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > MAX_XML_BYTES:
            return DocText(NOT_READ, note="The document is too large to read.")
        root = ET.fromstring(z.read("word/document.xml"))
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    lines = []
    for para in root.iter(ns + "p"):
        line = "".join(t.text or "" for t in para.iter(ns + "t")).strip()
        if line:
            lines.append(line)
    text = "\n".join(lines)
    return DocText(READ, text) if text else DocText(NOT_READ, note="The document has no text.")


def _xlsx(data: bytes) -> DocText:
    from openpyxl import load_workbook

    with zipfile.ZipFile(io.BytesIO(data)) as z:  # zip bomb check, as in the matrix importer
        if sum(i.file_size for i in z.infolist()) > 50 * 1024 * 1024:
            return DocText(NOT_READ, note="The workbook is too large to read.")
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets[:MAX_SHEETS]:
        out.append(f"[sheet: {ws.title}]")
        for n, row in enumerate(ws.iter_rows(values_only=True)):
            if n >= MAX_SHEET_ROWS:
                out.append("... (more rows not read)")
                break
            cells = ["" if c is None else str(c) for c in row]
            if any(cells):
                out.append(" | ".join(cells))
    text = "\n".join(out).strip()
    return DocText(READ, text) if text else DocText(NOT_READ, note="The workbook is empty.")


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _csv(data: bytes) -> DocText:
    rows = []
    for n, row in enumerate(csv.reader(io.StringIO(_decode(data)))):
        if n >= MAX_SHEET_ROWS * 2:
            rows.append("... (more rows not read)")
            break
        rows.append(" | ".join(row))
    text = "\n".join(rows).strip()
    return DocText(READ, text) if text else DocText(NOT_READ, note="The file is empty.")


def _eml(data: bytes) -> DocText:
    msg = BytesParser(policy=policy.default).parsebytes(data)
    head = [f"{h}: {msg[h]}" for h in ("From", "To", "Cc", "Date", "Subject") if msg[h]]
    body = msg.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body is not None else ""
    if body is not None and body.get_content_type() == "text/html":
        import re
        text = re.sub(r"<(script|style).*?</\1>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"[ \t]+", " ", text)
    names = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
    if names:
        head.append("Attachments (names only, not read): " + ", ".join(names))
    full = "\n".join(head) + "\n\n" + (text or "").strip()
    return DocText(READ, full.strip()) if (text or "").strip() else DocText(NOT_READ, note="The email has no readable body.")


def read_text(name: str, ext: str, data: bytes) -> DocText:
    """Text of one attachment. Never raises: a broken file is `not_read` with a reason."""
    ext = ext.lower()
    try:
        if ext == ".pdf":
            return _pdf(data)
        if ext == ".docx":
            return _docx(data)
        if ext == ".xlsx":
            return _xlsx(data)
        if ext == ".csv":
            return _csv(data)
        if ext == ".txt":
            text = _decode(data).strip()
            return DocText(READ, text) if text else DocText(NOT_READ, note="The file is empty.")
        if ext == ".eml":
            return _eml(data)
        if ext == ".msg":
            return DocText(NOT_READ, note="Outlook .msg files can't be read yet. Save the email as .eml or PDF.")
        if ext in (".png", ".jpg", ".jpeg"):
            return DocText(NOT_READ, note="Images are not read (no OCR). Attach the text as PDF or .txt if it matters.")
    except Exception:  # a hostile or corrupt file must not stop the assessment
        return DocText(NOT_READ, note="The file could not be read (corrupt or unsupported).")
    return DocText(NOT_READ, note="This file type is not read.")
