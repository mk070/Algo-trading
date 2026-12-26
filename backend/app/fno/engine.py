"""Preregistered NIFTY long-option intraday paper experiment. No network, broker orders or fills."""
from __future__ import annotations

import datetime as dt
import hashlib
import math
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Any, Optional
from zoneinfo import ZoneInfo

from app.engine.calendars import NSE_TRADING_HOLIDAYS, is_exchange_holiday, get_session_hours
from app.virtual_capital import VIRTUAL_CAPITAL_INR
from app.fno.strategy_rules import BASE_STRATEGIES, TREND, OPENING, default_definitions, validate_parameters

IST = ZoneInfo("Asia/Kolkata")
UTC = dt.timezone.utc
VERSION = "fno-paper-v1"
MAX_PREMIUM_RISK = 2000.0
MAX_QUOTE_AGE_SECONDS = 20
MAX_SNAPSHOT_AGE_SECONDS = 60
MAX_SPREAD_FRACTION = 0.03
ATM_TOLERANCE_FRACTION = 0.0025
OPEN_TIME, MARKET_CLOSE = dt.time(9, 15), dt.time(15, 30)
ENTRY_CUTOFF, CLOSE_CUTOFF = dt.time(14, 30), dt.time(15, 15)
HOLD_MINUTES, PENDING_MINUTES = 30, 10
STOP_FRACTION = 0.25  # observed, never guaranteed; entire premium can be lost
SLIPPAGE_FRACTION = Decimal("0.001")
FEE_SOURCE = "https://upstox.com/brokerage-charges/"
FEE_MODEL_DATE = "2026-12-26"
STRATEGIES = {sid: name for sid, (name, _) in BASE_STRATEGIES.items()}


def aware_time(value: Any = None) -> dt.datetime:
    if value is None:
        return dt.datetime.now(UTC)
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if not isinstance(parsed, dt.datetime) or parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required")
    return parsed.astimezone(UTC)


def required_time(value: Any) -> dt.datetime:
    if value is None:
        raise ValueError("Missing observed timestamp")
    return aware_time(value)


def regular_market_open(now: dt.datetime) -> bool:
    local = aware_time(now).astimezone(IST)
    if local.weekday() >= 5 or not any(day.year == local.year for day in NSE_TRADING_HOLIDAYS) or is_exchange_holiday("IN", local.date()):
        return False
    start, end, _ = get_session_hours("IN", local.date())
    # Predeclared regular-session research only; do not infer special-session hours.
    return start == OPEN_TIME and end == MARKET_CLOSE and OPEN_TIME <= local.time() < MARKET_CLOSE


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _whole_positive(value: Any) -> Optional[int]:
    n = _number(value)
    return int(n) if n is not None and n > 0 and n.is_integer() else None


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def option_fees(price: float, quantity: int, side: str) -> float:
    """Conservative estimate of standard Upstox NSE option fees as verified 2026-12-26.

    Flat INR20/order; sell STT .15%; exchange .03553%; SEBI INR10/crore;
    IPFT INR.01/crore; buy stamp .003%; GST 18% (includes SEBI conservatively).
    No DP fees. Components round upwards. Actual contract note can differ.
    No exercised/expiry settlement model. Source: FEE_SOURCE.
    """
    if side not in ("BUY", "SELL") or _number(price) is None or price <= 0 or _whole_positive(quantity) is None:
        raise ValueError("Invalid option premium, quantity or side")
    turnover = Decimal(str(price)) * quantity
    brokerage = Decimal("20")
    exchange = _money(turnover * Decimal("0.0003553"))
    sebi = _money(turnover * Decimal("0.000001"))
    ipft = _money(turnover * Decimal("0.000000001"))
    stt = _money(turnover * Decimal("0.0015")) if side == "SELL" else Decimal("0")
    stamp = _money(turnover * Decimal("0.00003")) if side == "BUY" else Decimal("0")
    gst = _money((brokerage + exchange + sebi + ipft) * Decimal("0.18"))
    return float(_money(brokerage + exchange + sebi + ipft + stt + stamp + gst))


