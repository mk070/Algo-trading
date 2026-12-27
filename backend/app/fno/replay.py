"""Historical underlying-rule replay; no execution quotes or ledger mutations."""
import datetime as dt
from urllib.parse import quote

from app.fno.engine import IST, OPEN_TIME, MARKET_CLOSE, ENTRY_CUTOFF, _normalize_candles, evaluate_rule
from app.fno.strategy_rules import TREND, default_definitions
from app.fno.provider import UNDERLYING_KEY, _expected_slots, _normalized_candles, fno_provider, DataUnavailable
from app.engine.calendars import (get_expected_trading_days, get_last_completed_continuous_session as get_last_completed_trading_session,
                                  get_session_hours, NSE_TRADING_HOLIDAYS)

REPLAY_LOOKBACK_DAYS = 30
WARMUP_DAYS = 10
TREND_WARMUP = 100
M15 = dt.timedelta(minutes=15)
PROVIDER_REASONS = {
    "UPSTOX_TOKEN_UNCONFIGURED": "Upstox history access is not configured.",
    "UPSTOX_HTTP_UNAVAILABLE": "Upstox historical data request failed. Retry later.",
    "UPSTOX_RATE_LIMIT_OR_COOLDOWN": "Upstox history is rate-limited or cooling down. Retry later.",
    "UPSTOX_REQUEST_TIMEOUT": "Upstox historical data request timed out. Retry later.",
    "UPSTOX_INVALID_RESPONSE": "Upstox returned an invalid historical response.",
    "INVALID_HISTORY": "Upstox returned an invalid historical response.",
    "INVALID_CANDLE_RESPONSE": "Upstox returned an invalid candle response.",
    "CONFLICTING_DUPLICATE_CANDLE": "Upstox returned conflicting duplicate candles; no result inferred.",
}


def _calendar_verified(first: dt.date, last: dt.date) -> bool:
    years = {holiday.year for holiday in NSE_TRADING_HOLIDAYS}
    return all(year in years for year in range(first.year, last.year+1))


def _regular(day: dt.date) -> bool:
    return day.weekday() < 5 and get_session_hours("IN", day)[:2] == (OPEN_TIME, MARKET_CLOSE)


def replay_session_catalog(now: dt.datetime) -> dict:
    """Calendar metadata only, no DB or market-data/provider requests."""
    latest = get_last_completed_trading_session("IN", now)
    earliest = latest - dt.timedelta(days=REPLAY_LOOKBACK_DAYS)
    if not _calendar_verified(earliest-dt.timedelta(days=WARMUP_DAYS), now.astimezone(IST).date()):
        return {"status": "CALENDAR_UNVERIFIED", "reason": "The NSE calendar is not verified for this replay window.",
                "latest_completed_session": None, "sessions": []}
    sessions = [d.isoformat() for d in reversed(get_expected_trading_days("IN", earliest, latest)) if _regular(d)]
    return {"status": "READY" if sessions else "DATA_UNAVAILABLE", "latest_completed_session": sessions[0] if sessions else None,
            "sessions": sessions, "reason": "Completed regular NSE sessions; market-data coverage is checked when you replay."}


