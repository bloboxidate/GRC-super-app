import ipaddress
import re
from datetime import date, datetime, timezone
from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, field_validator, model_validator


def _ensure_utc(v):
    # SQLite hands back naive datetimes that are really UTC; mark them so the
    # browser doesn't read them as local time.
    if isinstance(v, datetime) and v.tzinfo is None:
        return v.replace(tzinfo=timezone.utc)
    return v


UtcDatetime = Annotated[datetime, BeforeValidator(_ensure_utc)]

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Protocol(str, Enum):
    TCP = "TCP"
    UDP = "UDP"
    ICMP = "ICMP"
    OTHER = "Other"


class Environment(str, Enum):
    PRODUCTION = "production"
    TESTING = "testing"
    DEVELOPMENT = "development"


def _check_ip(value: str) -> str:
    value = value.strip()
    try:
        if "/" in value:
            ipaddress.ip_network(value, strict=False)
        else:
            ipaddress.ip_address(value)
    except ValueError:
        raise ValueError(f"'{value}' is not a valid IP address or CIDR")
    return value


_PORT_RE = re.compile(r"^(\d{1,5})(?:-(\d{1,5}))?$")


class FirewallRuleIn(BaseModel):
    source_ip: str
    source_owner: Short
    destination_ip: str
    destination_owner: Short
    port: str
    service: Short
    protocol: Protocol
    source_function: Text
    destination_function: Text
    business_justification: Text
    technical_justification: Text
    duration_permanent: bool
    duration_days: int | None = Field(default=None, ge=1, le=3650)
    environment: Environment

    @field_validator("source_ip", "destination_ip")
    @classmethod
    def _ips(cls, v: str) -> str:
        return _check_ip(v)

    @field_validator("port")
    @classmethod
    def _port(cls, v: str) -> str:
        v = v.strip()
        m = _PORT_RE.match(v)
        if not m:
            raise ValueError("port must be a number (e.g. 443) or a range (e.g. 8000-8100)")
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        if not (1 <= lo <= 65535 and 1 <= hi <= 65535) or lo > hi:
            raise ValueError("port must be within 1-65535 and the range must be ascending")
        return v

    @model_validator(mode="after")
    def _duration(self):
        if self.duration_permanent:
            self.duration_days = None
        elif self.duration_days is None:
            raise ValueError("duration_days is required unless the rule is permanent")
        return self


