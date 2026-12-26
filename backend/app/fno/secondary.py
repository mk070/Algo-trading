"""Optional Angel One confirmation for private NIFTY paper-market data.

Only underlying OHLCV may be a secondary fallback. Upstox remains mandatory for
market-open confirmation, full option-chain identity, spot and executable-depth
observations. The secondary diagnostic never supplies entry/exit prices.
"""
from __future__ import annotations

import codecs
import datetime as dt
import json
import math
import os
import re
import threading
import time
from typing import Any, Optional
from zoneinfo import ZoneInfo

import requests

from app.engine.calendars import is_market_open
from app.providers.base import as_utc_timestamp
from app.providers.request_layer import ProviderRateLimitError

UTC = dt.timezone.utc
IST = ZoneInfo("Asia/Kolkata")
INDEX_TOKEN = "99926000"  # NSE NIFTY index token verified with SmartAPI
MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
TOKEN_PATTERN = re.compile(r"^NSE_FO\|([0-9]+)$")
MASTER_LIMIT = 60 * 1024 * 1024
MAX_DIAGNOSTIC_CONTRACTS = 22
AUTH_COOLDOWN_SECONDS = 300
DIAGNOSTIC_INTERVAL_SECONDS = 60
MASTER_RETRY_SECONDS = 900


class SecondaryUnavailable(RuntimeError):
    pass


def _number(value: Any) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError("invalid numeric field")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("invalid positive field")
    return number


def _timestamp(value: Any) -> Optional[dt.datetime]:
    ts = as_utc_timestamp(value, naive_tz=IST)
    if ts is None and isinstance(value, str):
        try:
            ts = dt.datetime.strptime(value, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST).astimezone(UTC)
        except ValueError:
            return None
    return ts


def _fresh(ts: Optional[dt.datetime], now: dt.datetime) -> bool:
    return bool(ts and -5 <= (now - ts).total_seconds() <= 20
                and ts.astimezone(IST).date() == now.astimezone(IST).date()
                and is_market_open("IN", ts))


def _iter_master_array(chunks):
    """Bounded streaming JSON array; avoid loading the entire exchange master."""
    decode = codecs.getincrementaldecoder("utf-8-sig")()
    decoder = json.JSONDecoder()
    buffer = ""
    total = 0
    started = False
    top = True
    deadline = time.monotonic() + 25
    for chunk in chunks:
        if time.monotonic() > deadline:
            raise SecondaryUnavailable("ANGELONE_MASTER_TIME_LIMIT")
        total += len(chunk)
        if total > MASTER_LIMIT:
            raise SecondaryUnavailable("ANGELONE_MASTER_SIZE_LIMIT")
        buffer += decode.decode(chunk)
        while True:
            buffer = buffer.lstrip()
            if not started:
                if not buffer:
                    break
                if buffer[0] != "[":
                    raise SecondaryUnavailable("ANGELONE_MASTER_INVALID")
                buffer = buffer[1:]
                started = True
                continue
            if not buffer:
                break
            if buffer[0] == "]":
                return
            if not top:
                if buffer[0] != ",":
                    raise SecondaryUnavailable("ANGELONE_MASTER_INVALID")
                buffer = buffer[1:].lstrip()
                top = True
                if not buffer:
                    break
            try:
                row, end = decoder.raw_decode(buffer)
            except ValueError:
                if len(buffer) > 1024 * 1024:
                    raise SecondaryUnavailable("ANGELONE_MASTER_ROW_LIMIT") from None
                break
            if not isinstance(row, dict):
                raise SecondaryUnavailable("ANGELONE_MASTER_INVALID")
            yield row
            buffer = buffer[end:]
            top = False
    raise SecondaryUnavailable("ANGELONE_MASTER_INCOMPLETE")


def _master_contract(row: dict, today: dt.date) -> Optional[dict]:
    if row.get("exch_seg") != "NFO" or row.get("name") != "NIFTY" or row.get("instrumenttype") != "OPTIDX":
        return None
    try:
        expiry = dt.datetime.strptime(str(row["expiry"]).title(), "%d%b%Y").date()
        symbol = str(row["symbol"])
        token = str(row["token"])
        side = symbol[-2:]
        lot = _number(row["lotsize"])
        if expiry < today or side not in {"CE", "PE"} or not lot.is_integer() or not token.isdigit():
            return None
        return {"token": token, "trading_symbol": symbol, "expiry": expiry.isoformat(),
                "strike": _number(row["strike"]) / 100, "option_type": side, "lot_size": int(lot),
                "tick_size": _number(row["tick_size"]) / 100}
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def _same_identity(primary: dict, secondary: dict) -> bool:
    try:
        return (primary["expiry"] == secondary["expiry"] and primary["option_type"] == secondary["option_type"]
                and primary["lot_size"] == secondary["lot_size"]
                and abs(float(primary["strike"]) - secondary["strike"]) < 1e-6
                and abs(float(primary["tick_size"]) - secondary["tick_size"]) < 1e-8)
    except (KeyError, ValueError, TypeError):
        return False


