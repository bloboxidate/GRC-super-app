"""Search across the requests the caller may open (the Ctrl+K palette). The visibility rule is
`serialize.visible_clause`, the SQL twin of `can_view`, so search can never show what the request page would hide."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import serialize, workflow as wf
from ..auth import User, get_current_user
from ..db import get_db
from ..models import FirewallRule, ServiceRequest
from ..schemas import SearchHit, SearchOut

router = APIRouter(prefix="/api")

LIMIT = 10


def _has(column, needle: str):
    # lower() on both sides so matching is case-insensitive on every database; autoescape makes % and _ literal
    return func.lower(column).contains(needle.lower(), autoescape=True)


@router.get("/search", response_model=SearchOut)
def search(q: str = Query(default="", max_length=100), db: Session = Depends(get_db),
           user: User = Depends(get_current_user)):
    needle = q.strip()
    if len(needle) < 2:
        return SearchOut(query=needle, hits=[])
    rule_match = or_(*[_has(c, needle) for c in (FirewallRule.source_ip, FirewallRule.destination_ip,
                                                  FirewallRule.service, FirewallRule.source_owner,
                                                  FirewallRule.destination_owner)])
    text_match = [_has(c, needle) for c in (ServiceRequest.request_ref, ServiceRequest.request_name,
                                             ServiceRequest.requester_name, ServiceRequest.requester_email,
                                             ServiceRequest.project_description)]
    digits = needle.lstrip("#").lstrip("pP")  # "12", "#12" or "P12" find project number 12
    if digits.isdigit() and len(digits) <= 9:
        text_match.append(ServiceRequest.project_no == int(digits))
    stmt = (select(ServiceRequest).options(*serialize.load_options())
            .where(serialize.visible_clause(db, user), or_(*text_match, ServiceRequest.firewall_rules.any(rule_match)))
            .order_by(ServiceRequest.updated_at.desc(), ServiceRequest.id.desc()).limit(LIMIT))
    hits = []
    n = needle.lower()
    for r in db.scalars(stmt).all():
        matched = ""
        for rule in r.firewall_rules:
            if n in rule.source_ip.lower() or n in rule.destination_ip.lower():
                matched = f"IP {rule.source_ip if n in rule.source_ip.lower() else rule.destination_ip}"
                break
            if n in rule.service.lower():
                matched = f"Service {rule.service}"
                break
        hits.append(SearchHit(
            id=r.id, request_ref=r.request_ref, request_name=r.request_name, status=r.status,
            status_label=wf.LABELS.get(r.status, r.status), requester_name=r.requester_name,
            project_no=r.project_no, demand=r.demand.name if r.demand else None,
            assigned_to=r.assigned_spoc.name if r.assigned_spoc else None, matched=matched))
    return SearchOut(query=needle, hits=hits)
