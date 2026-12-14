"""KPIs, trends and the CXO update. KPIs and trends: everything for the manager and auditors, the demand type's
projects for a demand manager, a SPOC's own projects for that SPOC (see `scope.stats_clause`). The CXO update: see `cxo`."""
import bisect
import csv
import io
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import serialize, workflow as wf
from ..auth import AUDITOR, DEMAND_MANAGER, MANAGER, SPOC, User, require_any_capability, require_capability
from ..db import get_db
from ..models import Demand, RequestEvent, RequestMessage, ServiceRequest, Staff, as_utc, utcnow
from ..schemas import CxoOut, CxoRow, DemandKpi, KpiOut, KpiTotals, SlaKpi, SpocKpi, StatusCount, TrendsOut, TrendWeek
from ..scope import owned_demand, stats_clause, team_ids

router = APIRouter(prefix="/api")

# "Uncompleted" = still being worked or waiting. Closed (ended without implementation) is reported on its own.
UNCOMPLETED = {wf.INITIATION, wf.EVALUATION, wf.PENDING_INPUT, wf.RE_EVALUATION, wf.ON_HOLD}
CSV_HEADER = ["Project ID", "DEMAND", "Request name", "Description", "Status"]


def _range(date_from: date | None, date_to: date | None):
    start = datetime.combine(date_from, time.min, tzinfo=timezone.utc) if date_from else None
    end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=timezone.utc) if date_to else None
    return start, end


def _requests(db: Session, date_from: date | None = None, date_to: date | None = None, clause=None) -> list[ServiceRequest]:
    start, end = _range(date_from, date_to)
    stmt = select(ServiceRequest).options(*serialize.load_options())
    if clause is not None:
        stmt = stmt.where(clause)
    if start:
        stmt = stmt.where(ServiceRequest.created_at >= start)
    if end:
        stmt = stmt.where(ServiceRequest.created_at < end)
    return list(db.scalars(stmt).all())


def _waiting_count(db: Session, date_from: date | None, date_to: date | None) -> int:
    """Requests still waiting for a first SPOC (not projects yet), by creation date."""
    start, end = _range(date_from, date_to)
    stmt = select(func.count()).select_from(ServiceRequest).where(ServiceRequest.project_no.is_(None))
    if start:
        stmt = stmt.where(ServiceRequest.created_at >= start)
    if end:
        stmt = stmt.where(ServiceRequest.created_at < end)
    return db.scalar(stmt) or 0


