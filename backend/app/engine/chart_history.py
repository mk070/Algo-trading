"""Bounded read-only chart history, separate from signal ingestion and evaluation."""
from __future__ import annotations

import datetime as dt
import logging
import math
import threading
import time
from collections import OrderedDict
from typing import Optional
from zoneinfo import ZoneInfo

import pandas as pd

from app.engine.calendars import (
    NSE_TRADING_HOLIDAYS,
    US_EXCHANGE_HOLIDAYS,
    get_last_completed_continuous_session,
    get_last_completed_trading_session,
    is_market_open,
)
from app.engine.indicators import add_all_indicators
from app.models import DailyBar, Instrument
from app.providers.request_layer import request_layers

logger = logging.getLogger(__name__)
HISTORY_FLOOR = dt.date(2000, 1, 1)
MAX_DAILY_PAGE = 1000
MAX_WEEKLY_PAGE = 150
MAX_INTRADAY_PAGE = 1000
OHLCV = ("open", "high", "low", "close", "volume")
INDICATORS = ("ema20", "ema50", "sma50", "sma150", "sma200", "rsi14", "atr14")
_INTRADAY = {
    "1m": 1, "1min": 1, "one_minute": 1,
    "3m": 3, "three_minute": 3,
    "5m": 5, "five_minute": 5,
    "15m": 15, "15min": 15, "fifteen_minute": 15,
    "30m": 30, "thirty_minute": 30,
    "1h": 60, "60m": 60, "one_hour": 60,
}
_ANGEL_INTERVAL = {
    1: "ONE_MINUTE", 3: "THREE_MINUTE", 5: "FIVE_MINUTE",
    15: "FIFTEEN_MINUTE", 30: "THIRTY_MINUTE", 60: "ONE_HOUR",
}
_INDEX_SYMBOLS = {"NIFTY", "NIFTY50", "BANKNIFTY", "SENSEX", "BSESN",
                  "^NSEI", "^NSEBANK", "^BSESN", "NSE:NIFTY", "NSE:BANKNIFTY", "BSE:SENSEX"}
_SOURCE_BY_MARKET = {"IN": ("upstox", "angelone", "yfinance"), "US": ("alpaca_iex", "yfinance")}
_cache_lock = threading.Lock()
_cache = OrderedDict()
_CACHE_LIMIT = 12


def clear_chart_history_cache():
    with _cache_lock:
        _cache.clear()


def chart_timeframe(tf: str) -> str:
    if tf in ("1d", "d", "day", "daily"):
        return "daily"
    if tf in ("1w", "w", "week", "weekly"):
        return "weekly"
    if tf in _INTRADAY:
        return "intraday"
    raise ValueError("Unsupported chart timeframe")


def _zone(market: str) -> ZoneInfo:
    return ZoneInfo("Asia/Kolkata" if market == "IN" else "America/New_York")


def _valid_frame(frame, *, source: str, market: str, symbol: str,
                 start: dt.date, end: dt.date, now: dt.datetime, intraday: bool = False, weekly: bool = False) -> pd.DataFrame:
    """Keep genuine, finite rows only, with strict dates and no conflicting duplicates."""
    if frame is None or frame.empty or not all(c in frame.columns for c in OHLCV):
        return pd.DataFrame()
    time_col = "timestamp" if intraday else "date"
    if time_col not in frame.columns:
        return pd.DataFrame()
    rows = []
    zone = _zone(market)
    holidays = NSE_TRADING_HOLIDAYS if market == "IN" else US_EXCHANGE_HOLIDAYS
    for raw in frame.to_dict("records"):
        if raw.get("source") is not None and raw["source"] != source:
            continue   # a chart never joins different providers
        try:
            ts = pd.Timestamp(raw[time_col])
            if pd.isna(ts):
                continue
            if intraday:
                ts = ts.tz_localize(zone) if ts.tzinfo is None else ts.tz_convert(zone)
                day = ts.date()
                if ts.to_pydatetime() > now:
                    continue
                key = ts.tz_convert("UTC")
            else:
                day = ts.date()
                key = day
            if not start <= day <= end or (not weekly and day in holidays):
                continue
            values = {k: float(raw[k]) for k in OHLCV}
            if not all(math.isfinite(x) for x in values.values()):
                continue
            op, hi, lo, close, vol = (values[k] for k in OHLCV)
            if min(op, hi, lo, close) <= 0 or hi < max(op, close) or lo > min(op, close) or hi < lo or vol < 0:
                continue
            # Equity rows with zero traded volume are not executable candles.
            # Index series legitimately report zero volume, so keep them.
            if market == "IN" and symbol not in _INDEX_SYMBOLS and not symbol.startswith("^") and vol == 0:
                continue
            rows.append({time_col: key, **values})
        except (ValueError, TypeError, OverflowError):
            continue
    if not rows:
        return pd.DataFrame()
    data = pd.DataFrame(rows).drop_duplicates()
    # Different OHLCV values at the same time are ambiguous, not arbitrary last-write-wins.
    data = data.loc[~data.duplicated(time_col, keep=False)]
    return data.sort_values(time_col).reset_index(drop=True)


