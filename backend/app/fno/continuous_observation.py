"""One fixed NIFTY display observation on the existing chart socket.

In-memory research evidence only. Never run strategies or write a ledger,
never infer a confirmed breakout, executable option book, or coverage from LTP.
"""
from __future__ import annotations

import copy
import datetime as dt
import math
from threading import Lock

from app.fno.engine import (
    IST, UTC, ENTRY_CUTOFF, _normalize_candles, aware_time,
    snapshot_has_observed_market,
)
from app.fno.strategy_rules import OPENING, TREND, validate_parameters
from app.providers.chart_stream import OBSERVATION_KEY, MAX_AGE_MS, continuous_open
from app.settings import settings


def _now():
    return dt.datetime.now(UTC)


def _stamp(value):
    if not isinstance(value, str):
        raise ValueError("Missing original timestamp")
    return aware_time(value)


def _fresh(at, stamp):
    return 0 <= (at - stamp).total_seconds() <= MAX_AGE_MS / 1000


def reference_from_scan(snapshot, verdict, definitions, at):
    """Previous confirmed scan ranges, not the strategy evaluator or EMA signal."""
    if (verdict.get("status") != "READY" or snapshot.get("underlying") != "NIFTY"
            or not snapshot_has_observed_market(snapshot, at)
            or snapshot.get("candles_source") not in {"upstox", "angelone"}):
        return None
    candles, _ = _normalize_candles(snapshot, at)
    if not candles:
        return None
    end = candles[-1]["timestamp"] + dt.timedelta(minutes=15)
    today = [c for c in candles if c["timestamp"].date() == at.astimezone(IST).date()]
    levels = []
    for d in definitions:
        if d.get("enabled") is not True:
            continue
        template = d["template"]
        params = validate_parameters(template, d["parameters"])
        if template == OPENING:
            count = params["opening_bars"]
            if len(today) < count:
                continue
            window = today[:count]
            kind = "OPENING_RANGE"
        elif template == TREND:
            count = params["lookback_bars"]
            if len(candles) < count:
                continue
            window = candles[-count:]
            # Exact prior range for the next bar; no EMA claim. Ignore broken
            # historical windows rather than invent missing candles.
            from app.fno.engine import _trend_breakout
            _, reason = _trend_breakout(candles, **params)
            if reason.startswith(("INSUFFICIENT_", "HISTORICAL_", "MISSING_")):
                continue
            kind = "PRIOR_BAR_RANGE"
        else:
            continue
        levels.append({"strategy_id": d["strategy_id"], "strategy_revision": d["revision"],
                       "kind": kind, "high": max(c["high"] for c in window), "low": min(c["low"] for c in window)})
    return {"observed_at": at.isoformat(), "completed_bar_end": end.astimezone(UTC).isoformat(),
            "expires_at": (end + dt.timedelta(minutes=15)).astimezone(UTC).isoformat(),
            "candle_source": snapshot["candles_source"], "levels": levels}


