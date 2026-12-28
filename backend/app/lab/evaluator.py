"""Strategy Lab — Forward Paper Evaluator.

This module implements deterministic, non-liquidating paper-trade evaluation.

Key contracts:
- Uses study's FROZEN configuration only. Never reads live strategy config.
- Signals on the latest available bar become TomorrowOrders; they do NOT become
  paper fills until the next session's actual bar is available.
- Open positions are preserved — no END_OF_DATA liquidation.
- Gap-through-stop: if next session opens below stop, fill at open (with slippage).
- Idempotent: same data + same config → same DB rows, no duplicates.
- Deterministic trade key: SHA-256(study_id|strategy_id|config_hash|symbol|entry_date_iso).

Engine version: v1.0 (2026-11-24)
"""

import datetime
import hashlib
import json
import logging
import math
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Set

import numpy as np
import pandas as pd

from app.engine.indicators import add_all_indicators
from app.lab.signals import SIGNAL_FUNCTIONS
from app.virtual_capital import VIRTUAL_CAPITAL_INR, LEGACY_PRACTICAL_CAPITAL_INR

logger = logging.getLogger(__name__)

ENGINE_VERSION = "v1.1"
SLIPPAGE_PCT = 0.0010   # 10 bps one-way
MIN_HISTORY_BARS = 220  # bars needed before study start for warm-up

# Zerodha delivery cost constants
_STT = 0.001
_EXC = 0.00003
_SEBI = 10.0 / 10_000_000
_STAMP = 0.00015
_DP = 13.50
_GST = 0.18


def _cost_leg(turnover: float, side: str) -> float:
    stt = _STT * turnover
    exc = _EXC * turnover
    sebi = _SEBI * turnover
    stamp = _STAMP * turnover if side == "BUY" else 0.0
    dp = _DP if side == "SELL" else 0.0
    gst = _GST * (exc + sebi + dp)
    return stt + exc + sebi + stamp + dp + gst


def _round_trip_cost(entry: float, exit_: float, qty: int) -> float:
    return _cost_leg(entry * qty, "BUY") + _cost_leg(exit_ * qty, "SELL")


def _size_paper_entry(entry_price: float, stop_price: Optional[float], capital: float,
                      risk_pct: float, cash: float, rejection: Optional[List[str]] = None) -> int:
    """Shared whole-share, cash, risk, position-cap and estimated fee filter.

    Both next-session previews and actual open fills must pass these same
    safeguards; the actual open is always checked again when it arrives.
    """
    def reject(reason):
        if rejection is not None:
            rejection.append(reason)
        return 0

    if not all(math.isfinite(x) for x in (entry_price, capital, risk_pct, cash)):
        return reject("INVALID_ENTRY_CAPITAL_RISK_OR_CASH")
    if entry_price <= 0 or capital <= 0 or risk_pct <= 0 or cash <= 0:
        return reject("NONPOSITIVE_ENTRY_CAPITAL_RISK_OR_CASH")
    if stop_price is not None and (not math.isfinite(stop_price) or stop_price <= 0):
        return reject("INVALID_ACTUAL_OPEN_STOP")
    risk_per_share = entry_price - stop_price if stop_price is not None else entry_price * 0.02
    if risk_per_share <= 0:
        return reject("NONPOSITIVE_RISK_PER_SHARE")
    limits = {"RISK": int(capital * (risk_pct / 100.0) / risk_per_share),
              "POSITION": int(capital * 0.20 / entry_price), "CASH": int(cash / entry_price)}
    qty = min(limits.values())
    if qty <= 0:
        return reject("NO_WHOLE_SHARE_FITS_" + "_".join(k for k, v in limits.items() if v <= 0) + "_CAP")
    while qty > 0 and entry_price * qty + _cost_leg(entry_price * qty, "BUY") > cash:
        qty -= 1
    if qty <= 0:
        return reject("BUY_COSTS_EXCEED_AVAILABLE_CASH")
    if _round_trip_cost(entry_price, entry_price, qty) / (risk_per_share * qty) > 0.25:
        return reject("ROUND_TRIP_COST_EXCEEDS_25PCT_RISK")
    return qty


def make_trade_key(study_id: str, strategy_id: str, config_hash: str, symbol: str, entry_date: Any) -> str:
    """Deterministic trade key — same params always produce same key."""
    raw = f"{study_id}|{strategy_id}|{config_hash}|{symbol}|{str(entry_date)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:64]


def make_order_key(study_id: str, strategy_id: str, config_hash: str, symbol: str, signal_date: Any) -> str:
    raw = f"order|{study_id}|{strategy_id}|{config_hash}|{symbol}|{str(signal_date)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:64]