def executable_price(price: float, tick: float, side: str) -> Optional[float]:
    """Adverse execution estimate: observed ask/bid plus/minus max(one tick, 0.1%)."""
    p, t = _number(price), _number(tick)
    if p is None or t is None or p <= 0 or t <= 0 or side not in ("BUY", "SELL"):
        return None
    d, step = Decimal(str(p)), Decimal(str(t))
    slip = max(step, d * SLIPPAGE_FRACTION)
    raw = d + slip if side == "BUY" else d - slip
    ticks = (raw / step).to_integral_value(rounding=ROUND_CEILING if side == "BUY" else ROUND_FLOOR)
    return float(ticks * step) if ticks > 0 else None


def validate_contract(contract: Any, now: dt.datetime, *, for_entry: bool = True,
                      quantity: Optional[int] = None) -> tuple[Optional[dict], str]:
    if not isinstance(contract, dict):
        return None, "OPTION_QUOTE_MISSING"
    key = contract.get("instrument_key")
    if not isinstance(key, str) or not key.startswith("NSE_FO|") or contract.get("option_type") not in {"CE", "PE"}:
        return None, "INVALID_OPTION_CONTRACT"
    lot = _whole_positive(contract.get("lot_size"))
    tick, strike = _number(contract.get("tick_size")), _number(contract.get("strike"))
    try:
        expiry = dt.date.fromisoformat(str(contract["expiry"]))
        timestamp = required_time(contract["quote_timestamp"])
    except (KeyError, TypeError, ValueError):
        return None, "INVALID_EXPIRY_OR_QUOTE_TIMESTAMP"
    day = aware_time(now).astimezone(IST).date()
    dte = (expiry - day).days
    if dte <= 0 or (for_entry and not 7 <= dte <= 21):
        return None, "OUTSIDE_EXPIRY_WINDOW"
    if for_entry and contract.get("selection_eligible") is False:
        return None, "NOT_ENTRY_ELIGIBLE"
    if lot is None or tick is None or tick <= 0 or strike is None or strike <= 0:
        return None, "INVALID_CONTRACT_METADATA"
    if quantity is not None and (_whole_positive(quantity) is None or quantity % lot):
        return None, "INVALID_WHOLE_LOT"
    age = (aware_time(now) - timestamp).total_seconds()
    if not 0 <= age <= MAX_QUOTE_AGE_SECONDS or timestamp.astimezone(IST).date() != day:
        return None, "STALE_OPTION_QUOTE"
    bid, ask = _number(contract.get("bid")), _number(contract.get("ask"))
    bid_size, ask_size = _number(contract.get("bid_size")), _number(contract.get("ask_size"))
    volume, oi = _number(contract.get("volume")), _number(contract.get("oi"))
    units = quantity or lot
    if bid is None or bid <= 0 or bid_size is None or bid_size < units:
        return None, "INSUFFICIENT_EXECUTABLE_BID_DEPTH"
    if for_entry:
        if ask is None or ask < bid or ask_size is None or ask_size < units:
            return None, "INSUFFICIENT_EXECUTABLE_ASK_DEPTH"
        if (ask - bid) / ((ask + bid) / 2.0) > MAX_SPREAD_FRACTION:
            return None, "SPREAD_TOO_WIDE"
        if volume is None or volume < lot or oi is None or oi < lot:
            return None, "INSUFFICIENT_VOLUME_OR_OI"
    if executable_price(bid, tick, "SELL") is None:
        return None, "NO_POSITIVE_CONSERVATIVE_BID"
    out = dict(instrument_key=key, lot_size=lot, tick_size=tick, strike=strike, expiry=expiry.isoformat(),
               dte=dte, option_type=contract["option_type"], quote_timestamp=timestamp.isoformat(), bid=bid, ask=ask,
               bid_size=bid_size, ask_size=ask_size, volume=volume, oi=oi, last_price=_number(contract.get("last_price")),
               selection_eligible=contract.get("selection_eligible") is not False)
    return out, "OK"


