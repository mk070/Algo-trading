"""Private read-only charts of exact persisted paper option events.

Only the recorded, currently verified contract key may request option candles.
No broker orders, evaluations, alerts, account writes or index proxy.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import re
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.fno import service
from app.fno.provider import (
    IST, UTC, CANDLE_INTERVAL, OPTION_KEY, _expected_slots, _normalized_candles,
    DataUnavailable, fno_provider,
)
from app.models import SettingKV

logger = logging.getLogger(__name__)
_ID = re.compile(r"^[0-9a-f]{64}$")


def _price(value):
    try:
        v = float(value)
        return v if math.isfinite(v) and v > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _timestamp(value):
    try:
        stamp = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return stamp.astimezone(UTC) if stamp.tzinfo else None
    except (ValueError, TypeError):
        return None


def _event_row(db: Session, event_id: str):
    if not _ID.fullmatch(event_id or ""):
        return None
    row = db.query(SettingKV).filter(SettingKV.key == service.EVENT_PREFIX + event_id).first()
    if row is None:
        return None
    event = service._decode(row)
    return event if event.get("event_id") == event_id else None


def _paired_event(db, strategy_id, signal_key, kind, contract):
    if not isinstance(strategy_id, str) or not isinstance(signal_key, str) or not signal_key:
        return None
    event = _event_row(db, service._event_id(strategy_id, kind, signal_key))
    if (event is None or event.get("strategy_id") != strategy_id or event.get("signal_key") != signal_key
            or event.get("event_type") != kind):
        return None
    other = event.get("contract")
    if isinstance(contract, dict) and isinstance(other, dict) and service._same_contract(contract, other):
        return event
    return None


def _contract_candles(contract, day, now):
    if not isinstance(contract, dict) or not OPTION_KEY.fullmatch(str(contract.get("instrument_key", ""))):
        return [], "DATA_UNAVAILABLE", "No verified option contract was selected; no index proxy chart."
    try:
        expiry = dt.date.fromisoformat(contract["expiry"])
    except (KeyError, TypeError, ValueError):
        return [], "DATA_UNAVAILABLE", "The recorded contract expiry is unavailable."
    today = now.astimezone(IST).date()
    if expiry < today:
        return [], "DATA_UNAVAILABLE", "Contract expired; free expired option candles are unavailable. Recorded paper execution retained."
    if day is None or day > today or day > expiry or day < today - dt.timedelta(days=30):
        return [], "DATA_UNAVAILABLE", "The requested session is outside verified active-contract history."
    slots = set(_expected_slots(day, day, now))
    if not slots:
        return [], "DATA_UNAVAILABLE", "No completed NSE candles for the recorded session."
    try:
        key = contract["instrument_key"]
        live = fno_provider._contract_metadata(today).get(key)
        if not live or not service._same_contract(contract, live):
            return [], "DATA_UNAVAILABLE", "The recorded option identity is no longer verified; no substitute."
        if day == today:
            path = f"/v3/historical-candle/intraday/{quote(key, safe='')}/minutes/15"
        else:
            path = f"/v3/historical-candle/{quote(key, safe='')}/minutes/15/{day}/{day}"
        payload = fno_provider._get(path)
        if not isinstance(payload, dict):
            raise DataUnavailable("INVALID_OPTION_HISTORY")
        actual = _normalized_candles(payload.get("candles"), slots)
    except Exception as exc:
        logger.info("F&O option chart unavailable (%s)", type(exc).__name__)
        return [], "DATA_UNAVAILABLE", "Actual option-contract candles could not be retrieved; execution audit retained."
    bars = [{
        "time": int(stamp.timestamp()), "open": row["open"], "high": row["high"],
        "low": row["low"], "close": row["close"], "volume": row["volume"],
    } for stamp, row in sorted(actual.items())]
    if not bars:
        return [], "DATA_UNAVAILABLE", "No genuine option candles for this session."
    return (bars, "READY" if set(actual) == slots else "PARTIAL",
            "Actual Upstox 15-minute option-premium candles; retrospective chart context, not execution-quote evidence. "
            "Unavailable intervals remain missing; recorded bid/ask paper fills are distinct.")


def _build(db, event, position, strategy_id, now):
    contract = (position or event or {}).get("contract")
    signal_key = (position or event or {}).get("signal_key")
    entry = _paired_event(db, strategy_id, signal_key, "ENTRY", contract)
    exit_event = _paired_event(db, strategy_id, signal_key, "EXIT", contract)
    signal = _paired_event(db, strategy_id, signal_key, "SIGNAL", contract)
    if event and event.get("event_type") == "SIGNAL":
        signal = event
    source = position or entry or {}
    entry_date = source.get("entered_at") or (entry or {}).get("observed_at")
    entry_price = _price(source.get("entry_price") or (entry or {}).get("price"))
    if exit_event and not entry_date:
        entry_date = exit_event.get("entered_at")
        entry_price = _price(exit_event.get("entry_price"))
    if not _timestamp(entry_date) or not entry_price:
        entry_date = entry_price = None
    exit_date = (exit_event or {}).get("observed_at")
    exit_price = _price((exit_event or {}).get("price"))
    if not _timestamp(exit_date) or not exit_price:
        exit_date = exit_price = None
    stop_price = _price(source.get("stop_price") or (exit_event or {}).get("stop_price"))
    planned_exit = source.get("planned_exit_at") or (exit_event or {}).get("planned_exit_at")
    planned_exit = planned_exit if _timestamp(planned_exit) else None
    session_date = (position or event or entry or {}).get("session_date")
    try:
        day = dt.date.fromisoformat(session_date)
    except (TypeError, ValueError):
        day = None
    bars, state, note = _contract_candles(contract, day, now)
    label = "NIFTY option (contract unavailable)"
    if isinstance(contract, dict):
        label = f"NIFTY {contract.get('strike', '')} {contract.get('option_type', '')} {contract.get('expiry', '')}".strip()
    markers = []
    def add_marker(date, price, kind, text, color):
        stamp = _timestamp(date)
        if stamp is None:
            return
        unix = int(stamp.timestamp())
        markers.append(dict(date=date, time=unix - unix % int(CANDLE_INTERVAL.total_seconds()),
                            price=price, type=kind, label=text, color=color))
    add_marker((signal or {}).get("observed_at"), None, "SIGNAL", "Recorded paper signal", "#a78bfa")
    if entry_price:
        add_marker(entry_date, entry_price, "BUY", "Recorded simulated entry", "#34d399")
    add_marker(planned_exit, None, "PLANNED_EXIT", "Time exit target", "#fbbf24")
    if exit_price:
        add_marker(exit_date, exit_price, "SELL", "Recorded simulated exit", "#60a5fa")
    segments = []
    start = _timestamp(entry_date)
    end = _timestamp(exit_date) if exit_date else (_timestamp((position or {}).get("last_mark_at")) or start)
    if start and end and end >= start:
        start_unix, end_unix = int(start.timestamp()), int(end.timestamp())
        step = int(CANDLE_INTERVAL.total_seconds())
        for price, kind, color in ((entry_price, "ENTRY", "#34d399"), (stop_price, "STOP", "#ef4444")):
            if price:
                segments.append(dict(startDate=start.isoformat(), endDate=end.isoformat(),
                                     startTime=start_unix - start_unix % step, endTime=end_unix - end_unix % step,
                                     price=price, type=kind, color=color, style="solid" if kind == "ENTRY" else "dashed"))
    status = "CLOSED" if exit_date else ("OPEN" if entry_date else (event or {}).get("event_type", "UNKNOWN"))
    return {
        "symbol": label, "timeframe": "15m", "source": "upstox_option", "bars": bars,
        "markers": markers, "segments": segments,
        "history": {"source": "upstox_option", "price_basis": "raw_option", "status": state, "note": note,
                    "first_time": bars[0]["time"] if bars else None, "last_time": bars[-1]["time"] if bars else None,
                    "next_before": None, "has_more": False},
        "trade_info": {"symbol": label, "contract": contract, "source": "fno_paper", "status": status,
                       "strategy_id": strategy_id, "signal_date": (signal or {}).get("observed_at"),
                       "entry_date": entry_date, "entry_price": entry_price, "entry_quote_at":
                           (position or {}).get("entry_quote_at") or (entry or {}).get("quote_timestamp") or (exit_event or {}).get("entry_quote_at"),
                       "exit_date": exit_date, "exit_price": exit_price,
                       "exit_quote_at": (exit_event or {}).get("quote_timestamp"),
                       "stop_price": stop_price, "target_price": None,
                       "planned_exit_date": planned_exit, "exit_reason": (exit_event or {}).get("reason"),
                       "reason_text": (event or position or {}).get("reason"),
                       "signal_key": signal_key, "paper_only": True},
    }


def event_chart(db: Session, event_id: str, now: dt.datetime):
    event = _event_row(db, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Paper event not found")
    strategy_id = event.get("strategy_id")
    position = None
    try:
        state = service._read_state(db)
        current = (state or {}).get("accounts", {}).get(strategy_id, {}).get("open_position")
        if (current and current.get("signal_key") == event.get("signal_key")
                and isinstance(current.get("contract"), dict) and isinstance(event.get("contract"), dict)
                and service._same_contract(current["contract"], event["contract"])):
            position = current
    except (ValueError, KeyError, TypeError):
        pass  # Event audit remains useful even if the current state is invalid.
    return _build(db, event, position, strategy_id, now)


def position_chart(db: Session, strategy_id: str, now: dt.datetime, signal_key=None):
    current = service._read_state(db)
    account = (current or {}).get("accounts", {}).get(strategy_id)
    position = (account or {}).get("open_position")
    if not position:
        raise HTTPException(status_code=404, detail="No current paper position")
    if signal_key is not None and position.get("signal_key") != signal_key:
        raise HTTPException(status_code=409, detail="Paper position changed; refresh current records")
    entry = _paired_event(db, strategy_id, position.get("signal_key"), "ENTRY", position.get("contract"))
    return _build(db, entry, position, strategy_id, now)