def compute_kpis(db: Session, now: datetime, date_from: date | None = None, date_to: date | None = None,
                 user: User | None = None) -> KpiOut:
    """The KPI figures. With no `user` (or a manager or auditor) they cover every project; a demand manager gets the
    projects of their demand type and their team's workload; a SPOC gets only the projects assigned to them."""
    if user is not None and user.role == DEMAND_MANAGER:
        scope = "demand"
    elif user is not None and user.role == SPOC:
        scope = "self"
    else:
        scope = "all"
    everything = _requests(db, date_from, date_to, stats_clause(db, user) if user is not None else None)
    projects = [r for r in everything if r.project_no is not None]
    if scope == "all":
        waiting: int | None = len(everything) - len(projects)
    elif scope == "demand":
        waiting = _waiting_count(db, date_from, date_to)  # the shared queue every demand manager can pick from
    else:
        waiting = None  # a SPOC has no queue
    mine = owned_demand(db, user.staff_id) if scope == "demand" else None
    if scope == "all":
        scope_label = "All projects"
    elif scope == "self":
        scope_label = user.name
    else:
        scope_label = mine.name if mine else "No demand type yet"
    completed = [r for r in projects if r.status == wf.COMPLETED]

    totals = KpiTotals(
        projects=len(projects),
        completed=len(completed),
        uncompleted=sum(1 for r in projects if r.status in UNCOMPLETED),
        closed=sum(1 for r in projects if r.status == wf.CLOSED),
        unassigned=waiting,
    )

    if scope == "all":
        names = [d.name for d in db.scalars(select(Demand).order_by(Demand.name)).all()]
    else:  # only the demand types this person's figures actually cover
        names = sorted({r.demand.name for r in projects if r.demand is not None} | ({mine.name} if mine else set()))
    if any(r.demand is None for r in projects):
        names.append("No demand set")
    by_demand = []
    for name in names:
        rows = [r for r in projects if (r.demand.name if r.demand else "No demand set") == name]
        by_demand.append(DemandKpi(
            demand=name,
            completed=sum(1 for r in rows if r.status == wf.COMPLETED),
            uncompleted=sum(1 for r in rows if r.status in UNCOMPLETED),
            closed=sum(1 for r in rows if r.status == wf.CLOSED),
            total=len(rows),
        ))

    statuses = [StatusCount(key=s, label=wf.LABELS[s], count=sum(1 for r in projects if r.status == s))
                for s in wf.STATUSES]

    ever_overdue = set(db.scalars(select(RequestEvent.request_id).where(RequestEvent.kind == "sla_overdue")).all())
    within = [r for r in completed if r.id not in ever_overdue]
    durations = [(as_utc(r.resolved_at) - as_utc(r.first_assigned_at)).total_seconds() / 86400
                 for r in completed if r.resolved_at and r.first_assigned_at]
    sla = SlaKpi(
        overdue_now=sum(1 for r in projects if wf.sla_summary(r, now)["state"] == "overdue"),
        completed_total=len(completed),
        completed_within_sla=len(within),
        within_sla_pct=round(100 * len(within) / len(completed), 1) if completed else None,
        avg_days_to_complete=round(sum(durations) / len(durations), 1) if durations else None,
    )

    workload = []
    people = select(Staff).where(Staff.role.in_(sorted(wf.WORKERS))).order_by(Staff.name)
    if scope == "demand":
        people = people.where(Staff.id.in_(team_ids(db, user)))
    for s in ([] if scope == "self" else db.scalars(people).all()):  # a SPOC's own figures are the totals
        mine = [r for r in projects if r.assigned_spoc_id == s.id]
        if not s.active and not mine:
            continue
        workload.append(SpocKpi(
            staff_id=s.id, name=s.name, role=s.role,
            open=sum(1 for r in mine if r.status not in wf.FINAL),
            completed=sum(1 for r in mine if r.status == wf.COMPLETED),
            overdue=sum(1 for r in mine if wf.sla_summary(r, now)["state"] == "overdue"),
        ))

    return KpiOut(generated_at=now, date_from=date_from, date_to=date_to, scope=scope, scope_label=scope_label,
                  totals=totals, by_demand=by_demand, statuses=statuses, sla=sla, spoc_workload=workload)


@router.get("/reports/kpis", response_model=KpiOut)
def kpis(
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    db: Session = Depends(get_db),
    user: User = Depends(require_any_capability("view_reports", "view_stats")),
):
    return compute_kpis(db, utcnow(), date_from, date_to, user)


