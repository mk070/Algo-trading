import datetime
import logging
import math
from typing import Dict, List, Optional
import pandas as pd
from sqlalchemy.orm import Session

from app.models import DailyBar, LatestQuote
from app.providers.alpaca_provider import AlpacaProvider
from app.providers.angelone_provider import AngelOneProvider
from app.providers.base import (
    DecisionQuote,
    IneligibleQuoteError,
    MarketDataProvider,
    ProviderHealth,
    Quote,
    QuoteFreshness,
    classify_quote_freshness,
    validate_candle_data,
)
from app.providers.kite_provider import KitePortfolioReader
from app.providers.request_layer import request_layers
from app.providers.upstox_provider import UpstoxProvider
from app.providers.yfinance_provider import YFinanceProvider
from app.settings import settings

logger = logging.getLogger(__name__)


class ProviderManager:
    """Orchestrates market data providers, failovers, freshness monitoring, and caching."""

    def __init__(self):
        self.angelone = AngelOneProvider()
        self.upstox = UpstoxProvider()
        self.yfinance = YFinanceProvider()
        self.alpaca = AlpacaProvider()
        self.kite = KitePortfolioReader()

    def get_provider_chain(self, market: str) -> List[MarketDataProvider]:
        if market.upper() == "IN":
            chain: List[MarketDataProvider] = []
            if self.upstox.is_configured():
                chain.append(self.upstox)
            chain.extend([self.angelone, self.yfinance])
            return chain
        else:
            return [self.alpaca, self.yfinance]

    def get_daily_bars(
        self,
        symbols: List[str],
        start: datetime.date,
        end: datetime.date,
        market: str = "IN",
        db: Optional[Session] = None,
    ) -> Dict[str, pd.DataFrame]:
        results: Dict[str, pd.DataFrame] = {}
        missing_symbols = list(symbols)

        # Use exchange sessions (not calendar-day proximity) when judging cached bars.
        from app.engine.calendars import get_expected_trading_days, get_last_completed_trading_session
        completed_end = min(end, get_last_completed_trading_session(market))
        expected = set(get_expected_trading_days(market, start, completed_end))
        # 1. Try reading from PostgreSQL cache if DB session is provided
        if db is not None:
            cached_dfs = {}
            from collections import defaultdict
            # Batch query in chunks of 500 symbols to minimize database roundtrips
            for i in range(0, len(symbols), 500):
                chunk = symbols[i : i + 500]
                rows = (
                    db.query(DailyBar)
                    .filter(
                        DailyBar.symbol.in_(chunk),
                        DailyBar.date >= start,
                        DailyBar.date <= end,
                        DailyBar.source.notin_(['synthetic_fixture', 'mock', 'synthetic_fallback']),
                    )
                    .order_by(DailyBar.symbol, DailyBar.date.asc())
                    .all()
                )
                sym_rows = defaultdict(list)
                for r in rows:
                    sym_rows[r.symbol].append(r)

                for sym, s_rows in sym_rows.items():
                    if s_rows and expected:
                        cached_dates = {row.date for row in s_rows}
                        if expected.issubset(cached_dates):
                            df = pd.DataFrame(
                                [
                                    {
                                        "date": r.date,
                                        "open": r.split_adj_open if r.split_adj_open is not None else r.open,
                                        "high": r.split_adj_high if r.split_adj_high is not None else r.high,
                                        "low": r.split_adj_low if r.split_adj_low is not None else r.low,
                                        "close": r.split_adj_close if r.split_adj_close is not None else r.close,
                                        "raw_open": r.open,
                                        "raw_high": r.high,
                                        "raw_low": r.low,
                                        "raw_close": r.close,
                                        "adj_close": r.adj_close,
                                        "volume": r.volume,
                                        "source": r.source,
                                        "split_adj_open": r.split_adj_open,
                                        "split_adj_high": r.split_adj_high,
                                        "split_adj_low": r.split_adj_low,
                                        "split_adj_close": r.split_adj_close,
                                        "dividend_factor": r.dividend_factor or 1.0,
                                        "is_split_adjusted": r.is_split_adjusted,
                                    }
                                    for r in s_rows
                                ]
                            )
                            cached_dfs[sym] = df
            for sym, df in cached_dfs.items():
                results[sym] = df
                if sym in missing_symbols:
                    missing_symbols.remove(sym)

        if not missing_symbols:
            return results

        # 2. Fetch missing symbols via provider chain wrapped in request layer
        chain = self.get_provider_chain(market)
        for provider in chain:
            try:
                rl = request_layers.get(provider.name)
                req_key = f"daily_bars:{provider.name}:{market}:{','.join(sorted(missing_symbols))}:{start}:{end}"
                def _fetch_bars(p=provider, syms=missing_symbols, s=start, e=end, m=market):
                    try:
                        return p.daily_bars(syms, s, e, market=m)
                    except TypeError:
                        return p.daily_bars(syms, s, e)

                if rl:
                    bars = rl.execute(req_key, _fetch_bars, ttl_sec=300.0)
                else:
                    bars = _fetch_bars()

                for sym, df in bars.items():
                    if df is not None and not df.empty:
                        results[sym] = df
                        if sym in missing_symbols:
                            missing_symbols.remove(sym)
                        # Save to DB cache
                        if db is not None:
                            self._cache_bars_to_db(db, sym, df)
            except Exception as e:
                logger.warning(f"Provider {provider.name} failed for {market}: {e}")

            if not missing_symbols:
                break

        return results

    def get_intraday_bars(
        self,
        symbols: List[str],
        interval: str = "FIFTEEN_MINUTE",
        days: int = 5,
        market: str = "IN",
    ) -> Dict[str, pd.DataFrame]:
        results: Dict[str, pd.DataFrame] = {}
        missing_symbols = list(symbols)

        chain = self.get_provider_chain(market)
        for provider in chain:
            try:
                if hasattr(provider, "intraday_bars"):
                    yf_interval = "15m" if "FIFTEEN" in interval.upper() or interval == "15m" else interval
                    if provider.name == "yfinance":
                        bars = provider.intraday_bars(missing_symbols, interval=yf_interval, days=days, market=market)
                    else:
                        bars = provider.intraday_bars(missing_symbols, interval=interval, days=days)

                    for sym, df in bars.items():
                        if df is not None and not df.empty:
                            results[sym] = df
                            if sym in missing_symbols:
                                missing_symbols.remove(sym)
            except Exception as e:
                logger.warning(f"Provider {provider.name} failed intraday bars for {market}: {e}")

            if not missing_symbols:
                break

        return results

    def _cache_bars_to_db(self, db: Session, symbol: str, df: pd.DataFrame):
        try:
            for _, row in df.iterrows():
                row_date = row["date"]
                if isinstance(row_date, str):
                    row_date = datetime.date.fromisoformat(row_date)
                elif isinstance(row_date, pd.Timestamp):
                    row_date = row_date.date()

                existing = (
                    db.query(DailyBar)
                    .filter(DailyBar.symbol == symbol, DailyBar.date == row_date)
                    .first()
                )
                split_adj_open = float(row.get("split_adj_open", row["open"]))
                split_adj_high = float(row.get("split_adj_high", row["high"]))
                split_adj_low = float(row.get("split_adj_low", row["low"]))
                split_adj_close = float(row.get("split_adj_close", row["close"]))
                dividend_factor = float(row.get("dividend_factor", 1.0))
                is_split_adjusted = bool(row.get("is_split_adjusted", True))

                if existing:
                    existing.open = float(row['open'])
                    existing.high = float(row['high'])
                    existing.low = float(row['low'])
                    existing.close = float(row['close'])
                    existing.adj_close = float(row.get('adj_close', row['close']))
                    existing.volume = float(row['volume'])
                    existing.source = str(row.get('source', 'unknown'))
                    existing.split_adj_open = split_adj_open
                    existing.split_adj_high = split_adj_high
                    existing.split_adj_low = split_adj_low
                    existing.split_adj_close = split_adj_close
                    existing.dividend_factor = dividend_factor
                    existing.is_split_adjusted = is_split_adjusted
                else:
                    bar = DailyBar(
                        symbol=symbol,
                        date=row_date,
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=float(row["close"]),
                        adj_close=float(row.get("adj_close", row["close"])),
                        volume=float(row["volume"]),
                        source=str(row.get("source", "unknown")),
                        split_adj_open=split_adj_open,
                        split_adj_high=split_adj_high,
                        split_adj_low=split_adj_low,
                        split_adj_close=split_adj_close,
                        dividend_factor=dividend_factor,
                        is_split_adjusted=is_split_adjusted,
                    )
                    db.add(bar)
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning(f"Error caching bars for {symbol}: {e}")

    def save_latest_quotes_to_db(self, quotes: Dict[str, Quote], market: str, db: Session):
        """Multi-worker state synchronization: upserts latest quotes into PostgreSQL."""
        try:
            for sym, q in quotes.items():
                if q.provider in ('synthetic_fallback', 'mock', 'synthetic_fixture'):
                    continue
                existing = (
                    db.query(LatestQuote)
                    .filter(LatestQuote.symbol == sym, LatestQuote.market == market)
                    .first()
                )
                if existing:
                    existing.price = q.price
                    existing.provider = q.provider
                    existing.exchange_ts = q.exchange_ts
                    existing.received_ts = q.received_ts
                    existing.freshness = q.freshness.value if isinstance(q.freshness, QuoteFreshness) else str(q.freshness)
                    existing.realtime = q.realtime
                    existing.day_volume = q.day_volume
                    existing.open = q.open
                    existing.high = q.high
                    existing.low = q.low
                    existing.close = q.prev_close
                else:
                    new_q = LatestQuote(
                        symbol=sym,
                        market=market,
                        price=q.price,
                        provider=q.provider,
                        exchange_ts=q.exchange_ts,
                        received_ts=q.received_ts,
                        freshness=q.freshness.value if isinstance(q.freshness, QuoteFreshness) else str(q.freshness),
                        realtime=q.realtime,
                        day_volume=q.day_volume,
                        open=q.open,
                        high=q.high,
                        low=q.low,
                        close=q.prev_close,
                    )
                    db.add(new_q)
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning(f"Error persisting latest quotes to DB: {e}")

    @staticmethod
    def _quote_aliases(symbol: str, market: str) -> set[str]:
        """Map equivalent symbols without treating BSE equity and NSE equity as interchangeable."""
        key = symbol.strip().upper()
        if market.upper() != "IN":
            return {key}
        clean = key.removeprefix("NSE:").removeprefix("BSE:").removesuffix(".NS").removesuffix(".BO")
        if clean in {"SENSEX", "BSESN", "^BSESN"}:
            return {"SENSEX", "BSESN", "^BSESN", "BSE:SENSEX"}
        if clean in {"NIFTY", "NIFTY50", "^NSEI"}:
            return {"NIFTY", "NIFTY50", "^NSEI", "NSE:NIFTY"}
        if clean in {"BANKNIFTY", "^NSEBANK"}:
            return {"BANKNIFTY", "^NSEBANK", "NSE:BANKNIFTY"}
        if key.startswith("BSE:") or key.endswith(".BO"):
            return {f"BSE:{clean}", f"{clean}.BO"}
        return {clean, f"NSE:{clean}", f"{clean}.NS"}

    def get_quotes(
        self,
        symbols: List[str],
        market: str = "IN",
        db: Optional[Session] = None,
    ) -> Dict[str, Quote]:
        """Keep the best display quote, but continue failover until it is decision-eligible."""
        market = market.upper()
        quotes: Dict[str, Quote] = {}
        requested = list(dict.fromkeys(symbols))
        ranks = {
            QuoteFreshness.UNAVAILABLE: 0, QuoteFreshness.STALE: 1,
            QuoteFreshness.DELAYED: 2, QuoteFreshness.FRESH: 3,
        }
        fetched = set()
        def display_rank(quote):
            # Fresh realtime broker quotes always win. If neither is eligible
            # for decisions, retain a verified Upstox/Angel last trade instead
            # of replacing it with a delayed Yahoo receipt-time snapshot.
            if market == "IN" and quote.provider in {"upstox", "angelone"} and quote.realtime and quote.freshness == QuoteFreshness.STALE:
                return 2.5
            return ranks[quote.freshness]
        def aware(ts):
            return ts if ts.tzinfo else ts.replace(tzinfo=datetime.timezone.utc)

        def accept(symbol: str, quote: Quote) -> bool:
            if quote.provider in {"synthetic_fallback", "mock", "synthetic_fixture"} or not math.isfinite(quote.price) or quote.price <= 0:
                return False
            existing = quotes.get(symbol)
            if existing is not None and (display_rank(existing), aware(existing.exchange_ts)) > (display_rank(quote), aware(quote.exchange_ts)):
                return False
            quotes[symbol] = quote
            return True

        def missing_symbols() -> List[str]:
            return [s for s in requested if s not in quotes or quotes[s].freshness != QuoteFreshness.FRESH or not quotes[s].realtime]

        # Shared DB quotes are never promoted from delayed/unavailable merely
        # because their stored receipt-time timestamp is recent.
        if db is not None:
            try:
                db_quotes = db.query(LatestQuote).filter(LatestQuote.symbol.in_(requested), LatestQuote.market == market).all()
                now = datetime.datetime.now(datetime.timezone.utc)
                for row in db_quotes:
                    try:
                        declared = QuoteFreshness(row.freshness)
                    except (TypeError, ValueError):
                        declared = QuoteFreshness.UNAVAILABLE
                    ts = aware(row.exchange_ts)
                    freshness = classify_quote_freshness(ts, now, bool(row.realtime), declared)
                    prev_c = row.close if row.close and row.close > 0 else None
                    accept(row.symbol, Quote(
                        symbol=row.symbol, market=market, price=row.price, provider=row.provider,
                        exchange_ts=ts, received_ts=row.received_ts, freshness=freshness,
                        realtime=row.realtime, day_volume=row.day_volume, open=row.open,
                        high=row.high, low=row.low, close=row.close, prev_close=prev_c,
                        change=round(row.price - prev_c, 2) if prev_c is not None else None,
                        change_pct=round((row.price - prev_c) * 100.0 / prev_c, 2) if prev_c is not None else None,
                    ))
            except Exception as e:
                logger.warning(f"Error fetching shared quotes from DB: {type(e).__name__}")

        # 2. Query providers until each requested symbol receives a FRESH real-time
        # quote. Retain a delayed or stale value for display only if none succeeds.
        for provider in self.get_provider_chain(market):
            missing = missing_symbols()
            if not missing:
                break
            if market == "IN" and provider.name == "yfinance":
                # A delayed public quote cannot improve a genuine broker last
                # trade. Avoid unnecessary public requests for those symbols.
                missing = [sym for sym in missing if sym not in quotes or display_rank(quotes[sym]) < 2.5]
                if not missing:
                    continue
            try:
                rl = request_layers.get(provider.name)
                req_key = f"quotes:{provider.name}:{market}:{','.join(sorted(missing))}"
                def _fetch_quotes(p=provider, syms=missing, m=market):
                    try:
                        return p.quotes(syms, market=m)
                    except TypeError:
                        return p.quotes(syms)

                res = rl.execute(req_key, _fetch_quotes, ttl_sec=5.0) if rl else _fetch_quotes()
                now = datetime.datetime.now(datetime.timezone.utc)
                for sym in missing:
                    raw_q = res.get(sym)
                    if raw_q is None:
                        aliases = self._quote_aliases(sym, market)
                        raw_q = next((q for key, q in res.items() if aliases & self._quote_aliases(key, market)), None)
                    if raw_q is None:
                        continue
                    ts = aware(raw_q.exchange_ts)
                    realtime = raw_q.realtime and raw_q.is_realtime
                    declared = raw_q.freshness
                    if raw_q.is_stale and declared == QuoteFreshness.FRESH:
                        declared = QuoteFreshness.STALE
                    freshness = classify_quote_freshness(ts, now, realtime, declared)
                    prev_c = raw_q.prev_close if raw_q.prev_close and raw_q.prev_close > 0 else None
                    q = Quote(
                        symbol=sym, market=market, price=raw_q.price, provider=raw_q.provider or provider.name,
                        exchange_ts=ts, received_ts=raw_q.received_ts, freshness=freshness,
                        realtime=realtime, day_volume=raw_q.day_volume, open=raw_q.open, high=raw_q.high,
                        low=raw_q.low, close=raw_q.close, prev_close=prev_c,
                        change=raw_q.change if raw_q.change is not None else (round(raw_q.price - prev_c, 2) if prev_c is not None else None),
                        change_pct=raw_q.change_pct if raw_q.change_pct is not None else (round((raw_q.price - prev_c) * 100.0 / prev_c, 2) if prev_c is not None else None),
                        bid=raw_q.bid, ask=raw_q.ask,
                    )
                    if accept(sym, q):
                        fetched.add(sym)
            except Exception as e:
                logger.warning(f"Provider {provider.name} quote failed: {type(e).__name__}")

        # Persist real provider results, not each UI alias or yesterday's DB snapshot.
        if db is not None and fetched:
            self.save_latest_quotes_to_db({sym: quotes[sym] for sym in fetched}, market, db)

        # Keep legacy aliases used by display clients, without crossing exchanges.
        result = dict(quotes)
        for sym, q in quotes.items():
            for alias in self._quote_aliases(sym, market):
                result.setdefault(alias, q)
        return result

    def get_decision_quotes(
        self,
        symbols: List[str],
        market: str = "IN",
        db: Optional[Session] = None,
    ) -> Dict[str, DecisionQuote]:
        """Decision Lane boundary: strictly filters out any non-FRESH or non-realtime quotes."""
        all_quotes = self.get_quotes(symbols, market=market, db=db)
        decision_quotes: Dict[str, DecisionQuote] = {}
        for sym, q in all_quotes.items():
            try:
                dq = q.to_decision_quote()
                decision_quotes[sym] = dq
            except IneligibleQuoteError as e:
                logger.debug(f"Quote for {sym} excluded from decision lane: {e}")
        return decision_quotes

    def check_health(self) -> Dict[str, ProviderHealth]:
        def _enrich(h: ProviderHealth) -> ProviderHealth:
            rl = request_layers.get(h.name)
            if rl:
                m = rl.get_metrics()
                h.success_rate = m["success_rate"]
                h.p50_latency_ms = m["p50_latency_ms"]
                h.p95_latency_ms = m["p95_latency_ms"]
                h.circuit_state = m["circuit_state"]
                h.cooldown_until = m["cooldown_until"]
                if m.get("last_error"):
                    h.last_error = m["last_error"]
            return h

        return {
            "angelone": _enrich(self.angelone.health()),
            "upstox": _enrich(self.upstox.health()),
            "yfinance": _enrich(self.yfinance.health()),
            "alpaca": _enrich(self.alpaca.health()),
            "kite_personal": _enrich(
                ProviderHealth(
                    name="kite_personal",
                    status="HEALTHY" if self.kite.is_authenticated() else ("CONFIGURED_NOT_AUTH" if self.kite.is_configured() else "NOT_CONFIGURED"),
                    is_realtime=False,
                    message="Zerodha Kite Personal connected" if self.kite.is_authenticated() else "Daily login required via /portfolio/kite/login-url",
                )
            ),
        }


provider_manager = ProviderManager()

