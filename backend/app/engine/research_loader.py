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
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import pandas as pd
from sqlalchemy.orm import Session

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
    """Return the snapshot's Indian equities, using positive market membership.

    A hard-coded US ticker blacklist missed SPY/^GSPC and index benchmarks.
    Preserve manifest membership while intersecting with the configured NSE equity universe.
    """
    import csv
    import json
    indian_symbols = set()
    universe_path = DATA_DIR / "universe" / "research_universe_v1.csv"
    if universe_path.exists():
        with universe_path.open(encoding="utf-8-sig", newline="") as f:
            indian_symbols.update(
                row["symbol"] for row in csv.DictReader(f)
                if row.get("market", "").upper() == "IN" and row.get("instrument_type", "EQUITY") == "EQUITY"
            )
    # The preregistered CSV is the frozen universe, not a union with the
    # application's broader, changing scanner universe.
    if not indian_symbols:
        try:
            from app.engine.universe import universe_manager
            indian_symbols.update(s.symbol for s in universe_manager.load_universe("IN") if s.market == "IN")
        except Exception as e:
            logger.warning("[paper_loader] Could not load NSE universe: %s", type(e).__name__)
    manifest_path = DATA_DIR / "research" / "research_snapshot_manifest.json"
    if manifest_path.exists():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            symbols = indian_symbols.intersection(data.get("symbols", []))
            if symbols:
                return sorted(symbols)
        except Exception as e:
            logger.warning("[paper_loader] Failed reading snapshot manifest: %s", type(e).__name__)
    return sorted(indian_symbols)[:100]


def load_research_bars_for_paper(
    db=None,
    symbols: Optional[List[str]] = None,
    min_history_bars: int = 220,
    max_sessions: int = 400,
    force_refresh: bool = False,
) -> Tuple[Dict[str, pd.DataFrame], Optional[datetime.date]]:
    """Load bars for forward paper evaluation from Neon PostgreSQL (most current).

    Optimized for Neon free plan:
    - Filters by Indian instruments in SQL.
    - Selects only required OHLCV columns.
    - Limits to last ~400 sessions (min_date ~600 calendar days ago).
    - In-process TTL cache (10 min) to avoid duplicate egress on repeated queries.
    - Tracks and logs egress byte/row count (target < 10 MB per run).

    Returns (bars_dict, data_through_date).
    """
    global _paper_bars_cache
    now = datetime.datetime.now(datetime.timezone.utc)

    # Only cache the default full-universe request. Targeted reloads must not
    # replace the shared full-universe cache or return an unrelated symbol set.
    cacheable = symbols is None and min_history_bars == 220 and max_sessions == 400
    # 1. Check in-process cache
    if cacheable and not force_refresh and _paper_bars_cache["cached_at"] is not None:
        age = (now - _paper_bars_cache["cached_at"]).total_seconds()
        if age < PAPER_CACHE_TTL_SECONDS and _paper_bars_cache["bars_dict"]:
            logger.debug(f"[paper_loader] Using in-process cache ({age:.0f}s old)")
            return dict(_paper_bars_cache["bars_dict"]), _paper_bars_cache["data_through_date"]

    bars_dict: Dict[str, pd.DataFrame] = {}
    data_through_date: Optional[datetime.date] = None

    target_symbols = symbols if symbols is not None else get_indian_paper_universe_symbols()
    if not target_symbols:
        return {}, None

    # Calculate min_date for ~400 trading sessions (approx 600 calendar days)
    from app.engine.calendars import get_last_completed_trading_session
    end_date = get_last_completed_trading_session("IN")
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
                .join(Instrument, Instrument.symbol == DailyBar.symbol)
                .filter(
                    Instrument.market == "IN",
                    DailyBar.date >= min_date,
                    DailyBar.date <= end_date,
                    DailyBar.source.notin_(["synthetic_fixture", "mock", "synthetic_fallback"]),
                )
            )
            if target_symbols:
                q = q.filter(DailyBar.symbol.in_(target_symbols))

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
                row_dict = {
                    "date": r.date,
                    "open": float(r.split_adj_open or r.open or 0),
                    "high": float(r.split_adj_high or r.high or 0),
                    "low": float(r.split_adj_low or r.low or 0),
                    "close": float(r.split_adj_close or r.close or 0),
                    "volume": float(r.volume or 0),
                }
                result_dict.setdefault(r.symbol, []).append(row_dict)

            out: Dict[str, pd.DataFrame] = {}
            for sym, items in result_dict.items():
                df = pd.DataFrame(items)
                df["date"] = pd.to_datetime(df["date"]).dt.date
                df = df.sort_values("date").reset_index(drop=True)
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

    # Fallback to local parquet snapshot if DB returned nothing
    if not bars_dict:
        logger.warning("[paper_loader] DB unavailable — falling back to local parquet snapshot")
        snapshot_path = get_research_snapshot_path()
        if snapshot_path and snapshot_path.exists():
            try:
                raw = pd.read_parquet(snapshot_path)
                if "date" in raw.columns:
                    raw["date"] = pd.to_datetime(raw["date"]).dt.date
                if target_symbols:
                    raw = raw[raw["symbol"].isin(target_symbols)]
                raw = raw[(raw["date"] >= min_date) & (raw["date"] <= end_date)]
                if "source" in raw.columns:
                    raw = raw[~raw["source"].isin(["synthetic_fixture", "mock", "synthetic_fallback"])]
                for sym, grp in raw.groupby("symbol"):
                    df = grp.sort_values("date").reset_index(drop=True)
                    if len(df) >= min_history_bars:
                        bars_dict[sym] = df
                if bars_dict:
                    all_dates = [d for df in bars_dict.values() for d in df["date"].tolist()]
                    data_through_date = max(all_dates) if all_dates else None
                    logger.info(f"[paper_loader] Parquet fallback loaded {len(bars_dict)} symbols through {data_through_date}")
            except Exception as e:
                logger.error(f"[paper_loader] Parquet fallback also failed: {e}")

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
