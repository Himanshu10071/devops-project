"""Session and rate-limit enforcement for the guest API."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from hmac import digest
from ipaddress import ip_address, ip_network
from secrets import token_urlsafe
from time import time

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .demo_models import DemoIP, DemoSession

COOKIE = "__Host-ironpulse-demo"
HOUR = 3600
START_WINDOW = 600
START_LIMIT = 5
REQUESTS_PER_MINUTE = 180


def now_seconds() -> int:
    return int(time())


def rate_error(message: str, retry_after: int):
    return HTTPException(429, message, headers={"Retry-After": str(max(1, retry_after))})


def request_ip_key(request: Request) -> str:
    try:
        peer = ip_address(request.client.host if request.client else "")
        if settings.demo_trusted_proxies:
            if not any(peer in network for network in settings.demo_trusted_proxies):
                raise ValueError("untrusted proxy")
            addresses = request.headers.getlist("x-ironpulse-client-ip")
            if len(addresses) != 1 or "%" in addresses[0]:
                raise ValueError("expected one plain client IP")
            client = ip_address(addresses[0])
        else:
            client = peer
    except ValueError as exc:
        raise HTTPException(403, "Demo requests must come through the configured proxy.") from exc
    if client.version == 6 and client.ipv4_mapped is not None:
        client = client.ipv4_mapped
    # Use the IPv6 network prefix so rotating privacy addresses cannot reset quota.
    identifier = str(ip_network(f"{client}/64", strict=False)) if client.version == 6 else str(client)
    key = settings.demo_ip_secret.get_secret_value().encode()
    return digest(key, identifier.encode(), "sha256").hex()


def lock_ip(db: Session, key: str) -> DemoIP:
    # The upsert creates or locks the IP row. The database keeps the lock until
    # commit, including when a guest write and its quota debit share the transaction.
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(DemoIP).values(
        key=key, expires_at=now_seconds() + HOUR, actions=[], starts=[], request_minute=0, requests=0,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[DemoIP.key], set_={"expires_at": statement.excluded.expires_at},
    ).returning(DemoIP)
    return db.scalars(statement, execution_options={"populate_existing": True}).one()


@dataclass
class GuestRequest:
    db: Session
    ip_key: str
    token_hash: str | None

    def session(self, *, lock=False, required=True) -> DemoSession | None:
        session = self.db.get(DemoSession, self.token_hash, with_for_update=lock) if self.token_hash else None
        if session and session.ip_key == self.ip_key and session.expires_at > now_seconds():
            return session
        if required:
            raise HTTPException(401, "Your demo session expired or your network changed. Select Try Demo to continue.")
        return None


def guest_request(request: Request, db: Session = Depends(get_db)) -> GuestRequest:
    if not settings.demo_enabled:
        raise HTTPException(404, "The guest demo is disabled.")
    origin = request.headers.getlist("origin")
    if (
        request.headers.get("sec-fetch-site") in ("cross-site", "same-site")
        or (origin and origin != [settings.demo_origin])
        or (request.method != "GET" and origin != [settings.demo_origin])
    ):
        raise HTTPException(403, "Open the demo on the IronPulse site.")
    key = request_ip_key(request)
    ip = lock_ip(db, key)
    now = now_seconds()
    minute = now // 60
    if ip.request_minute != minute:
        ip.request_minute = minute
        ip.requests = 0
    if ip.requests >= REQUESTS_PER_MINUTE:
        raise rate_error("Too many demo requests. Try again shortly.", 60 - now % 60)
    ip.requests += 1
    ip.expires_at = now + HOUR
    db.commit()
    token = request.cookies.get(COOKIE)
    token_hash = sha256(token.encode()).hexdigest() if token and len(token) == 43 and token.isascii() else None
    return GuestRequest(db, key, token_hash)


def recent_actions(ip: DemoIP, now: int) -> list[int]:
    return [timestamp for timestamp in ip.actions if timestamp > now - HOUR]


def session_state(ip: DemoIP, session: DemoSession | None) -> dict:
    actions = recent_actions(ip, now_seconds())
    remaining = max(0, settings.demo_action_limit - len(actions))
    def as_date(timestamp):
        return datetime.fromtimestamp(timestamp, timezone.utc)

    return {
        "active": session is not None,
        "limit": settings.demo_action_limit,
        "remaining": remaining,
        "expires_at": as_date(session.expires_at) if session else None,
        "resets_at": as_date(actions[len(actions) - settings.demo_action_limit] + HOUR) if not remaining else None,
    }


def start_session(guest: GuestRequest, response: Response) -> tuple[DemoIP, DemoSession, bool]:
    ip = lock_ip(guest.db, guest.ip_key)
    existing = guest.session(lock=True, required=False)
    if existing:
        return ip, existing, False
    now = now_seconds()
    starts = [timestamp for timestamp in ip.starts if timestamp > now - START_WINDOW]
    if len(starts) >= START_LIMIT:
        raise rate_error("Too many demo sessions from this network. Try again later.", starts[0] + START_WINDOW - now)
    ip.starts = [*starts, now]
    token = token_urlsafe(32)
    session = DemoSession(
        token_hash=sha256(token.encode()).hexdigest(),
        ip_key=guest.ip_key,
        expires_at=now + settings.demo_session_ttl_seconds,
    )
    guest.db.add(session)
    guest.db.flush()
    response.set_cookie(
        COOKIE, token, max_age=settings.demo_session_ttl_seconds,
        secure=True, httponly=True, samesite="strict", path="/",
    )
    return ip, session, True


def cleanup_expired(db: Session):
    now = now_seconds()
    db.execute(delete(DemoIP).where(DemoIP.expires_at <= now))
    db.execute(delete(DemoSession).where(DemoSession.expires_at <= now))
    db.commit()
