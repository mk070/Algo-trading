"""Research Data Loader Module.

Switches between local Parquet snapshot and Neon PostgreSQL via the
RESEARCH_DATA_SOURCE configuration setting (default: 'parquet').
Guarantees that research workloads, backtests, and audit metrics do not
exhaust Neon PostgreSQL compute or egress allowances.

load_research_bars_for_paper() always queries Neon PostgreSQL directly
so that forward paper evaluation uses the most recent market data, not
a stale parquet snapshot.
"""

import datetime
import logging
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import pandas as pd
from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import Session, aliased

from app.models import DailyBar
from app.settings import DATA_DIR, settings

logger = logging.getLogger(__name__)

# In-memory cache for research snapshot DataFrame
_cached_parquet_df: Optional[pd.DataFrame] = None


def get_research_snapshot_path() -> Optional[Path]:
    p = DATA_DIR / "research" / "research_snapshot_20261106.parquet"
    if p.exists():
        return p
    # Fallback to any parquet in data/research
    candidates = list((DATA_DIR / "research").glob("*.parquet"))
    for c in candidates:
        if "snapshot" in c.name:
            return c
    return candidates[0] if candidates else None


def load_research_bars(
    symbols: List[str],
    start_date: Optional[Any] = None,
    end_date: Optional[Any] = None,
    db: Optional[Session] = None,
) -> Dict[str, pd.DataFrame]:
    """Loads daily bars for research workloads.
    Uses local Parquet if RESEARCH_DATA_SOURCE='parquet' (default),
    otherwise queries PostgreSQL via db session.
    """
    global _cached_parquet_df
    source = settings.research_data_source.lower().strip()

    if source == "parquet":
        snapshot_path = get_research_snapshot_path()
        if snapshot_path:
            try:
                if _cached_parquet_df is None:
                    logger.info(f"Loading local research snapshot from {snapshot_path.name}...")
                    _cached_parquet_df = pd.read_parquet(snapshot_path)
                    if "date" in _cached_parquet_df.columns:
                        _cached_parquet_df["date"] = pd.to_datetime(_cached_parquet_df["date"]).dt.date

                df = _cached_parquet_df
                if symbols:
                    df = df[df["symbol"].isin(symbols)]
                if start_date:
                    df = df[df["date"] >= start_date]
                if end_date:
                    df = df[df["date"] <= end_date]

                results: Dict[str, pd.DataFrame] = {}
                for sym, grp in df.groupby("symbol"):
                    results[sym] = grp.sort_values("date").copy()
                return results
            except Exception as e:
                logger.warning(f"Failed to load research parquet ({e}), falling back to database.")

    # Fallback to DB if parquet unavailable or source is 'db'
    if db is None:
        return {}

    query = db.query(DailyBar).filter(DailyBar.symbol.in_(symbols))
    if start_date:
        query = query.filter(DailyBar.date >= start_date)
    if end_date:
        query = query.filter(DailyBar.date <= end_date)

    rows = query.order_by(DailyBar.symbol, DailyBar.date.asc()).all()
    results = {}
    for r in rows:
        row_dict = {
            "date": r.date,
            "open": r.split_adj_open or r.open,
            "high": r.split_adj_high or r.high,
            "low": r.split_adj_low or r.low,
            "close": r.split_adj_close or r.close,
            "adj_close": r.adj_close or r.close,
            "volume": r.volume,
            "source": r.source,
        }
        results.setdefault(r.symbol, []).append(row_dict)

    return {sym: pd.DataFrame(items) for sym, items in results.items()}


# ─── Forward Paper Evaluation Loader ─────────────────────────────────────────

_paper_bars_cache: Dict[str, Any] = {
    "cached_at": None,
    "bars_dict": None,
    "data_through_date": None,
}
PAPER_CACHE_TTL_SECONDS = 600  # 10 minutes