def _cached_provider(manager, provider, symbol: str, market: str, kind: str,
                     interval: int, start: dt.date, end: dt.date, current: bool,
                     now: dt.datetime) -> pd.DataFrame:
    key = (provider.name, symbol, market, kind, interval, start, end, current)
    ttl = 45 if current else (120 if kind == "intraday" else 900)
    with _cache_lock:
        cached = _cache.get(key)
        if cached is not None and cached[0] > time.monotonic():
            _cache.move_to_end(key)
            return cached[1].copy()
    def request():
        if provider.name == "upstox":
            unit = {"daily": "days", "weekly": "weeks", "intraday": "minutes"}[kind]
            df = provider.chart_history_bars(symbol, unit, interval, start, end)
            # The current session candle must come from a real provider candle
            # endpoint; never fabricate OHLC from a last-price quote.
            if current and kind != "weekly":
                try:
                    today = now.astimezone(_zone(market)).date()
                    current_df = provider.chart_history_bars(
                        symbol, unit, interval, today, today, current_session=True,
                    )
                    if current_df is not None and not current_df.empty:
                        df = pd.concat([df, current_df], ignore_index=True)
                except Exception as exc:
                    logger.debug("Current-session chart unavailable: %s", type(exc).__name__)
            return df
        if kind == "intraday":
            interval_name = _ANGEL_INTERVAL[interval] if provider.name == "angelone" else ("1h" if interval == 60 else f"{interval}m")
            days = (end - start).days + 1
            if provider.name == "yfinance":
                return provider.intraday_bars([symbol], interval=interval_name, days=days, market=market).get(symbol)
            return provider.intraday_bars([symbol], interval=interval_name, days=days).get(symbol)
        if provider.name == "yfinance":
            return provider.daily_bars([symbol], start, end, market=market).get(symbol)
        # Angel and Alpaca signatures intentionally do not take a market argument.
        return provider.daily_bars([symbol], start, end).get(symbol)

    layer = request_layers.get(provider.name)
    # Use provider single-flight/rate limit without adding an unbounded chart cache.
    frame = (layer.execute(f"chart:{key}", request, max_retries=0) if layer else request())
    filtered = _valid_frame(frame, source=provider.name, market=market, symbol=symbol,
                            start=start, end=now.astimezone(_zone(market)).date() if current else end,
                            now=now, intraday=kind == "intraday", weekly=kind == "weekly")
    if not filtered.empty:
        with _cache_lock:
            _cache[key] = (time.monotonic() + ttl, filtered.copy())
            _cache.move_to_end(key)
            while len(_cache) > _CACHE_LIMIT:
                _cache.popitem(last=False)
    return filtered


def _weekly_from_daily(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame
    data = frame.copy()
    data["date"] = data["date"].map(lambda d: d - dt.timedelta(days=d.weekday()))
    # Every candle aggregates actual returned daily bars, never fills a missing day.
    return data.groupby("date", as_index=False).agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"),
    )


