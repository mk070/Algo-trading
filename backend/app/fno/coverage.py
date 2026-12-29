"""Calendar-aware visibility of genuine prospective archive windows.

This module uses existing archive metadata only. It never interprets a missing
archive as a scheduler failure, a no-signal result, or an execution/fill.
"""
from __future__ import annotations

import datetime as dt
from app.engine.calendars import NSE_TRADING_HOLIDAYS, get_session_hours, is_exchange_holiday
from app.fno.archive import MAX_SAMPLES_PER_SESSION
from app.fno.engine import OPEN_TIME
from app.paper_monitor import IST, UTC


def _aware(value):
    if not isinstance(value, str):
        raise ValueError("Missing explicit archive timestamp")
    stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("Naive archive timestamp")
    return stamp.astimezone(UTC)


def slot_coverage(day: dt.date, now: dt.datetime, samples, *, archive_available: bool = True) -> dict:
    """24 quote-observation windows, not 25 underlying bars or workflow attempts."""
    base = {
        "status": "UNAVAILABLE", "reason": "Archived observation coverage unavailable.",
        "expected": None, "intended_due": None, "verified": None,
        "unobserved": None, "awaiting": None, "upcoming": None, "slots": [],
    }
    if not archive_available:
        return base
    try:
        if now.tzinfo is None or now.utcoffset() is None or not isinstance(samples, list):
            raise ValueError("Invalid selected-session clock or sample storage")
        now = now.astimezone(UTC)
        if not any(value.year == day.year for value in NSE_TRADING_HOLIDAYS):
            return {**base, "status": "CALENDAR_UNVERIFIED", "reason": "Calendar year is not verified."}
        opened, closed, _ = get_session_hours("IN", day)
        regular = day.weekday() < 5 and not is_exchange_holiday("IN", day) and (opened, closed) == (dt.time(9, 15), dt.time(15, 30))
        if not regular:
            if samples:
                raise ValueError("Archive unexpectedly contains nonregular-session samples")
            return {**base, "status": "NONREGULAR_SESSION", "reason": "No regular prospective sampling windows on this date.",
                    "expected": 0, "intended_due": 0, "verified": 0, "unobserved": 0, "awaiting": 0, "upcoming": 0}
        start = dt.datetime.combine(day, OPEN_TIME, IST).astimezone(UTC)
        recorded = {}
        for sample in samples:
            if (not isinstance(sample, dict) or sample.get("session_date") != day.isoformat()
                    or sample.get("source") != "upstox"):
                raise ValueError("Invalid archive identity")
            index = sample.get("slot_index")
            if type(index) is not int or not 0 <= index < MAX_SAMPLES_PER_SESSION or index in recorded:
                raise ValueError("Invalid or duplicate archive slot")
            candle_start = start + dt.timedelta(minutes=15 * index)
            candle_end = candle_start + dt.timedelta(minutes=15)
            observed = _aware(sample.get("observed_at"))
            if (_aware(sample.get("slot_start")) != candle_start
                    or _aware(sample.get("slot_end")) != candle_end
                    or not candle_end <= observed < candle_end + dt.timedelta(minutes=15)
                    or observed > now):
                raise ValueError("Archive timing contradicts its window")
            recorded[index] = observed
        slots = []
        due = verified = unobserved = awaiting = upcoming = 0
        for index in range(MAX_SAMPLES_PER_SESSION):
            # First underlying candle completes at 09:30; quote observation
            # window ends at next 15-minute completion, strictly before close.
            window_start = start + dt.timedelta(minutes=15 * (index + 1))
            window_end = window_start + dt.timedelta(minutes=15)
            intended = window_start + dt.timedelta(minutes=2)
            if now >= intended:
                due += 1
            observed = recorded.get(index)
            if observed is not None:
                status = "VERIFIED"
                verified += 1
            elif now >= window_end:
                status = "UNOBSERVED"
                unobserved += 1
            elif now >= window_start:
                status = "AWAITING"
                awaiting += 1
            else:
                status = "UPCOMING"
                upcoming += 1
            slots.append({"slot_index": index, "window_start": window_start.isoformat(),
                          "window_end": window_end.isoformat(), "intended_run_at": intended.isoformat(),
                          "status": status, "observation_at": observed.isoformat() if observed is not None else None})
        return {"status": "AVAILABLE",
                "reason": "Regular-session windows; missing archive evidence does not prove a failed scheduler run or no signal.",
                "expected": MAX_SAMPLES_PER_SESSION, "intended_due": due, "verified": verified,
                "unobserved": unobserved, "awaiting": awaiting, "upcoming": upcoming, "slots": slots}
    except (ValueError, TypeError, OverflowError, AttributeError, KeyError):
        return {**base, "reason": "Archive slot identity or timing is incomplete; coverage unknown."}