def historical_replay(now: dt.datetime, day: dt.date | None = None, definitions: list[dict] | None = None) -> dict:
    definitions = default_definitions() if definitions is None else definitions
    catalog = replay_session_catalog(now)
    latest = get_last_completed_trading_session("IN", now)
    day = day or (dt.date.fromisoformat(catalog["latest_completed_session"]) if catalog["latest_completed_session"] else latest)
    base = {"session_date": day.isoformat(), "source": "upstox", "mode": "HISTORICAL_UNDERLYING_REPLAY",
            "candles": [], "strategies": [], "fills_available": False,
            "latest_completed_session": catalog["latest_completed_session"], "provider_requested": False,
            "verified_session_bars": None, "expected_session_bars": 25,
            "verified_warmup_bars": None, "required_warmup_bars": TREND_WARMUP if any(d["template"] == TREND for d in definitions) else 0}
    if catalog["status"] != "READY":
        return {**base, "status": "DATA_UNAVAILABLE", "reason_code": "CALENDAR_UNVERIFIED", "reason": catalog["reason"]}
    if day not in get_expected_trading_days("IN", day, day):
        return {**base, "status": "MARKET_CLOSED", "reason_code": "MARKET_CLOSED", "reason": "No NSE session on this date. Choose a completed session from the list."}
    if day.isoformat() not in catalog["sessions"]:
        return {**base, "status": "DATA_UNAVAILABLE", "reason_code": "SESSION_NOT_ELIGIBLE", "reason": "Choose a completed regular NSE session in the last 30 days."}
    end = dt.datetime.combine(day, MARKET_CLOSE, IST)
    first = day - dt.timedelta(days=WARMUP_DAYS) if base["required_warmup_bars"] else day
    slots = set(_expected_slots(first, day, end))
    base["provider_requested"] = True
    try:
        payload = fno_provider._get(f"/v3/historical-candle/{quote(UNDERLYING_KEY, safe='')}/minutes/15/{day}/{first}")
        if not isinstance(payload, dict):
            raise DataUnavailable("INVALID_HISTORY")
        by_time = _normalized_candles(payload.get("candles"), slots)
    except DataUnavailable as exc:
        code = str(exc) if str(exc) in PROVIDER_REASONS else "UPSTOX_HISTORY_UNAVAILABLE"
        return {**base, "status": "DATA_UNAVAILABLE", "reason_code": code,
                "reason": PROVIDER_REASONS.get(code, "Upstox history could not be retrieved. Retry later.")}
    current = sorted(k for k in slots if k.astimezone(IST).date() == day)
    base["verified_session_bars"] = sum(k in by_time for k in current)
    if len(current) != 25 or not set(current).issubset(by_time):
        return {**base, "status": "DATA_UNAVAILABLE", "reason_code": "INCOMPLETE_SESSION_CANDLES",
                "missing_session_slots_ist": [k.astimezone(IST).strftime("%H:%M") for k in current if k not in by_time],
                "reason": f"Only {base['verified_session_bars']} of 25 completed 15-minute session candles were verified. No result inferred."}
    # Match the aggregate comparison's contiguous 100-bar warm-up policy;
    # never bridge gaps by silently substituting bars from older sessions.
    warmup = []
    if base["required_warmup_bars"]:
        for previous in reversed(get_expected_trading_days("IN", first, day-dt.timedelta(days=1))):
            expected = [dt.datetime.combine(previous, OPEN_TIME, IST)+i*M15 for i in range(25)]
            if not _regular(previous) or any(k not in by_time for k in expected):
                break
            warmup = [by_time[k] for k in expected] + warmup
            if len(warmup) >= TREND_WARMUP:
                break
    base["verified_warmup_bars"] = len(warmup)
    warmup_missing = base["required_warmup_bars"] and len(warmup) < TREND_WARMUP
    checks = {d["strategy_id"]: {"strategy_id": d["strategy_id"], "name": d["name"],
                               "template": d["template"], "revision": d["revision"],
                               "parameters": dict(d["parameters"]), "enabled": d["enabled"],
                               "evaluation_status": "DATA_UNAVAILABLE" if warmup_missing and d["template"] == TREND else "READY",
                               "evaluation_reason": f"Only {len(warmup)} of {TREND_WARMUP} contiguous prior candles verified." if warmup_missing and d["template"] == TREND else None,
                               "evaluations": []} for d in definitions}
    active = [d for d in definitions if checks[d["strategy_id"]]["evaluation_status"] == "READY"]
    for i, stamp in enumerate(current):
        if not active:
            break
        observed = stamp + M15
        if observed.astimezone(IST).time() >= ENTRY_CUTOFF:
            break
        candles, reason = _normalize_candles({"completed_candles": warmup + [by_time[t] for t in current[:i+1]]}, observed)
        if not candles:
            return {**base, "status": "DATA_UNAVAILABLE", "reason_code": reason, "reason": "Verified candle sequence is unsuitable for replay: " + reason}
        for definition in active:
            direction, reason = evaluate_rule(definition, candles, day)
            result = checks[definition["strategy_id"]]
            result["evaluations"].append({"at": observed.isoformat(), "underlying_close": candles[-1]["close"], "direction": direction, "reason": reason})
    status = "PARTIAL" if warmup_missing and active else "DATA_UNAVAILABLE" if warmup_missing else "READY"
    reason = "Real historical NIFTY candles; technical triggers only, no historical bid/ask fills."
    if warmup_missing:
        reason = f"Only {len(warmup)} of {TREND_WARMUP} contiguous prior candles verified; trend evaluation is unavailable. " + ("Opening-range results use the complete selected session only." if active else "No strategy result inferred.")
    return {**base, "status": status, "reason_code": "INSUFFICIENT_WARMUP" if warmup_missing else "OK", "reason": reason,
            "candles": [by_time[t] for t in current], "strategies": list(checks.values())}