def _stored_source_allowed(db, symbol, market, source):
    if source not in _SOURCE_BY_MARKET[market] or symbol.startswith("BSE:") or symbol.endswith(".BO"):
        return False
    if source != "yfinance":
        return True
    # The cache table has no market column. Yahoo rows are ambiguous unless the
    # instrument registry corroborates exactly one market. Never guess.
    known = {m for m, in db.query(Instrument.market).filter(Instrument.symbol == symbol).distinct().all()}
    return known == {market}


def _stored_page(db, symbol, market, start, end, now, pinned_source=None):
    if db is None:
        return pd.DataFrame(), None
    sources = [pinned_source] if pinned_source else _SOURCE_BY_MARKET[market]
    chosen, chosen_source = pd.DataFrame(), None
    for source in sources:
        if not _stored_source_allowed(db, symbol, market, source):
            continue
        raw = db.query(DailyBar.date, DailyBar.open, DailyBar.high, DailyBar.low,
                       DailyBar.close, DailyBar.volume, DailyBar.source).filter(
            DailyBar.symbol == symbol, DailyBar.source == source,
            DailyBar.date >= start, DailyBar.date <= end,
        ).order_by(DailyBar.date.desc()).limit(2000).all()
        df = _valid_frame(pd.DataFrame(raw, columns=["date", *OHLCV, "source"]),
                          source=source, symbol=symbol, market=market, start=start, end=end, now=now)
        if not df.empty and (chosen.empty or df.iloc[-1]["date"] > chosen.iloc[-1]["date"]):
            chosen, chosen_source = df, "persisted:" + source
    return chosen, chosen_source


def _meta(source=None, **kwargs):
    return {
        "source": source, "price_basis": ("stored_provider_ohlc" if source and source.startswith("persisted:") else
            "provider_split_adjusted_ohlc" if source == "alpaca_iex" else "provider_reported_ohlc"),
        "first_time": None, "last_time": None, "next_before": None,
        "has_more": False, "status": "UNAVAILABLE", "note": None,
        **kwargs,
    }


