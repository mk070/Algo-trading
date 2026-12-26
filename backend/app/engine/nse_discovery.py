"""Independent NSE cash-equity discovery. Never changes the production/paper universe.

The BOD master and candles are Upstox data for the owner's private research.
A QUALIFIED row means this screening policy passed, not a trade recommendation.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import io
import json
import math
import re
from dataclasses import asdict, dataclass
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import Any, Iterable, Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from app.engine.calendars import get_expected_trading_days, get_last_completed_trading_session
from app.engine.corporate_actions import VERIFIED_SPLITS
from app.engine.indicators import compute_atr_wilder
from app.settings import settings

MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
HISTORY_URL = "https://api.upstox.com/v3/historical-candle"
IST = ZoneInfo("Asia/Kolkata")
MASTER_MAX_AGE_HOURS = 48
POLICY_VERSION = "nse-discovery-v1"
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9&.\-]*$")
NON_EQUITY_NAME = re.compile(
    r"\b(?:ETF|BEES|REIT|INVIT|MUTUAL FUND|INDEX FUND|"
    r"REAL ESTATE INVESTMENT TRUST|INFRASTRUCTURE INVESTMENT TRUST)\b", re.I
)


@dataclass(frozen=True)
class MasterInstrument:
    identity: str
    symbol: str
    name: str
    isin: str
    provider_key: str
    series: str
    security_type: str
    tier: str
    lot_size: int
    eligible: bool
    master_status: str
    reason: str
    aliases: tuple[str, ...] = ()

    @property
    def signature(self) -> str:
        return digest(asdict(self))


def digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def clean_symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    if symbol.startswith("NSE:"):
        symbol = symbol[4:].strip()
    if symbol.endswith(".NS"):
        symbol = symbol[:-3]
    return symbol


def _serial_key(item: dict) -> str:
    return str(item.get("instrument_key") or "").strip().upper()


def _parse_one(item: dict, tiers: dict[str, str]) -> MasterInstrument:
    symbol = clean_symbol(item.get("trading_symbol"))
    name = str(item.get("name") or symbol).strip()
    isin = str(item.get("isin") or "").strip().upper()
    key = _serial_key(item)
    series = str(item.get("instrument_type") or "").strip().upper()
    security_type = str(item.get("security_type") or "").strip().upper()
    identity = key if key.startswith("NSE_EQ|") else "INVALID|" + digest(item)[:20]
    try:
        lot = int(item.get("lot_size"))
        if lot <= 0:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        lot = 0
    eligible, status, reason = False, "MASTER_INVALID", "Identity, exchange, symbol or lot size could not be verified"
    valid_identity = (
        str(item.get("exchange") or "").upper() == "NSE"
        and ISIN_RE.fullmatch(isin)
        and key == f"NSE_EQ|{isin}"
        and SYMBOL_RE.fullmatch(symbol)
        and lot > 0
    )
    if valid_identity:
        if series != "EQ":
            status, reason = "SERIES_EXCLUDED", f"NSE series {series or 'UNKNOWN'} is not regular EQ"
        elif security_type != "NORMAL":
            status, reason = "SECURITY_EXCLUDED", f"NSE security type {security_type or 'UNKNOWN'} is not NORMAL"
        elif not isin.startswith("INE"):
            status, reason = "NON_EQUITY_EXCLUDED", "ISIN is not a regular Indian corporate equity (INE)"
        elif NON_EQUITY_NAME.search(name) or symbol.endswith(("ETF", "BEES", "REIT", "INVIT")):
            status, reason = "NON_EQUITY_EXCLUDED", "ETF, fund, REIT or InvIT name/symbol"
        else:
            eligible, status, reason = True, "UNSCANNED", "Regular NSE EQ candidate; daily qualification pending"
    return MasterInstrument(identity, symbol or "(unknown)", name, isin, key, series, security_type,
                            tiers.get(symbol, "Small"), lot, eligible, status, reason,
                            (str(item.get("trading_symbol") or ""),))


def parse_master(records: Iterable[dict], tier_tags: Optional[dict[str, str]] = None) -> tuple[list[MasterInstrument], dict]:
    """Keep every unique NSE_EQ identity, including explicit excluded/conflict rows.

    Repeated NSE:/plain aliases for one key collapse. Conflicting regular EQ names
    for one ISIN, or one symbol mapped to multiple tradable ISINs, fail closed.
    """
    tiers = tier_tags or {}
    groups: dict[str, list[MasterInstrument]] = {}
    segment_rows = eq_rows = 0
    for item in records:
        if not isinstance(item, dict) or item.get("segment") != "NSE_EQ":
            continue
        segment_rows += 1
        eq_rows += int(item.get("instrument_type") == "EQ")
        row = _parse_one(item, tiers)
        groups.setdefault(row.identity, []).append(row)
    output = []
    for identity, rows in sorted(groups.items()):
        candidates = [r for r in rows if r.eligible]
        # Prefer a regular eligible listing over a separately listed excluded series.
        chosen = sorted(candidates or rows, key=lambda r: (r.symbol, r.series, r.name))[0]
        aliases = tuple(sorted({a for r in rows for a in r.aliases if a}))
        eligible_names = {r.symbol for r in candidates}
        eligible_signatures = {(r.symbol, r.isin, r.security_type, r.lot_size) for r in candidates}
        eq_variants = {(r.symbol, r.isin, r.security_type, r.lot_size) for r in rows if r.series == "EQ"}
        invalid_eq_conflict = any(r.series == "EQ" and r.master_status == "MASTER_INVALID" for r in rows)
        changes: dict[str, Any] = {"aliases": aliases}
        if len(eligible_names) > 1 or len(eligible_signatures) > 1 or (candidates and (invalid_eq_conflict or len(eq_variants) > 1)):
            changes.update(eligible=False, master_status="IDENTITY_CONFLICT",
                           reason="Conflicting master identities or trading symbols for one instrument key")
        output.append(MasterInstrument(**{**asdict(chosen), **changes}))
    by_symbol: dict[str, list[str]] = {}
    for r in output:
        if r.eligible:
            by_symbol.setdefault(r.symbol, []).append(r.identity)
    collision_ids = {key for ids in by_symbol.values() if len(ids) > 1 for key in ids}
    output = [
        MasterInstrument(**{**asdict(r), "eligible": False, "master_status": "IDENTITY_CONFLICT",
                            "reason": "Same normalized NSE trading symbol maps to different ISINs"})
        if r.identity in collision_ids else r for r in output
    ]
    meta = {"segment_rows": segment_rows, "raw_eq_rows": eq_rows, "unique_identities": len(output),
            "duplicates_collapsed": segment_rows - len(output), "eligible_equities": sum(r.eligible for r in output)}
    if not output or not meta["eligible_equities"]:
        raise ValueError("Master contains no valid regular NSE equities; cache must not be replaced")
    return output, meta


@dataclass(frozen=True)
class DiscoveryPolicy:
    capital: float = 20_000.0
    min_history: int = 252
    history_days: int = 430
    min_turnover: float = 100_000_000.0
    min_price: float = 50.0
    max_atr_pct: float = 6.0
    max_share_price_pct: float = 25.0
    gap_review_pct: float = 25.0
    version: str = POLICY_VERSION

    def __post_init__(self):
        limits = (self.capital, self.min_turnover, self.min_price, self.max_atr_pct,
                  self.max_share_price_pct, self.gap_review_pct)
        if not all(math.isfinite(x) and x > 0 for x in limits) or self.max_share_price_pct > 100:
            raise ValueError("Discovery policy requires positive finite risk/price/liquidity limits")
        if self.min_history < 252 or self.history_days < self.min_history:
            raise ValueError("Discovery requires at least 252 annual history bars")

    @property
    def max_lot_cost(self) -> float:
        return self.capital * self.max_share_price_pct / 100.0

    @property
    def signature(self) -> str:
        return digest(asdict(self))

    @classmethod
    def configured(cls) -> "DiscoveryPolicy":
        market, risk = settings.get_market_config("IN"), settings.get_risk_config()
        return cls(min_turnover=market.min_avg_traded_value, min_price=market.min_price,
                   max_atr_pct=risk.max_atr_pct, max_share_price_pct=risk.max_share_price_pct_of_capital)


@dataclass(frozen=True)
class Candle:
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float


class ProviderFailure(RuntimeError):
    def __init__(self, status: str, message: str, retry_seconds: float = 300.0, halt: bool = False):
        super().__init__(message)
        self.status, self.retry_seconds, self.halt = status, retry_seconds, halt


def parse_candles(rows: Any, start: dt.date, end: dt.date) -> list[Candle]:
    if not isinstance(rows, list):
        raise ProviderFailure("DATA_ERROR", "Upstox response did not contain a candle array")
    by_date: dict[str, Candle] = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            raise ProviderFailure("DATA_ERROR", "Malformed daily candle")
        try:
            stamp = dt.datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
            if stamp.tzinfo is not None:
                stamp = stamp.astimezone(IST)
            elif len(str(row[0])) != 10:
                raise ValueError("ambiguous timezone")
            day = stamp.date()
            o, h, l, c, v = map(float, row[1:6])
            if not all(math.isfinite(x) for x in (o, h, l, c, v)):
                raise ValueError
            if min(o, h, l, c) <= 0 or v < 0 or l > min(o, c) or h < max(o, c) or h < l:
                raise ValueError
            if not start <= day <= end:
                raise ValueError("candle out of requested completed-session range")
            candle = Candle(day.isoformat(), o, h, l, c, v)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ProviderFailure("DATA_ERROR", "Invalid, non-finite or out-of-window OHLCV") from exc
        if candle.date in by_date and by_date[candle.date] != candle:
            raise ProviderFailure("DATA_ERROR", "Conflicting duplicate daily candles")
        by_date[candle.date] = candle
    return [by_date[k] for k in sorted(by_date)]


class UpstoxDiscoveryClient:
    """Exact instrument-key historical reads, no broker order APIs or automatic retries."""

    def __init__(self, token: Optional[str] = None, request_get=None):
        self.token = (token or settings.upstox_analytics_token or settings.upstox_access_token or "").strip()
        self.request_get = request_get or requests.get

    def configured(self) -> bool:
        return bool(self.token and "your_" not in self.token.lower())

    def download_master(self) -> list[dict]:
        parts, size = [], 0
        try:
            with self.request_get(MASTER_URL, timeout=(5, 25), stream=True) as response:
                response.raise_for_status()
                for chunk in response.iter_content(65536):
                    size += len(chunk)
                    if size > 20_000_000:
                        raise ValueError("compressed master exceeds safety limit")
                    parts.append(chunk)
            with gzip.GzipFile(fileobj=io.BytesIO(b"".join(parts))) as stream:
                value = stream.read(80_000_001)
            if len(value) > 80_000_000:
                raise ValueError("master exceeds safety limit")
            records = json.loads(value)
            if not isinstance(records, list):
                raise ValueError("master JSON is not a list")
            return records
        except Exception as exc:
            raise ProviderFailure("MASTER_FETCH_ERROR", f"Public master unavailable ({type(exc).__name__})", halt=True) from exc

    def fetch_history(self, instrument: MasterInstrument, start: dt.date, end: dt.date) -> list[Candle]:
        if not self.configured():
            raise ProviderFailure("AUTH_REQUIRED", "Upstox read-only market data token not configured", halt=True)
        if not instrument.eligible or instrument.provider_key != f"NSE_EQ|{instrument.isin}":
            raise ProviderFailure("DATA_ERROR", "Exact regular NSE EQ identity is required")
        url = f"{HISTORY_URL}/{quote(instrument.provider_key, safe='')}/days/1/{end.isoformat()}/{start.isoformat()}"
        try:
            response = self.request_get(url, headers={"Accept": "application/json", "Authorization": f"Bearer {self.token}"},
                                        timeout=(5, 20))
        except requests.RequestException as exc:
            raise ProviderFailure("FETCH_ERROR", "Historical data request failed or timed out") from exc
        if response.status_code in (401, 403):
            raise ProviderFailure("AUTH_REQUIRED", "Upstox rejected the historical data credential", halt=True)
        if response.status_code == 429:
            try:
                delay = max(60.0, float(response.headers.get("Retry-After", 60)))
                if not math.isfinite(delay):
                    delay = 300.0
            except (TypeError, ValueError):
                try:
                    retry_date = parsedate_to_datetime(response.headers.get("Retry-After", ""))
                    if retry_date.tzinfo is None:
                        retry_date = retry_date.replace(tzinfo=dt.timezone.utc)
                    delay = max(60.0, (retry_date - dt.datetime.now(dt.timezone.utc)).total_seconds())
                except (TypeError, ValueError, OverflowError):
                    delay = 300.0
            raise ProviderFailure("RATE_LIMITED", "Provider rate limit; worker paused", retry_seconds=delay, halt=True)
        if response.status_code != 200:
            raise ProviderFailure("FETCH_ERROR", f"Upstox historical HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderFailure("DATA_ERROR", "Upstox returned malformed candle JSON") from exc
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise ProviderFailure("FETCH_ERROR", "Upstox did not report a successful historical response")
        data = payload.get("data")
        return parse_candles(data.get("candles") if isinstance(data, dict) else None, start, end)


@lru_cache(maxsize=32)
def expected_sessions(target: dt.date, history_days: int) -> tuple[str, ...]:
    return tuple(d.isoformat() for d in get_expected_trading_days("IN", target - dt.timedelta(days=history_days), target))


def completed_session() -> dt.date:
    return get_last_completed_trading_session("IN")


def _split_normalized(candles: list[Candle], symbol: str, policy: DiscoveryPolicy) -> tuple[list[Candle], str, Optional[str]]:
    """Normalize only listed verified split events when raw discontinuity matches.
    Unexplained gaps fail closed; this is not an exhaustive corporate-action audit.
    """
    result = [asdict(c) for c in candles]
    normalized = False
    for action in VERIFIED_SPLITS.get(symbol, []):
        ex_date, ratio = action["ex_date"].isoformat(), float(action["ratio"])
        if ratio <= 1 or not result[0]["date"] < ex_date <= result[-1]["date"]:
            continue
        after = next(i for i, row in enumerate(result) if row["date"] >= ex_date)
        prev, current = result[after - 1]["close"], result[after]["open"]
        observed = prev / current
        if abs(observed / ratio - 1) <= 0.12:
            for row in result[:after]:
                for key in ("open", "high", "low", "close"):
                    row[key] /= ratio
            normalized = True
        elif abs(current / prev - 1) * 100 > policy.gap_review_pct:
            return candles, "REVIEW_REQUIRED", f"Verified action {ex_date} has inconsistent price continuity"
    for previous, current in zip(result, result[1:]):
        gap_pct = abs(current["open"] / previous["close"] - 1) * 100
        if gap_pct > policy.gap_review_pct:
            return candles, "REVIEW_REQUIRED", f"Unexplained price gap {gap_pct:.1f}% on {current['date']}; verify corporate action"
    verified = "KNOWN_SPLIT_NORMALIZED" if normalized else "NO_UNEXPLAINED_GAPS"
    return [Candle(**row) for row in result], verified, None


def qualify(instrument: MasterInstrument, candles: list[Candle], target: dt.date, policy: DiscoveryPolicy) -> dict[str, Any]:
    """Explicit research qualification, with no strategy activation or trade signal."""
    metrics: dict[str, Any] = {
        "status": "NO_DATA", "reason": "Successful provider read contained no candles",
        "latest_session": None, "bars_count": 0, "has_data": False, "fresh": False,
        "enough_history": False, "liquid": False, "is_affordable": False,
        "last_price": None, "avg_turnover": None, "atr_pct": None,
        "corporate_action_status": "NOT_CHECKED", "qualified": False,
    }
    def reject(status: str, reason: str) -> dict:
        return {**metrics, "status": status, "reason": reason}
    if not instrument.eligible:
        return reject(instrument.master_status, instrument.reason)
    if not candles:
        return metrics
    expected = set(expected_sessions(target, policy.history_days))
    # Storage is independent of DailyBar; dates must be valid exchange sessions.
    if any(c.date not in expected for c in candles):
        return reject("DATA_ERROR", "Provider returned a date outside the reviewed NSE session calendar")
    ordered = sorted(candles, key=lambda c: c.date)
    if len({c.date for c in ordered}) != len(ordered):
        return reject("DATA_ERROR", "Duplicate completed-session dates")
    for c in ordered:
        if not all(math.isfinite(x) for x in (c.open, c.high, c.low, c.close, c.volume)) or min(c.open, c.high, c.low, c.close) <= 0 or c.volume < 0 or c.low > min(c.open, c.close) or c.high < max(c.open, c.close):
            return reject("DATA_ERROR", "Invalid OHLCV in cached history")
    latest = ordered[-1]
    metrics.update(latest_session=latest.date, bars_count=len(ordered), has_data=True,
                   fresh=latest.date == target.isoformat(), last_price=round(latest.close, 4),
                   is_affordable=latest.close * instrument.lot_size <= policy.max_lot_cost)
    if not metrics["fresh"]:
        return reject("STALE_DATA", "Latest completed NSE session is missing")
    if len(ordered) < policy.min_history:
        return reject("INSUFFICIENT_HISTORY (<252 bars)", f"{len(ordered)} valid bars; {policy.min_history} required")
    required = set(sorted(expected)[-policy.min_history:])
    if len(required) < policy.min_history or not required.issubset({c.date for c in ordered}):
        return reject("HISTORY_GAPS", "Missing sessions in the most recent required annual lookback")
    metrics["enough_history"] = True
    recent = ordered[-20:]
    turnover = sum(c.close * c.volume for c in recent) / len(recent)
    metrics.update(avg_turnover=round(turnover, 2), liquid=turnover >= policy.min_turnover and latest.volume > 0)
    adjusted, action_status, action_reason = _split_normalized(ordered, instrument.symbol, policy)
    metrics["corporate_action_status"] = action_status
    if action_reason:
        return reject("CORPORATE_ACTION_REVIEW", action_reason)
    df = pd.DataFrame([asdict(c) for c in adjusted])
    atr = float(compute_atr_wilder(df.high, df.low, df.close).iloc[-1])
    if not math.isfinite(atr):
        return reject("DATA_ERROR", "ATR unavailable after validated history")
    atr_pct = atr / adjusted[-1].close * 100
    metrics["atr_pct"] = round(atr_pct, 4)
    if not metrics["liquid"]:
        return reject("ILLIQUID", f"20-day average turnover below INR {policy.min_turnover:,.0f}, or no latest-session volume")
    if latest.close < policy.min_price:
        return reject("PRICE_FLOOR", f"Latest price below INR {policy.min_price:,.2f}")
    if not metrics["is_affordable"]:
        return reject("UNAFFORDABLE", f"Minimum lot cost exceeds INR {policy.max_lot_cost:,.0f} ({policy.max_share_price_pct:g}% of INR {policy.capital:,.0f} research capital)")
    if atr_pct > policy.max_atr_pct:
        return reject("VOLATILITY_CAP", f"ATR {atr_pct:.2f}% exceeds {policy.max_atr_pct:g}%")
    return {**metrics, "status": "QUALIFIED", "qualified": True,
            "reason": "Passed discovery filters; corporate-action screen is not exhaustive and no strategy has been run."}
