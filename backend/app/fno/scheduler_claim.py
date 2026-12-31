"""Isolated scheduling authority and durable at-most-once admission.

Uses only existing SettingKV rows; no provider or ledger mutations. A lease is
an observation deadline, not authority to reclaim an ambiguous prior dispatch.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import update, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.fno.engine import IST, UTC, VERSION, ENTRY_CUTOFF, PENDING_MINUTES, aware_time, regular_market_open
from app.models import SettingKV

AUTHORITY_KEY = "fno_scheduler:v1:authority"
ACTIVE_KEY = "fno_scheduler:v1:active"
SLOT_PREFIX = "fno_scheduler:v1:slot:"
VERSION_ID = "fno-paper-slot-v1"
FOLLOWUP_ID = "fno-paper-slot-followup-v1"
FOLLOWUP_OFFSET = dt.timedelta(minutes=4)
FOLLOWUP_WAIT = dt.timedelta(seconds=60)
FOLLOWUP_MARGIN = dt.timedelta(seconds=95)
MAX_LATE = dt.timedelta(minutes=2)
LEASE_LENGTH = dt.timedelta(minutes=3)
HEX = re.compile(r"[0-9a-f]{64}\Z")


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)


def stamp(at):
    return aware_time(at).isoformat(timespec="seconds")


def strategy_hash(definitions):
    """Exact saved strategy configuration, not a claim of profitability."""
    # Account/pending state changes through the session, so hash only frozen
    # rules rather than the mutable has_open_position/has_pending_signal view.
    fields = ("strategy_id", "name", "template", "enabled", "parameters", "revision")
    records = sorted([{k: d[k] for k in fields} for d in definitions], key=lambda d: d["strategy_id"])
    return hashlib.sha256(encode({"engine": VERSION, "definitions": records}).encode()).hexdigest()


@dataclass(frozen=True)
class SlotIntent:
    session: dt.date
    slot_index: int
    config_hash: str
    phase: str = "primary"

    def __post_init__(self):
        if (type(self.session) is not dt.date or type(self.slot_index) is not int or not 0 <= self.slot_index < 24
                or type(self.config_hash) is not str or not HEX.fullmatch(self.config_hash)
                or self.phase not in ("primary", "followup")):
            raise ValueError("Invalid slot identity")
        if not regular_market_open(self.intended) or (self.phase == "followup" and self.intended.astimezone(IST).time() >= ENTRY_CUTOFF):
            raise ValueError("Not a verified regular NSE session")

    @property
    def intended(self):
        primary = (dt.datetime.combine(self.session, dt.time(9, 32), IST)
                   + dt.timedelta(minutes=15 * self.slot_index)).astimezone(UTC)
        return primary if self.phase == "primary" else primary + FOLLOWUP_OFFSET

    @property
    def primary_key(self):
        return f"{SLOT_PREFIX}{self.session.isoformat()}:{self.slot_index:02d}"

    @property
    def key(self):
        return self.primary_key if self.phase == "primary" else self.primary_key + ":followup"

    def permitted(self, now):
        now = aware_time(now)
        return regular_market_open(now) and self.intended <= now < self.intended + MAX_LATE

    def body(self):
        return encode({"kind": VERSION_ID if self.phase == "primary" else FOLLOWUP_ID, "session_date": self.session.isoformat(),
                       "slot_index": self.slot_index, "intended_at": stamp(self.intended),
                       "config_hash": self.config_hash})

    @classmethod
    def parse(cls, raw):
        try:
            body = json.loads(raw)
            phase = {VERSION_ID: "primary", FOLLOWUP_ID: "followup"}[body["kind"]]
            intent = cls(dt.date.fromisoformat(body["session_date"]), body["slot_index"], body["config_hash"], phase)
            if raw != intent.body():
                raise ValueError("Noncanonical or unexpected body")
            return intent
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ValueError("Invalid signed slot body") from exc


@dataclass(frozen=True)
class Admission:
    status: str
    claim_id: str | None = None
    slot_key: str | None = None
    lineage: tuple = ()

    @property
    def granted(self):
        return self.status == "CLAIMED"


def _read(db, key):
    row = db.get(SettingKV, key, populate_existing=True)
    return None if row is None else row.value_json


def _value(raw):
    if raw is None:
        return None
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Invalid scheduler control row")
    return value


def _insert(db, key, value, now):
    dialect = db.get_bind().dialect.name
    factory = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
    if factory is None:
        raise ValueError("Unsupported scheduler storage")
    stmt = factory(SettingKV).values(key=key, value_json=encode(value), updated_at=now)
    return db.execute(stmt.on_conflict_do_nothing(index_elements=["key"])).rowcount == 1


def _cas(db, key, expected, value, now):
    return db.execute(update(SettingKV).where(SettingKV.key == key, SettingKV.value_json == expected)
                      .values(value_json=encode(value), updated_at=now)).rowcount == 1


def _serialize(db, authority_raw, now):
    # A compare-and-swap no-op write on the authority row serializes all
    # guarded dispatches and cutover changes (also works for SQLite fixtures).
    # PostgreSQL lock acquisition is explicitly bounded.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET LOCAL lock_timeout = '250ms'"))
    return _cas(db, AUTHORITY_KEY, authority_raw, _value(authority_raw), now)


def expected_authority(intent):
    return {"mode": "qstash", "session_date": intent.session.isoformat(), "config_hash": intent.config_hash}


def mode_allowed(db, runtime_mode, writer, intent=None, *, guard_enabled=False):
    """Read-only gate; cross-process authority mismatches fail closed."""
    if guard_enabled is not True:
        return False
    auth = _value(_read(db, AUTHORITY_KEY))
    if writer == "existing":
        return runtime_mode == "existing" and auth == {"mode": "existing"}
    return (writer == "qstash" and runtime_mode == "qstash" and intent is not None
            and auth == expected_authority(intent))


def pending_identity(account):
    """Exact persisted pending signal identity, never an executable quote."""
    try:
        pending = account["pending_signal"]
        if account.get("enabled") is not True or account.get("open_position") or not pending:
            return None
        sid, key = account["strategy_id"], pending["signal_key"]
        contract = pending["contract"]["instrument_key"]
        quantity = pending["quantity"]
        day = dt.date.fromisoformat(pending["session_date"])
        if not isinstance(pending.get("created_at"), str) or not isinstance(pending.get("expires_at"), str):
            return None
        created, expires = aware_time(pending["created_at"]), aware_time(pending["expires_at"])
        if (type(sid) is not str or not re.fullmatch(r"[A-Z0-9_a-f]{1,80}", sid)
                or type(key) is not str or not HEX.fullmatch(key)
                or type(contract) is not str or not re.fullmatch(r"NSE_FO\|[0-9]{1,30}", contract)
                or type(quantity) is not int or quantity <= 0
                or created.astimezone(IST).date() != day or expires.astimezone(IST).date() != day
                or not created < expires <= created + dt.timedelta(minutes=PENDING_MINUTES)
                or expires.astimezone(IST).time() > ENTRY_CUTOFF):
            return None
        return {"strategy_id": sid, "signal_key": key, "instrument_key": contract,
                "quantity": quantity, "session_date": day.isoformat(),
                "created_at": created.isoformat(), "expires_at": expires.isoformat()}
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def matching_pending(account, lineage, now):
    identity = pending_identity(account)
    return bool(identity and identity in lineage and aware_time(identity["created_at"]) + FOLLOWUP_WAIT <= now
                and now + FOLLOWUP_MARGIN < aware_time(identity["expires_at"]))


def _primary_lineage(active, result, now):
    if (active.get("phase") != "primary" or result.get("status") != "READY"
            or any(result.get(field) is not True for field in ("paper_only", "storage_available", "provider_market_open", "calendar_open"))):
        return []
    started = aware_time(active["started_at"])
    accounts = result.get("accounts")
    if not isinstance(accounts, list):
        return []
    out = []
    for account in accounts[:6]:
        identity = pending_identity(account)
        if identity and started <= aware_time(identity["created_at"]) <= now and identity not in out:
            out.append(identity)
    return out


def _followup_lineage(db, intent, now):
    parent = _value(_read(db, intent.primary_key))
    if (not parent or parent.get("state") != "RETURNED" or parent.get("phase") != "primary"
            or parent.get("config_hash") != intent.config_hash or parent.get("result_status") != "READY"):
        return ()
    if now < aware_time(parent["finished_at"]) + FOLLOWUP_WAIT:
        return ()
    values = parent.get("pending_lineage")
    if not isinstance(values, list) or len(values) > 6:
        return ()
    return tuple(v for v in values if isinstance(v, dict) and v.get("session_date") == intent.session.isoformat()
                 and aware_time(v["created_at"]) + FOLLOWUP_WAIT <= now
                 and now + FOLLOWUP_MARGIN < aware_time(v["expires_at"]))


def admit(db, *, runtime_mode, writer, now, intent=None, guard_enabled=False):
    """Commit authority and claim BEFORE calling provider or paper engine.

    The original unguarded legacy endpoint bypasses this function entirely.
    Once explicitly enabled, both writers require a matching durable authority.
    Drain old writers before guard/authority transition; never reclaim on expiry.
    """
    if guard_enabled is not True:
        return Admission("GUARD_DISABLED")
    now = aware_time(now)
    try:
        if writer == "qstash" and (intent is None or not intent.permitted(now)):
            db.rollback()
            return Admission("SLOT_OUTSIDE_WINDOW")
        raw = _read(db, AUTHORITY_KEY)
        if raw is None or not mode_allowed(db, runtime_mode, writer, intent, guard_enabled=True):
            db.rollback()
            return Admission("WRITER_NOT_AUTHORIZED")
        if not _serialize(db, raw, now):
            db.rollback()
            return Admission("AUTHORITY_CHANGED")
        # Read lock/slot only after authority lock, not a stale cached row.
        if intent is not None and _read(db, intent.key) is not None:
            db.rollback()
            return Admission("SLOT_ALREADY_CLAIMED")
        active_raw = _read(db, ACTIVE_KEY)
        active = _value(active_raw)
        if active is not None and active.get("state") != "IDLE":
            expired = now >= aware_time(active["lease_until"])
            db.rollback()
            return Admission("RECONCILIATION_REQUIRED" if expired else "WRITER_BUSY")
        lineage = _followup_lineage(db, intent, now) if intent is not None and intent.phase == "followup" else ()
        if intent is not None and intent.phase == "followup" and not lineage:
            db.rollback()
            return Admission("NO_TIMELY_PRIMARY_PENDING")
        claim_id = uuid.uuid4().hex
        claim = {"state": "RUNNING", "writer": writer, "claim_id": claim_id,
                 "started_at": now.isoformat(), "lease_until": (now + LEASE_LENGTH).isoformat(),
                 "phase": intent.phase if intent else None,
                 "slot_key": intent.key if intent else None,
                 "intended_at": stamp(intent.intended) if intent else None,
                 "config_hash": intent.config_hash if intent else None}
        locked = (_insert(db, ACTIVE_KEY, claim, now) if active_raw is None
                  else _cas(db, ACTIVE_KEY, active_raw, claim, now))
        if not locked or (intent is not None and not _insert(db, intent.key, claim, now)):
            db.rollback()
            return Admission("CLAIM_CONFLICT")
        db.commit()
        return Admission("CLAIMED", claim_id, intent.key if intent else None, lineage)
    except Exception:
        db.rollback()
        return Admission("CLAIM_STORAGE_UNAVAILABLE")


def finish(db, admission, now, result):
    """Record terminal attempt, not a replayable provider result or a fill.

    Storage uncertainty leaves active row running; never free another writer or
    permit retry of a potentially committed slot.
    """
    now = aware_time(now)
    if not admission.granted or not admission.claim_id or result.get("storage_available") is False:
        db.rollback()
        return "RECONCILIATION_REQUIRED"
    try:
        authority = _read(db, AUTHORITY_KEY)
        if authority is None or not _serialize(db, authority, now):
            db.rollback()
            return "RECONCILIATION_REQUIRED"
        raw = _read(db, ACTIVE_KEY)
        active = _value(raw)
        if not active or active.get("state") != "RUNNING" or active.get("claim_id") != admission.claim_id or active.get("slot_key") != admission.slot_key:
            db.rollback()
            return "RECONCILIATION_REQUIRED"
        # The actual engine result stays in the existing paper audit/ledger.
        status = result.get("status")
        if type(status) is not str or not re.fullmatch(r"[A-Z_]{1,50}", status):
            db.rollback()
            return "RECONCILIATION_REQUIRED"
        if admission.slot_key:
            slot_raw = _read(db, admission.slot_key)
            if _value(slot_raw) != active or not _cas(db, admission.slot_key, slot_raw,
                    {**active, "state": "RETURNED", "finished_at": now.isoformat(), "result_status": status,
                     "pending_lineage": _primary_lineage(active, result, now)}, now):
                db.rollback()
                return "RECONCILIATION_REQUIRED"
        if not _cas(db, ACTIVE_KEY, raw, {"state": "IDLE", "last_finished_at": stamp(now)}, now):
            db.rollback()
            return "RECONCILIATION_REQUIRED"
        db.commit()
        return "RECORDED"
    except Exception:
        db.rollback()
        return "RECONCILIATION_REQUIRED"


def configure_guarded_authority(db, value, now):
    """Offline/operator reviewed cutover helper. Not exposed by any route.

    Calling initial preparation is subject to external quiescence on the older
    unguarded writer. Subsequent changes serialize with guarded admission and
    refuse active/ambiguous leases. No automatic recovery.
    """
    now = aware_time(now)
    try:
        if value != {"mode": "existing"}:
            intent = SlotIntent(dt.date.fromisoformat(value["session_date"]), 0, value["config_hash"])
            if value != expected_authority(intent):
                raise ValueError("Invalid authority")
        raw = _read(db, AUTHORITY_KEY)
        if raw is None:
            if value != {"mode": "existing"} or not _insert(db, AUTHORITY_KEY, value, now):
                db.rollback()
                return False
        else:
            if not _serialize(db, raw, now):
                db.rollback()
                return False
            active = _value(_read(db, ACTIVE_KEY))
            if active is not None and active.get("state") != "IDLE":
                db.rollback()
                return False
            if not _cas(db, AUTHORITY_KEY, raw, value, now):
                db.rollback()
                return False
        db.commit()
        return True
    except Exception:
        db.rollback()
        return False