# ─── Reason text templates ────────────────────────────────────────────────────

REASON_TEMPLATES = {
    "S01": "EMA{ema_len} pullback with RSI{rsi_len} upward turn while above long-term trend filter.",
    "S02": "Closed above prior {donchian_len}-bar Donchian high with volume {vol_multiplier:.1f}x confirmation.",
    "S03": "Closed above {lookback}-day high with volume confirmation while above SMA50 and SMA200.",
    "S04": "RSI({rsi_len}) dropped below {rsi_oversold:.0f} (oversold) while above 200-day SMA — mean reversion setup.",
    "S05": "{consecutive_down} consecutive lower closes while above SMA50 and SMA200 — mean reversion dip.",
    "S06": "Closed back above lower Bollinger Band ({bb_len},{bb_std:.0f}σ) while above 200-day average.",
    "S07": "Gapped up {min_gap_pct:.0f}%+ at open with volume {vol_multiplier:.0f}x avg — pivot breakout.",
    "S08": "New {lookback_days}-day high with positive {rs_lookback_days}d relative strength and volume confirmation.",
    "S09": "NR{nr_bars} inside-day contraction — range compression before potential expansion.",
    "S10": "EMA{ema_fast}/EMA{ema_slow} bullish cross with volume confirmation above 200-day SMA.",
}


def build_reason_text(strategy_id: str, params: Dict[str, Any]) -> str:
    template = REASON_TEMPLATES.get(strategy_id, f"{strategy_id} signal.")
    try:
        return template.format(**params)
    except (KeyError, ValueError):
        return f"{strategy_id} signal triggered."


# ─── Main evaluator ───────────────────────────────────────────────────────────

@dataclass
class OpenPosition:
    symbol: str
    entry_date: Any
    entry_price: float
    stop_price: Optional[float]
    qty: int
    planned_exit_date: Any
    signal_date: Any
    reason_text: str
    signal_context: Dict[str, Any]
    trade_key: str
    days_held: int = 0
    is_stale_data: bool = False
    strategy_id: str = ""
    unrealized_pnl: float = 0.0


@dataclass
class ClosedTrade:
    symbol: str
    strategy_id: str
    config_hash: str
    signal_date: Any
    entry_date: Any
    entry_price: float
    exit_date: Any
    exit_price: float
    stop_price: Optional[float]
    qty: int
    gross_pnl: float
    costs: float
    net_pnl: float
    r_multiple: float
    exit_reason: str
    planned_exit_date: Any
    reason_text: str
    signal_context: Dict[str, Any]
    trade_key: str
    holding_days_target: int