def get_indian_paper_universe_symbols() -> List[str]:
    """Frozen NSE research equities, excluding configured cross-market collisions.

    DailyBar's current primary key is (symbol,date), not (market,symbol,date).
    A non-frozen or ambiguous symbol cannot safely enter paper evaluation.
    Missing registry inputs therefore fail closed instead of silently expanding
    the active strategy universe to an unrelated scanner universe.
    """
    import csv
    import json
    try:
        universe_path = DATA_DIR / "universe" / "research_universe_v1.csv"
        with universe_path.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        indian_symbols = {
            row["symbol"].strip().upper() for row in rows
            if row.get("market", "").upper() == "IN" and row.get("instrument_type", "").upper() == "EQUITY"
        }
        us_symbols = {row["symbol"].strip().upper() for row in rows if row.get("market", "").upper() == "US"}
        for filename in ("sp500.csv", "sp400.csv"):
            path = DATA_DIR / "universe" / filename
            if path.exists():
                with path.open(encoding="utf-8-sig", newline="") as f:
                    us_symbols.update(row["symbol"].strip().upper() for row in csv.DictReader(f) if row.get("symbol"))
        manifest = json.loads((DATA_DIR / "research" / "research_snapshot_manifest.json").read_text(encoding="utf-8"))
        manifest_symbols = {str(symbol).strip().upper() for symbol in manifest.get("symbols", [])}
        collisions = indian_symbols & us_symbols
        if collisions:
            logger.warning("[paper_loader] Excluding cross-market symbol collisions: %s", sorted(collisions))
        return sorted((indian_symbols & manifest_symbols) - us_symbols)
    except (OSError, ValueError, KeyError, TypeError) as e:
        logger.warning("[paper_loader] Frozen universe unavailable: %s", type(e).__name__)
        return []