class ContinuousObservation:
    def __init__(self, now=_now):
        self.now = now
        self.lock = Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.day = None
            self.state = "WAITING"
            self.reason = "NO_PROVIDER_EVENT"
            self.quote = None
            self.last_trade = None
            self.last_price = None
            self.last_frame = None
            self.count = 0
            self.gaps = 0
            self.last_gap = None
            self.reference = None

    def _roll(self, at):
        day = at.astimezone(IST).date()
        if self.day != day:
            self.day = day
            self.state, self.reason, self.quote = "WAITING", "NO_PROVIDER_EVENT", None
            self.last_trade = self.last_frame = self.last_price = self.reference = self.last_gap = None
            self.count = self.gaps = 0

    def _invalidate(self, state, reason, at):
        if self.state == "FRESH" and state not in {"MARKET_CLOSED", "DISABLED"}:
            self.gaps += 1
            self.last_gap = {"at": at.isoformat(), "reason": reason}
        self.state, self.reason, self.quote = state, reason, None

    def publish(self, event):
        """Bounded in-memory accounting on feed thread; no provider/DB/network calls."""
        at = aware_time(self.now())
        with self.lock:
            self._roll(at)
            if event.get("type") == "status":
                state = event.get("status")
                if state in {"CONNECTING", "DISCONNECTED", "STALE", "MARKET_CLOSED", "CAPACITY", "DISABLED"}:
                    self._invalidate(state, event.get("reason") or state, at)
                return
            if event.get("type") != "quote" or event.get("instrument_key") != OBSERVATION_KEY:
                return
            try:
                received = _stamp(event.get("received_ts"))
                trade = _stamp(event.get("exchange_ts"))
                frame = _stamp(event.get("provider_ts"))
                price = event["price"]
                if (event.get("provider") != "upstox" or event.get("freshness") != "FRESH"
                        or event.get("market_session_open") is not True or not continuous_open(at)
                        or not isinstance(price, (float, int)) or isinstance(price, bool)
                        or not math.isfinite(price) or price <= 0
                        or not all(_fresh(at, t) for t in (received, trade, frame))
                        or trade > frame or trade.astimezone(IST).date() != self.day):
                    self._invalidate("STALE", "UNVERIFIED_DISPLAY_QUOTE", at)
                    return
            except (ValueError, TypeError, KeyError, OverflowError):
                self._invalidate("STALE", "UNVERIFIED_DISPLAY_QUOTE", at)
                return
            # Keep original clocks across reconnect. Repeated same-price trade
            # frames are not new trades. No old frame may re-establish freshness.
            if (self.last_frame is not None and frame <= self.last_frame) or (
                    self.last_trade is not None and (trade < self.last_trade or
                    (trade == self.last_trade and price != self.last_price))):
                return
            if self.last_trade is None or trade > self.last_trade:
                self.count += 1
            self.last_frame, self.last_trade, self.last_price = frame, trade, price
            self.state, self.reason = "FRESH", "ACTUAL_NIFTY_DISPLAY_QUOTE"
            self.quote = {"price": price, "exchange_ts": trade.isoformat(),
                          "provider_ts": frame.isoformat(), "received_ts": received.isoformat()}

    def capture_reference(self, snapshot, verdict, definitions, at):
        reference = reference_from_scan(snapshot, verdict, definitions, at)
        if reference is None:
            return
        with self.lock:
            self._roll(at)
            self.reference = reference

    def view(self, at):
        with self.lock:
            state, reason = self.state, self.reason
            quote = copy.deepcopy(self.quote)
            reference = copy.deepcopy(self.reference)
            same_day = at.astimezone(IST).date() == self.day
            count, gaps, last_gap = (self.count, self.gaps, copy.deepcopy(self.last_gap)) if same_day else (0, 0, None)
            last_trade_at = self.last_trade.isoformat() if same_day and self.last_trade else None
        if not continuous_open(at):
            state, reason, quote = "MARKET_CLOSED", "CONTINUOUS_SESSION_CLOSED", None
        elif not same_day:
            state, reason, quote = "WAITING", "NO_PROVIDER_EVENT_TODAY", None
        elif quote and not all(_fresh(at, _stamp(quote[k])) for k in ("exchange_ts", "provider_ts", "received_ts")):
            state, reason, quote = "STALE", "DISPLAY_QUOTE_EXPIRED", None
        valid_reference = (same_day and reference and quote
                           and at.astimezone(IST).time() < ENTRY_CUTOFF
                           and _stamp(reference["completed_bar_end"]) <= at < _stamp(reference["expires_at"]))
        if valid_reference:
            for level in reference["levels"]:
                price = quote["price"]
                level["relation"] = "ABOVE" if price > level["high"] else "BELOW" if price < level["low"] else "WITHIN"
        else:
            reference = None
        return {"status": state, "reason": reason, "quote": quote, "distinct_trade_timestamps": count,
                "last_trade_at": last_trade_at, "observed_gap_transitions": gaps,
                "last_gap": last_gap, "provisional_reference": reference,
                "market_session_date": at.astimezone(IST).date().isoformat()}


observer = ContinuousObservation()


def status(at=None):
    at = aware_time(at)
    enabled = bool(settings.fno_paper_enabled and settings.fno_continuous_observation_enabled)
    data = observer.view(at) if enabled else {"status": "DISABLED", "reason": "OBSERVATION_FLAG_OFF",
        "quote": None, "distinct_trade_timestamps": None, "last_trade_at": None,
        "observed_gap_transitions": None, "last_gap": None, "provisional_reference": None}
    return {**data, "enabled": enabled, "paper_only": True, "process_local": True,
            "always_on": False, "durable_coverage": False, "entry_scans": False,
            "executable_depth": False, "instrument_key": OBSERVATION_KEY,
            "mode": "SHARED_DISPLAY_STREAM_ONLY", "source": "upstox"}