def _book_mid(raw: dict, tick: float) -> float:
    depth = raw.get("depth")
    if not isinstance(depth, dict):
        raise ValueError("missing depth")
    bid, ask = depth["buy"][0], depth["sell"][0]
    bp, ap = _number(bid["price"]), _number(ask["price"])
    bq, aq = _number(bid["quantity"]), _number(ask["quantity"])
    if (ap < bp or not bq.is_integer() or not aq.is_integer()
            or any(abs(x/tick-round(x/tick)) > 1e-5 for x in (bp,ap))):
        raise ValueError("invalid executable depth")
    return (bp + ap) / 2


class AngelOneFNOSecondary:
    def __init__(self, provider=None, enabled: Optional[bool] = None):
        self._injected_provider = provider
        self._enabled = enabled
        self._operation_lock = threading.Lock()
        self._diagnostic_lock = threading.Lock()
        self._next_auth = 0.0
        self._next_market_data = 0.0
        self._master_retry = 0.0
        self._master_day: Optional[dt.date] = None
        self._master: dict[str, dict] = {}
        self._last_diag_started = float("-inf")
        self._diagnostic_result: Optional[dict] = None
        self._diagnostic_key = None
        self._diagnostic_running = False

    @property
    def enabled(self) -> bool:
        return self._enabled if self._enabled is not None else os.getenv("FNO_ANGELONE_SECONDARY_ENABLED", "false").strip().lower() in {"true", "1", "yes"}

    def _provider(self):
        if self._injected_provider is not None:
            return self._injected_provider
        # Reuse the app's guarded session rather than create a new login per run.
        from app.providers.manager import provider_manager
        return provider_manager.angelone

    def _ensure_auth(self):
        if not self.enabled:
            raise SecondaryUnavailable("ANGELONE_SECONDARY_DISABLED")
        provider = self._provider()
        if not provider.is_configured():
            raise SecondaryUnavailable("ANGELONE_SECONDARY_NOT_CONFIGURED")
        if time.monotonic() < self._next_market_data:
            raise SecondaryUnavailable("ANGELONE_SECONDARY_COOLDOWN")
        if provider.is_authenticated():
            return provider
        if time.monotonic() < self._next_auth:
            raise SecondaryUnavailable("ANGELONE_AUTH_COOLDOWN")
        self._next_auth = time.monotonic() + AUTH_COOLDOWN_SECONDS
        try:
            if not provider._ensure_session():
                raise SecondaryUnavailable("ANGELONE_AUTH_UNAVAILABLE")
        except ProviderRateLimitError:
            self._next_market_data = time.monotonic() + AUTH_COOLDOWN_SECONDS
            raise SecondaryUnavailable("ANGELONE_SECONDARY_COOLDOWN") from None
        return provider

    def _market_call(self, fn, *args):
        try:
            result = fn(*args)
        except ProviderRateLimitError:
            self._next_market_data = time.monotonic() + AUTH_COOLDOWN_SECONDS
            raise SecondaryUnavailable("ANGELONE_SECONDARY_COOLDOWN") from None
        except Exception:
            self._next_market_data = time.monotonic() + 60
            raise SecondaryUnavailable("ANGELONE_DATA_UNAVAILABLE") from None
        if not isinstance(result, dict) or result.get("status") is not True:
            # Do not print SDK messages, request headers, raw errors or credentials.
            self._next_market_data = time.monotonic() + 60
            raise SecondaryUnavailable("ANGELONE_DATA_UNAVAILABLE")
        return result.get("data")

    def underlying_candles(self, first: dt.date, now: dt.datetime) -> list:
        """One homogeneous NSE index 15m series; caller validates session slots."""
        if not is_market_open("IN", now):
            raise SecondaryUnavailable("MARKET_CLOSED")
        if now.astimezone(IST).date() - first > dt.timedelta(days=14):
            raise SecondaryUnavailable("ANGELONE_HISTORY_RANGE_OUT_OF_BOUNDS")
        if not self._operation_lock.acquire(blocking=False):
            raise SecondaryUnavailable("ANGELONE_SECONDARY_BUSY")
        try:
            provider = self._ensure_auth()
            rows = self._market_call(provider._fetch_candles_raw, INDEX_TOKEN, "FIFTEEN_MINUTE",
                                     first.isoformat() + " 09:15", now.astimezone(IST).strftime("%Y-%m-%d %H:%M"), "NSE")
            if not isinstance(rows, list) or not rows:
                raise SecondaryUnavailable("ANGELONE_NIFTY_HISTORY_UNAVAILABLE")
            return rows
        finally:
            self._operation_lock.release()

    def _load_master(self, today: dt.date) -> dict[str, dict]:
        if self._master_day == today and self._master:
            return self._master
        if time.monotonic() < self._master_retry:
            raise SecondaryUnavailable("ANGELONE_MASTER_RETRY_COOLDOWN")
        self._master_retry = time.monotonic() + MASTER_RETRY_SECONDS
        metadata = {}
        conflicts = set()
        try:
            with requests.get(MASTER_URL, timeout=(4,8), allow_redirects=False, stream=True) as response:
                if response.status_code != 200:
                    raise SecondaryUnavailable("ANGELONE_MASTER_UNAVAILABLE")
                for row in _iter_master_array(response.iter_content(chunk_size=65536)):
                    contract = _master_contract(row, today)
                    if contract:
                        key = contract["token"]
                        if key in metadata and metadata[key] != contract:
                            conflicts.add(key)
                        else:
                            metadata[key] = contract
        except SecondaryUnavailable:
            raise
        except Exception:
            raise SecondaryUnavailable("ANGELONE_MASTER_UNAVAILABLE") from None
        for key in conflicts:
            metadata.pop(key, None)
        if not metadata:
            raise SecondaryUnavailable("ANGELONE_NIFTY_MASTER_EMPTY")
        self._master_day = today
        self._master = metadata
        return metadata

    @staticmethod
    def _base_status(status, reason, now) -> dict:
        return {"status": status, "reason": reason, "source": "angelone", "as_of": now.isoformat(),
                "identity_matches": 0, "fresh_quotes": 0, "compared_quotes": 0, "max_mid_difference_pct": None}

    def compare(self, primary: dict, now: Optional[dt.datetime] = None) -> dict:
        """Compare only exact contracts and contemporaneous fresh quotes.

        Diagnostic fields contain counts/percentage differences, never raw broker
        credentials, quote prices, tokens, or executable alternative prices.
        """
        injected_clock = now is not None
        now = now or dt.datetime.now(UTC)
        base = self._base_status("UNAVAILABLE", "ANGELONE_SECONDARY_UNAVAILABLE", now)
        if primary.get("status") != "READY" or primary.get("market_open") is not True or not is_market_open("IN", now):
            return {**base, "status": "NOT_APPLICABLE", "reason": "PRIMARY_MARKET_NOT_READY"}
        contracts = primary.get("contracts") or []
        if not isinstance(contracts, list) or not contracts or len(contracts) > MAX_DIAGNOSTIC_CONTRACTS:
            return {**base, "reason": "NO_BOUNDED_PRIMARY_CONTRACTS"}
        if not self._operation_lock.acquire(blocking=False):
            return {**base, "reason": "ANGELONE_SECONDARY_BUSY"}
        try:
            provider = self._ensure_auth()
            metadata = self._load_master(now.astimezone(IST).date())
            matches = {}
            for primary_contract in contracts:
                if not isinstance(primary_contract, dict):
                    continue
                match = TOKEN_PATTERN.fullmatch(str(primary_contract.get("instrument_key", "")))
                if match and match.group(1) in metadata:
                    token = match.group(1)
                    record = metadata[token]
                    if _same_identity(primary_contract, record):
                        matches[token] = (primary_contract, record)
            base["identity_matches"] = len(matches)
            if len(matches) != len(contracts):
                return {**base, "status": "IDENTITY_MISMATCH", "reason": "ANGELONE_CONTRACT_IDENTITY_NOT_VERIFIED"}
            data = self._market_call(provider._paced_api_call, "fno_full_quote", 1.1,
                                     provider.smart_api.getMarketData, "FULL",
                                     {"NSE": [INDEX_TOKEN], "NFO": sorted(matches)})
            if not isinstance(data, dict) or not isinstance(data.get("fetched"), list):
                return {**base, "reason": "ANGELONE_FULL_QUOTE_UNAVAILABLE"}
            # Real calls may cross a time boundary; injected test clock is explicit.
            observed = now if injected_clock else dt.datetime.now(UTC)
            if not is_market_open("IN", observed):
                return {**base, "status": "NOT_APPLICABLE", "reason": "MARKET_CLOSED_DURING_DIAGNOSTIC", "as_of": observed.isoformat()}
            by_token = {}
            for row in data["fetched"]:
                if not isinstance(row, dict):
                    continue
                token = str(row.get("symbolToken"))
                if token in by_token and by_token[token] != row:
                    return {**base, "status": "IDENTITY_MISMATCH", "reason": "ANGELONE_DUPLICATE_QUOTE_IDENTITY"}
                by_token[token] = row
            idx = by_token.get(INDEX_TOKEN, {})
            if idx.get("exchange") != "NSE" or not _fresh(_timestamp(idx.get("exchFeedTime")), observed):
                return {**base, "status": "STALE_DATA", "reason": "ANGELONE_NIFTY_QUOTE_STALE"}
            differences = []
            fresh_count = 0
            for token,(c,record) in matches.items():
                quote = by_token.get(token,{})
                try:
                    secondary_time = _timestamp(quote.get("exchFeedTime"))
                    if (quote.get("exchange") != "NFO" or quote.get("tradingSymbol") != record["trading_symbol"]
                            or not _fresh(secondary_time, observed)):
                        continue
                    secondary_mid = _book_mid(quote,record["tick_size"])
                    fresh_count += 1
                    primary_time = _timestamp(c.get("quote_timestamp"))
                    if not _fresh(primary_time, observed) or abs((primary_time-secondary_time).total_seconds()) > 20:
                        continue
                    primary_mid = (_number(c.get("bid")) + _number(c.get("ask"))) / 2
                    differences.append(abs(secondary_mid-primary_mid)/primary_mid*100)
                except (ValueError, KeyError, TypeError, IndexError, OverflowError):
                    continue
            base.update(as_of=observed.isoformat(), fresh_quotes=fresh_count, compared_quotes=len(differences))
            if fresh_count != len(matches):
                return {**base,"status":"STALE_DATA","reason":"ANGELONE_FRESH_DEPTH_NOT_COMPLETE"}
            if len(differences) != len(matches):
                return {**base,"status":"NOT_SIMULTANEOUS","reason":"PRIMARY_AND_SECONDARY_TIMESTAMP_WINDOW_MISMATCH"}
            maximum = round(max(differences),4) if differences else None
            if maximum is not None and maximum > 3.0:
                return {**base,"status":"DIVERGENT_QUOTES","reason":"CONTEMPORANEOUS_MID_DIFFERENCE_GT_3_PCT","max_mid_difference_pct":maximum}
            return {**base,"status":"VERIFIED","reason":"EXACT_IDENTITY_AND_CONTEMPORANEOUS_DEPTH_VERIFIED","max_mid_difference_pct":maximum}
        except SecondaryUnavailable as exc:
            return {**base,"reason":str(exc)}
        except Exception:
            return base
        finally:
            self._operation_lock.release()

    def diagnostic_for(self, snapshot: dict) -> dict:
        """Spawn an opt-in, throttled diagnostic without delaying primary quotes."""
        now = dt.datetime.now(UTC)
        if not self.enabled:
            return self._base_status("DISABLED", "ANGELONE_SECONDARY_DISABLED", now)
        if snapshot.get("status") != "READY" or snapshot.get("market_open") is not True or not is_market_open("IN", now):
            return self._base_status("NOT_APPLICABLE","PRIMARY_MARKET_NOT_READY",now)
        contracts = snapshot.get("contracts") or []
        if not contracts or len(contracts)>MAX_DIAGNOSTIC_CONTRACTS:
            return self._base_status("UNAVAILABLE","NO_BOUNDED_PRIMARY_CONTRACTS",now)
        key = (now.astimezone(IST).date(), tuple(sorted((str(c.get("instrument_key")),str(c.get("expiry")),str(c.get("strike")),str(c.get("option_type")),str(c.get("lot_size")),str(c.get("tick_size"))) for c in contracts)))
        with self._diagnostic_lock:
            cached = self._diagnostic_result if self._diagnostic_key == key else None
            prior_time = _timestamp(cached.get("as_of")) if cached else None
            # A cached diagnostic is explicitly historical, not a fresh validation
            # of this newly observed primary snapshot.
            prior = {**cached,"historical_observation":True} if prior_time and (now-prior_time).total_seconds() <= 120 else None
            if not self._diagnostic_running and time.monotonic()-self._last_diag_started >= DIAGNOSTIC_INTERVAL_SECONDS:
                self._diagnostic_running = True
                self._last_diag_started = time.monotonic()
                relevant = {"status":"READY","market_open":True,"contracts":[dict(c) for c in contracts]}
                def worker():
                    try:
                        result = self.compare(relevant)
                        with self._diagnostic_lock:
                            self._diagnostic_key = key
                            self._diagnostic_result = result
                    finally:
                        with self._diagnostic_lock:
                            self._diagnostic_running = False
                threading.Thread(target=worker,name="angelone-fno-diagnostic",daemon=True).start()
            return prior or self._base_status("PENDING", "ANGELONE_DIAGNOSTIC_NOT_YET_AVAILABLE", now)
