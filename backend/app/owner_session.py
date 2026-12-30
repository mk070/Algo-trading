"""Owner-only remembered browser sessions.

The first-party UI proxy owns the Secure HttpOnly refresh cookie. APIs and
direct Render SSE requests still use Authorization (short-lived memory-only
access grants), so no third-party cookie, query token, or proxy SSE is needed.
Opaque cookie digests are stored in the existing settings_kv table, with
absolute expiry and token-rotation binding. No schema migration or raw
credential persistence. Bearer authentication for CLI/schedulers is unchanged.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.db import SessionLocal, get_db
from app.models import SettingKV
from app.settings import settings

COOKIE = "__Host-nitiarc_owner"
KEY_PREFIX = "owner_browser_session:v1:"
ACCESS_PREFIX = "niti1"
COOKIE_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z", re.ASCII)
DIGEST_RE = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
ACCESS_TTL = 10 * 60
REMEMBER_TTL = 7 * 24 * 60 * 60
SESSION_TTL = 12 * 60 * 60
MAX_SESSIONS = 32
security = HTTPBearer(auto_error=False)
router = APIRouter(prefix="/api/auth", tags=["Owner browser session"])


def _configured_token() -> str:
    token = (settings.app_token or "").strip()
    return token if token and token != "demo-token-change-in-prod" and not token.lower().startswith("your_") else ""


def primary_owner_bearer(credentials: HTTPAuthorizationCredentials | None) -> bool:
    token = _configured_token()
    supplied = credentials.credentials.strip() if credentials and credentials.credentials else ""
    return bool(token and hmac.compare_digest(token.encode(), supplied.encode()))


def _sign(token: str, purpose: str, payload: str) -> str:
    return hmac.new(token.encode(), (purpose + "\n" + payload).encode(), hashlib.sha256).hexdigest()


def _cookie_digest(value: str | None) -> str | None:
    if not isinstance(value, str) or not COOKIE_RE.fullmatch(value):
        return None
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _row_expiry(row: SettingKV | None, token: str, digest: str, now: int) -> int | None:
    try:
        if row is None:
            return None
        payload = json.loads(row.value_json)
        expiry = payload["expires"]
        binding = payload["binding"]
        if (type(expiry) is not int or expiry <= now
                or expiry > now + REMEMBER_TTL or not isinstance(binding, str)
                or not hmac.compare_digest(binding.encode(), _sign(token, "refresh-v1", digest).encode())):
            return None
        return expiry
    except (KeyError, TypeError, ValueError):
        return None


def valid_owner_bearer(request: Request, credentials: HTTPAuthorizationCredentials | None) -> bool:
    """Validate CLI bearer or a revocable browser grant; cache only within request."""
    if primary_owner_bearer(credentials):
        return True
    token = _configured_token()
    supplied = credentials.credentials.strip() if credentials and credentials.credentials else ""
    if not token or not settings.is_production or not supplied.startswith(ACCESS_PREFIX + ".") or len(supplied) > 180:
        return False
    parts = supplied.split(".")
    if len(parts) != 4:
        return False
    _, digest, expiry_text, signature = parts
    if not DIGEST_RE.fullmatch(digest) or not DIGEST_RE.fullmatch(signature) or not expiry_text.isascii() or not expiry_text.isdigit():
        return False
    now = int(time.time())
    expiry = int(expiry_text)
    if expiry <= now or expiry > now + ACCESS_TTL:
        return False
    if not hmac.compare_digest(_sign(token, "access-v1", digest + "." + expiry_text), signature):
        return False
    # Strict routes may check again after the global guard. Never cache across
    # requests: a lock must revoke even another tab's existing access grant.
    cached = getattr(request.state, "owner_browser_session", None)
    if cached == digest:
        return True
    try:
        with SessionLocal() as db:
            session_expiry = _row_expiry(db.get(SettingKV, KEY_PREFIX + digest), token, digest, now)
    except Exception:
        return False
    if session_expiry is None or expiry > session_expiry:
        return False
    request.state.owner_browser_session = digest
    request.state.owner_browser_access_expiry = expiry
    request.state.owner_browser_token_binding = _sign(token, "stream-v1", digest)
    return True



async def browser_stream_authorized(request: Request) -> bool:
    """Bound browser SSE leases and recheck revocation at most once a minute.

    Ordinary machine/CLI token streams retain their original behavior. Keep
    database lookups off the event loop and never read per market tick.
    """
    digest = getattr(request.state, "owner_browser_session", None)
    if digest is None:
        return True
    now = int(time.time())
    if now >= getattr(request.state, "owner_browser_access_expiry", 0):
        return False
    token = _configured_token()
    if not token or not hmac.compare_digest(
        getattr(request.state, "owner_browser_token_binding", ""),
        _sign(token, "stream-v1", digest),
    ):
        return False
    monotonic = time.monotonic()
    if monotonic < getattr(request.state, "owner_stream_next_check", 0):
        return True

    def active():
        try:
            with SessionLocal() as db:
                return _row_expiry(db.get(SettingKV, KEY_PREFIX + digest), token, digest, now) is not None
        except Exception:
            return False

    if not await asyncio.to_thread(active):
        return False
    request.state.owner_stream_next_check = monotonic + 60
    return True

def _check_first_party(request: Request, response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Pragma"] = "no-cache"
    # The canonical HTTPS UI calls /api/auth through the existing first-party
    # Vercel rewrite; do not permit arbitrary Vercel previews or CORS callers.
    if not settings.is_production or not _configured_token():
        raise HTTPException(401, "Owner browser sessions unavailable.", headers={"Cache-Control": "private, no-store"})
    if (request.headers.get("origin") != settings.owner_session_origin
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
        raise HTTPException(403, "Owner session requires the first-party workspace.", headers={"Cache-Control": "private, no-store"})


def _access_grant(token: str, digest: str, session_expiry: int, now: int):
    expiry = min(now + ACCESS_TTL, session_expiry)
    signed = digest + "." + str(expiry)
    return {
        "status": "OK",
        "access_token": f"{ACCESS_PREFIX}.{signed}.{_sign(token, 'access-v1', signed)}",
        "expires_in": expiry - now,
    }


def _delete_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")


def _set_cookie(response: Response, value: str, remembered: bool) -> None:
    # __Host- requires Secure, no Domain, Path=/; browser never exposes value to
    # document.cookie and cross-site requests cannot send the refresh cookie.
    response.set_cookie(COOKIE, value, max_age=REMEMBER_TTL if remembered else None,
                        path="/", secure=True, httponly=True, samesite="strict")


class SessionLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    remember: StrictBool = False


@router.post("/session")
def create_session(payload: SessionLogin, request: Request, response: Response,
                   credentials: HTTPAuthorizationCredentials = Security(security), db: Session = Depends(get_db)):
    _check_first_party(request, response)
    # Only the main owner API bearer can create a remembered device, never an
    # access grant stolen from an existing session.
    if not primary_owner_bearer(credentials):
        raise HTTPException(401, "Invalid owner API token.", headers={"Cache-Control": "private, no-store"})
    token, now = _configured_token(), int(time.time())
    prior = _cookie_digest(request.cookies.get(COOKIE))
    # Serialize the small login namespace on PostgreSQL so the device bound
    # remains true across multiple worker processes and simultaneous logins.
    if db.bind and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": 174509327413})
    # Keep device slots bounded. Read only this namespace during intentional
    # login, not hourly scans nor ordinary API traffic.
    rows = db.scalars(select(SettingKV).where(SettingKV.key >= KEY_PREFIX, SettingKV.key < KEY_PREFIX[:-1] + ";").order_by(SettingKV.key).limit(MAX_SESSIONS + 1)).all()
    active = []
    for row in rows:
        if not row.key.startswith(KEY_PREFIX):
            continue
        digest = row.key.removeprefix(KEY_PREFIX)
        if digest == prior or not DIGEST_RE.fullmatch(digest) or _row_expiry(row, token, digest, now) is None:
            db.delete(row)
        else:
            active.append(row)
    if len(active) >= MAX_SESSIONS or len(rows) > MAX_SESSIONS:
        raise HTTPException(409, "Too many remembered devices. Lock an existing device first.", headers={"Cache-Control": "private, no-store"})
    value = secrets.token_urlsafe(32)
    digest = _cookie_digest(value)
    assert digest is not None
    expiry = now + (REMEMBER_TTL if payload.remember else SESSION_TTL)
    db.add(SettingKV(key=KEY_PREFIX + digest, value_json=json.dumps({
        "expires": expiry, "binding": _sign(token, "refresh-v1", digest),
    })))
    db.commit()
    _set_cookie(response, value, payload.remember)
    return _access_grant(token, digest, expiry, now)


@router.post("/session/restore")
def restore_session(request: Request, response: Response, db: Session = Depends(get_db)):
    _check_first_party(request, response)
    digest = _cookie_digest(request.cookies.get(COOKIE))
    token, now = _configured_token(), int(time.time())
    expiry = _row_expiry(db.get(SettingKV, KEY_PREFIX + digest), token, digest, now) if digest else None
    if not digest or expiry is None:
        # Expired/rotated/revoked cookies fail closed. A plain missing/expired
        # session does not require logging a fault.
        _delete_cookie(response)
        response.status_code = 401
        return {"status": "LOCKED"}
    return _access_grant(token, digest, expiry, now)


@router.post("/session/lock")
def lock_session(request: Request, response: Response, credentials: HTTPAuthorizationCredentials = Security(security), db: Session = Depends(get_db)):
    _check_first_party(request, response)
    digest = _cookie_digest(request.cookies.get(COOKIE))
    digests = {digest} if digest else set()
    if valid_owner_bearer(request, credentials):
        access_digest = getattr(request.state, "owner_browser_session", None)
        if access_digest:
            digests.add(access_digest)
    if digests:
        db.execute(delete(SettingKV).where(SettingKV.key.in_([KEY_PREFIX + d for d in digests])))
        db.commit()
    _delete_cookie(response)
    return {"status": "LOCKED"}