def compute_trends(db: Session, today: date, weeks: int, user: User | None = None) -> TrendsOut:
    """Per Sunday-Saturday week: requests created, projects completed, SLA overdue flags, and how many of the
    completed ones never went overdue. Built from the event log, so a request that was reopened and completed
    again counts again in the week it was completed."""
    this_sunday = wf.week_bounds(today)[0]
    sundays = [this_sunday - timedelta(days=7 * i) for i in range(weeks - 1, -1, -1)]
    bounds = [wf.week_bounds(s) for s in sundays]
    starts = [b[2] for b in bounds]
    span_start, span_end = starts[0], bounds[-1][3]

    def bucket(ts: datetime) -> int | None:
        ts = as_utc(ts)
        if not span_start <= ts < span_end:
            return None
        return bisect.bisect_right(starts, ts) - 1

    clause = stats_clause(db, user) if user is not None else None  # whose requests these weeks cover
    created_stmt = select(ServiceRequest.created_at).where(
        ServiceRequest.created_at >= span_start, ServiceRequest.created_at < span_end)
    if clause is not None:
        created_stmt = created_stmt.where(clause)
    created = [0] * weeks
    for ts in db.scalars(created_stmt).all():
        i = bucket(ts)
        if i is not None:
            created[i] += 1

    completed_ids: list[set[int]] = [set() for _ in range(weeks)]
    overdue_ids: list[set[int]] = [set() for _ in range(weeks)]
    event_stmt = select(RequestEvent.request_id, RequestEvent.kind, RequestEvent.to_status,
                        RequestEvent.created_at).where(
        RequestEvent.created_at >= span_start, RequestEvent.created_at < span_end,
        RequestEvent.kind.in_(["status_changed", "sla_overdue"]))
    if clause is not None:
        event_stmt = event_stmt.where(RequestEvent.request_id.in_(select(ServiceRequest.id).where(clause)))
    events = db.execute(event_stmt).all()
    for request_id, kind, to_status, ts in events:
        i = bucket(ts)
        if i is None:
            continue
        if kind == "sla_overdue":
            overdue_ids[i].add(request_id)
        elif to_status == wf.COMPLETED:
            completed_ids[i].add(request_id)

    ever_overdue = set(db.scalars(select(RequestEvent.request_id).where(RequestEvent.kind == "sla_overdue")).all())
    out = []
    for i, (sunday, saturday, _, _) in enumerate(bounds):
        done = completed_ids[i]
        within = len([r for r in done if r not in ever_overdue])
        out.append(TrendWeek(
            week_start=sunday, week_end=saturday, label=f"{sunday.day} {sunday.strftime('%b')}",
            created=created[i], completed=len(done), overdue_flagged=len(overdue_ids[i]),
            completed_within_sla=within, within_sla_pct=round(100 * within / len(done), 1) if done else None))
    return TrendsOut(weeks=out)


@router.get("/reports/trends", response_model=TrendsOut)
def trends(
    weeks: int = Query(12, ge=2, le=52),
    db: Session = Depends(get_db),
    user: User = Depends(require_any_capability("view_reports", "view_stats")),
):
    """Week-by-week trends for the last `weeks` weeks (Sunday-Saturday, working time zone), the current one last,
    for the same slice of projects as `kpis`."""
    return compute_trends(db, utcnow().astimezone(wf.work_tz()).date(), weeks, user)


# What counts as "acted on" for the weekly update. Reminders, overdue flags and SLA restarts are the system
# talking, not someone working the project, so they do not count on their own.
# Labels are team sorting metadata, so a label change alone does not make a project "acted on" that week.
ACTION_KINDS = {"status_changed", "auto_hold", "auto_close", "assigned", "project_updated", "reopen_requested"}


def acted_on_ids(db: Session, start: datetime, end: datetime) -> set[int]:
    """Requests that had a real action or a message between `start` (inclusive) and `end` (exclusive)."""
    events = db.scalars(select(RequestEvent.request_id).where(
        RequestEvent.kind.in_(ACTION_KINDS), RequestEvent.created_at >= start, RequestEvent.created_at < end)).all()
    messages = db.scalars(select(RequestMessage.request_id).where(
        RequestMessage.created_at >= start, RequestMessage.created_at < end)).all()
    return set(events) | set(messages)


