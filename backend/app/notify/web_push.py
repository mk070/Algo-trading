"""Owner-only, opt-in, paper notification delivery.

The committed Alert ledger is the source/inbox. No broker/strategy calls occur
here. PostgreSQL uniqueness and leased claims protect independent workers.
Web Push is at-least-once for ambiguous network failures; the service worker
uses a stable notification tag. ACCEPTED means push-service acceptance only.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import math
import re
import uuid
from html.parser import HTMLParser
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sqlalchemy import and_, exists, or_, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models import Alert, PushDelivery, PushDevice, SettingKV
from app.notify.signal_delivery import KEY as PAPER_PREF_KEY, paper_alerts_enabled
from app.settings import settings

logger = logging.getLogger(__name__)
MAX_DEVICES = 8
MAX_ATTEMPTS = 3
FNO_TTL = 300
SWING_TTL = 1800
LEASE_SECONDS = 60
PAPER_TYPES = frozenset({"LAB_PAPER_SIGNAL", "FNO_PAPER_SIGNAL", "FNO_PAPER_ENTRY",
                         "FNO_PAPER_EXIT", "FNO_PAPER_REVIEW_REQUIRED"})
PUSH_HOSTS = frozenset({"fcm.googleapis.com", "android.googleapis.com",
                        "web.push.apple.com", "updates.push.services.mozilla.com"})
TERMINAL = {"ACCEPTED", "EXPIRED", "SUPPRESSED", "FAILED", "GONE"}


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def aware(value):
    return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def _decode(value: str, size: int) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", value):
        raise ValueError("Invalid base64url key")
    value = value.rstrip("=")
    data = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if len(data) != size:
        raise ValueError("Invalid key size")
    return data


def configured() -> bool:
    if not settings.web_push_enabled:
        return False
    try:
        pub = _decode(settings.web_push_vapid_public_key, 65)
        raw = _decode(settings.web_push_vapid_private_key, 32)
        key = ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
        actual = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        subject = settings.web_push_vapid_subject or ""
        return actual == pub and bool(re.fullmatch(r"mailto:[^\s@]+@[^\s@]+\.[^\s@]+", subject))
    except (ValueError, TypeError, OverflowError):
        return False


def ready() -> bool:
    return configured() and settings.alerts_enabled


def key_id():
    return hashlib.sha256(_decode(settings.web_push_vapid_public_key, 65)).hexdigest()


def validate_endpoint(endpoint: str) -> str:
    if not isinstance(endpoint, str) or not 1 <= len(endpoint) <= 2048 or re.search(r"[\x00-\x20\x7f\\]", endpoint):
        raise ValueError("Unsupported push endpoint")
    url = urlsplit(endpoint)
    if (url.scheme != "https" or url.hostname not in PUSH_HOSTS or url.netloc != url.hostname
            or not url.path.startswith("/") or len(url.path) < 2 or url.fragment):
        raise ValueError("Unsupported push endpoint")
    return endpoint


def validate_subscription(endpoint, p256dh, auth):
    endpoint = validate_endpoint(endpoint)
    point = _decode(p256dh, 65)
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
    _decode(auth, 16)
    return endpoint


def device_id(endpoint):
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


def _pref_since(db):
    row = db.query(SettingKV.updated_at).filter(SettingKV.key == PAPER_PREF_KEY).one_or_none()
    return aware(row[0]) if row and row[0] else None


def registration_status(db, endpoint):
    row = db.get(PushDevice, device_id(validate_endpoint(endpoint)))
    return {"registered": bool(row and row.active and configured() and row.vapid_key_id == key_id())}


def register(db, endpoint, p256dh, auth, now=None):
    if not configured():
        raise RuntimeError("Push is not configured")
    endpoint = validate_subscription(endpoint, p256dh, auth)
    now = now or now_utc()
    did = device_id(endpoint)
    # Serialize registration cap across API workers, without touching paper rows.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(174306281)"))
    row = db.query(PushDevice).filter_by(id=did).with_for_update().one_or_none()
    if row and row.active and row.vapid_key_id == key_id() and row.p256dh == p256dh and row.auth == auth:
        return {"registered": True}
    if db.query(PushDevice).filter(PushDevice.active.is_(True), PushDevice.id != did).count() >= MAX_DEVICES:
        raise ValueError("Device limit reached; remove an existing subscription")
    if row is None:
        row = PushDevice(id=did)
        db.add(row)
    row.endpoint, row.p256dh, row.auth = endpoint, p256dh, auth
    row.vapid_key_id, row.active = key_id(), True
    row.registered_at = row.last_changed_at = now
    db.commit()
    return {"registered": True}


def _revoke(row, now):
    row.active = False
    row.endpoint = row.p256dh = row.auth = ""
    row.last_changed_at = now


def revoke(db, endpoint, now=None):
    now = now or now_utc()
    row = db.query(PushDevice).filter_by(id=device_id(validate_endpoint(endpoint))).with_for_update().one_or_none()
    if row:
        _revoke(row, now)
        db.commit()
    return {"registered": False}


def _payload(alert):
    if alert.type not in PAPER_TYPES or alert.market != "IN":
        return None
    try:
        value = json.loads(alert.payload_json or "{}")
    except (ValueError, TypeError):
        return None
    if not isinstance(value, dict) or value.get("push_eligible") is not True:
        return None
    if value.get("delivery_status") == "SUPPRESSED_BY_OWNER":
        return None
    if alert.type == "LAB_PAPER_SIGNAL":
        if value.get("paper_only") is not True or value.get("kind") not in {
            "ENTRY", "BUY", "EXIT", "SKIPPED", "CANCELLED", "UNRESOLVED"
        }:
            return None
    elif value.get("event_type") != alert.type.removeprefix("FNO_PAPER_"):
        return None
    return value


def _label(alert, payload):
    if alert.type == "LAB_PAPER_SIGNAL":
        labels = {"ENTRY": "Watch only", "BUY": "Paper buy recorded", "EXIT": "Paper exit recorded",
                  "SKIPPED": "Paper setup skipped", "CANCELLED": "Paper setup cancelled",
                  "UNRESOLVED": "Paper setup not verified"}
        return labels[payload["kind"]], "/paper-trading"
    labels = {"SIGNAL": "Watch only", "ENTRY": "Paper buy recorded", "EXIT": "Paper exit recorded",
              "REVIEW_REQUIRED": "Review required"}
    return labels[payload["event_type"]], "/fno-signals"


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
    def handle_data(self, data):
        self.parts.append(data)


def inbox(db, notice=None, now=None):
    """Bounded read of only explicitly Web Push-eligible paper source alerts."""
    now = now or now_utc()
    query = db.query(Alert).filter(Alert.type.in_(PAPER_TYPES),
                                  Alert.ts >= now - dt.timedelta(days=7), Alert.ts <= now)
    rows = query.order_by(Alert.ts.desc(), Alert.id.desc()).limit(100).all()
    if notice and not any(row.id == notice for row in rows):
        row = query.filter(Alert.id == notice).one_or_none()
        if row:
            rows.insert(0, row)
    result = []
    for row in rows:
        payload = _payload(row)
        if not payload:
            continue
        label, path = _label(row, payload)
        parser = _Text()
        parser.feed((row.body or "")[:6000])
        result.append({"id": row.id, "title": label, "symbol": row.symbol,
                       "body": "".join(parser.parts)[:2000], "path": path,
                       "created_at": aware(row.ts).isoformat(), "paper_only": True})
        if len(result) == 50:
            break
    return result


def _insert(db, model):
    if db.get_bind().dialect.name == "postgresql":
        return pg_insert(model)
    if db.get_bind().dialect.name == "sqlite":
        return sqlite_insert(model)
    raise RuntimeError("Unsupported push storage")


def enqueue(db, now):
    """Recover from crashes after source commit, never import historical signals.

    Opt-in is recorded at source claim, device must already be registered, and
    any owner preference change invalidates outstanding pre-change alerts.
    """
    if not ready() or not paper_alerts_enabled(db):
        return 0
    pref_since = _pref_since(db)
    devices = db.query(PushDevice).filter_by(active=True, vapid_key_id=key_id()).all()
    if not devices:
        return 0
    count = 0
    for device in devices:
        cutoff = max(aware(device.registered_at), now - dt.timedelta(seconds=SWING_TTL))
        if pref_since:
            cutoff = max(cutoff, pref_since)
        # Avoid repeatedly transferring already-enqueued alert bodies over Neon.
        source = db.query(Alert).filter(
            Alert.type.in_(PAPER_TYPES), Alert.ts <= now, Alert.ts >= cutoff,
            ~exists().where(PushDelivery.alert_id == Alert.id, PushDelivery.device_id == device.id),
        ).order_by(Alert.ts.desc(), Alert.id.desc()).limit(200).all()
        for row in source:
            if not _payload(row):
                continue
            created = aware(row.ts)
            expires = created + dt.timedelta(seconds=SWING_TTL if row.type == "LAB_PAPER_SIGNAL" else FNO_TTL)
            if expires <= now:
                continue
            stmt = _insert(db, PushDelivery).values(
                alert_id=row.id, device_id=device.id, status="PENDING", attempts=0,
                next_attempt_at=now, expires_at=expires, updated_at=now,
            )
            result = db.execute(stmt.on_conflict_do_nothing(index_elements=["alert_id", "device_id"]))
            count += max(result.rowcount, 0)
    db.commit()
    return count


def _claim(db, now):
    # Stale/expired work is terminal, including claims abandoned by a crash.
    db.query(PushDelivery).filter(
        PushDelivery.status.notin_(TERMINAL), PushDelivery.expires_at <= now,
        or_(PushDelivery.lease_until.is_(None), PushDelivery.lease_until <= now),
    ).update({PushDelivery.status: "EXPIRED", PushDelivery.updated_at: now,
              PushDelivery.claim_token: None, PushDelivery.lease_until: None}, synchronize_session=False)
    db.query(PushDelivery).filter(
        PushDelivery.status == "CLAIMED", PushDelivery.lease_until <= now,
        PushDelivery.attempts >= MAX_ATTEMPTS,
    ).update({PushDelivery.status: "FAILED", PushDelivery.updated_at: now,
              PushDelivery.last_error: "LEASE_EXHAUSTED", PushDelivery.claim_token: None,
              PushDelivery.lease_until: None}, synchronize_session=False)
    row = db.query(PushDelivery).filter(
        PushDelivery.expires_at > now, PushDelivery.attempts < MAX_ATTEMPTS,
        or_(and_(PushDelivery.status.in_(["PENDING", "RETRY"]), PushDelivery.next_attempt_at <= now),
            and_(PushDelivery.status == "CLAIMED", PushDelivery.lease_until <= now)),
    ).order_by(PushDelivery.next_attempt_at, PushDelivery.id).with_for_update(skip_locked=True).first()
    if not row:
        db.commit()
        return None
    token = str(uuid.uuid4())
    row.status, row.claim_token = "CLAIMED", token
    row.lease_until = now + dt.timedelta(seconds=LEASE_SECONDS)
    row.attempts += 1
    row.updated_at = now
    result = (row.id, token, row.alert_id, row.device_id, row.attempts, aware(row.expires_at))
    db.commit()
    return result


def _transport(subscription, data, ttl):
    """Prevent redirects to non-push destinations and redact exceptions at caller."""
    import requests
    from pywebpush import webpush

    class NoRedirect(requests.Session):
        def request(self, *args, **kwargs):
            kwargs["allow_redirects"] = False
            return super().request(*args, **kwargs)

    validate_subscription(subscription["endpoint"], subscription["keys"]["p256dh"], subscription["keys"]["auth"])
    with NoRedirect() as session:
        session.trust_env = False
        response = webpush(
            subscription_info=subscription, data=data,
            vapid_private_key=settings.web_push_vapid_private_key,
            vapid_claims={"sub": settings.web_push_vapid_subject},
            timeout=8, ttl=ttl, requests_session=session,
        )
        return int(response.status_code)


class ConnectionTestCooldown(ValueError):
    def __init__(self, retry_after):
        self.retry_after = max(1, min(300, math.ceil(retry_after)))
        super().__init__("Connection test cooldown")


def send_connection_test(db, endpoint, *, now=None, transport=_transport):
    """Explicit device test: no trading Alert, no retries, no signal relabeling."""
    if not ready():
        raise RuntimeError("Push delivery unavailable")
    now = now or now_utc()
    row = db.query(PushDevice).filter_by(id=device_id(validate_endpoint(endpoint))).with_for_update().one_or_none()
    if not row or not row.active or row.vapid_key_id != key_id():
        raise ValueError("Device not registered")
    if row.last_test_at and now - aware(row.last_test_at) < dt.timedelta(minutes=5):
        raise ConnectionTestCooldown(300 - (now - aware(row.last_test_at)).total_seconds())
    subscription = {"endpoint": row.endpoint, "keys": {"p256dh": row.p256dh, "auth": row.auth}}
    row.last_test_at = now
    db.commit()  # reserve cooldown before the outbound request
    data = json.dumps({"version": 1, "test": True, "expires_at": (now + dt.timedelta(seconds=60)).isoformat()},
                      separators=(",", ":"))
    try:
        code = transport(subscription, data, 60)
    except Exception:
        code = None
    return {"accepted": code in (200, 201, 202, 204), "test_only": True}


def _send_claim(db, claim, now, transport):
    rid, token, alert_id, did, attempt, expires = claim
    device = db.get(PushDevice, did, populate_existing=True)
    alert = db.get(Alert, alert_id, populate_existing=True)
    pref_since = _pref_since(db)
    changed = aware(device.last_changed_at) if device else None
    eligible = (ready() and paper_alerts_enabled(db) and alert and _payload(alert)
                and device and device.active and device.vapid_key_id == key_id()
                and aware(alert.ts) >= aware(device.registered_at)
                and (pref_since is None or aware(alert.ts) >= pref_since))
    # No DB lock is held during network I/O. Revocation cannot retract an already
    # in-flight external request, but blocks every subsequent attempt.
    subscription = {"endpoint": device.endpoint, "keys": {"p256dh": device.p256dh, "auth": device.auth}} if eligible else None
    db.commit()
    current = now()
    status, error = "SUPPRESSED", None
    ttl = int((expires - current).total_seconds())
    if ttl <= 0:
        status = "EXPIRED"
    elif eligible:
        data = json.dumps({"version": 1, "id": alert_id, "paper_only": True,
                           "expires_at": expires.isoformat()}, separators=(",", ":"))
        code = None
        try:
            code = transport(subscription, data, ttl)
        except Exception as exc:
            # pywebpush raises for HTTP failures. Never log endpoints, auth,
            # response payloads, key material or repr(exception).
            response = getattr(exc, "response", None)
            code = getattr(response, "status_code", None) if response is not None else None
        if code in (200, 201, 202, 204):
            status = "ACCEPTED"
        elif code in (404, 410):
            status, error = "GONE", f"HTTP_{code}"
        elif code is None or code in (408, 429) or (isinstance(code, int) and 500 <= code <= 599):
            status = "RETRY" if attempt < MAX_ATTEMPTS else "FAILED"
            error = f"HTTP_{code}" if code else "NETWORK_UNKNOWN"
        else:
            status, error = "FAILED", (f"HTTP_{code}" if isinstance(code, int) else "PUSH_ERROR")
    current = now()
    next_at = current + dt.timedelta(seconds=30 * (2 ** (attempt - 1)))
    if status == "RETRY" and next_at >= expires:
        status = "EXPIRED"
    row = db.query(PushDelivery).filter_by(id=rid, claim_token=token, status="CLAIMED").with_for_update().one_or_none()
    if row is None:
        db.rollback()
        return "CLAIM_LOST"
    row.status, row.last_error, row.updated_at = status, error, current
    row.next_attempt_at, row.claim_token, row.lease_until = next_at, None, None
    if status == "GONE":
        device = db.query(PushDevice).filter_by(id=did).with_for_update().populate_existing().one_or_none()
        if device and aware(device.last_changed_at) == changed:
            _revoke(device, current)
    db.commit()
    return status


def drain(db, *, clock=now_utc, transport=_transport, limit=4):
    """Bounded single invocation; no-op before DB access if feature is off."""
    if not ready():
        return {"enabled": False, "enqueued": 0, "processed": {}}
    counts = {}
    n = enqueue(db, clock())
    for _ in range(max(0, min(limit, 4))):
        claim = _claim(db, clock())
        if not claim:
            break
        status = _send_claim(db, claim, clock, transport)
        counts[status] = counts.get(status, 0) + 1
    return {"enabled": True, "enqueued": n, "processed": counts}


def scheduled_drain():
    if not ready():
        return
    from app.db import SessionLocal
    with SessionLocal() as db:
        try:
            drain(db)
        except Exception as exc:
            db.rollback()
            logger.warning("Web Push worker unavailable (%s)", type(exc).__name__)


def request_awake_drain():
    """Wake the existing bounded worker after a durable eligible alert commit.

    This schedules work; it performs no transport or strategy operation in the
    caller's transaction. Periodic draining remains the retry fallback. Never
    compete with a configured signed hosted dispatcher.
    """
    if not ready() or settings.web_push_qstash_enabled:
        return False
    try:
        from app.scheduler.jobs import scheduler
        if not scheduler.running:
            return False
        job = scheduler.get_job("web_push_outbox")
        if job is None:
            return False
        job.modify(next_run_time=now_utc())
        return True
    except Exception as exc:
        logger.warning("Early Web Push wake unavailable (%s)", type(exc).__name__)
        return False