class FirewallRuleOut(FirewallRuleIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class KasperskyStatus(str, Enum):
    INSTALLED_FUNCTIONAL = "installed_functional"
    NOT_INSTALLED = "not_installed"
    INSTALLED_NOT_FUNCTIONAL = "installed_not_functional"


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^\+?[\d\s\-().]+$")


RequestName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class FirewallAccessCreate(BaseModel):
    request_type: Literal["firewall_access"]
    request_name: RequestName
    requester_name: Short
    requester_email: str
    requester_phone: str
    is_project_related: bool
    project_assessed_by_grc: bool | None = None
    assessment_thread: str | None = Field(default=None, max_length=4000)
    hardening_va_passed: bool
    hardening_va_comment: str | None = Field(default=None, max_length=4000)
    kaspersky_status: KasperskyStatus
    rules: list[FirewallRuleIn] = Field(min_length=1, max_length=100)

    @field_validator("requester_email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip()
        if len(v) > 254 or not _EMAIL_RE.match(v):
            raise ValueError("enter a valid email address")
        return v

    @field_validator("requester_phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        v = v.strip()
        digits = sum(c.isdigit() for c in v)
        if len(v) > 40 or not _PHONE_RE.match(v) or not 6 <= digits <= 15:
            raise ValueError("enter a valid phone number (6-15 digits, may start with +)")
        return v

    @model_validator(mode="after")
    def _hardening(self):
        comment = (self.hardening_va_comment or "").strip()
        if self.hardening_va_passed:
            self.hardening_va_comment = None
        elif not comment:
            raise ValueError(
                "hardening_va_comment is required when not every element passed hardening "
                "and vulnerability assessment"
            )
        else:
            self.hardening_va_comment = comment
        return self

    @model_validator(mode="after")
    def _assessment(self):
        if not self.is_project_related:
            self.project_assessed_by_grc = None
            self.assessment_thread = None
            return self
        if self.project_assessed_by_grc is None:
            raise ValueError("project_assessed_by_grc is required when the request is project related")
        if self.project_assessed_by_grc:
            thread = (self.assessment_thread or "").strip()
            if not thread:
                raise ValueError("assessment_thread is required when the project was assessed by GRC")
            self.assessment_thread = thread
        else:
            self.assessment_thread = None
        return self


# Add further request types here as a discriminated union on `request_type`.
RequestCreate = FirewallAccessCreate


class StaffBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: str


class SlaOut(BaseModel):
    # not_started | running | paused | overdue | stopped
    state: str
    due_at: UtcDatetime | None = None
    seconds_left: int | None = None
    # Running and past 75% of the window: the SPOC and the owning demand manager get one warning.
    at_risk: bool = False


class RuleBrief(BaseModel):
    source_ip: str
    destination_ip: str
    protocol: str
    port: str


class DemandBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class LabelBrief(BaseModel):
    """A label as shown on a request. Team only: `serialize` leaves the list empty for the requester."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    active: bool = True


class ServiceRequestSummary(BaseModel):
    """A request as shown on cards and in lists (board, list view, assigner queue, My requests)."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    request_ref: str
    request_type: str
    request_name: str = ""
    status: str
    requester_name: str
    created_at: UtcDatetime
    project_no: int | None = None
    demand: DemandBrief | None = None
    has_description: bool = False
    # Filled by app/serialize.py, not read from the database row.
    status_label: str = ""
    requester_email: str = ""
    updated_at: UtcDatetime | None = None
    assigned_spoc: StaffBrief | None = None
    sla: SlaOut | None = None
    rule_count: int = 0
    first_rule: RuleBrief | None = None
    pending_since: UtcDatetime | None = None
    reopen_requested: bool = False
    awaiting_my_reply: bool = False
    viewer_is_owner: bool = False
    message_count: int = 0
    last_message_role: str | None = None
    # True on a SPOC's board for requests that were taken away from them (On hold).
    read_only: bool = False
    # Team-only labels of the request's demand type; always set by serialize (empty for the requester).
    labels: list[LabelBrief] = []


class ServiceRequestOut(ServiceRequestSummary):
    updated_at: UtcDatetime | None = None
    submitted_by_name: str
    previous_spoc: StaffBrief | None = None
    project_description: str | None = None
    resolution_note: str | None = None
    resolved_at: UtcDatetime | None = None
    on_hold_at: UtcDatetime | None = None
    requester_phone: str
    is_project_related: bool
    project_assessed_by_grc: bool | None
    assessment_thread: str | None
    hardening_va_passed: bool
    hardening_va_comment: str | None
    kaspersky_status: KasperskyStatus
    firewall_rules: list[FirewallRuleOut]


class RequestTypeOut(BaseModel):
    key: str
    label: str
    description: str


class UserOut(BaseModel):
    id: str
    username: str = ""
    name: str
    email: str = ""
    phone: str = ""
    role: str = "requester"
    role_label: str = "Requester"
    staff_id: int | None = None
    capabilities: list[str] = []
    must_change_password: bool = False
    auth_mode: str = "local"  # "open" = no sign-in (dev): the UI shows the per-tab user switcher


class LoginIn(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


class StatusChangeIn(BaseModel):
    to_status: str
    message: str | None = Field(default=None, max_length=4000)
    note: str | None = Field(default=None, max_length=4000)
    reason: str | None = Field(default=None, max_length=4000)


class MessageIn(BaseModel):
    body: str = Field(max_length=4000)
    # An internal note: only the team and auditors see it, the requester is not told.
    internal: bool = False


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    author_name: str
    author_role: str
    body: str
    internal: bool = False
    created_at: UtcDatetime


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kind: str
    from_status: str | None
    to_status: str | None
    actor_name: str
    note: str | None
    created_at: UtcDatetime


class AssignIn(BaseModel):
    spoc_id: int
    # Required the first time a request is assigned (it becomes a project then).
    demand_id: int | None = None


class BulkAssignIn(BaseModel):
    request_ids: list[int] = Field(min_length=1, max_length=50)
    spoc_id: int
    demand_id: int | None = None


class BulkAssignItem(BaseModel):
    request_id: int
    request_ref: str | None = None
    ok: bool
    error: str | None = None


class BulkAssignOut(BaseModel):
    assigned: int
    failed: int
    results: list[BulkAssignItem]


class ProjectDetailsIn(BaseModel):
    description: str | None = Field(default=None, max_length=500)
    demand_id: int | None = None


class StatusOption(BaseModel):
    key: str
    label: str


class BoardOut(BaseModel):
    statuses: list[StatusOption]
    columns: dict[str, list[ServiceRequestSummary]]


class StaffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: str
    name: str
    email: str
    role: str
    active: bool
    open_count: int = 0
    demand_id: int | None = None  # the demand type (team) of a demand manager or SPOC


Role =Literal["requester", "spoc", "demand_manager", "manager", "auditor"]


def _valid_email(v: str) -> str:
    v = v.strip()
    if len(v) > 254 or not _EMAIL_RE.match(v):
        raise ValueError("enter a valid email address")
    return v


class UserAdminOut(BaseModel):
    """An account as shown on the Team page."""

    id: int
    user_id: str
    username: str
    name: str
    email: str
    phone: str
    role: str
    role_label: str
    active: bool
    must_change_password: bool
    staff_id: int | None = None
    open_count: int = 0
    demand: DemandBrief | None = None  # the demand type (team) of a demand manager or SPOC


class UserCreateIn(BaseModel):
    username: str = Field(min_length=3, max_length=40)
    name: Short
    email: str
    phone: str = Field(default="", max_length=40)
    role: Role = "requester"
    # Manager only: the demand type (team) a new SPOC or demand manager belongs to: an existing type, or for a
    # demand manager the name of a new one. Any number of demand managers and SPOCs can share a type.
    demand_id: int | None = None
    new_demand_name: Short | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return _valid_email(v)


class UserCreatedOut(BaseModel):
    user: UserAdminOut
    temporary_password: str


class UserPatchIn(BaseModel):
    name: Short | None = None
    email: str | None = None
    phone: str | None = Field(default=None, max_length=40)
    role: Role | None = None
    active: bool | None = None
    demand_id: int | None = None  # the demand type (team) of a demand manager or SPOC (manager only)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str | None) -> str | None:
        return None if v is None else _valid_email(v)


class PasswordResetOut(BaseModel):
    temporary_password: str


class DemandManagerBrief(BaseModel):
    staff_id: int
    name: str


class LabelOut(BaseModel):
    id: int
    name: str
    active: bool
    demand: DemandBrief
    request_count: int = 0  # requests that carry it now


class LabelIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    # The demand type the label belongs to. A demand manager's own type is used (and a different one refused);
    # the manager must say which.
    demand_id: int | None = None


class LabelPatch(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] | None = None
    active: bool | None = None


class SetLabelsIn(BaseModel):
    """The complete list of labels the request should have after the call (any number, none clears them)."""
    label_ids: list[int] = Field(default_factory=list, max_length=1000)


class DemandOut(BaseModel):
    id: int
    name: str
    active: bool
    project_count: int = 0
    # The active demand managers set to this type (any number). Set on a demand manager with `demand_id`.
    managers: list[DemandManagerBrief] = []


class DemandIn(BaseModel):
    name: Short


class DemandPatch(BaseModel):
    name: Short | None = None
    active: bool | None = None


# ---------- reports ----------

class KpiTotals(BaseModel):
    projects: int
    completed: int
    uncompleted: int
    closed: int
    unassigned: int | None  # requests still waiting for a SPOC; None for a SPOC, who has no queue


class DemandKpi(BaseModel):
    demand: str
    completed: int
    uncompleted: int
    closed: int
    total: int


class StatusCount(BaseModel):
    key: str
    label: str
    count: int


class SlaKpi(BaseModel):
    overdue_now: int
    completed_total: int
    completed_within_sla: int
    within_sla_pct: float | None
    avg_days_to_complete: float | None


class SpocKpi(BaseModel):
    staff_id: int
    name: str
    role: str
    open: int
    completed: int
    overdue: int


class KpiOut(BaseModel):
    generated_at: UtcDatetime
    date_from: date | None
    date_to: date | None
    scope: Literal["all", "demand", "self"] = "all"  # whose projects these figures cover
    scope_label: str = "All projects"  # "All projects", the demand type's name, or the SPOC's name
    totals: KpiTotals
    by_demand: list[DemandKpi]
    statuses: list[StatusCount]
    sla: SlaKpi
    spoc_workload: list[SpocKpi]


class CxoRow(BaseModel):
    request_id: int
    project_no: int
    demand: str | None
    request_name: str
    description: str | None
    status: str
    status_label: str


class CxoOut(BaseModel):
    generated_at: UtcDatetime
    week_start: date  # the Sunday the week starts on
    week_end: date  # the Saturday it ends on
    week_label: str
    scope: str
    demand: str | None
    rows: list[CxoRow]


class TrendWeek(BaseModel):
    week_start: date
    week_end: date
    label: str
    created: int
    completed: int
    overdue_flagged: int
    completed_within_sla: int
    within_sla_pct: float | None


class TrendsOut(BaseModel):
    weeks: list[TrendWeek]


class HolidayIn(BaseModel):
    day: date
    name: Short


class HolidayOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    day: date
    name: str


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    request_id: int | None
    kind: str
    title: str
    body: str
    created_at: UtcDatetime
    read_at: UtcDatetime | None


class NotificationList(BaseModel):
    items: list[NotificationOut]
    unread_count: int


class RunJobsIn(BaseModel):
    now: datetime | None = None


# ---------- teams ----------

class TeamMember(BaseModel):
    staff_id: int
    account_id: int | None = None
    name: str
    email: str
    role: str
    active: bool
    open_count: int = 0


class TeamOut(BaseModel):
    """A demand type and its team: the demand managers (any number) and the SPOCs set to it."""

    demand: DemandBrief
    active: bool = True
    project_count: int = 0
    managers: list[TeamMember]
    members: list[TeamMember]  # the SPOCs


class TeamsOut(BaseModel):
    teams: list[TeamOut]
    # Demand managers and SPOCs with no demand type yet (nothing can be assigned to them). Manager only.
    unassigned: list[TeamMember]


# ---------- attachments, matrix import, search ----------

class AttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    request_id: int
    original_name: str
    size: int
    kind: str
    uploaded_by_name: str
    created_at: UtcDatetime
    can_delete: bool = False


class MatrixFieldOut(BaseModel):
    key: str
    label: str


class MatrixRowError(BaseModel):
    row: int  # the row number in the file (1-based, as Excel shows it)
    field: str
    message: str


class MatrixImportOut(BaseModel):
    filename: str
    headers: list[str]
    fields: list[MatrixFieldOut]
    mapping: dict[str, int | None]
    preview: list[list[str]]  # the first rows as read, for the mapping screen
    total_rows: int
    rules: list[FirewallRuleIn]  # the rows that passed validation
    errors: list[MatrixRowError]
    bad_rows: int
    too_many_rows: bool = False


class SearchHit(BaseModel):
    id: int
    request_ref: str
    request_name: str
    status: str
    status_label: str
    requester_name: str
    project_no: int | None = None
    demand: str | None = None
    assigned_to: str | None = None
    matched: str = ""  # a short hint about what matched, e.g. "IP 10.0.0.5"


class SearchOut(BaseModel):
    query: str
    hits: list[SearchHit]