def cxo_rows(db: Session, user: User, start: datetime, end: datetime, demand_id: int | None, scope: str) -> list[CxoRow]:
    """Projects acted on during the week, limited to what `user` may report on."""
    ids = acted_on_ids(db, start, end)
    if not ids:
        return []
    stmt = (select(ServiceRequest).options(*serialize.load_options())
            .where(ServiceRequest.project_no.is_not(None), ServiceRequest.id.in_(ids)))
    if user.role == DEMAND_MANAGER:  # their Demand and their team's work
        conditions = [ServiceRequest.assigned_spoc_id.in_(team_ids(db, user))]
        mine = owned_demand(db, user.staff_id)
        if mine is not None:
            conditions.append(ServiceRequest.demand_id == mine.id)
        stmt = stmt.where(or_(*conditions))
    elif user.role not in (MANAGER, AUDITOR):  # a SPOC: only their own projects (the auditor reads everything)
        stmt = stmt.where(ServiceRequest.assigned_spoc_id == user.staff_id)
    if demand_id is not None:
        stmt = stmt.where(ServiceRequest.demand_id == demand_id)
    rows = list(db.scalars(stmt).all())
    if scope == "completed":
        rows = [r for r in rows if r.status == wf.COMPLETED]
    elif scope == "uncompleted":
        rows = [r for r in rows if r.status in UNCOMPLETED]
    return [
        CxoRow(request_id=r.id, project_no=r.project_no, demand=r.demand.name if r.demand else None,
               request_name=r.request_name, description=r.project_description, status=r.status,
               status_label=wf.LABELS[r.status])
        for r in sorted(rows, key=lambda r: r.project_no)
    ]


def _csv_safe(value):
    """Stop spreadsheet formula injection: a cell that starts with = + - @ is read as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _cxo_xlsx(rows: list[CxoRow], week_label: str) -> bytes:
    """The CXO table as an Excel file. Every text cell is stored as plain text (never a formula) and also gets the
    same leading-quote guard as the CSV, so a request name like `=HYPERLINK(...)` can't run when someone opens it."""
    wb = Workbook()
    ws = wb.active
    ws.title = "CXO update"
    ws.append(CSV_HEADER)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="E30613")
    for r in rows:
        ws.append([r.project_no, _csv_safe(r.demand or ""), _csv_safe(r.request_name),
                   _csv_safe(r.description or ""), _csv_safe(r.status_label)])
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"  # force text: openpyxl would otherwise store "=..." as a formula
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for column, width in zip("ABCDE", (12, 18, 36, 70, 16)):
        ws.column_dimensions[column].width = width
    ws.freeze_panes = "A2"
    ws.sheet_properties.tabColor = "E30613"
    ws.oddHeader.center.text = f"CXO update, {week_label}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _week_label(sunday: date, saturday: date) -> str:
    def fmt(d: date) -> str:
        return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"

    return f"{fmt(sunday)} - {fmt(saturday)} {saturday.year}"


@router.get("/reports/cxo", response_model=CxoOut)
def cxo(
    week: date | None = None,
    demand_id: int | None = None,
    scope: Literal["all", "completed", "uncompleted"] = "all",
    format: Literal["json", "csv", "xlsx"] = "json",
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("view_cxo")),
):
    """The weekly CXO update: projects acted on during the Sunday-Saturday week containing `week`
    (default: this week), for the projects this user may report on."""
    now = utcnow()
    day = week or now.astimezone(wf.work_tz()).date()
    sunday, saturday, start, end = wf.week_bounds(day)
    rows = cxo_rows(db, user, start, end, demand_id, scope)
    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
        writer.writerow(CSV_HEADER)
        for r in rows:
            writer.writerow([r.project_no, _csv_safe(r.demand or ""), _csv_safe(r.request_name),
                             _csv_safe(r.description or ""), _csv_safe(r.status_label)])
        # The BOM makes Excel read the file as UTF-8.
        return Response(
            content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="cxo-update-week-of-{sunday.isoformat()}.csv"'},
        )
    if format == "xlsx":
        return Response(
            content=_cxo_xlsx(rows, _week_label(sunday, saturday)),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="cxo-update-week-of-{sunday.isoformat()}.xlsx"'},
        )
    demand = db.get(Demand, demand_id).name if demand_id is not None and db.get(Demand, demand_id) else None
    return CxoOut(generated_at=now, week_start=sunday, week_end=saturday, week_label=_week_label(sunday, saturday),
                  scope=scope, demand=demand, rows=rows)