def size_one_lot(contract: dict, cash: float = VIRTUAL_CAPITAL_INR) -> dict:
    """One actual lot only. Premium plus both estimated fees are capped at INR2k."""
    qty = int(contract["lot_size"])
    price = executable_price(contract["ask"], contract["tick_size"], "BUY")
    if price is None:
        return {"status": "REJECTED", "reason": "NO_EXECUTABLE_ASK"}
    buy_fee, sell_fee = option_fees(price, qty, "BUY"), option_fees(price, qty, "SELL")
    premium = round(price * qty, 2)
    fees = round(buy_fee + sell_fee, 2)
    risk = round(premium + fees, 2)
    result = {"quantity": qty, "estimated_entry": price, "estimated_cost": fees,
              "estimated_buy_fee": buy_fee, "estimated_sell_fee": sell_fee,
              "total_risk": risk, "estimated_premium": premium}
    if risk > min(MAX_PREMIUM_RISK, cash) or premium + buy_fee > cash:
        return {**result, "status": "REJECTED", "reason": "ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP"}
    return {**result, "status": "SIGNAL", "reason": "One whole ATM lot fits virtual premium and fee cap"}


def _choose_contract(contracts: list, direction: str, spot: float, now: dt.datetime) -> tuple[Optional[dict], str]:
    day = now.astimezone(IST).date()
    option_type = "CE" if direction == "BULLISH" else "PE"
    candidates = []
    for c in contracts:
        if not isinstance(c, dict) or c.get("option_type") != option_type or c.get("selection_eligible") is False:
            continue
        strike = _number(c.get("strike"))
        try:
            dte = (dt.date.fromisoformat(str(c["expiry"])) - day).days
        except (KeyError, ValueError, TypeError):
            continue
        key = c.get("instrument_key")
        if strike is None or not isinstance(key, str) or not key.startswith("NSE_FO|") or not 7 <= dte <= 21:
            continue
        if abs(strike - spot) / spot > ATM_TOLERANCE_FRACTION:
            continue
        candidates.append((abs(strike - spot), dte, strike, key, c))
    if not candidates:
        return None, "NO_NEAR_ATM_CONTRACT_WITH_7_TO_21_DTE"
    # Select nearest strike then earliest expiry independently of affordability.
    # Do not shop for cheap OTM contracts or alternative expiry to force a signal.
    return validate_contract(min(candidates, key=lambda x: x[:4])[-1], now)


def _snapshot_fresh(snapshot: dict, now: dt.datetime) -> bool:
    try:
        stamp = required_time(snapshot["as_of"])
    except (KeyError, ValueError, TypeError):
        return False
    return 0 <= (now - stamp).total_seconds() <= MAX_SNAPSHOT_AGE_SECONDS


def snapshot_has_observed_market(snapshot: dict, now: dt.datetime) -> bool:
    return isinstance(snapshot, dict) and snapshot.get("source") == "upstox" and snapshot.get("market_open") is True and regular_market_open(now) and _snapshot_fresh(snapshot, now)


