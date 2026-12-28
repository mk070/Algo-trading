import datetime
import json
import logging
import math
from sqlalchemy import func, case
from typing import Any, Dict, List, Optional
import pandas as pd
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import FundamentalSnapshot, Instrument, DailyBar, Scan, Signal
from app.engine.calendars import get_last_completed_trading_session, get_expected_trading_days
from app.engine.corporate_actions import VERIFIED_SPLITS
from app.settings import settings
from app.engine.fundamentals_engine import fundamentals_engine

logger = logging.getLogger(__name__)


class ValueRadarEngine:
    """Evaluates value opportunities across the entire scanned universe using stored
    fundamental snapshots and technical trend stabilization criteria.
    Includes transparent 'Why Zero' exclusion metrics.
    """

    def __init__(self):
        self.cfg = settings.fundamentals_config

    @staticmethod
    def _persisted_technical(session, symbols, market, completed):
        """Only completed, consecutive daily bars from a consistent market source.
        Aggregate inside SQL; return at most one small row per covered symbol.
        A below-SMA stock without current base-scan evidence remains UNKNOWN.
        """
        if not symbols:
            return {}
        dates = get_expected_trading_days(market, completed - datetime.timedelta(days=400), completed)[-200:]
        if len(dates) != 200:
            return {}
        # Explicitly market-specific provider sources; yfinance symbols may collide
        # across IN/US in DailyBar's legacy symbol/date primary key.
        sources = ("upstox", "angelone") if market == "IN" else ("alpaca_iex",)
        price = case((DailyBar.is_split_adjusted.is_(True), DailyBar.split_adj_close), else_=DailyBar.close)
        rows = (session.query(DailyBar.symbol, func.count(), func.min(DailyBar.source),
                              func.max(DailyBar.source), func.avg(price),
                              func.max(case((DailyBar.date == completed, price), else_=None)),
                              func.sum(case((DailyBar.is_split_adjusted.is_(True), 1), else_=0)))
                .filter(DailyBar.symbol.in_(symbols), DailyBar.date.in_(dates),
                        DailyBar.source.in_(sources), price > 0, price < 1e12)
                .group_by(DailyBar.symbol).all())
        result = {}
        for sym, count, source_min, source_max, sma, last, adjusted in rows:
            if adjusted not in (0,200) or (adjusted == 0 and any(dates[0] <= action['ex_date'] <= completed for action in VERIFIED_SPLITS.get(sym,[]))):
                continue
            if count == 200 and source_min == source_max and sma and last and math.isfinite(sma) and math.isfinite(last):
                if last >= sma:
                    result[sym] = "ABOVE_200_SMA"
        # Only a persisted valid base from the latest completed scan may qualify.
        # Absence is not automatically negative (scan may cover a different universe).
        bases = (session.query(Signal.symbol).join(Scan, Signal.scan_id == Scan.id)
                 .filter(Scan.market == market, Scan.session_date == completed,
                         Signal.market == market, Signal.symbol.in_(symbols),
                         Signal.setup.in_(("VCP", "PULLBACK")), Signal.trigger > 0,
                         Signal.state.in_(("WATCHLIST", "APPROACHING", "PRE_BREAKOUT_WATCHLIST")),
                         Signal.valid_until >= completed).distinct().all())
        for (sym,) in bases:
            result.setdefault(sym, "VALID_BASE")
        return result

    def evaluate_universe(
        self,
        market: str = "IN",
        candidate_symbols: Optional[List[str]] = None,
        bars_dict: Optional[Dict[str, pd.DataFrame]] = None,
        setups_dict: Optional[Dict[str, Any]] = None,
        min_tier: str = "Small",  # Large, Mid, Small
        db: Optional[Session] = None,
    ) -> Dict[str, Any]:
        session = db or SessionLocal()
        try:
            # 1. Fetch universe symbols if not provided
            symbols = candidate_symbols
            instrument_map = {}
            if symbols is None:
                inst_rows = session.query(Instrument.symbol, Instrument.universe_tier, Instrument.sector).filter(Instrument.market == market, Instrument.active == True).all()
                if inst_rows:
                    symbols = [r.symbol for r in inst_rows]
                    instrument_map = {r.symbol: r for r in inst_rows}
                else:
                    # DailyBar has no market identity; do not borrow other markets.
                    symbols = []

            # 2. Fetch all latest fundamental snapshots
            snapshots = fundamentals_engine.get_all_latest_snapshots(market=market, db=session, strict=True)

            symbols = list(dict.fromkeys(symbols or []))
            total_scanned = len(symbols)
            with_fundamentals = 0
            no_fundamentals = 0
            passed_tier = 0
            excluded_tier = 0
            passed_valuation = 0
            excluded_valuation = 0
            passed_quality = 0
            excluded_quality = 0
            passed_growth = 0
            excluded_growth = 0
            passed_stabilizing = 0
            excluded_stabilizing = 0

            tier_weights = {"Large": 3, "Mid": 2, "Small": 1}
            min_tier_val = tier_weights.get(min_tier, 1)

            ideas = []
            unknown = {stage: 0 for stage in ("valuation", "quality", "growth", "stabilizing")}
            as_of_dates = []
            sources = set()
            growth_candidates = []
            completed = get_last_completed_trading_session(market)

            for sym in symbols:
                inst = instrument_map.get(sym)
                tier = getattr(inst, "universe_tier", "Small") if inst else "Small"
                sector = getattr(inst, "sector", "General") if inst else "General"
                curr_tier_val = tier_weights.get(tier, 1)

                # Tier check
                if curr_tier_val < min_tier_val:
                    excluded_tier += 1
                    continue
                passed_tier += 1

                # Fundamental snapshot check
                snap = snapshots.get(sym)
                if not snap or getattr(snap, "completeness", None) == "NONE" or (getattr(snap, "as_of", None) and snap.as_of > datetime.date.today()):
                    no_fundamentals += 1
                    continue
                with_fundamentals += 1
                as_of = getattr(snap, "as_of", None)
                if as_of:
                    as_of_dates.append(as_of)
                source = getattr(snap, "source", None)
                if source:
                    sources.add(source)

                lights_dict = fundamentals_engine.evaluate_traffic_lights(sym, {
                    "revenue_yoy": snap.revenue_yoy,
                    "profit_yoy": snap.profit_yoy,
                    "op_margin": snap.op_margin,
                    "roce": snap.roce,
                    "roe": snap.roe,
                    "debt_equity": snap.debt_equity,
                    "interest_coverage": snap.interest_coverage,
                    "pe": snap.pe,
                    "sector_median_pe": snap.sector_median_pe,
                    "promoter_holding": snap.promoter_holding,
                    "pledge_pct": snap.pledge_pct,
                    "source": source or "UNKNOWN",
                    "period_end": getattr(snap, "period_end", None),
                }, sector=sector, market=market)

                lights = {l.get("metric"): l for l in lights_dict.get("lights", [])}

                # 1. Valuation Criterion: GREEN or YELLOW versus sector median
                val_light = next((l for name, l in lights.items() if "Valuation:" in name), None)
                val_status = val_light.get("status") if val_light else "UNKNOWN"
                if val_status == "UNKNOWN":
                    unknown["valuation"] += 1
                    continue
                if val_status not in ("GREEN", "YELLOW"):
                    excluded_valuation += 1
                    continue
                passed_valuation += 1

                # 2. Quality Criterion: ROCE or ROE at least YELLOW
                quality_light = next((l for name, l in lights.items() if name in ("ROCE", "ROE")), None)
                quality_status = quality_light.get("status") if quality_light else "UNKNOWN"
                if quality_status == "UNKNOWN":
                    unknown["quality"] += 1
                    continue
                if quality_status not in ("GREEN", "YELLOW"):
                    excluded_quality += 1
                    continue
                passed_quality += 1

                # 3. Growth Criterion: Profit & Revenue not RED
                growth_lights = [l for name, l in lights.items() if name in ("Latest-quarter profit growth YoY", "Revenue growth YoY")]
                if any(l.get("status") == "RED" for l in growth_lights):
                    excluded_growth += 1
                    continue
                if len(growth_lights) != 2 or any(l.get("status") not in ("GREEN", "YELLOW") for l in growth_lights):
                    unknown["growth"] += 1
                    continue
                passed_growth += 1
                growth_candidates.append((sym, tier, sector, lights_dict, val_light, quality_light, growth_lights))

            stored = self._persisted_technical(session, [x[0] for x in growth_candidates], market, completed) if bars_dict is None and setups_dict is None else {}
            for sym, tier, sector, lights_dict, val_light, quality_light, growth_lights in growth_candidates:

                # 4. Technical Stabilising Condition: Above 200 SMA or valid base forming
                df = bars_dict.get(sym) if bars_dict else None
                cand = setups_dict.get(sym) if setups_dict else None

                above_200 = stored.get(sym) == "ABOVE_200_SMA"
                base_forming = stored.get(sym) == "VALID_BASE"
                known_bars = False

                if df is not None and len(df) >= 200 and "close" in df.columns:
                    last_close = float(df["close"].iloc[-1])
                    sma200 = float(df["close"].rolling(200).mean().iloc[-1] or 0.0)
                    known_bars = math.isfinite(last_close) and math.isfinite(sma200) and last_close > 0 and sma200 > 0
                    above_200 = known_bars and last_close >= sma200

                if cand is not None and getattr(cand, "trigger", 0) > 0:
                    base_forming = True

                if not (above_200 or base_forming):
                    if known_bars and setups_dict is not None:
                        excluded_stabilizing += 1
                    else:
                        unknown["stabilizing"] += 1
                    continue
                passed_stabilizing += 1

                # Cyclical business check
                cyclical_sectors = [s.lower() for s in self.cfg.get("cyclical_sectors", [])]
                is_cyclical = any(cs in sector.lower() for cs in cyclical_sectors)
                cyclical_warning = (
                    "Cyclical stock: valuation may appear artificially low at peak earnings."
                    if is_cyclical else None
                )

                stabilizing_label = "ABOVE_200_SMA" if above_200 else "VALID_BASE"

                ideas.append({
                    "symbol": sym,
                    "market": market,
                    "tag": "VALUE_RADAR",
                    "source": "VALUE_RADAR",
                    "tier": tier,
                    "sector": sector,
                    "valuation": val_light or {},
                    "quality": quality_light or {},
                    "growth": growth_lights,
                    "stabilizing": stabilizing_label,
                    "detail_url": lights_dict.get("detail_url") or f"https://www.screener.in/company/{sym}/",
                    "label": "Research idea, not a trade signal; cheap stocks can stay cheap.",
                    "warning": "Check for value traps and cyclical peak earnings. A value idea still requires the normal DecisionPipeline and Risk Validator.",
                    "is_cyclical": is_cyclical,
                    "cyclical_note": cyclical_warning,
                })

            summary = {
                # Legacy alias is inventory, not evaluated count.
                "total_scanned": total_scanned,
                "inventory_count": total_scanned,
                "evaluated_valuation": passed_valuation + excluded_valuation,
                "coverage_pct": round(with_fundamentals / total_scanned * 100, 2) if total_scanned else None,
                "latest_snapshot_as_of": max(as_of_dates).isoformat() if as_of_dates else None,
                "sources": sorted(sources),
                "expected_technical_session": completed.isoformat(),
                "technical_through": completed.isoformat() if passed_stabilizing and bars_dict is None and setups_dict is None else None,
                "status": "NOT_EVALUATED" if not (passed_valuation + excluded_valuation) else "EVALUATED",

                "with_fundamentals": with_fundamentals,
                "no_fundamentals": no_fundamentals,
                "passed_tier": passed_tier,
                "excluded_tier": excluded_tier,
                "passed_valuation": passed_valuation if passed_valuation + excluded_valuation else None,
                "unknown_valuation": unknown["valuation"],
                "excluded_valuation": excluded_valuation if passed_valuation + excluded_valuation else None,
                "passed_quality": passed_quality if passed_quality + excluded_quality else None,
                "unknown_quality": unknown["quality"],
                "excluded_quality": excluded_quality if passed_quality + excluded_quality else None,
                "passed_growth": passed_growth if passed_growth + excluded_growth else None,
                "unknown_growth": unknown["growth"],
                "excluded_growth": excluded_growth if passed_growth + excluded_growth else None,
                "passed_stabilizing": passed_stabilizing if passed_stabilizing + excluded_stabilizing else None,
                "unknown_stabilizing": unknown["stabilizing"],
                "excluded_stabilizing": excluded_stabilizing if passed_stabilizing + excluded_stabilizing else None,
                "total_ideas": len(ideas),
            }

            if not with_fundamentals:
                explanation = (f"{total_scanned} instruments in inventory; 0 with fundamental data. "
                               "Not evaluated: valuation, quality, growth and technical criteria are unknown, "
                               "not rejected. No research ideas can be generated.")
            else:
                explanation = (f"{total_scanned} instruments in inventory, {with_fundamentals} with fundamentals, "
                               f"{passed_valuation + excluded_valuation} evaluated for valuation. "
                               f"{len(ideas)} research ideas; missing data remains unknown.")
            return {
                "market": market,
                "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "summary": summary,
                "explanation": explanation,
                "ideas": ideas,
            }
        finally:
            if db is None:
                session.close()


value_radar_engine = ValueRadarEngine()

