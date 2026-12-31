"""Read-only Upstox NIFTY option market data; no trading/portfolio APIs.

Official contract, full-market-quote, exchange-status and V3 history APIs.
All prices are INR; Upstox contract tick_size is delivered in paise.
The feed-update timestamp, never a receipt-time estimate, certifies option depth.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import threading
import time
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import Any, Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

from app.engine.calendars import get_expected_trading_days, get_last_completed_continuous_session as get_last_completed_trading_session, get_session_hours, is_market_open
from app.providers.base import as_utc_timestamp
from app.providers.request_layer import CircuitBreakerOpenError, ProviderRateLimitError, rate_limit_delay, request_layers
from app.settings import settings

UTC = dt.timezone.utc
IST = ZoneInfo("Asia/Kolkata")
BASE_URL = "https://api.upstox.com"
UNDERLYING_KEY = "NSE_INDEX|Nifty 50"
OPTION_KEY = re.compile(r"^NSE_FO\|[0-9]+$")
MIN_DTE, MAX_DTE = 7, 21
CANDLE_INTERVAL = dt.timedelta(minutes=15)
HISTORY_DAYS = 10
MIN_WARMUP_BARS = 70
NEAR_ATM_STRIKES = 5
MAX_EXPIRIES = 3
MAX_OPEN_CONTRACTS = 20
MAX_QUOTES = MAX_EXPIRIES * NEAR_ATM_STRIKES * 2 + MAX_OPEN_CONTRACTS + 1
QUOTE_MAX_AGE_SECONDS = 20
METADATA_TTL_SECONDS = 300


class DataUnavailable(RuntimeError):
    """Safe, fixed reason; never includes an HTTP payload or auth header."""


class StaleData(DataUnavailable):
    pass


def _number(value: Any, *, minimum: float = 0.0, positive: bool = False) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError("missing numeric market field")
    n = float(value)
    if not math.isfinite(n) or n < minimum or (positive and n <= 0):
        raise ValueError("invalid numeric market field")
    return n


def _integer(value: Any, *, positive: bool = False) -> int:
    n = _number(value, positive=positive)
    if not n.is_integer():
        raise ValueError("non-integer quantity")
    return int(n)


def _quote_timestamp(value: Any, now: dt.datetime) -> dt.datetime:
    ts = as_utc_timestamp(value)
    if ts is None:
        raise StaleData("MISSING_EXCHANGE_QUOTE_TIMESTAMP")
    age = (now - ts).total_seconds()
    session_start, session_end = _session_bounds(now.astimezone(IST).date())
    if (age < -5 or age > QUOTE_MAX_AGE_SECONDS or ts.astimezone(IST).date() != now.astimezone(IST).date()
            or ts < session_start or ts >= session_end):
        raise StaleData("EXCHANGE_QUOTE_STALE")
    return ts


def _session_bounds(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    start, end, _ = get_session_hours("IN", day)
    return dt.datetime.combine(day, start, IST).astimezone(UTC), dt.datetime.combine(day, end, IST).astimezone(UTC)


def _expected_slots(first: dt.date, last: dt.date, now: dt.datetime) -> list[dt.datetime]:
    if first > last:
        return []
    slots = []
    for day in get_expected_trading_days("IN", first, last):
        start, end = _session_bounds(day)
        while start + CANDLE_INTERVAL <= min(end, now):
            slots.append(start)
            start += CANDLE_INTERVAL
    return slots


def _normalized_candles(rows: Any, slots: set[dt.datetime]) -> dict[dt.datetime, dict]:
    if not isinstance(rows, list):
        raise DataUnavailable("INVALID_CANDLE_RESPONSE")
    out = {}
    for raw in rows:
        if not isinstance(raw, (list, tuple)) or len(raw) < 6:
            continue
        timestamp = as_utc_timestamp(raw[0])
        if timestamp not in slots:
            continue  # Includes a currently forming/future/closed-session bar.
        try:
            o, h, l, c = (_number(x, positive=True) for x in raw[1:5])
            volume = _number(raw[5])
            if h < max(o, c) or l > min(o, c) or h < l:
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        candle = {"timestamp": timestamp.isoformat(), "open": o, "high": h,
                  "low": l, "close": c, "volume": volume,
                  "session_date": timestamp.astimezone(IST).date().isoformat()}
        if timestamp in out and out[timestamp] != candle:
            raise DataUnavailable("CONFLICTING_DUPLICATE_CANDLE")
        out[timestamp] = candle
    return out


def _tick_size_rupees(raw: Any) -> float:
    # Upstox option contract metadata supplies 5 (paise), not 5 INR.
    # Accept decimal INR only when already fractional; price-grid checks below
    # reject inconsistent metadata rather than guessing a different tick.
    value = _number(raw, positive=True)
    if value >= 1:
        if not value.is_integer():
            raise ValueError("invalid paise tick")
        tick = value / 100.0
    else:
        tick = value
    return tick


def _on_tick(price: float, tick: float) -> bool:
    try:
        units = Decimal(str(price)) / Decimal(str(tick))
        return abs(units - units.to_integral_value()) <= Decimal("0.000001")
    except (InvalidOperation, ZeroDivisionError):
        return False


class UpstoxFNOProvider:
    """Bounded, synchronous read-only snapshot provider for paper signals."""

    def __init__(self, token: Optional[str] = None, secondary=None):
        self._explicit_token = token
        self.secondary = secondary
        self._snapshot_lock = threading.Lock()
        self._metadata_day: Optional[dt.date] = None
        self._metadata_cached_at = 0.0
        self._metadata: dict[str, dict] = {}
        self._history_key: Optional[tuple[dt.date, dt.date]] = None
        self._history: dict[dt.datetime, dict] = {}
        self._history_next_retry = 0.0

    def _token(self) -> str:
        value = self._explicit_token if self._explicit_token is not None else (
            getattr(settings, "upstox_analytics_token", None) or getattr(settings, "upstox_access_token", None)
        )
        token = str(value or "").strip().strip('"').strip("'")
        if not token or "your_" in token.lower() or "placeholder" in token.lower():
            raise DataUnavailable("UPSTOX_TOKEN_UNCONFIGURED")
        return token

    def _get(self, path: str, params: Optional[dict] = None) -> Any:
        # Only internal, fixed read-only API paths are passed here. Do not follow
        # redirects with authorization headers, log payloads, or retry synchronously.
        token = self._token()
        def read():
            try:
                response = requests.get(BASE_URL + path, params=params,
                    headers={"Accept": "application/json", "Authorization": "Bearer " + token},
                    timeout=(4, 8), allow_redirects=False)
                if response.status_code != 200:
                    response.raise_for_status()
                    raise DataUnavailable("UPSTOX_HTTP_UNAVAILABLE")
                payload = response.json()
                if not isinstance(payload, dict) or payload.get("status") != "success" or "data" not in payload:
                    raise DataUnavailable("UPSTOX_INVALID_RESPONSE")
                return payload["data"]
            except requests.RequestException as exc:
                delay = rate_limit_delay(exc)
                if delay is not None:
                    raise ProviderRateLimitError(delay) from None
                raise DataUnavailable("UPSTOX_HTTP_UNAVAILABLE") from None
            except ValueError:
                raise DataUnavailable("UPSTOX_INVALID_RESPONSE") from None
        try:
            # Shares the existing Upstox circuit/limit handling with the equity
            # module, but never uses stale TTL data for quotes or market status.
            return request_layers["upstox"].execute("fno:" + path + ":" + str(params or {}), read, max_retries=0)
        except (CircuitBreakerOpenError, ProviderRateLimitError):
            raise DataUnavailable("UPSTOX_RATE_LIMIT_OR_COOLDOWN") from None
        except TimeoutError:
            raise DataUnavailable("UPSTOX_REQUEST_TIMEOUT") from None

    def _market_is_open(self, now: dt.datetime) -> bool:
        status = self._get("/v2/market/status/NFO")
        if not isinstance(status, dict) or status.get("exchange") not in ("NFO", "NSE_FO"):
            raise DataUnavailable("NFO_MARKET_STATUS_UNAVAILABLE")
        state = status.get("status")
        if state in {"NORMAL_CLOSE", "PRE_OPEN_START", "PRE_OPEN_END", "CLOSING_START", "CLOSING_END"}:
            return False
        if state != "NORMAL_OPEN":
            raise DataUnavailable("NFO_MARKET_STATUS_UNKNOWN")
        updated = as_utc_timestamp(status.get("last_updated"))
        if updated is None or updated.astimezone(IST).date() != now.astimezone(IST).date() or updated > now + dt.timedelta(seconds=5):
            raise StaleData("NFO_MARKET_STATUS_STALE")
        return True

    def _quote_map(self, keys: Iterable[str]) -> dict[str, dict]:
        keys = list(dict.fromkeys(keys))
        if not keys or len(keys) > MAX_QUOTES:
            raise DataUnavailable("QUOTE_REQUEST_OUT_OF_BOUNDS")
        payload = self._get("/v2/market-quote/quotes", {"instrument_key": ",".join(keys)})
        if not isinstance(payload, dict):
            raise DataUnavailable("INVALID_FULL_QUOTE_RESPONSE")
        wanted = set(keys)
        result = {}
        for raw in payload.values():
            if not isinstance(raw, dict):
                continue
            key = raw.get("instrument_token")
            if key in wanted:
                if key in result and result[key] != raw:
                    raise DataUnavailable("CONFLICTING_DUPLICATE_QUOTE")
                result[key] = raw
        return result

    @staticmethod
    def _spot(quote_data: Optional[dict], now: dt.datetime) -> tuple[float, dt.datetime]:
        if not quote_data:
            raise DataUnavailable("NIFTY_SPOT_QUOTE_UNAVAILABLE")
        ts = _quote_timestamp(quote_data.get("timestamp"), now)
        try:
            return _number(quote_data.get("last_price"), positive=True), ts
        except (ValueError, TypeError, OverflowError):
            raise DataUnavailable("NIFTY_SPOT_PRICE_INVALID") from None

    def _contract_metadata(self, today: dt.date) -> dict[str, dict]:
        if self._metadata_day == today and self._metadata and time.monotonic() - self._metadata_cached_at < METADATA_TTL_SECONDS:
            return self._metadata
        raw = self._get("/v2/option/contract", {"instrument_key": UNDERLYING_KEY})
        if not isinstance(raw, list):
            raise DataUnavailable("INVALID_OPTION_CONTRACT_RESPONSE")
        metadata = {}
        bad_keys = set()
        for row in raw:
            if not isinstance(row, dict):
                continue
            key = row.get("instrument_key")
            option_type = row.get("instrument_type")
            if (not isinstance(key, str) or not OPTION_KEY.fullmatch(key) or row.get("segment") != "NSE_FO"
                    or row.get("exchange") != "NSE" or row.get("underlying_key") != UNDERLYING_KEY
                    or row.get("underlying_symbol") != "NIFTY" or row.get("underlying_type") != "INDEX"
                    or option_type not in ("CE", "PE")):
                continue
            try:
                expiry = dt.date.fromisoformat(row["expiry"])
                if expiry < today:
                    continue
                lot = _integer(row.get("lot_size"), positive=True)
                minimum_lot = _integer(row.get("minimum_lot"), positive=True)
                if minimum_lot != lot:
                    continue  # Ambiguous lot specification: do not invent execution units.
                contract = {"instrument_key": key, "expiry": expiry.isoformat(),
                    "strike": _number(row.get("strike_price"), positive=True), "option_type": option_type,
                    "lot_size": lot, "tick_size": _tick_size_rupees(row.get("tick_size")),
                    "dte": (expiry - today).days, "selection_eligible": False}
            except (ValueError, TypeError, KeyError, OverflowError):
                continue
            if key in metadata and metadata[key] != contract:
                bad_keys.add(key)
                continue
            metadata[key] = contract
        for key in bad_keys:
            metadata.pop(key, None)
        if not metadata:
            raise DataUnavailable("NO_VALID_NIFTY_CONTRACT_METADATA")
        self._metadata_day = today
        self._metadata_cached_at = time.monotonic()
        self._metadata = metadata
        return metadata

    @staticmethod
    def _entry_keys(metadata: dict[str, dict], spot: float) -> set[str]:
        # Select a bounded, paired near-ATM grid based on actual listed strikes.
        groups: dict[str, dict[float, dict[str, str]]] = {}
        for key, row in metadata.items():
            if MIN_DTE <= row["dte"] <= MAX_DTE:
                grouped = groups.setdefault(row["expiry"], {}).setdefault(row["strike"], {})
                side = row["option_type"]
                if side not in grouped:
                    grouped[side] = key
                elif grouped[side] != key:
                    grouped[side] = ""  # Duplicate instruments for same side: avoid arbitrary choice.
        selected = set()
        for expiry in sorted(groups)[:MAX_EXPIRIES]:
            pairs = {strike: sides for strike, sides in groups[expiry].items() if sides.get("CE") and sides.get("PE")}
            nearest = sorted(pairs, key=lambda strike: (abs(strike - spot), strike))[:NEAR_ATM_STRIKES]
            # Do not present arbitrary far-OTM contracts if near-ATM metadata is absent.
            if not nearest or abs(nearest[0] - spot) > spot * 0.005:
                continue
            for strike in nearest:
                if abs(strike - spot) <= spot * 0.015:
                    selected.update(pairs[strike].values())
        return selected

    @staticmethod
    def _target_pair(metadata: dict[str, dict], spot: float) -> set[str]:
        eligible = [row for row in metadata.values() if MIN_DTE <= row["dte"] <= MAX_DTE]
        if not eligible:
            return set()
        expiry = min(row["expiry"] for row in eligible)
        expiry_rows = [row for row in eligible if row["expiry"] == expiry]
        strike = min({row["strike"] for row in expiry_rows}, key=lambda k: (abs(k - spot), k))
        if abs(strike - spot) > spot * 0.005:
            return set()
        pair = [row for row in expiry_rows if row["strike"] == strike]
        if len(pair) != 2 or {row["option_type"] for row in pair} != {"CE", "PE"}:
            return set()
        return {row["instrument_key"] for row in pair}

    @staticmethod
    def _book(contract: dict, raw: Optional[dict], now: dt.datetime) -> dict:
        if not raw:
            raise DataUnavailable("OPTION_FULL_QUOTE_MISSING")
        ts = _quote_timestamp(raw.get("timestamp"), now)
        try:
            depth = raw.get("depth")
            if not isinstance(depth, dict):
                raise ValueError("missing depth")
            def levels(side):
                result = []
                for row in depth.get(side) or []:
                    if not isinstance(row, dict):
                        raise ValueError("invalid depth level")
                    price = _number(row.get("price"))
                    quantity = _integer(row.get("quantity"))
                    if price == 0 and quantity == 0:
                        continue  # Upstox pads unavailable levels with zeros.
                    if price <= 0 or quantity <= 0 or not _on_tick(price, contract["tick_size"]):
                        raise ValueError("invalid executable depth level")
                    result.append((price, quantity))
                return result
            buys, sells = levels("buy"), levels("sell")
            if not buys or not sells:
                raise ValueError("empty bid/ask depth")
            bid, bid_size = max(buys, key=lambda level: level[0])
            ask, ask_size = min(sells, key=lambda level: level[0])
            if bid > ask:
                raise ValueError("crossed depth")
            last = _number(raw.get("last_price"), positive=True)
            if not _on_tick(last, contract["tick_size"]):
                raise ValueError("last traded price off tick")
            volume, oi = _integer(raw.get("volume")), _number(raw.get("oi"))
        except (ValueError, TypeError, KeyError, OverflowError):
            raise DataUnavailable("OPTION_DEPTH_OR_LIQUIDITY_DATA_INVALID") from None
        last_trade = as_utc_timestamp(raw.get("last_trade_time"))
        return {**contract, "bid": bid, "ask": ask, "bid_size": bid_size, "ask_size": ask_size,
                "last_price": last, "quote_timestamp": ts.isoformat(), "volume": volume, "oi": oi,
                "last_trade_timestamp": last_trade.isoformat() if last_trade else None}

    def _primary_candles(self, now: dt.datetime) -> tuple[dict[dt.datetime, dict], set[dt.datetime]]:
        today = now.astimezone(IST).date()
        history_end = get_last_completed_trading_session("IN", now)
        first = today - dt.timedelta(days=HISTORY_DAYS)
        expected = _expected_slots(first, today, now)
        current_slots = {slot for slot in expected if slot.astimezone(IST).date() == today}
        if not current_slots:
            raise DataUnavailable("WAITING_FOR_FIRST_COMPLETED_15M_CANDLE")
        history_slots = set(expected) - current_slots
        key = (first, history_end)
        needed_history = set(expected[-MIN_WARMUP_BARS:]) - current_slots
        if self._history_key != key:
            self._history = {}
            self._history_next_retry = 0.0
            self._history_key = key
        if not needed_history.issubset(self._history) and time.monotonic() >= self._history_next_retry:
            # A partial prior-session response must be retried later, not cached
            # for an entire session or hammered on every UI poll.
            self._history_next_retry = time.monotonic() + 60.0
            path = f"/v3/historical-candle/{quote(UNDERLYING_KEY, safe='')}/minutes/15/{history_end.isoformat()}/{first.isoformat()}"
            payload = self._get(path)
            if not isinstance(payload, dict):
                raise DataUnavailable("INVALID_NIFTY_HISTORY_RESPONSE")
            self._history = _normalized_candles(payload.get("candles"), history_slots)
            self._history_key = key
        payload = self._get(f"/v3/historical-candle/intraday/{quote(UNDERLYING_KEY, safe='')}/minutes/15")
        if not isinstance(payload, dict):
            raise DataUnavailable("INVALID_NIFTY_INTRADAY_RESPONSE")
        current = _normalized_candles(payload.get("candles"), current_slots)
        available = {**self._history, **current}
        required = set(expected[-MIN_WARMUP_BARS:]) | current_slots
        if len(expected) < MIN_WARMUP_BARS or not required.issubset(available):
            # Missing (or partial) recent session bars cannot certify a fresh signal.
            raise StaleData("NIFTY_COMPLETED_CANDLES_MISSING")
        return available, set(expected)

    def _candles(self, now: dt.datetime) -> tuple[dict[dt.datetime, dict], set[dt.datetime]]:
        try:
            bars, slots = self._primary_candles(now)
            return {k: {**v, "source": "upstox"} for k, v in bars.items()}, slots
        except DataUnavailable as primary_error:
            if (self.secondary is None or not self.secondary.enabled or "RATE_LIMIT" in str(primary_error)
                    or "WAITING_FOR_FIRST" in str(primary_error)):
                raise
            # One optional alternative for the entire underlying history only;
            # never merge mixed-provider candles or replace option depth/spot.
            today = now.astimezone(IST).date()
            first = today - dt.timedelta(days=HISTORY_DAYS)
            ordered = _expected_slots(first, today, now)
            slots = set(ordered)
            current_slots = {slot for slot in slots if slot.astimezone(IST).date() == today}
            required = set(ordered[-MIN_WARMUP_BARS:]) | current_slots
            if not current_slots or len(ordered) < MIN_WARMUP_BARS:
                raise
            try:
                rows = self.secondary.underlying_candles(first, now)
                bars = _normalized_candles(rows, slots)
                if not required.issubset(bars):
                    raise StaleData("ANGELONE_COMPLETED_CANDLES_MISSING")
                return {k: {**v, "source": "angelone"} for k, v in bars.items()}, slots
            except Exception:
                # Keep the primary candle error rather than leaking SDK details.
                raise primary_error from None

    def _held_only(self, status, reason, current_time, market_open, requested, calendar_open) -> dict:
        """If underlying data fails, allow fresh observed risk-exit books only."""
        now = current_time()
        result = self._empty(status, reason, now, market_open, requested)
        if market_open and not calendar_open(now):
            return self._empty("MARKET_CLOSED", "NSE_SESSION_CLOSED_DURING_SNAPSHOT", now, False)
        if not market_open or not requested:
            return result
        try:
            metadata = self._contract_metadata(now.astimezone(IST).date())
            available = requested & set(metadata)
            if not available:
                return result
            quotes = self._quote_map(sorted(available))
            now = current_time()
            if not calendar_open(now):
                return self._empty("MARKET_CLOSED", "NSE_SESSION_CLOSED_DURING_SNAPSHOT", now, False)
            missing = set(requested)
            contracts = []
            for key in sorted(available):
                try:
                    contracts.append(self._book({**metadata[key], "selection_eligible": False}, quotes.get(key), now))
                    missing.discard(key)
                except DataUnavailable:
                    continue
            return {**result, "as_of": now.isoformat(), "contracts": contracts,
                    "missing_contract_keys": sorted(missing)}
        except Exception:
            return result  # No raw SDK/HTTP exception, no synthetic quote.

    def get_open_risk_snapshot(self, instrument_keys: Iterable[str], now: Optional[dt.datetime] = None) -> dict:
        """Exact held-contract books only: no candles, ATM scan, or secondary calls.

        Used by an optional bounded paper risk observer. Not a stream and not
        a substitute for the regular entry-candidate snapshot. The same market
        and book proof checks remain mandatory on every observation.
        """
        from app.fno.engine import regular_market_open
        started = time.monotonic()
        clock = now if now is not None else dt.datetime.now(UTC)
        if clock.tzinfo is None or clock.utcoffset() is None:
            return self._empty("DATA_UNAVAILABLE", "TIMEZONE_AWARE_CLOCK_REQUIRED", dt.datetime.now(UTC), False)
        clock = clock.astimezone(UTC)
        def current_time():
            return clock + dt.timedelta(seconds=time.monotonic() - started)
        if not regular_market_open(clock):
            return self._empty("MARKET_CLOSED", "NSE_SESSION_CLOSED", clock, False)
        requested = set()
        try:
            for key in instrument_keys:
                if not isinstance(key, str) or not OPTION_KEY.fullmatch(key):
                    return self._empty("DATA_UNAVAILABLE", "INVALID_OPEN_CONTRACT_KEY", clock, False)
                requested.add(key)
                if len(requested) > MAX_OPEN_CONTRACTS:
                    return self._empty("DATA_UNAVAILABLE", "TOO_MANY_OPEN_CONTRACT_KEYS", clock, False)
        except TypeError:
            return self._empty("DATA_UNAVAILABLE", "INVALID_OPEN_CONTRACT_KEY", clock, False)
        if not requested:
            return self._empty("NO_OPEN_POSITIONS", "NO_HELD_CONTRACT_REQUESTED", clock, False)
        if not self._snapshot_lock.acquire(blocking=False):
            return self._empty("DATA_UNAVAILABLE", "FNO_SNAPSHOT_ALREADY_RUNNING", clock, False, requested)
        try:
            if not self._market_is_open(current_time()):
                return self._empty("MARKET_CLOSED", "NFO_EXCHANGE_NOT_IN_NORMAL_SESSION", current_time(), False)
            result = self._held_only("RISK_ONLY", "EXACT_HELD_CONTRACT_BOOKS_ONLY", current_time,
                                     True, requested, regular_market_open)
            return {**result, "risk_only": True}
        except Exception:
            return self._empty("DATA_UNAVAILABLE", "RISK_BOOK_UNAVAILABLE", current_time(), False, requested)
        finally:
            self._snapshot_lock.release()

    def get_snapshot(self, now: Optional[dt.datetime] = None, open_contract_keys: Optional[Iterable[str]] = None,
                     instrument_keys: Optional[Iterable[str]] = None) -> dict:
        """Return a safe serializable snapshot. Only READY contains actionable data."""
        started = time.monotonic()
        clock = now if now is not None else dt.datetime.now(UTC)
        if clock.tzinfo is None or clock.utcoffset() is None:
            return self._empty("DATA_UNAVAILABLE", "TIMEZONE_AWARE_CLOCK_REQUIRED", dt.datetime.now(UTC), False)
        clock = clock.astimezone(UTC)
        def current_time():
            return clock + dt.timedelta(seconds=time.monotonic() - started)
        def calendar_open(ref):
            _, end = _session_bounds(ref.astimezone(IST).date())
            return is_market_open("IN", ref) and ref < end
        if not calendar_open(clock):
            return self._empty("MARKET_CLOSED", "NSE_SESSION_CLOSED", clock, False)
        # Prevent simultaneous API requests from fetching repeated metadata/books.
        if not self._snapshot_lock.acquire(blocking=False):
            return self._empty("DATA_UNAVAILABLE", "FNO_SNAPSHOT_ALREADY_RUNNING", clock, False)
        is_open = False
        requested: set[str] = set()
        try:
            for inputs in (open_contract_keys, instrument_keys):
                if inputs is None:
                    continue
                if isinstance(inputs, str):
                    inputs = [inputs]
                for key in inputs:
                    if not isinstance(key, str) or not OPTION_KEY.fullmatch(key):
                        raise DataUnavailable("INVALID_OPEN_CONTRACT_KEY")
                    requested.add(key)
                    if len(requested) > MAX_OPEN_CONTRACTS:
                        raise DataUnavailable("TOO_MANY_OPEN_CONTRACT_KEYS")
            is_open = self._market_is_open(current_time())
            if not is_open:
                return self._empty("MARKET_CLOSED", "NFO_EXCHANGE_NOT_IN_NORMAL_SESSION", current_time(), False)
            as_of = current_time()
            today = as_of.astimezone(IST).date()
            available, expected = self._candles(as_of)
            candles_source = next(iter(available.values()))["source"]
            metadata = self._contract_metadata(today)
            initial_quotes = self._quote_map([UNDERLYING_KEY])
            spot, _ = self._spot(initial_quotes.get(UNDERLYING_KEY), current_time())
            entry_keys = self._entry_keys(metadata, spot)
            missing = requested - set(metadata)
            if missing:
                return self._held_only("DATA_UNAVAILABLE", "OPEN_CONTRACT_METADATA_MISSING", current_time, is_open, requested, calendar_open)
            if not entry_keys and not requested:
                return self._empty("DATA_UNAVAILABLE", "NO_NEAR_ATM_7_TO_21_DTE_CONTRACTS", current_time(), is_open)
            quote_keys = entry_keys | requested
            quotes = self._quote_map([UNDERLYING_KEY] + sorted(quote_keys))
            as_of = current_time()
            if not calendar_open(as_of):
                return self._empty("MARKET_CLOSED", "NSE_SESSION_CLOSED_DURING_SNAPSHOT", as_of, False)
            # The session may have crossed another 15m boundary during I/O.
            current_slots = set(_expected_slots(today, today, as_of))
            if not current_slots.issubset(expected) or not current_slots.issubset(available):
                raise StaleData("NIFTY_NEW_COMPLETED_BAR_NOT_FETCHED")
            spot, spot_ts = self._spot(quotes.get(UNDERLYING_KEY), as_of)
            # Re-select against the actual final NIFTY spot. Never label a contract
            # eligible just because it was near ATM at the start of the network calls.
            # Actual nearest strike at earliest eligible expiry, not the cheapest
            # quote or the next contract with a conveniently available spread.
            intended_pair = self._target_pair(metadata, spot)
            final_entries = intended_pair & entry_keys
            contracts = []
            stale_quote = False
            unavailable_keys = set()
            for key in sorted(final_entries | requested):
                contract = {**metadata[key], "selection_eligible": key in final_entries}
                try:
                    contracts.append(self._book(contract, quotes.get(key), as_of))
                except StaleData:
                    stale_quote = True
                    unavailable_keys.add(key)
                except DataUnavailable:
                    unavailable_keys.add(key)
            missing_open = requested & unavailable_keys
            if missing_open:
                # Return only the verified other holdings, not a partial entry signal.
                held = [{**c, "selection_eligible": False} for c in contracts if c["instrument_key"] in requested]
                return {**self._empty("STALE_DATA" if stale_quote else "DATA_UNAVAILABLE", "OPEN_CONTRACT_QUOTE_UNAVAILABLE", as_of, is_open, missing_open), "contracts": held}
            # A signal universe needs an actual fresh CE and PE paired at the same
            # expiry/strike (all returned contracts themselves have valid depth).
            pairs = {}
            for row in contracts:
                if row["selection_eligible"]:
                    pairs.setdefault((row["expiry"], row["strike"]), set()).add(row["option_type"])
            paired = {pair for pair, sides in pairs.items() if sides == {"CE", "PE"}}
            # Do not admit unpaired candidates merely because another pair is healthy.
            for row in contracts:
                if (row["expiry"], row["strike"]) not in paired:
                    row["selection_eligible"] = False
            contracts = [c for c in contracts if c["selection_eligible"] or c["instrument_key"] in requested]
            if not paired or len(intended_pair) != 2:
                # Existing valid holding quotes can be consumed for conservative exit
                # checks by callers, but no entry signal is eligible on this status.
                return {**self._empty("STALE_DATA" if stale_quote else "DATA_UNAVAILABLE", "NO_FRESH_PAIRED_NEAR_ATM_QUOTES", as_of, is_open),
                        "spot": spot, "spot_timestamp": spot_ts.isoformat(),
                        "completed_candles": [available[k] for k in sorted(available)], "candles_source": candles_source, "contracts": contracts}
            return {"status": "READY", "reason": "NIFTY_COMPLETED_CANDLES_AND_OPTION_DEPTH_VERIFIED", "source": "upstox",
                    "market_open": True, "as_of": as_of.isoformat(), "underlying": "NIFTY",
                    "spot": spot, "spot_timestamp": spot_ts.isoformat(),
                    "completed_candles": [available[k] for k in sorted(available)], "candles_source": candles_source,
                    "contracts": contracts, "missing_contract_keys": []}
        except StaleData as exc:
            return self._held_only("STALE_DATA", str(exc), current_time, is_open, requested, calendar_open)
        except DataUnavailable as exc:
            return self._held_only("DATA_UNAVAILABLE", str(exc), current_time, is_open, requested, calendar_open)
        except Exception:
            # Never serialize a third-party exception, request headers or .env value.
            return self._empty("DATA_UNAVAILABLE", "FNO_PROVIDER_ERROR", current_time(), is_open)
        finally:
            self._snapshot_lock.release()

    @staticmethod
    def _empty(status: str, reason: str, now: dt.datetime, market_open: bool, missing=()) -> dict:
        return {"status": status, "reason": reason, "source": "upstox", "market_open": market_open,
                "as_of": now.astimezone(UTC).isoformat(), "underlying": "NIFTY", "spot": None,
                "spot_timestamp": None, "completed_candles": [], "candles_source": None, "contracts": [],
                "missing_contract_keys": sorted(missing)}


from app.fno.secondary import AngelOneFNOSecondary

angelone_secondary = AngelOneFNOSecondary()
fno_provider = UpstoxFNOProvider(secondary=angelone_secondary)
# Separate bounded exact-book cache/lock: a risk fetch must not seize the
# entry-snapshot lock. Both use the same account-wide request layer.
risk_provider = UpstoxFNOProvider()


def get_snapshot(now=None, open_contract_keys=None, instrument_keys=None) -> dict:
    snapshot = fno_provider.get_snapshot(now=now, open_contract_keys=open_contract_keys, instrument_keys=instrument_keys)
    try:
        return {**snapshot, "secondary": angelone_secondary.diagnostic_for(snapshot)}
    except Exception:
        # Secondary diagnostics must not modify primary readiness or execution data.
        return {**snapshot, "secondary": {"source": "angelone", "status": "UNAVAILABLE", "reason": "ANGELONE_DIAGNOSTIC_UNAVAILABLE"}}