def evaluate_study(
    study_id: str,
    db,
    preloaded_bars: Optional[Dict[str, pd.DataFrame]] = None,
    preloaded_data_through_date: Optional[datetime.date] = None,
    allow_stale_for_test: bool = False,
) -> Dict[str, Any]:
    """
    Deterministic non-liquidating forward paper evaluator.

    Loads frozen study config, historical bars, and existing open positions.
    Returns a full evaluation result dict. All DB writes happen in the caller
    (persist_evaluation_result) to keep this function pure/testable.
    """
    from app.lab.models_lab import LabStudy, LabStudyStrategy, LabStrategy, LabPaperHolding, LabTomorrowOrder, LabPaperTrade

    # 1. Load frozen study config
    study = db.query(LabStudy).filter(LabStudy.id == study_id).first()
    if not study:
        raise ValueError(f"Study {study_id} not found")
    if study.status not in ("ACTIVE", "PAUSED"):
        return {"status": "SKIPPED", "reason": f"Study status is {study.status}"}

    study_strategies = db.query(LabStudyStrategy).filter(LabStudyStrategy.study_id == study_id).all()
    if not study_strategies:
        return {"status": "ERROR", "reason": "No strategies in study"}
    if len({ss.strategy_id for ss in study_strategies}) != len(study_strategies):
        return {"status": "ERROR", "reason": "Duplicate strategy IDs in study; paper records cannot distinguish holding-period variants"}

    study_start = study.start_date
    capital = study.capital
    risk_pct = study.risk_pct
    max_positions = study.max_positions
    kill_threshold = study.kill_switch_threshold_pct / 100.0

    # 2. Load bars — use preloaded if provided (e.g. nightly batch), else load from Neon DB
    if preloaded_bars is not None:
        bars_dict = preloaded_bars
        data_through_date = preloaded_data_through_date
    else:
        from app.engine.research_loader import load_research_bars_for_paper
        bars_dict, data_through_date = load_research_bars_for_paper(db=db)

    quality_report = getattr(bars_dict, "quality_report", {})
    quarantined = dict(quality_report.get("quarantined", {}))
    bars_dict = dict(bars_dict)
    if not bars_dict:
        return {"status": "ERROR", "reason": "No bars available for evaluation", "quality_report": quality_report}

    # 2b. Stale data check against exchange calendar (unless marked is_test or explicitly allowed)
    is_test_study = getattr(study, "is_test", False) or allow_stale_for_test
    expected_last_session = None
    if not is_test_study:
        from app.engine.calendars import get_last_completed_trading_session
        expected_last_session = get_last_completed_trading_session("IN")
        if data_through_date is None or data_through_date < expected_last_session:
            logger.warning(
                f"[Lab Evaluator] STALE DATA for study {study_id}: latest bar {data_through_date} "
                f"< expected last completed session {expected_last_session}."
            )
            return {
                "status": "STALE_DATA",
                "study_id": study_id,
                "reason": (
                    f"Market data through {data_through_date} is older than expected last "
                    f"completed NSE session ({expected_last_session}). Evaluation halted to avoid misleading results."
                ),
                "data_through_date": str(data_through_date) if data_through_date else None,
                "expected_session_date": str(expected_last_session),
            }

    # 2c. Per-symbol freshness check for open positions and symbols with signals
    stale_symbols: Set[str] = set()
    existing_holdings = (
        db.query(LabPaperHolding).filter(LabPaperHolding.study_id == study_id).all()
        if db else []
    )
    held_symbols = {h.symbol for h in existing_holdings}

    # Existing holdings and pending study orders remain actionable even if their
    # symbol is stale. A last signal before the study started is merely warm-up
    # history: it must not block a new study (e.g. a retired historical ticker).
    existing_pending = (
        db.query(LabTomorrowOrder).filter(
            LabTomorrowOrder.study_id == study_id,
            LabTomorrowOrder.status == "PENDING",
            LabTomorrowOrder.signal_date >= study_start,
        ).all() if db else []
    )
    critical_symbols = held_symbols | {o.symbol for o in existing_pending}
    if quarantined:
        # Replaying a study without a previously traded symbol would erase history.
        closed_symbols = {sym for (sym,) in db.query(LabPaperTrade.symbol).filter(
            LabPaperTrade.study_id == study_id,
            LabPaperTrade.symbol.in_(list(quarantined)),
        ).distinct().all()}
        stale_symbols.update(set(quarantined) & (critical_symbols | closed_symbols))
    for ss in study_strategies:
        s_fn = SIGNAL_FUNCTIONS.get(ss.strategy_id)
        s_params = json.loads(ss.parameters_json) if ss.parameters_json else {}
        if not s_fn:
            continue
        for sym, df in bars_dict.items():
            if len(df) < 50 or "date" not in df.columns:
                continue
            try:
                dates = pd.to_datetime(df["date"]).dt.date
                latest = dates.max()
                if pd.isna(latest) or latest < study_start:
                    continue
                sig = s_fn(df, s_params)
                if len(sig) > 0 and bool(sig.iloc[-1]):
                    critical_symbols.add(sym)
            except Exception:
                pass

    if not is_test_study and expected_last_session and critical_symbols:
        missing_symbols = []
        for sym in critical_symbols:
            if sym in quarantined:
                continue
            df = bars_dict.get(sym)
            if df is None or df.empty or "date" not in df.columns:
                missing_symbols.append(sym)
                continue
            sym_max = df["date"].max()
            if hasattr(sym_max, "date"):
                sym_max = sym_max.date()
            if sym_max < expected_last_session:
                missing_symbols.append(sym)

        if missing_symbols:
            logger.warning(
                f"[Lab Evaluator] Per-symbol staleness detected for study {study_id}: "
                f"{len(missing_symbols)} critical symbol(s) lack data through {expected_last_session}: {missing_symbols}. "
                f"Attempting targeted re-ingest..."
            )
            try:
                from app.lab.ingest_paper import refresh_indian_paper_bars
                from app.engine.research_loader import load_research_bars_for_paper
                refresh_indian_paper_bars(db=db, symbols=missing_symbols, lookback_sessions=5)
                reloaded, _ = load_research_bars_for_paper(db=db, symbols=missing_symbols, force_refresh=True)
                quarantined.update(getattr(reloaded, "quality_report", {}).get("quarantined", {}))
                for s, d in reloaded.items():
                    bars_dict[s] = d
            except Exception as e:
                logger.error(f"[Lab Evaluator] Targeted re-ingest error: {e}")

            for sym in missing_symbols:
                df = bars_dict.get(sym)
                if df is None or df.empty or "date" not in df.columns:
                    stale_symbols.add(sym)
                    continue
                sym_max = df["date"].max()
                if hasattr(sym_max, "date"):
                    sym_max = sym_max.date()
                if sym_max < expected_last_session:
                    stale_symbols.add(sym)

            if stale_symbols:
                logger.warning(
                    f"[Lab Evaluator] PARTIAL_STALE: Symbols still lacking latest session: {stale_symbols}. "
                    f"Exits will not be checked for these symbols."
                )

    # Incomplete critical data must not overwrite existing trade/equity/holding rows.
    # Retain the stored holding snapshot and report the incomplete attempt to the audit log.
    def partial_stale_result():
        strat_by_id = {ss.strategy_id: ss for ss in study_strategies}
        held = []
        for holding in existing_holdings:
            ss = strat_by_id.get(holding.strategy_id)
            if ss is None:
                continue
            held.append(OpenPosition(
                symbol=holding.symbol, entry_date=holding.entry_date,
                entry_price=holding.entry_price, stop_price=holding.stop_price,
                qty=holding.qty,
                planned_exit_date=_add_trading_days(holding.entry_date, ss.holding_days, bars_dict),
                signal_date=holding.entry_date, reason_text="Existing holding; evaluation incomplete",
                signal_context={}, trade_key=make_trade_key(study_id, ss.strategy_id, ss.config_hash, holding.symbol, holding.entry_date),
                is_stale_data=holding.symbol in stale_symbols, strategy_id=ss.strategy_id,
            ))
        return {
            "status": "PARTIAL_STALE", "study_id": study_id,
            "reason": "Incomplete data for critical symbols; existing paper results preserved" + (f"; quarantined price basis: {sorted(stale_symbols & set(quarantined))}" if stale_symbols & set(quarantined) else ""),
            "quality_report": {**quality_report, "quarantined": quarantined},
            "stale_symbols": sorted(stale_symbols),
            "data_through_date": str(data_through_date) if data_through_date else None,
            "expected_session_date": str(expected_last_session) if expected_last_session else None,
            "registry_hash": _compute_registry_hash(study_strategies), "engine_version": ENGINE_VERSION,
            "closed_trades": [], "open_positions": held, "tomorrow_orders": {}, "daily_equity": {},
        }

    if stale_symbols:
        return partial_stale_result()

    # A rolling historical window must not silently restart an older study.
    if not is_test_study:
        earliest = min((df["date"].min() for df in bars_dict.values() if not df.empty and "date" in df.columns), default=None)
        if earliest is None or earliest > study_start:
            return {"status": "ERROR", "reason": "Study start no longer covered by historical bars; cannot safely replay"}

    # 3. Registry hash for audit
    registry_hash = _compute_registry_hash(study_strategies)

    # 4. Per-strategy evaluation
    all_closed: List[ClosedTrade] = []
    all_open: List[OpenPosition] = []
    tomorrow_orders_by_strategy: Dict[str, List[Dict]] = {}
    daily_equity_by_strategy: Dict[str, List[Dict]] = {}
    # Only previously persisted PENDING setups receive lifecycle audit entries.
    # The ordinary replay still evaluates all signals under the unchanged rules.
    tracked_orders = {o.order_key for o in existing_pending
                      if o.order_key == make_order_key(study_id, o.strategy_id, o.config_hash, o.symbol, o.signal_date)}
    entry_outcomes: Dict[str, Dict[str, Any]] = {}

    for ss in study_strategies:
        strategy_id = ss.strategy_id
        config_hash = ss.config_hash
        holding_days = ss.holding_days
        params = json.loads(ss.parameters_json) if ss.parameters_json else {}

        reason_text_template = build_reason_text(strategy_id, params)

        closed, open_pos, tomorrow, daily = _evaluate_strategy(
            strategy_id=strategy_id,
            config_hash=config_hash,
            holding_days=holding_days,
            params=params,
            bars_dict=bars_dict,
            study_id=study_id,
            study_start=study_start,
            capital=capital,
            risk_pct=risk_pct,
            max_positions=max_positions,
            kill_threshold=kill_threshold,
            data_through_date=data_through_date,
            reason_text_template=reason_text_template,
            db=db,
            stale_symbols=stale_symbols,
            tracked_order_keys=tracked_orders, entry_outcomes=entry_outcomes,
        )
        if not daily:
            return {"status": "SKIPPED", "study_id": study_id, "reason": f"No completed session to evaluate for strategy {strategy_id}", "data_through_date": str(data_through_date) if data_through_date else None}
        all_closed.extend(closed)
        all_open.extend(open_pos)
        tomorrow_orders_by_strategy[strategy_id] = tomorrow
        daily_equity_by_strategy[strategy_id] = daily

    # Replay can discover a position from an older, legitimate in-study signal
    # that is still open on a stale ticker even before any holdings were persisted.
    # Do not certify a current equity/trade ledger until its exit can be checked.
    if not is_test_study and expected_last_session:
        for position in all_open:
            df = bars_dict.get(position.symbol)
            if df is None or df.empty or "date" not in df.columns:
                stale_symbols.add(position.symbol)
                continue
            latest = pd.to_datetime(df["date"]).dt.date.max()
            if pd.isna(latest) or latest < expected_last_session:
                stale_symbols.add(position.symbol)
        if stale_symbols:
            return partial_stale_result()

    status = "OK"
    return {
        "status": status,
        "study_id": study_id,
        "stale_symbols": sorted(list(stale_symbols)),
        "quality_report": {**quality_report, "quarantined": quarantined},
        "data_through_date": str(data_through_date) if data_through_date else None,
        "expected_session_date": str(expected_last_session) if expected_last_session else None,
        "registry_hash": registry_hash,
        "engine_version": ENGINE_VERSION,
        "closed_trades": all_closed,
        "open_positions": all_open,
        "tomorrow_orders": tomorrow_orders_by_strategy,
        "entry_outcomes": entry_outcomes,
        "daily_equity": daily_equity_by_strategy,
        "kill_switch_triggered": any(row["drawdown_pct"] >= kill_threshold * 100 for rows in daily_equity_by_strategy.values() for row in rows),
    }


