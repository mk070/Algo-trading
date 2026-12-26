"""Private prospective samples of actual Upstox top-of-book, not historical ticks.

At most one immutable sample for each completed regular-session 15-minute slot.
No full chain, provider responses, credentials, synthetic prices, or backfilling.
These are research observations independent of paper candidate eligibility/fills.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Any, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import SettingKV
from app.fno.engine import (
    IST, UTC, OPEN_TIME, MAX_QUOTE_AGE_SECONDS, aware_time, required_time,
    snapshot_has_observed_market, _normalize_candles, _number, _whole_positive,
)

logger = logging.getLogger(__name__)
ARCHIVE_PREFIX = "fno_paper:v1:sample:"
SAMPLE_VERSION = "upstox-nifty-atm-15m-slot-v1"
# 375-minute regular session, strictly inside market hours: the 25th candle
# finishes at close, so only the first 24 completed slots are sampled.
MAX_SAMPLES_PER_SESSION = 24


def _actual_quote(contract: dict, now: dt.datetime, day: dt.date) -> Optional[dict]:
    """Record actual paired entry-universe depth, even if unaffordable/illiquid.

    Do not apply the experiment's entry cost, spread, OI or lot-depth thresholds:
    rejecting a paper candidate is itself useful data. Still require every sampled
    quote field to be present and numerically valid, not a placeholder.
    """
    if not isinstance(contract, dict) or contract.get("selection_eligible") is not True:
        return None
    key, option_type = contract.get("instrument_key"), contract.get("option_type")
    if not isinstance(key, str) or not key.startswith("NSE_FO|") or option_type not in {"CE", "PE"}:
        return None
    # Provider keys use NSE_FO|<numeric exchange token>. Never persist arbitrary strings.
    if not key.split("|", 1)[1].isdigit():
        return None
    try:
        expiry = dt.date.fromisoformat(str(contract["expiry"]))
        quote_time = required_time(contract["quote_timestamp"])
    except (KeyError, ValueError, TypeError):
        return None
    if not 7 <= (expiry - day).days <= 21:
        return None
    if quote_time.astimezone(IST).date() != day or not 0 <= (now - quote_time).total_seconds() <= MAX_QUOTE_AGE_SECONDS:
        return None
    lot, bid_size, ask_size = (_whole_positive(contract.get(k)) for k in ("lot_size", "bid_size", "ask_size"))
    tick, strike, bid, ask, volume, oi = (_number(contract.get(k)) for k in ("tick_size", "strike", "bid", "ask", "volume", "oi"))
    if None in (lot, bid_size, ask_size, tick, strike, bid, ask, volume, oi):
        return None
    if tick <= 0 or strike <= 0 or bid <= 0 or ask < bid or volume < 0 or oi < 0 or not volume.is_integer():
        return None
    return {"instrument_key": key, "expiry": expiry.isoformat(), "strike": strike, "option_type": option_type,
            "lot_size": lot, "tick_size": tick, "bid": bid, "ask": ask, "bid_size": bid_size,
            "ask_size": ask_size, "volume": int(volume), "oi": oi, "quote_timestamp": quote_time.isoformat()}


def build_observation(snapshot: Any, now: Any = None) -> tuple[Optional[dict], str]:
    """Pure whitelist normalization; no synthetic values or historical reconstruction."""
    at = aware_time(now)
    if not isinstance(snapshot, dict) or snapshot.get("status") != "READY" or not snapshot_has_observed_market(snapshot, at):
        return None, "NO_VALID_OPEN_SESSION_OBSERVATION"
    if snapshot.get("underlying") != "NIFTY":
        return None, "INVALID_UNDERLYING"
    candle_source = snapshot.get("candles_source", "upstox")
    if candle_source not in {"upstox", "angelone"}:
        return None, "UNVERIFIED_CANDLE_SOURCE"
    spot = _number(snapshot.get("spot"))
    try:
        spot_time = required_time(snapshot["spot_timestamp"])
        provider_time = required_time(snapshot["as_of"])
    except (KeyError, ValueError, TypeError):
        return None, "MISSING_OBSERVED_TIMESTAMP"
    day = at.astimezone(IST).date()
    if spot is None or spot <= 0 or spot_time.astimezone(IST).date() != day or not 0 <= (at - spot_time).total_seconds() <= MAX_QUOTE_AGE_SECONDS:
        return None, "STALE_OR_INVALID_SPOT"
    candles, reason = _normalize_candles(snapshot, at)
    if not candles:
        return None, reason
    latest = candles[-1]
    start = latest["timestamp"]
    session_start = dt.datetime.combine(day, OPEN_TIME, IST)
    slot = int((start - session_start).total_seconds() // (15 * 60))
    if start.date() != day or not 0 <= slot < MAX_SAMPLES_PER_SESSION or start != session_start + dt.timedelta(minutes=15 * slot):
        return None, "OUTSIDE_BOUNDED_COMPLETED_SESSION_SLOTS"
    raw_contracts = snapshot.get("contracts")
    if not isinstance(raw_contracts, list):
        return None, "MISSING_PAIRED_OPTIONS"
    # The provider selects exactly its declared near-ATM CE/PE pair. Ignore held-only
    # contract quotes; those already have a separate position/event paper ledger.
    eligible = [c for c in raw_contracts if isinstance(c, dict) and c.get("selection_eligible") is True]
    if len(eligible) != 2:
        return None, "MISSING_OR_AMBIGUOUS_PAIRED_OPTIONS"
    quotes = [_actual_quote(c, at, day) for c in eligible]
    if any(q is None for q in quotes):
        return None, "INVALID_OR_STALE_OPTION_QUOTE"
    call, put = sorted(quotes, key=lambda c: c["option_type"])
    if ((call["option_type"], put["option_type"]) != ("CE", "PE") or call["instrument_key"] == put["instrument_key"]
            or call["expiry"] != put["expiry"] or call["strike"] != put["strike"]):
        return None, "MISMATCHED_OPTION_PAIR"
    sample = {"version": SAMPLE_VERSION, "source": "upstox", "kind": "prospective_sampled_top_of_book",
              "not_historical_tick_or_full_chain": True, "session_date": day.isoformat(), "slot_index": slot,
              "slot_start": start.astimezone(UTC).isoformat(), "slot_end": (start + dt.timedelta(minutes=15)).astimezone(UTC).isoformat(),
              "observed_at": at.isoformat(), "provider_as_of": provider_time.isoformat(), "underlying": "NIFTY",
              "underlying_candle_source": candle_source, "spot_and_option_quote_source": "upstox",
              "spot": spot, "spot_timestamp": spot_time.isoformat(),
              "completed_underlying_candle": {"timestamp": start.astimezone(UTC).isoformat(), **{k: latest[k] for k in ("open", "high", "low", "close")}},
              "contracts": [call, put]}
    # Preserve actual optional underlying index volume, but never synthesize it.
    matching = [c for c in snapshot.get("completed_candles", []) if isinstance(c, dict) and c.get("timestamp") and required_time(c["timestamp"]) == start.astimezone(UTC)]
    if len(matching) == 1:
        volume = _number(matching[0].get("volume"))
        if volume is not None and volume >= 0:
            sample["completed_underlying_candle"]["volume"] = volume
    return sample, "OK"


def archive_observation(db: Session, snapshot: Any, now: Any = None) -> dict:
    """Append an immutable sample in its own transaction, after paper ledger commit.

    PostgreSQL/SQLite ON CONFLICT DO NOTHING on SettingKV's primary key provides
    cross-process atomic idempotency, including simultaneous first observations.
    No update/overwrite or other state change. Do not call before paper commit.
    """
    try:
        sample, reason = build_observation(snapshot, now)
        if sample is None:
            return {"status": "SKIPPED", "reason": reason}
        key = f"{ARCHIVE_PREFIX}{sample['session_date']}:{sample['slot_index']:02d}"
        dialect = db.get_bind().dialect.name
        insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        if insert is None:
            raise RuntimeError("Unsupported sample storage dialect")
        payload = json.dumps(sample, allow_nan=False, separators=(",", ":"), sort_keys=True)
        statement = insert(SettingKV).values(key=key, value_json=payload, updated_at=aware_time(sample["observed_at"]))
        result = db.execute(statement.on_conflict_do_nothing(index_elements=["key"]))
        inserted = result.rowcount == 1
        db.commit()
        return {"status": "STORED" if inserted else "DUPLICATE", "key": key, "session_date": sample["session_date"], "slot_index": sample["slot_index"]}
    except Exception as exc:
        db.rollback()
        logger.warning("F&O prospective sample unavailable (%s)", type(exc).__name__)
        return {"status": "UNAVAILABLE", "reason": "Sample archive failed closed; paper ledger unchanged"}