def load_chart_history(manager, *, symbol: str, market: str, tf: str, n: int, db=None,
                       before: Optional[dt.date] = None, history_source: Optional[str] = None,
                       now: Optional[dt.datetime] = None):
    """Return all available history page and indicator warmup, without database writes.

    Each request is bounded. Passing the returned source pins later pages to
    the same series/price basis; provider failover is allowed only on first load.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    kind = chart_timeframe(tf)
    if market not in _SOURCE_BY_MARKET:
        raise ValueError("Unsupported market")
    if before is not None and not history_source:
        raise ValueError("An older page requires its original history_source")
    if history_source is not None:
        raw = history_source.removeprefix("persisted:")
        if raw not in _SOURCE_BY_MARKET[market]:
            raise ValueError("Invalid history_source for market")
    if before is not None and kind == "intraday":
        raise ValueError("Older-date pagination is supported for daily and weekly charts only")

    today = now.astimezone(_zone(market)).date()
    completed = (get_last_completed_continuous_session if kind == "intraday" else get_last_completed_trading_session)(market, now)
    current = before is None and is_market_open(market, now)
    interval = _INTRADAY.get(tf, 1)
    size = min(max(1, n), MAX_INTRADAY_PAGE if kind == "intraday" else
               MAX_WEEKLY_PAGE if kind == "weekly" else MAX_DAILY_PAGE)
    if before is not None and before <= HISTORY_FLOOR:
        return pd.DataFrame(), [], _meta(history_source, status="EXHAUSTED", note="Reached supported history floor.")
    end = min(completed, before - dt.timedelta(days=1)) if before else completed
    if kind == "intraday":
        end = completed if current else today
        # V3 minute requests <=15m are bounded to one month; use smaller
        # windows for low timeframes to keep free-tier payloads reasonable.
        lookback = 7 if interval <= 3 else 15 if interval == 5 else 28 if interval == 15 else 60
        start = today - dt.timedelta(days=lookback)
    elif kind == "weekly":
        # Bound a fallback daily request (one call, no bulk download). Weekly
        # page ends before the next saved week so adjacent pages never overlap.
        start = max(HISTORY_FLOOR, end - dt.timedelta(days=7 * (size + 100)))
        start -= dt.timedelta(days=start.weekday()) if start > HISTORY_FLOOR + dt.timedelta(days=7) else dt.timedelta()
    else:
        # A ~250-bar indicator warmup precedes the visible page; only page_size
        # candles are serialized. Even a max page is below a decade.
        start = max(HISTORY_FLOOR, end - dt.timedelta(days=math.ceil((size + 250) * 1.65) + 30))

    df, source = pd.DataFrame(), None
    if not (history_source and history_source.startswith("persisted:")):
        for provider in manager.get_provider_chain(market):
            if history_source and provider.name != history_source:
                continue
            # Upstox has genuine native weekly candles; other providers use
            # bounded daily aggregation and never pretend daily data is weekly.
            provider_kind = "daily" if kind == "weekly" and provider.name != "upstox" else kind
            try:
                data = _cached_provider(manager, provider, symbol, market, provider_kind,
                                        interval, start, end,
                                        current and (kind == "intraday" or (provider.name == "upstox" and kind == "daily")), now)
            except Exception as exc:
                logger.warning("Chart history %s unavailable: %s", provider.name, type(exc).__name__)
                continue
            if not data.empty:
                df, source = (_weekly_from_daily(data) if kind == "weekly" and provider_kind == "daily" else data), provider.name
                break
    if df.empty and kind != "intraday" and (not history_source or history_source.startswith("persisted:")):
        pinned = history_source.removeprefix("persisted:") if history_source else None
        try:
            data, source = _stored_page(db, symbol, market, start, end, now, pinned)
            if not data.empty:
                df = _weekly_from_daily(data) if kind == "weekly" else data
        except Exception as exc:
            logger.warning("Stored chart history unavailable: %s", type(exc).__name__)
    if df.empty:
        return df, [], _meta(history_source, note="No verified bars in this range; the source may have no older data or be temporarily unavailable.")

    df = add_all_indicators(df)
    visible = df.iloc[-size:]
    candles = []
    time_col = "timestamp" if kind == "intraday" else "date"
    for _, row in visible.iterrows():
        stamp = row[time_col]
        candle = {"time": int(stamp.timestamp()) if kind == "intraday" else stamp.isoformat(),
                  **{k: round(float(row[k]), 2) if k != "volume" else float(row[k]) for k in OHLCV}}
        for indicator in INDICATORS:
            v = row.get(indicator)
            candle[indicator] = round(float(v), 1 if indicator == "rsi14" else 2) if v is not None and pd.notna(v) and math.isfinite(float(v)) else None
        candles.append(candle)
    first, last = candles[0]["time"], candles[-1]["time"]
    has_more = kind != "intraday" and dt.date.fromisoformat(first) > HISTORY_FLOOR
    note = ("Intraday history is a bounded recent window; wider zoom uses daily candles. "
            if kind == "intraday" else "Older bars load on demand from this same source. ")
    if source.startswith("persisted:"):
        note += "Existing recorded provider observations only; not a live feed. "
    note += "Availability depends on instrument listing and provider coverage; no missing candle is synthesized."
    status = "READY" if len(candles) == size else "PARTIAL"
    if kind == "daily" and before is None and visible.iloc[-1]["date"] < completed:
        status = "PARTIAL"
        note += " The most recent fully completed session is not present."
    meta = _meta(source, first_time=first, last_time=last, next_before=first if has_more else None,
                 has_more=has_more, status=status, note=note, page_size=size,
                 completed_through=completed.isoformat(),
                 latest_is_partial=(kind == "daily" and visible.iloc[-1]["date"] > completed))
    if kind == "intraday" and source == "alpaca_iex":
        meta["price_basis"] = "provider_reported_ohlc"
    return df, candles, meta
