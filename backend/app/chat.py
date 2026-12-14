"""Channel posts to Microsoft Teams (a Workflows / incoming-webhook URL). Off unless TEAMS_WEBHOOK_URL is set.

Like email, a post is first written to `chat_outbox` together with the change that caused it (so nothing is
posted for a request that failed) and delivered later by the scheduler. Only a short title, the request
reference and a link go out: never IP addresses or the request's contents.

The URL comes from the environment (an administrator), not from users, but it is still treated as untrusted
enough to refuse internal targets: https only, no credentials in the URL, and every address the host resolves
to must be public (IPv4 and IPv6, including 0.0.0.0, loopback, private, link-local, shared, mapped and
6to4/Teredo/NAT64 forms of those). The connection is then made to the *checked* address, with the real host
name used for TLS (SNI and certificate check) and the Host header, so a DNS answer that changes between the
check and the connection (DNS rebinding) cannot redirect the post. Redirects are never followed.
Set TEAMS_WEBHOOK_ALLOW_PRIVATE=1 only if the webhook is deliberately an on-premises relay.
"""
import ipaddress
import logging
import os
import socket
from datetime import datetime
from typing import Callable
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ChatOutbox, ServiceRequest, utcnow

log = logging.getLogger("spoc.chat")
MAX_ATTEMPTS = 5


class UnsafeTarget(ValueError):
    """The webhook URL points somewhere we refuse to post to."""


def webhook_url() -> str | None:
    return os.getenv("TEAMS_WEBHOOK_URL", "").strip() or None


def _allow_private() -> bool:
    return os.getenv("TEAMS_WEBHOOK_ALLOW_PRIVATE") == "1"


def _embedded_v4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address hidden inside a mapped, 6to4, Teredo or NAT64 IPv6 address, if any."""
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]  # (server, client): the client side is what traffic reaches
    if ip in ipaddress.ip_network("64:ff9b::/96"):
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        inner = _embedded_v4(ip)
        if inner is not None and not is_public(inner):
            return False
        if ip.teredo is not None:  # the Teredo server too
            if not is_public(ip.teredo[0]):
                return False
    return bool(ip.is_global) and not ip.is_multicast and not ip.is_unspecified


def check_url(url: str) -> tuple[str, int, str]:
    """Validate the URL's shape. Returns (host, port, path-and-query). Raises UnsafeTarget."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise UnsafeTarget("The Teams webhook URL must start with https://")
    if parts.username or parts.password:
        raise UnsafeTarget("The Teams webhook URL must not contain credentials")
    host = parts.hostname
    if not host:
        raise UnsafeTarget("The Teams webhook URL has no host")
    try:
        port = parts.port or 443
    except ValueError:
        raise UnsafeTarget("The Teams webhook URL has an invalid port")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return host, port, path


def resolve_public(host: str, port: int, resolver: Callable = socket.getaddrinfo) -> list[str]:
    """Resolve `host` and require that EVERY address is public. Returns the addresses to connect to."""
    try:
        literal = ipaddress.ip_address(host)
        addresses = [str(literal)]
    except ValueError:
        try:
            infos = resolver(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise UnsafeTarget(f"Could not resolve {host}: {exc}")
        addresses = sorted({info[4][0].split("%")[0] for info in infos})
    if not addresses:
        raise UnsafeTarget(f"{host} did not resolve to any address")
    if not _allow_private():
        for addr in addresses:
            if not is_public(ipaddress.ip_address(addr)):
                raise UnsafeTarget(f"{host} resolves to a non-public address ({addr}); refusing to post")
    return addresses


def card(title: str, body: str, link: str | None) -> dict:
    """An Adaptive Card in the envelope the Teams Workflows webhook expects."""
    content: dict = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [
            {"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium", "wrap": True},
            {"type": "TextBlock", "text": body, "wrap": True},
        ],
    }
    if link:
        content["actions"] = [{"type": "Action.OpenUrl", "title": "Open request", "url": link}]
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                                                "contentUrl": None, "content": content}]}


def send(url: str, payload: dict, resolver: Callable = socket.getaddrinfo) -> None:
    """Post `payload` to the checked address of `url`. Raises on a refused target or a non-2xx answer."""
    host, port, path = check_url(url)
    address = resolve_public(host, port, resolver)[0]
    netloc = f"[{address}]" if ":" in address else address
    host_header = host if port == 443 else f"{host}:{port}"
    with httpx.Client(timeout=10, follow_redirects=False) as client:
        response = client.post(f"https://{netloc}:{port}{path}", json=payload, headers={"Host": host_header},
                               extensions={"sni_hostname": host})
        response.raise_for_status()


# ---------- queue ----------

def post_channel(db: Session, req: ServiceRequest, title: str, body: str, now: datetime | None = None) -> None:
    """Queue a channel post about `req`. Does nothing unless a webhook is configured. Does not commit."""
    if webhook_url() is None:
        return
    from .notify import request_link  # local import: notify imports models only, avoid a cycle if that changes

    db.add(ChatOutbox(title=f"[{req.request_ref}] {title}"[:200], body=body, link=request_link(req.id),
                      created_at=now or utcnow()))


def flush_chat(db: Session, now: datetime | None = None, limit: int = 20,
               sender: Callable[[str, dict], None] = send) -> int:
    """Send queued posts. Returns how many were delivered. Failures are kept and retried (max 5 attempts)."""
    url = webhook_url()
    if url is None:
        return 0
    now = now or utcnow()
    rows = db.scalars(select(ChatOutbox).where(ChatOutbox.sent_at.is_(None), ChatOutbox.attempts < MAX_ATTEMPTS)
                      .order_by(ChatOutbox.id).limit(limit)).all()
    done = 0
    for row in rows:
        row.attempts += 1
        try:
            sender(url, card(row.title, row.body, row.link))
            row.sent_at = now
            row.error = None
            done += 1
        except Exception as exc:  # refused target, network error, non-2xx: keep the row and retry
            row.error = str(exc)[:500]
            log.warning("Teams post failed (attempt %s): %s", row.attempts, exc)
    db.commit()
    return done