def _evaluate_strategy(
    strategy_id: str,
    config_hash: str,
    holding_days: int,
    params: Dict[str, Any],
    bars_dict: Dict[str, pd.DataFrame],
    study_id: str,
    study_start: datetime.date,
    capital: float,
    risk_pct: float,
    max_positions: int,
    kill_threshold: float,
    data_through_date: Optional[datetime.date],
    reason_text_template: str,
    db,
    stale_symbols: Optional[Set[str]] = None,
    tracked_order_keys: Optional[Set[str]] = None,
    entry_outcomes: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[List[ClosedTrade], List[OpenPosition], List[Dict], List[Dict]]:
    """
    Evaluate one strategy for one study.
    Returns (closed_trades, open_positions, tomorrow_orders, daily_equity_rows).
    """
    signal_fn = SIGNAL_FUNCTIONS.get(strategy_id)
    if not signal_fn:
        logger.warning(f"No signal function for {strategy_id}")
        return [], [], [], []

    atr_mult = float(params.get("stop_atr_mult", 1.5))

    # Rebuild deterministically from the frozen study start. Seeding holdings
    # from the end of a prior evaluation would produce pre-entry exits and
    # phantom cash when replaying earlier sessions.
    open_positions: Dict[str, OpenPosition] = {}
    pending_entries: Dict[str, Dict[str, Any]] = {}

    # Pre-enrich all bars and compute signals
    enriched_dict: Dict[str, pd.DataFrame] = {}
    signal_dict: Dict[str, pd.Series] = {}

    for sym, df in bars_dict.items():
        if len(df) < 50:
            continue
        df2 = df.copy()
        if "atr14" not in df2.columns:
            df2 = add_all_indicators(df2)
        enriched_dict[sym] = df2.reset_index(drop=True)
        try:
            sig = signal_fn(df2, params)
            signal_dict[sym] = sig.reset_index(drop=True)
        except Exception as e:
            logger.warning(f"Signal error {strategy_id}/{sym}: {e}")

    # Build sorted date list from study start (include pre-history for existing positions)
    all_dates_set = set()
    for df in enriched_dict.values():
        col = df["date"] if "date" in df.columns else pd.Series(df.index)
        all_dates_set.update(col.tolist())
    all_dates = sorted(all_dates_set)

    # Filter to study window + allow pre-start for existing positions
    study_dates = [d for d in all_dates if d >= study_start and (data_through_date is None or d <= data_through_date)]

    closed_trades: List[ClosedTrade] = []
    tomorrow_orders: List[Dict] = []
    daily_equity: List[Dict] = []
    cash = capital
    realized_pnl = 0.0
    cumulative_costs = 0.0
    peak_equity = capital
    kill_triggered = False

    def audit_entry(sym, signal_date, session_date, status, reason, **facts):
        order_key = make_order_key(study_id, strategy_id, config_hash, sym, signal_date)
        if entry_outcomes is not None and tracked_order_keys and order_key in tracked_order_keys:
            entry_outcomes[order_key] = {"order_key": order_key, "strategy_id": strategy_id,
                "config_hash": config_hash, "symbol": sym, "signal_date": signal_date,
                "session_date": session_date, "status": status, "reason": reason, **facts}

    def close_positions(to_close):
        nonlocal cash, realized_pnl, cumulative_costs
        for sym, exit_price, exit_date, reason in to_close:
            pos = open_positions.pop(sym)
            qty = pos.qty
            entry_price = pos.entry_price
            stop = pos.stop_price
            gross = (exit_price - entry_price) * qty
            costs = _round_trip_cost(entry_price, exit_price, qty)
            net = gross - costs
            risk_per_share = abs(entry_price - stop) if stop else entry_price * 0.02
            r_mult = net / (risk_per_share * qty) if risk_per_share * qty > 0 else 0.0

            cash += exit_price * qty - _cost_leg(exit_price * qty, "SELL")
            realized_pnl += net
            cumulative_costs += _cost_leg(exit_price * qty, "SELL")

            closed_trades.append(ClosedTrade(
                symbol=sym,
                strategy_id=strategy_id,
                config_hash=config_hash,
                signal_date=pos.signal_date,
                entry_date=pos.entry_date,
                entry_price=entry_price,
                exit_date=exit_date,
                exit_price=round(exit_price, 4),
                stop_price=stop,
                qty=qty,
                gross_pnl=round(gross, 2),
                costs=round(costs, 2),
                net_pnl=round(net, 2),
                r_multiple=round(r_mult, 4),
                exit_reason=reason,
                planned_exit_date=pos.planned_exit_date,
                reason_text=pos.reason_text,
                signal_context=pos.signal_context,
                trade_key=pos.trade_key,
                holding_days_target=holding_days,
            ))

    for today in study_dates:
        if kill_triggered:
            break

        syms_today = sorted([
            sym for sym, df in enriched_dict.items()
            if _has_date(df, today)
        ])

        # Positions with a scheduled open exit or a gap-through stop are sold
        # before new open fills; never allow a later intraday low to move a time exit.
        open_exits = []
        for sym, pos in list(open_positions.items()):
            if stale_symbols and sym in stale_symbols:
                pos.is_stale_data = True
                continue
            if sym not in enriched_dict or today < pos.entry_date:
                continue
            df = enriched_dict[sym]
            i = _find_date_idx(df, today)
            if i is None:
                continue
            open_price = float(df.iloc[i]["open"])
            if pos.stop_price is not None and open_price < pos.stop_price:
                open_exits.append((sym, open_price * (1 - SLIPPAGE_PCT), today, "GAP_THROUGH_STOP"))
            elif today >= pos.planned_exit_date:
                open_exits.append((sym, open_price * (1 - SLIPPAGE_PCT), today, "TIME_EXIT"))
        close_positions(open_exits)

        # Fill yesterday's queued signals at today's actual open. No future entry
        # may be counted as a position or marked to market on its signal day.
        for sym, pending in sorted(list(pending_entries.items())):
            if pending["entry_date"] != today:
                continue
            pending_entries.pop(sym)
            if sym in open_positions or len(open_positions) >= max_positions:
                audit_entry(sym, pending["signal_date"], today, "SKIPPED",
                            "SYMBOL_ALREADY_HELD" if sym in open_positions else "MAX_POSITIONS_REACHED")
                continue
            df = enriched_dict[sym]
            i = _find_date_idx(df, today)
            if i is None:
                # This is a genuine evaluator branch, never a claim that data was complete.
                audit_entry(sym, pending["signal_date"], today, "UNRESOLVED", "NO_ACTUAL_ENTRY_BAR")
                continue
            entry_price = float(df.iloc[i]["open"]) * (1 + SLIPPAGE_PCT)
            stop_price = entry_price - atr_mult * pending["atr"] if strategy_id != "S04" else None
            rejection = []
            qty = _size_paper_entry(entry_price, stop_price, capital, risk_pct, cash, rejection=rejection)
            if qty <= 0:
                audit_entry(sym, pending["signal_date"], today, "SKIPPED",
                            rejection[0] if rejection else "ACTUAL_OPEN_SIZING_GATE_REJECTED",
                            reference_actual_open=float(df.iloc[i]["open"]), reference_model_entry=entry_price)
                continue
            buy_cost = _cost_leg(entry_price * qty, "BUY")
            cash -= entry_price * qty + buy_cost
            cumulative_costs += buy_cost
            open_positions[sym] = OpenPosition(
                symbol=sym, entry_date=today, entry_price=entry_price, stop_price=stop_price,
                qty=qty, planned_exit_date=_add_trading_days(today, holding_days, bars_dict),
                signal_date=pending["signal_date"], reason_text=pending["reason"],
                signal_context=pending["ctx"],
                trade_key=make_trade_key(study_id, strategy_id, config_hash, sym, today),
                strategy_id=strategy_id,
            )
            audit_entry(sym, pending["signal_date"], today, "FILLED", "ACTUAL_NEXT_OPEN_WITH_MODEL_SLIPPAGE",
                        entry_date=today, entry_price=entry_price, stop_price=stop_price, qty=qty,
                        trade_key=open_positions[sym].trade_key)

        # ── 1. Process exits for open positions ───────────────────────────────
        to_close: List[Tuple[str, float, Any, str]] = []
        for sym, pos in list(open_positions.items()):
            if today < pos.entry_date:
                continue
            if stale_symbols and sym in stale_symbols:
                # Per-symbol staleness: do not mark exits as checked on missing session
                pos.is_stale_data = True
                continue
            if sym not in enriched_dict:
                continue
            df = enriched_dict[sym]
            i = _find_date_idx(df, today)
            if i is None:
                continue

            pos.days_held += 1
            bar = df.iloc[i]

            stop = pos.stop_price
            if stop is not None and float(bar["low"]) <= stop:
                fill = max(stop, float(bar["low"])) * (1 - SLIPPAGE_PCT)
                to_close.append((sym, fill, today, "STOP_HIT"))
        close_positions(to_close)

        # ── 2. Check for new entry signals ────────────────────────────────────
        is_latest_bar = (today == study_dates[-1]) if study_dates else False
        preview_cash = cash

        for sym in syms_today:
            if sym in open_positions or sym in pending_entries or (stale_symbols and sym in stale_symbols):
                continue
            if len(open_positions) + len(pending_entries) + len(tomorrow_orders) >= max_positions:
                break
            if sym not in signal_dict or sym not in enriched_dict:
                continue

            df = enriched_dict[sym]
            sig = signal_dict[sym]
            i = _find_date_idx(df, today)
            if i is None or not bool(sig.iloc[i]):
                continue

            # Need next bar to fill — check if next bar exists
            if i + 1 >= len(df) or (data_through_date is not None and df.iloc[i + 1]["date"] > data_through_date):
                # This is the latest available bar — signal becomes TomorrowOrder
                if is_latest_bar or today == study_dates[-1]:
                    curr_bar = df.iloc[i]
                    atr = float(curr_bar.get("atr14", curr_bar["close"] * 0.02)) or curr_bar["close"] * 0.02
                    if pd.isna(atr) or atr <= 0:
                        atr = curr_bar["close"] * 0.02
                    est_entry = float(curr_bar["close"]) * (1 + SLIPPAGE_PCT)
                    stop_price = est_entry - atr_mult * atr if strategy_id != "S04" else None
                    research_qty = _size_paper_entry(est_entry, stop_price, capital, risk_pct, preview_cash)
                    if research_qty <= 0:
                        continue
                    # New paper studies use one independent fixed virtual account per strategy.
                    # Preserve the explicitly legacy comparison budget while applying identical guards.
                    if capital == VIRTUAL_CAPITAL_INR:
                        practical_qty = research_qty
                    else:
                        practical_qty = _size_paper_entry(est_entry, stop_price, LEGACY_PRACTICAL_CAPITAL_INR,
                                                          risk_pct, LEGACY_PRACTICAL_CAPITAL_INR)
                    preview_cash -= est_entry * research_qty + _cost_leg(est_entry * research_qty, "BUY")

                    # Build signal context
                    ctx = _build_signal_context(strategy_id, params, curr_bar)
                    reason = build_reason_text(strategy_id, params)

                    planned_exit = _add_trading_days(today, holding_days + 1, bars_dict)
                    okey = make_order_key(study_id, strategy_id, config_hash, sym, today)
                    tomorrow_orders.append({
                        "order_key": okey,
                        "study_id": study_id,
                        "strategy_id": strategy_id,
                        "config_hash": config_hash,
                        "symbol": sym,
                        "signal_date": today,
                        "signal_reason": reason,
                        "signal_context_json": json.dumps(ctx),
                        "planned_entry": round(est_entry, 2),
                        "stop_price": round(stop_price, 2) if stop_price else None,
                        "research_qty": research_qty,
                        "practical_qty": practical_qty,
                        "planned_exit_date": planned_exit,
                        "holding_days_target": holding_days,
                        "data_through_date": data_through_date,
                        "status": "PENDING",
                    })
                continue

            # Next bar available — fill at next open
            next_bar = df.iloc[i + 1]
            next_date = next_bar["date"] if "date" in next_bar else next_bar.name

            # Only fill if next_date is within study window
            if next_date < study_start:
                continue

            curr_bar = df.iloc[i]
            atr = curr_bar.get("atr14", curr_bar["close"] * 0.02)
            atr = float(atr) if atr is not None and pd.notna(atr) and float(atr) > 0 else float(curr_bar["close"]) * 0.02
            pending_entries[sym] = {"entry_date": next_date, "signal_date": today, "atr": atr,
                                    "ctx": _build_signal_context(strategy_id, params, curr_bar),
                                    "reason": build_reason_text(strategy_id, params)}

        # ── 3. Daily equity snapshot ───────────────────────────────────────────
        invested = 0.0
        unrealized = 0.0
        for sym, pos in open_positions.items():
            if sym in enriched_dict:
                df = enriched_dict[sym]
                i = _find_date_idx(df, today)
                if i is not None:
                    last_close = float(df.iloc[i]["close"])
                    pos_val = last_close * pos.qty
                    invested += pos.entry_price * pos.qty
                    pos.unrealized_pnl = (last_close - pos.entry_price) * pos.qty - _round_trip_cost(pos.entry_price, last_close, pos.qty)
                    # Buy cost was paid in cash at entry; count only estimated sell cost in equity.
                    unrealized += (last_close - pos.entry_price) * pos.qty - _cost_leg(last_close * pos.qty, "SELL")

        total_equity = cash + sum(pos.entry_price * pos.qty for pos in open_positions.values()) + unrealized
        if total_equity > peak_equity:
            peak_equity = total_equity
        drawdown = (peak_equity - total_equity) / peak_equity * 100 if peak_equity > 0 else 0.0
        cum_ret = (total_equity / capital - 1) * 100

        # Kill switch check
        if drawdown >= kill_threshold * 100:
            kill_triggered = True
            for sym, pending in pending_entries.items():
                audit_entry(sym, pending["signal_date"], today, "CANCELLED", "STUDY_DRAWDOWN_KILL_SWITCH")
            for order in tomorrow_orders:
                audit_entry(order["symbol"], order["signal_date"], today, "CANCELLED", "STUDY_DRAWDOWN_KILL_SWITCH")
            tomorrow_orders.clear()
            pending_entries.clear()
            logger.warning(f"[Lab] Kill switch triggered for study {study_id} strategy {strategy_id}: drawdown {drawdown:.1f}%")

        daily_equity.append({
            "strategy_id": strategy_id,
            "session_date": today,
            "cash": round(cash, 2),
            "invested_value": round(invested, 2),
            "total_equity": round(total_equity, 2),
            "peak_equity": round(peak_equity, 2),
            "drawdown_pct": round(drawdown, 4),
            "cumulative_return_pct": round(cum_ret, 4),
            "realized_pnl": round(realized_pnl, 2),
            "unrealized_pnl": round(unrealized, 2),
            "open_positions": len(open_positions),
            "trades_today": len(open_exits) + len(to_close),
            "cumulative_costs": round(cumulative_costs, 2),
        })

    # Return open positions (not liquidated)
    return closed_trades, list(open_positions.values()), tomorrow_orders, daily_equity


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _has_date(df: pd.DataFrame, d: datetime.date) -> bool:
    col = df["date"] if "date" in df.columns else pd.Series(df.index)
    return bool((col == d).any())


def _find_date_idx(df: pd.DataFrame, d: datetime.date) -> Optional[int]:
    col = df["date"] if "date" in df.columns else pd.Series(df.index)
    matches = col[col == d].index
    return int(matches[0]) if len(matches) > 0 else None


def _add_trading_days(start: datetime.date, n: int, bars_dict: Dict[str, pd.DataFrame]) -> datetime.date:
    """Return approximate trading day n sessions after start."""
    # Use actual dates from bars if available
    all_dates = sorted(set(
        d for df in bars_dict.values()
        for d in (df["date"].tolist() if "date" in df.columns else df.index.tolist())
        if d > start
    ))
    if len(all_dates) >= n:
        return all_dates[n - 1]
    # Fallback: add calendar days
    result = start
    added = 0
    while added < n:
        result += datetime.timedelta(days=1)
        if result.weekday() < 5:
            added += 1
    return result


def _build_signal_context(strategy_id: str, params: Dict, bar: pd.Series) -> Dict[str, Any]:
    """Capture key indicator values at signal time for card display."""
    ctx: Dict[str, Any] = {
        "close": float(bar.get("close", 0)),
        "volume": float(bar.get("volume", 0)),
    }
    for field in ["rsi14", "atr14", "ema20", "ema50", "sma50", "sma200", "avg_vol20"]:
        v = bar.get(field)
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            ctx[field] = round(float(v), 4)
    return ctx


def _compute_registry_hash(study_strategies) -> str:
    """Hash of the study's frozen strategy configurations."""
    items = sorted(
        (ss.strategy_id, ss.config_hash, ss.holding_days)
        for ss in study_strategies
    )
    raw = json.dumps(items)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]
