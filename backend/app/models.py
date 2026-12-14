from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, String, Table, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; everything we store is UTC, so re-attach it."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


class Account(Base):
    """Someone who can sign in (built-in login). Replaced by the identity
    provider when Keycloak/SSO is connected; `user_id` is the subject either way."""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(254))
    phone: Mapped[str] = mapped_column(String(40), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    # The Keycloak user (`sub`) this account is. Set the first time they sign in through Keycloak (AUTH_MODE=keycloak).
    keycloak_sub: Mapped[str | None] = mapped_column(String(200), nullable=True, unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuthSession(Base):
    """A signed-in browser or API client. Only the SHA-256 of the token is stored."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[str] = mapped_column(String(200), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Demand(Base):
    """The demand type of a project (a business line), e.g. ETISALAT or superpay. It is a label on a project,
    not a team: any number of demand managers can be set to a type (`Staff.demand_id`), each with their own team.

    Older databases still have a `demands.owner_staff_id` column. Nothing reads or writes it any more
    (see `migrate.ensure_schema`, which copied it into `staff.demand_id` once)."""

    __tablename__ = "demands"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Staff(Base):
    """People who work requests. This table is the source of truth for roles:
    anyone without an active row is a plain requester."""

    __tablename__ = "staff"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(254))
    role: Mapped[str] = mapped_column(String(20))  # "spoc" | "demand_manager" | "manager"
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # The demand type this person works for. A demand type IS the team: its demand managers (any number) and its
    # SPOCs. Only demand managers and SPOCs have one (cleared when someone becomes anything else).
    # Older databases still have `staff.team_lead_id` (SPOC -> one demand manager); nothing reads or writes it
    # any more (`migrate.ensure_schema` copied it into `demand_id` once).
    demand_id: Mapped[int | None] = mapped_column(ForeignKey("demands.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Label(Base):
    """A label the team puts on requests to sort and find them (for example "PCI" or "Vendor").

    Labels belong to one demand type (the team): a demand manager creates labels for their own type, the manager for
    any type, and a request can only carry labels of its own demand type. Labels are team-only: the requester never
    sees them. A label is never deleted, only deactivated, so history stays intact; an inactive label stays on the
    requests that already have it but cannot be added to others."""

    __tablename__ = "labels"
    __table_args__ = (UniqueConstraint("demand_id", "name_key", name="uq_labels_demand_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    demand_id: Mapped[int] = mapped_column(ForeignKey("demands.id"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    name_key: Mapped[str] = mapped_column(String(40))  # lower-case name: names are unique per type, ignoring case
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by_name: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    demand: Mapped[Demand] = relationship()


request_labels = Table(
    "request_labels", Base.metadata,
    Column("request_id", ForeignKey("service_requests.id"), primary_key=True),
    Column("label_id", ForeignKey("labels.id"), primary_key=True),
)


class ServiceRequest(Base):
    __tablename__ = "service_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_ref: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    request_type: Mapped[str] = mapped_column(String(50), index=True)
    request_name: Mapped[str] = mapped_column(String(120))  # entered by the requester
    status: Mapped[str] = mapped_column(String(30), default="initiation", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    # The logged-in account that submitted the request (used for visibility/audit).
    submitted_by_id: Mapped[str] = mapped_column(String(200), index=True)
    submitted_by_name: Mapped[str] = mapped_column(String(200))

    # The person the request is for. Entered on the form (may differ from the account).
    requester_name: Mapped[str] = mapped_column(String(200))
    requester_email: Mapped[str] = mapped_column(String(254))
    requester_phone: Mapped[str] = mapped_column(String(40))

    is_project_related: Mapped[bool] = mapped_column(Boolean)
    project_assessed_by_grc: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    assessment_thread: Mapped[str | None] = mapped_column(Text, nullable=True)
    hardening_va_passed: Mapped[bool] = mapped_column(Boolean)
    hardening_va_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    kaspersky_status: Mapped[str] = mapped_column(String(30))

    # Workflow: who handles it and the SLA / reminder clocks (all UTC).
    assigned_spoc_id: Mapped[int | None] = mapped_column(ForeignKey("staff.id"), nullable=True, index=True)
    previous_spoc_id: Mapped[int | None] = mapped_column(ForeignKey("staff.id"), nullable=True, index=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_breached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set once when the "at risk" warning went out for the current SLA window; cleared when the SLA restarts.
    sla_warned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pending_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    on_hold_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reopen_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Project data: a request becomes a "project" at its first assignment.
    project_no: Mapped[int | None] = mapped_column(Integer, unique=True, nullable=True)
    first_assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    demand_id: Mapped[int | None] = mapped_column(ForeignKey("demands.id"), nullable=True, index=True)
    project_description: Mapped[str | None] = mapped_column(Text, nullable=True)

    demand: Mapped[Demand | None] = relationship()
    assigned_spoc: Mapped[Staff | None] = relationship(foreign_keys=[assigned_spoc_id])
    previous_spoc: Mapped[Staff | None] = relationship(foreign_keys=[previous_spoc_id])
    firewall_rules: Mapped[list["FirewallRule"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="FirewallRule.id"
    )
    messages: Mapped[list["RequestMessage"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="RequestMessage.id"
    )
    events: Mapped[list["RequestEvent"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="RequestEvent.id"
    )
    labels: Mapped[list[Label]] = relationship(secondary=request_labels, order_by=Label.name_key)


class FirewallRule(Base):
    __tablename__ = "firewall_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("service_requests.id"), index=True)

    source_ip: Mapped[str] = mapped_column(String(64))
    source_owner: Mapped[str] = mapped_column(String(200))
    destination_ip: Mapped[str] = mapped_column(String(64))
    destination_owner: Mapped[str] = mapped_column(String(200))
    port: Mapped[str] = mapped_column(String(20))
    service: Mapped[str] = mapped_column(String(200))
    protocol: Mapped[str] = mapped_column(String(20))
    source_function: Mapped[str] = mapped_column(Text)
    destination_function: Mapped[str] = mapped_column(Text)
    business_justification: Mapped[str] = mapped_column(Text)
    technical_justification: Mapped[str] = mapped_column(Text)
    duration_permanent: Mapped[bool] = mapped_column(Boolean)
    duration_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    environment: Mapped[str] = mapped_column(String(20))

    request: Mapped[ServiceRequest] = relationship(back_populates="firewall_rules")


class RequestMessage(Base):
    """The conversation between requester and SPOC/manager."""

    __tablename__ = "request_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("service_requests.id"), index=True)
    author_id: Mapped[str] = mapped_column(String(200))
    author_name: Mapped[str] = mapped_column(String(200))
    author_role: Mapped[str] = mapped_column(String(20))  # requester | spoc | manager
    body: Mapped[str] = mapped_column(Text)
    # An internal note: visible to the team (and auditors), never to the requester, and it tells nobody.
    internal: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    request: Mapped[ServiceRequest] = relationship(back_populates="messages")


class Attachment(Base):
    """A file attached to a request (the GRC assessment email, a VA report ...).

    The bytes live on disk under UPLOAD_DIR, outside anything served statically, under a random name
    (`stored_name`). The client's file name is kept only for display and the download header."""

    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("service_requests.id"), index=True)
    uploaded_by_id: Mapped[str] = mapped_column(String(200))
    uploaded_by_name: Mapped[str] = mapped_column(String(200))
    original_name: Mapped[str] = mapped_column(String(200))
    stored_name: Mapped[str] = mapped_column(String(64), unique=True)
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(20), default="other")  # assessment | va_report | other
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Assessment(Base):
    """The initial assessment of a request by the local language model (see `app/assessment.py`).

    One row per run. A run is queued when the request is submitted or the requester adds or removes a file, waits
    a short while so one run covers a batch of uploads, and is then picked up by the scheduler. The result is a
    draft for the team; it never changes the request."""

    __tablename__ = "assessments"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("service_requests.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="queued", index=True)  # queued|running|done|failed
    trigger: Mapped[str] = mapped_column(String(40), default="submitted")  # submitted | files_changed | manual
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON of AssessmentResult
    documents: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON: which files were read, and why not
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ChatOutbox(Base):
    """Channel posts (Microsoft Teams) waiting to be sent. Written together with the change that caused them,
    so nothing is posted for a request that failed; delivered by the scheduler."""

    __tablename__ = "chat_outbox"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class RequestEvent(Base):
    """Audit timeline: assignments, status changes, SLA restarts, reminders, auto-holds."""

    __tablename__ = "request_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("service_requests.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    from_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    actor_id: Mapped[str] = mapped_column(String(200))
    actor_name: Mapped[str] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    request: Mapped[ServiceRequest] = relationship(back_populates="events")


class Notification(Base):
    """In-app notification for one account."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(200), index=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("service_requests.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EmailOutbox(Base):
    """Emails waiting to be sent (or logged, when SMTP is not configured)."""

    __tablename__ = "email_outbox"

    id: Mapped[int] = mapped_column(primary_key=True)
    to_address: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Holiday(Base):
    """Public holidays, skipped when counting working days for the SLA."""

    __tablename__ = "holidays"

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True)
    name: Mapped[str] = mapped_column(String(200))


class Meta(Base):
    """Small key/value store for one-time flags (for example 'teams were seeded')."""

    __tablename__ = "app_meta"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))
