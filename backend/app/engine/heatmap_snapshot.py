"""Owner-only display snapshot from stored observations; no vendor requests or state changes."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from zoneinfo import ZoneInfo

from app.engine.calendars import get_expected_trading_days, get_last_completed_trading_session, is_exchange_holiday
from app.models import DailyBar, Instrument, LatestQuote
from app.providers.base import as_utc_timestamp
from app.providers.display_fields import number_or_none

# The daily-bar table has no market column. Broker-specific sources prove their
# market; the generic Yahoo source requires an unambiguous instrument catalog.
_SOURCES = {"IN": {"upstox", "angelone", "yfinance"}, "US": {"alpaca_iex", "yfinance"}}
_BATCH_SIZE = 500


def _chunks(symbols):
    return (symbols[i:i + _BATCH_SIZE] for i in range(0, len(symbols), _BATCH_SIZE))


def _bar_values(row):
    values = tuple(number_or_none(getattr(row, key)) for key in ("open", "high", "low", "close", "volume"))
    if any(v is None for v in values):
        return None
    op, hi, lo, close, vol = values
    if min(op, hi, lo, close) <= 0 or hi < max(op, close) or lo > min(op, close) or hi < lo or vol <= 0:
        return None
    return close, vol


def _same_price_basis(old, new):
    if old.source != new.source or old.is_split_adjusted != new.is_split_adjusted:
        return False
    a, b = number_or_none(old.split_adj_close), number_or_none(new.split_adj_close)
    # Suppress a raw close-to-close return if a known corporate-action factor
    # changed or only one of the two sessions has an adjustment basis.
    if a is None or b is None:
        return a is None and b is None
    if a <= 0 or b <= 0:
        return False
    return abs(a / old.close - b / new.close) <= 1e-5


def load_closed_heatmap_fields(db, symbols, market, now=None):
    """Read at most two exact completed sessions per instrument and one quote per missing instrument.

    A source-matched consecutive-session close pair is the only basis for a
    daily change. Older prices and timestamped stored quotes are labelled and
    never counted as a latest-session move. The display route does not ingest.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    latest = get_last_completed_trading_session(market, now)
    sessions = get_expected_trading_days(market, latest - dt.timedelta(days=14), latest)
    wanted = sessions[-2:]
    prior = wanted[-2] if len(wanted) == 2 else None
    sources = _SOURCES[market]
    fields = {}
    symbols = sorted(set(symbols))
    zone = ZoneInfo("Asia/Kolkata" if market == "IN" else "America/New_York")
    for chunk in _chunks(symbols):
        known = defaultdict(set)
        for symbol, registered_market in db.query(Instrument.symbol, Instrument.market).filter(
            Instrument.symbol.in_(chunk)
        ).distinct().all():
            known[symbol].add(registered_market)
        rows = db.query(DailyBar.symbol, DailyBar.date, DailyBar.open, DailyBar.high, DailyBar.low,
                        DailyBar.close, DailyBar.volume, DailyBar.source, DailyBar.is_split_adjusted,
                        DailyBar.split_adj_close).filter(
            DailyBar.symbol.in_(chunk), DailyBar.date.in_(wanted), DailyBar.source.in_(sources),
        ).all()
        by_symbol = defaultdict(dict)
        for row in rows:
            if row.symbol.startswith("BSE:") or row.symbol.endswith(".BO"):
                continue
            if known[row.symbol] - {market}:
                continue
            if row.source == "yfinance" and known[row.symbol] != {market}:
                continue
            if _bar_values(row) is not None:
                by_symbol[row.symbol][row.date] = row
        quote_needed = []
        for symbol in chunk:
            observations = by_symbol[symbol]
            if not observations:
                quote_needed.append(symbol)
                continue
            row = observations[max(observations)]
            close, volume = _bar_values(row)
            change = pct = None
            previous = observations.get(prior)
            if row.date == latest and previous is not None and _same_price_basis(previous, row):
                change = close - previous.close
                pct = 100.0 * change / previous.close
            fields[symbol] = dict(price=close, change=change, change_pct=pct, volume=volume,
                                  quote_source=row.source, exchange_ts=None, freshness="HISTORICAL",
                                  is_realtime=False, data_session=row.date.isoformat(), observation_type="DAILY_CLOSE")
            if row.date != latest:
                quote_needed.append(symbol)
        if quote_needed:
            # LatestQuote has explicit market identity, unlike DailyBar. Its
            # persisted format lacks previous close, so expose price only.
            quotes = db.query(LatestQuote.symbol, LatestQuote.price, LatestQuote.provider,
                              LatestQuote.exchange_ts, LatestQuote.freshness,
                              LatestQuote.day_volume).filter(
                LatestQuote.symbol.in_(quote_needed), LatestQuote.market == market,
                LatestQuote.provider.in_(sources),
            ).all()
            for quote in quotes:
                price = number_or_none(quote.price)
                stamp = as_utc_timestamp(quote.exchange_ts, naive_tz=dt.timezone.utc)
                if price is None or price <= 0 or stamp is None or stamp > now or quote.freshness not in {"FRESH", "STALE", "DELAYED"}:
                    continue
                day = stamp.astimezone(zone).date()
                if day > latest or is_exchange_holiday(market, day) or (quote.symbol in fields and day.isoformat() <= fields[quote.symbol]["data_session"]):
                    continue
                volume = number_or_none(quote.day_volume)
                fields[quote.symbol] = dict(price=price, change=None, change_pct=None,
                                            volume=volume if volume is not None and volume > 0 else None,
                                            quote_source=quote.provider, exchange_ts=stamp.isoformat(),
                                            freshness="HISTORICAL", is_realtime=False,
                                            data_session=day.isoformat(), observation_type="STORED_QUOTE")
    return fields, latest.isoformat()