def load_research_bars_for_paper(
    db=None,
    symbols: Optional[List[str]] = None,
    min_history_bars: int = 220,
    max_sessions: int = 400,
    force_refresh: bool = False,
) -> Tuple[Dict[str, pd.DataFrame], Optional[datetime.date]]:
    """Load bars for forward paper evaluation from Neon PostgreSQL (most current).

    Optimized for Neon free plan:
    - Uses frozen NSE universe membership and corroborated Indian data provenance in SQL.
    - Selects only required OHLCV columns.
    - Limits to last ~400 sessions (min_date ~600 calendar days ago).
    - In-process TTL cache (10 min) to avoid duplicate egress on repeated queries.
    - Tracks and logs egress byte/row count (target < 10 MB per run).

    Returns (bars_dict, data_through_date).
    """
    global _paper_bars_cache
    now = datetime.datetime.now(datetime.timezone.utc)

    # A completed session invalidates the prior session's cache even within TTL.
    from app.engine.calendars import get_last_completed_trading_session
    end_date = get_last_completed_trading_session("IN")
    # Only cache the default full-universe request. Targeted reloads must not
    # replace the shared full-universe cache or return an unrelated symbol set.
    cacheable = symbols is None and min_history_bars == 220 and max_sessions == 400
    # 1. Check in-process cache
    if cacheable and not force_refresh and _paper_bars_cache["cached_at"] is not None:
        age = (now - _paper_bars_cache["cached_at"]).total_seconds()
        if (age < PAPER_CACHE_TTL_SECONDS and _paper_bars_cache["bars_dict"]
                and _paper_bars_cache["data_through_date"] == end_date):
            logger.debug(f"[paper_loader] Using in-process cache ({age:.0f}s old)")
            return dict(_paper_bars_cache["bars_dict"]), _paper_bars_cache["data_through_date"]

    bars_dict: Dict[str, pd.DataFrame] = {}
    data_through_date: Optional[datetime.date] = None

    # Targeted refreshes cannot introduce a renamed/foreign/non-frozen symbol.
    canonical = set(get_indian_paper_universe_symbols())
    target_symbols = sorted(canonical if symbols is None else canonical.intersection(symbols))
    if not target_symbols:
        return {}, None
    if symbols is not None and set(symbols) - canonical:
        logger.warning("[paper_loader] Rejected non-frozen requested symbols: %s", sorted(set(symbols) - canonical))

    # Calculate min_date for ~400 trading sessions (approx 600 calendar days)
    min_date = end_date - datetime.timedelta(days=int(max_sessions * 1.5))

    _db = db
    _owns_ctx = False
    if _db is None:
        try:
            from app.db import transaction_context
            _owns_ctx = True
        except ImportError:
            pass

    def _query_db(session) -> Tuple[Dict[str, pd.DataFrame], Optional[datetime.date]]:
        try:
            from app.models import Instrument
            # The canonical dataset can legitimately have no instrument metadata
            # (e.g. restored DB with market bars but an empty instrument catalog).
            # Never assume all rows from a shared ticker are Indian: reject any
            # explicit conflicting market metadata. Yahoo's source name alone does
            # not indicate exchange, so require either IN metadata or recent bars
            # from an Indian primary provider for the same frozen symbol.
            primary_sources = ("angelone", "upstox")
            primary = aliased(DailyBar)
            has_primary_history = exists().where(and_(
                primary.symbol == DailyBar.symbol,
                primary.date >= min_date,
                primary.date <= end_date,
                primary.source.in_(primary_sources),
            ))
            has_indian_metadata = exists().where(and_(
                Instrument.symbol == DailyBar.symbol, Instrument.market == "IN",
            ))
            conflicting_metadata = exists().where(and_(
                Instrument.symbol == DailyBar.symbol, Instrument.market != "IN",
            ))
            # Project only needed columns in SQL
            q = (
                session.query(
                    DailyBar.symbol,
                    DailyBar.date,
                    DailyBar.open,
                    DailyBar.high,
                    DailyBar.low,
                    DailyBar.close,
                    DailyBar.split_adj_open,
                    DailyBar.split_adj_high,
                    DailyBar.split_adj_low,
                    DailyBar.split_adj_close,
                    DailyBar.volume,
                )
                .filter(
                    DailyBar.symbol.in_(target_symbols),
                    DailyBar.date >= min_date,
                    DailyBar.date <= end_date,
                    ~conflicting_metadata,
                    or_(
                        DailyBar.source.in_(primary_sources),
                        and_(DailyBar.source == "yfinance", or_(has_indian_metadata, has_primary_history)),
                    ),
                )
            )

            q = q.order_by(DailyBar.symbol.asc(), DailyBar.date.asc())
            rows = q.all()

            row_count = len(rows)
            # Estimate egress size: 11 fields * avg ~8 bytes = ~88 bytes/row
            egress_mb = (row_count * 88) / (1024 * 1024)
            logger.info(
                f"[paper_loader] Neon SQL egress: {row_count} rows (~{egress_mb:.2f} MB) "
                f"across requested symbols since {min_date}. Target: <10 MB."
            )

            if not rows:
                return {}, None

            result_dict: Dict[str, list] = {}

            for r in rows:
                if r.symbol not in target_symbols:
                    continue
                try:
                    row_dict = {
                        "date": r.date,
                        **{field: float(getattr(r, f"split_adj_{field}") if getattr(r, f"split_adj_{field}") is not None else getattr(r, field))
                           for field in ("open", "high", "low", "close")},
                        "volume": float(r.volume),
                    }
                except (TypeError, ValueError):
                    continue
                prices = [row_dict[field] for field in ("open", "high", "low", "close")]
                if (not all(math.isfinite(price) and price > 0 for price in prices)
                        or not math.isfinite(row_dict["volume"]) or row_dict["volume"] < 0
                        or row_dict["high"] < max(row_dict["open"], row_dict["close"])
                        or row_dict["low"] > min(row_dict["open"], row_dict["close"])):
                    continue  # Do not invent/repair invalid prices during forward evaluation.
                result_dict.setdefault(r.symbol, []).append(row_dict)

            out: Dict[str, pd.DataFrame] = {}
            for sym, items in result_dict.items():
                df = pd.DataFrame(items)
                df["date"] = pd.to_datetime(df["date"]).dt.date
                df = df.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
                if len(df) >= min_history_bars:
                    out[sym] = df

            # Only retained, evaluation-eligible bars may certify freshness.
            max_d = max((df["date"].max() for df in out.values()), default=None)
            return out, max_d

        except Exception as e:
            logger.warning("[paper_loader] Neon SQL query failed: %s", type(e).__name__)
            session.rollback()
            return {}, None

    if _db is not None:
        bars_dict, data_through_date = _query_db(_db)
    elif _owns_ctx:
        from app.db import transaction_context
        try:
            with transaction_context() as session:
                bars_dict, data_through_date = _query_db(session)
        except Exception as e:
            logger.warning(f"[paper_loader] DB session failed: {e}")

    # The frozen research Parquet may be weeks behind the current market. It
    # cannot be presented as production forward paper data on a DB outage.
    if not bars_dict:
        logger.warning("[paper_loader] No eligible current-source bars; forward evaluation must fail closed")

    # Update cache
    if cacheable and bars_dict:
        _paper_bars_cache = {
            "cached_at": now,
            "bars_dict": bars_dict,
            "data_through_date": data_through_date,
        }

    logger.info(f"[paper_loader] Loaded {len(bars_dict)} symbols for paper eval, data through {data_through_date}")
    return bars_dict, data_through_date


def get_paper_data_staleness(data_through_date: Optional[datetime.date]) -> int:
    """Return missed completed NSE sessions; -1 when no data exists."""
    if data_through_date is None:
        return -1
    from app.engine.calendars import get_last_completed_trading_session, get_expected_trading_days
    last_session = get_last_completed_trading_session("IN")
    return len(get_expected_trading_days("IN", data_through_date + datetime.timedelta(days=1), last_session))
