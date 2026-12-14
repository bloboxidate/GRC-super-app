"""File attachments on a request: the GRC assessment email, vulnerability-assessment reports, screenshots.

Storage and validation rules (the reasons are the point; a file upload is where portals usually get hurt):
- Files live under UPLOAD_DIR (default `backend/uploads`), which nothing serves statically. They can only be
  read through the download endpoint, which checks `serialize.can_view` for the request first.
- The name on disk is a random hex string. The client's file name is never used to build a path; it is
  cleaned (directory parts, control characters and quotes removed) and kept only for display and for the
  download's file name.
- Allow-list of extensions, a size cap per file and a file-count cap per request. The first bytes must match
  the claimed type (PDF, PNG, JPEG, Outlook .msg, Office zip containers), and the text types (.eml, .txt, .csv)
  must not contain NUL bytes. A mismatch is refused, so `evil.exe` renamed to `.pdf` does not get in.
- Downloads are always sent as `application/octet-stream` attachments with `nosniff` and a locked-down CSP, so a
  browser never renders an uploaded file in our origin (no stored XSS through an HTML/SVG upload).
"""
import hashlib
import os
import re
import uuid
from pathlib import Path

from .workflow import WorkflowError

MAX_BYTES = 10 * 1024 * 1024
MAX_FILES_PER_REQUEST = 10
KINDS = ("assessment", "va_report", "other")
ALLOWED_EXTENSIONS = (".pdf", ".eml", ".msg", ".png", ".jpg", ".jpeg", ".txt", ".csv", ".xlsx", ".docx")

_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # Outlook .msg is an OLE compound file
_TEXT_TYPES = {".eml", ".txt", ".csv"}


def upload_dir() -> Path:
    configured = os.getenv("UPLOAD_DIR")
    return Path(configured) if configured else Path(__file__).resolve().parent.parent / "uploads"


def clean_name(name: str | None) -> str:
    """A display-safe file name: no directories, control characters or quotes, at most 150 characters."""
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f\"<>|:*?]", "", name).strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    if len(name) > 150:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 150 - len(ext) - 1] + "." + ext) if dot and len(ext) <= 8 else name[:150]
    return name


def extension(name: str) -> str:
    return os.path.splitext(name)[1].lower()


def sniff_matches(ext: str, head: bytes) -> bool:
    """Do the file's first bytes fit what its extension claims?"""
    if ext == ".pdf":
        return b"%PDF-" in head[:1024]
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".msg":
        return head.startswith(_OLE)
    if ext in (".xlsx", ".docx"):
        return head.startswith(b"PK\x03\x04")
    if ext in _TEXT_TYPES:
        return b"\x00" not in head[:8192]
    return False


def validate_upload(original_name: str | None, data: bytes, kind: str) -> tuple[str, str]:
    """Return (clean display name, extension) or raise a 4xx `WorkflowError`."""
    name = clean_name(original_name)
    if not name:
        raise WorkflowError(422, "The file has no usable name.")
    ext = extension(name)
    if ext not in ALLOWED_EXTENSIONS:
        raise WorkflowError(422, f"That file type isn't allowed. Allowed: {', '.join(ALLOWED_EXTENSIONS)}.")
    if kind not in KINDS:
        raise WorkflowError(422, "Unknown attachment type.")
    if not data:
        raise WorkflowError(422, "The file is empty.")
    if len(data) > MAX_BYTES:
        raise WorkflowError(413, f"The file is too large. The limit is {MAX_BYTES // (1024 * 1024)} MB.")
    if not sniff_matches(ext, data[:8192]):
        raise WorkflowError(422, f"The file's content doesn't look like a {ext} file.")
    return name, ext


def _path(request_id: int, stored_name: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", stored_name):  # never trust a value that ends up in a path
        raise ValueError("bad stored name")
    return upload_dir() / str(int(request_id)) / stored_name


def save_bytes(request_id: int, data: bytes) -> tuple[str, str]:
    """Write `data` under a random name. Returns (stored_name, sha256)."""
    stored = uuid.uuid4().hex
    path = _path(request_id, stored)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return stored, hashlib.sha256(data).hexdigest()


def file_path(request_id: int, stored_name: str) -> Path:
    return _path(request_id, stored_name)


def remove_file(request_id: int, stored_name: str) -> None:
    try:
        _path(request_id, stored_name).unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
