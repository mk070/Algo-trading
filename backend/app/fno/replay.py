"""Historical underlying-rule replay; no execution quotes or ledger mutations."""
import datetime as dt
from urllib.parse import quote

from app.fno.engine import IST, ENTRY_CUTOFF, _normalize_candles, evaluate_rule
from app.fno.strategy_rules import default_definitions
from app.fno.provider import UNDERLYING_KEY, _expected_slots, _normalized_candles, fno_provider, DataUnavailable
from app.engine.calendars import get_expected_trading_days, get_last_completed_trading_session


def historical_replay(now: dt.datetime, day: dt.date | None = None, definitions: list[dict] | None = None) -> dict:
    definitions = default_definitions() if definitions is None else definitions
    latest = get_last_completed_trading_session("IN", now)
    day = day or latest
    base = {"session_date": day.isoformat(), "source": "upstox", "mode": "HISTORICAL_UNDERLYING_REPLAY",
            "candles": [], "strategies": [], "fills_available": False}
    if day not in get_expected_trading_days("IN", day, day):
        return {**base, "status": "MARKET_CLOSED", "reason": "No regular NSE session on this date."}
    if day > latest or day < latest - dt.timedelta(days=30):
        return {**base, "status": "DATA_UNAVAILABLE", "reason": "Choose a completed session in the last 30 days."}
    end = dt.datetime.combine(day, dt.time(15, 30), IST)
    first = day - dt.timedelta(days=10)
    slots = set(_expected_slots(first, day, end))
    try:
        payload = fno_provider._get(f"/v3/historical-candle/{quote(UNDERLYING_KEY, safe='')}/minutes/15/{day}/{first}")
        if not isinstance(payload, dict):
            raise DataUnavailable("INVALID_HISTORY")
        by_time = _normalized_candles(payload.get("candles"), slots)
    except DataUnavailable:
        return {**base, "status": "DATA_UNAVAILABLE", "reason": "Upstox history could not be retrieved."}
    current = sorted(k for k in slots if k.astimezone(IST).date() == day)
    if len(current) != 25 or not set(current).issubset(by_time):
        return {**base, "status": "DATA_UNAVAILABLE", "reason": "The requested session has incomplete verified candles."}
    checks = {d["strategy_id"]: {"strategy_id": d["strategy_id"], "name": d["name"],
                               "template": d["template"], "revision": d["revision"],
                               "parameters": dict(d["parameters"]), "enabled": d["enabled"],
                               "evaluations": []} for d in definitions}
    for stamp in current:
        observed = stamp + dt.timedelta(minutes=15)
        if observed.astimezone(IST).time() >= ENTRY_CUTOFF:
            break
        candles, reason = _normalize_candles({"completed_candles": [v for t, v in sorted(by_time.items()) if t <= stamp]}, observed)
        if not candles:
            return {**base, "status": "DATA_UNAVAILABLE", "reason": reason}
        for definition in definitions:
            # A paused strategy may be researched; replay never generates live paper events.
            direction, reason = evaluate_rule(definition, candles, day)
            result = checks[definition["strategy_id"]]
            result["evaluations"].append({"at": observed.isoformat(), "underlying_close": candles[-1]["close"], "direction": direction, "reason": reason})
    return {**base, "status": "READY", "reason": "Real historical NIFTY candles; technical triggers only, no historical bid/ask fills.",
            "candles": [by_time[t] for t in current], "strategies": list(checks.values())}