def _normalize_candles(snapshot: dict, now: dt.datetime) -> tuple[list, str]:
    local = now.astimezone(IST)
    market_start = dt.datetime.combine(local.date(), OPEN_TIME, tzinfo=IST)
    count = int((local - market_start).total_seconds() // 900)
    if count <= 0:
        return [], "WAITING_FIRST_COMPLETED_15M_BAR"
    latest = market_start + dt.timedelta(minutes=15 * (count - 1))
    candles = {}
    for raw in snapshot.get("completed_candles") or []:
        if not isinstance(raw, dict):
            return [], "INVALID_CANDLE"
        try:
            stamp = required_time(raw["timestamp"]).astimezone(IST)
        except (KeyError, TypeError, ValueError):
            return [], "INVALID_CANDLE_TIMESTAMP"
        values = [_number(raw.get(field)) for field in ("open", "high", "low", "close")]
        if any(v is None or v <= 0 for v in values) or stamp + dt.timedelta(minutes=15) > local:
            return [], "INVALID_OR_INCOMPLETE_CANDLE"
        op, hi, lo, close = values
        if hi < max(op, close) or lo > min(op, close) or hi < lo:
            return [], "INVALID_OHLC"
        if not (OPEN_TIME <= stamp.time() < MARKET_CLOSE) or stamp.minute % 15 or stamp.second or stamp.microsecond or is_exchange_holiday("IN", stamp.date()):
            return [], "INVALID_EXCHANGE_CANDLE_SESSION"
        if stamp in candles:
            return [], "DUPLICATE_CANDLE"
        candles[stamp] = {"timestamp": stamp, "open": op, "high": hi, "low": lo, "close": close}
    ordered = [candles[k] for k in sorted(candles)]
    if not ordered or ordered[-1]["timestamp"] != latest:
        return [], "LATEST_COMPLETED_CANDLE_MISSING"
    expected = {market_start + dt.timedelta(minutes=15*i) for i in range(count)}
    if not expected.issubset(candles):
        return [], "CURRENT_SESSION_CANDLE_GAP"
    return ordered, "OK"


def _trend_breakout(candles: list, lookback_bars: int = 20, ema_period: int = 50) -> tuple[Optional[str], str]:
    if len(candles) < max(lookback_bars + 1, ema_period):
        return None, f"INSUFFICIENT_EMA{ema_period}_HISTORY"
    window = candles[-100:]
    for a, b in zip(window, window[1:]):
        t1, t2 = a["timestamp"], b["timestamp"]
        if t1.date() == t2.date() and t2 - t1 != dt.timedelta(minutes=15):
            return None, "HISTORICAL_CANDLE_GAP"
        if t1.date() != t2.date():
            if t1.time() != dt.time(15, 15) or t2.time() != OPEN_TIME:
                return None, "HISTORICAL_SESSION_BOUNDARY_GAP"
            scan = t1.date() + dt.timedelta(days=1)
            while scan < t2.date():
                if not is_exchange_holiday("IN", scan):
                    return None, "MISSING_HISTORICAL_SESSION"
                scan += dt.timedelta(days=1)
    closes = [c["close"] for c in window]
    ema = sum(closes[:ema_period]) / float(ema_period)
    for close in closes[ema_period:]:
        ema += (close - ema) * (2.0 / (ema_period + 1))
    latest = candles[-1]["close"]
    history = candles[-(lookback_bars + 1):-1]
    if latest > max(c["high"] for c in history) and latest > ema:
        return "BULLISH", f"Completed 15m close above prior {lookback_bars}-bar high and EMA{ema_period}"
    if latest < min(c["low"] for c in history) and latest < ema:
        return "BEARISH", f"Completed 15m close below prior {lookback_bars}-bar low and EMA{ema_period}"
    return None, f"NO_{lookback_bars}BAR_BREAKOUT_ALIGNED_WITH_EMA{ema_period}"


def _opening_breakout(candles: list, day: dt.date, opening_bars: int = 2) -> tuple[Optional[str], str]:
    today = [c for c in candles if c["timestamp"].date() == day]
    if len(today) < opening_bars + 1:
        return None, "WAITING_FOR_COMPLETED_POST_OPENING_RANGE_BAR"
    top, bottom = max(c["high"] for c in today[:opening_bars]), min(c["low"] for c in today[:opening_bars])
    previous, current = today[-2]["close"], today[-1]["close"]
    if previous <= top < current:
        return "BULLISH", f"Completed close crosses above first {opening_bars * 15}m opening-range high"
    if previous >= bottom > current:
        return "BEARISH", f"Completed close crosses below first {opening_bars * 15}m opening-range low"
    return None, "NO_FRESH_OPENING_RANGE_BREAKOUT"


def evaluate_rule(definition: dict, candles: list, day: dt.date) -> tuple[Optional[str], str]:
    """Shared template evaluator for runtime and historical replay."""
    template = definition["template"]
    params = validate_parameters(template, definition["parameters"])
    if template == TREND:
        return _trend_breakout(candles, **params)
    if template == OPENING:
        return _opening_breakout(candles, day, **params)
    raise ValueError("Unknown strategy template")


def signal_key(strategy_id: str, timestamp: dt.datetime, direction: str) -> str:
    raw = f"{VERSION}|{strategy_id}|{aware_time(timestamp).isoformat()}|{direction}"
    return hashlib.sha256(raw.encode()).hexdigest()


def evaluate_snapshot(snapshot: dict, now: Any = None, definitions: Optional[list[dict]] = None) -> dict:
    """Pure comparison of completed underlying candles, never a fill."""
    now = aware_time(now)
    local = now.astimezone(IST)
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    definitions = default_definitions() if definitions is None else definitions
    result = {"version": VERSION, "status": "DATA_UNAVAILABLE", "reason": "No read-only market data", "market_open": snapshot.get("market_open") if isinstance(snapshot.get("market_open"), bool) else None,
              "source": snapshot.get("source") if snapshot.get("source") == "upstox" else None,
              "as_of": snapshot.get("as_of"), "observed_at": now.isoformat(), "session_date": local.date().isoformat(),
              "underlying": "NIFTY", "spot": _number(snapshot.get("spot")), "candidates": []}
    def unavailable(status, reason):
        result.update(status=status, reason=reason)
        result["candidates"] = [{"strategy_id": d["strategy_id"], "strategy_name": d["name"],
                                 "strategy_revision": d["revision"], "status": status if d["enabled"] else "PAUSED",
                                 "reason": reason if d["enabled"] else "Paused by owner; no new signals",
                                 "direction": None, "contract": None, "quantity": 0} for d in definitions]
        return result
    if not any(day.year == local.year for day in NSE_TRADING_HOLIDAYS):
        return unavailable("DATA_UNAVAILABLE", "Exchange holiday calendar not populated for this year")
    if not regular_market_open(now):
        return unavailable("MARKET_CLOSED", "Not an open regular NSE F&O research session")
    if snapshot.get("status") == "MARKET_CLOSED":
        result["market_open"] = False
        return unavailable("MARKET_CLOSED", "Read-only provider reports the NFO market closed")
    if snapshot.get("status") != "READY" or not snapshot_has_observed_market(snapshot, now):
        status = "STALE_DATA" if snapshot.get("status") == "STALE_DATA" or (snapshot.get("status") == "READY" and not _snapshot_fresh(snapshot, now)) else "DATA_UNAVAILABLE"
        return unavailable(status, "No fresh, complete read-only Upstox observation")
    if snapshot.get("underlying") != "NIFTY" or result["spot"] is None or result["spot"] <= 0:
        return unavailable("DATA_UNAVAILABLE", "Invalid NIFTY underlying quote")
    try:
        spot_stamp = required_time(snapshot["spot_timestamp"])
        if not 0 <= (now - spot_stamp).total_seconds() <= MAX_QUOTE_AGE_SECONDS or spot_stamp.astimezone(IST).date() != local.date():
            return unavailable("STALE_DATA", "Stale NIFTY spot timestamp")
    except (KeyError, ValueError, TypeError):
        return unavailable("STALE_DATA", "No observed NIFTY spot timestamp")
    if local.time() >= ENTRY_CUTOFF:
        return unavailable("ENTRY_CUTOFF", "New entries stop at 14:30 IST; exit observations remain active")
    candles, reason = _normalize_candles(snapshot, now)
    if not candles:
        return unavailable("WAITING_BARS" if reason.startswith("WAITING") else "STALE_DATA", reason)
    result.update(status="READY", reason="Completed underlying candles and fresh market observation")
    for definition in definitions:
        sid, name = definition["strategy_id"], definition["name"]
        if not definition["enabled"]:
            result["candidates"].append({"strategy_id": sid, "strategy_name": name, "strategy_revision": definition["revision"],
                                         "status": "PAUSED", "reason": "Paused by owner; no new signals",
                                         "direction": None, "contract": None, "quantity": 0})
            continue
        direction, reason = evaluate_rule(definition, candles, local.date())
        candidate = {"strategy_id": sid, "strategy_name": name, "strategy_revision": definition["revision"], "status": "NO_SIGNAL", "direction": direction,
                     "reason": reason, "contract": None, "quantity": 0, "signal_timestamp": None, "signal_key": None}
        if direction:
            signal_time = candles[-1]["timestamp"] + dt.timedelta(minutes=15)
            candidate.update(signal_timestamp=signal_time.astimezone(UTC).isoformat(), signal_key=signal_key(sid, signal_time, direction), technical_reason=reason)
            contract, quote_status = _choose_contract(snapshot.get("contracts") or [], direction, result["spot"], now)
            if contract is None:
                candidate.update(status="REJECTED", reason=quote_status)
            else:
                candidate.update(contract=contract, **size_one_lot(contract))
        result["candidates"].append(candidate)
    return result
