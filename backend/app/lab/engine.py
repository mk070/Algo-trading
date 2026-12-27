"""Strategy Lab — Backtest Engine.

Port of the cost and execution model from cycle4_paper.py and backtest/simulator.py.
Deterministic: same inputs + params always produce same trades.
No look-ahead: signals computed on bar[i] use only bars 0..i.
Entry: open of bar[i+1] with slippage.
Exit: time stop (holding_days) or stop-hit (whichever comes first).
"""

import hashlib
import json
import logging
import math
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from app.engine.indicators import add_all_indicators, compute_atr_wilder
from app.lab.signals import SIGNAL_FUNCTIONS
from app.virtual_capital import VIRTUAL_CAPITAL_INR

logger = logging.getLogger(__name__)

# Cost model constants (Zerodha delivery)
STT_PCT = 0.001          # 0.1% each side
EXCHANGE_PCT = 0.00003   # 0.003%
SEBI_PER_CRORE = 10.0
STAMP_BUY_PCT = 0.00015  # 0.015% buy only
DP_FLAT_SELL = 13.50     # INR per sold scrip
GST_PCT = 0.18
SLIPPAGE_PCT = 0.0010    # 10 bps one-way


def compute_zerodha_cost(turnover: float, side: str) -> float:
    """Return total cost for a single leg (buy or sell) in INR."""
    if turnover <= 0:
        return 0.0
    stt = STT_PCT * turnover
    exc = EXCHANGE_PCT * turnover
    sebi = (SEBI_PER_CRORE / 10_000_000) * turnover
    stamp = STAMP_BUY_PCT * turnover if side.upper() == "BUY" else 0.0
    dp = DP_FLAT_SELL if side.upper() == "SELL" else 0.0
    gst = GST_PCT * (exc + sebi + dp)
    return stt + exc + sebi + stamp + dp + gst


def compute_round_trip_cost(entry_price: float, exit_price: float, qty: int) -> float:
    """Full round-trip cost (buy + sell) in INR."""
    buy_turn = entry_price * qty
    sell_turn = exit_price * qty
    return compute_zerodha_cost(buy_turn, "BUY") + compute_zerodha_cost(sell_turn, "SELL")


def compute_config_hash(strategy_id: str, params: Dict[str, Any], holding_days: int) -> str:
    """Deterministic SHA-256 hash of strategy configuration."""
    payload = json.dumps({
        "strategy_id": strategy_id,
        "params": params,
        "holding_days": holding_days,
    }, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


@dataclass
class LabTradeRecord:
    symbol: str
    strategy_id: str
    holding_days_target: int
    entry_date: Any
    entry_price: float
    exit_date: Optional[Any]
    exit_price: Optional[float]
    stop_price: Optional[float]
    qty: int
    gross_pnl: float
    costs: float
    net_pnl: float
    r_multiple: float
    exit_reason: str
    holding_days_actual: int
    signal_date: Optional[Any] = None
    planned_exit_date: Optional[Any] = None


def run_single_strategy_backtest(
    strategy_id: str,
    params: Dict[str, Any],
    holding_days: int,
    bars_dict: Dict[str, pd.DataFrame],
    capital: float = VIRTUAL_CAPITAL_INR,
    risk_pct: float = 0.5,
    max_positions: int = 5,
    stop_atr_mult: float = 1.5,
    evaluation_start: Optional[Any] = None,
) -> Tuple[List[LabTradeRecord], Dict[str, Any]]:
    """Run a deterministic, cash-funded, next-open historical backtest.

    Queue signals at the close. On the following available symbol bar, fill
    at its open without hindsight. A position held for N sessions exits at
    the open of session N+1; an earlier stop uses the actual gap open or stop
    level with sell slippage. Buy fees are reserved before any entry fills.
    """
    signal_fn = SIGNAL_FUNCTIONS.get(strategy_id)
    if signal_fn is None:
        raise ValueError(f"Unknown strategy: {strategy_id}")
    atr_mult = float(params.get("stop_atr_mult", stop_atr_mult))
    if not (math.isfinite(capital) and capital > 0 and math.isfinite(risk_pct) and risk_pct > 0 and
            holding_days > 0 and max_positions > 0 and math.isfinite(atr_mult) and atr_mult > 0):
        raise ValueError("Invalid backtest sizing or holding parameters")

    all_trades: List[LabTradeRecord] = []
    open_positions: Dict[str, Dict] = {}
    pending_entries: Dict[str, Dict] = {}
    signals_dict: Dict[str, pd.Series] = {}
    enriched_dict: Dict[str, pd.DataFrame] = {}
    rows_by_date: Dict[Any, Dict[str, int]] = {}
    calendar_dates = set()
    diagnostic = dict(raw_signal_count=0, position_limit_rejections=0, already_held_rejections=0, queued_signals=0, zero_quantity_rejections=0, cost_cash_rejections=0, invalid_fill_rejections=0, fill_slot_rejections=0)

    # Normalize and order dated bars before any indicator or signal computation.
    # A DatetimeIndex is supported without losing its dates during reset_index.
    for sym, raw_df in bars_dict.items():
        df = raw_df.copy()
        date_values = df["date"] if "date" in df.columns else pd.Series(df.index, index=df.index)
        if "date" not in df.columns and not isinstance(df.index, pd.DatetimeIndex):
            logger.warning("Skipping %s: no dated bars", sym)
            continue
        df["date"] = pd.to_datetime(date_values, errors="coerce").dt.date
        df = df.reset_index(drop=True)  # avoid ambiguity for a date-named index
        df = df.dropna(subset=["date"]).sort_values("date", kind="stable").drop_duplicates("date", keep="last").reset_index(drop=True)
        calendar_dates.update(df["date"])
        if len(df) < 50:
            continue
        if "atr14" not in df.columns:
            df = add_all_indicators(df)
        try:
            sig = signal_fn(df, params).reset_index(drop=True)
            if len(sig) != len(df):
                raise ValueError("Signal length does not match bar count")
        except Exception as e:
            logger.warning(f"Signal error {strategy_id}/{sym}: {e}")
            continue
        enriched_dict[sym] = df
        signals_dict[sym] = sig
        for i, d in enumerate(df["date"]):
            rows_by_date.setdefault(d, {})[sym] = i

    all_dates = sorted(calendar_dates)
    # Warm-up input is used only for indicators; no historical trades or equity
    # observations before the explicit evaluation boundary.
    if evaluation_start is not None:
        evaluation_start = pd.to_datetime(evaluation_start).date()
        if evaluation_start not in calendar_dates:
            raise ValueError("Evaluation start must be an observed market session")
    risk_amount = capital * (risk_pct / 100.0)
    cash = float(capital)
    equity_curve: List[float] = []

    def positive_price(value: Any) -> Optional[float]:
        try:
            price = float(value)
            return price if math.isfinite(price) and price > 0 else None
        except (ValueError, TypeError):
            return None

    def close_position(sym: str, exit_price: float, date: Any, reason: str, days_held: int) -> None:
        nonlocal cash
        pos = open_positions.pop(sym)
        qty, entry_price, stop = pos["qty"], pos["entry_price"], pos["stop_price"]
        sell_cost = compute_zerodha_cost(exit_price * qty, "SELL")
        gross = (exit_price - entry_price) * qty
        costs = pos["buy_cost"] + sell_cost
        net = gross - costs
        cash += exit_price * qty - sell_cost
        r_mult = net / (pos["risk_per_share"] * qty)
        all_trades.append(LabTradeRecord(
            symbol=str(sym), strategy_id=str(strategy_id), holding_days_target=int(holding_days),
            entry_date=pos["entry_date"], entry_price=entry_price, exit_date=date,
            exit_price=round(exit_price, 4), stop_price=stop, qty=qty,
            gross_pnl=round(gross, 2), costs=round(costs, 2), net_pnl=round(net, 2),
            r_multiple=round(r_mult, 4), exit_reason=reason, holding_days_actual=max(1, days_held),
            signal_date=pos["signal_date"], planned_exit_date=pos["planned_exit_date"],
        ))

    for date_idx, today in enumerate(all_dates):
        if evaluation_start is not None and today < evaluation_start:
            continue
        rows = rows_by_date.get(today, {})

        # 1. Existing positions that must exit at this session's opening price.
        # Time exits are at the open, before any intraday stop could occur.
        for sym, pos in sorted(list(open_positions.items())):
            if sym not in rows:
                continue  # missing symbol bar: no fabricated execution
            bar = enriched_dict[sym].iloc[rows[sym]]
            op = positive_price(bar["open"])
            if op is None:
                continue
            stop = pos["stop_price"]
            held = date_idx - pos["entry_idx"]
            if stop is not None and op < stop:
                close_position(sym, op * (1 - SLIPPAGE_PCT), today, "GAP_THROUGH_STOP", held)
            elif date_idx >= pos["planned_exit_idx"]:
                close_position(sym, op * (1 - SLIPPAGE_PCT), today, "TIME_EXIT", held)

        # 2. Fill only the entries actually queued on a prior close. Sizing
        # uses today's open and available cash, never tomorrow's known price.
        for sym, pending in sorted(list(pending_entries.items())):
            if pending["entry_date"] != today:
                continue
            pending_entries.pop(sym)
            if sym in open_positions or len(open_positions) >= max_positions or sym not in rows:
                diagnostic["fill_slot_rejections"] += 1
                continue
            bar = enriched_dict[sym].iloc[rows[sym]]
            op = positive_price(bar["open"])
            if op is None:
                diagnostic["invalid_fill_rejections"] += 1
                continue
            entry_price = op * (1 + SLIPPAGE_PCT)
            stop = entry_price - atr_mult * pending["atr"] if strategy_id != "S04" else None
            risk_per_share = entry_price - stop if stop is not None else entry_price * 0.02
            if risk_per_share <= 0 or not math.isfinite(risk_per_share) or (stop is not None and stop <= 0):
                diagnostic["invalid_fill_rejections"] += 1
                continue
            # The delivery buy fee is proportional; use the full outlay per
            # share. A zero-risk/affordability quantity always skips the entry.
            unit_outlay = entry_price + compute_zerodha_cost(entry_price, "BUY")
            qty = min(int(risk_amount / risk_per_share), int(capital * 0.20 / entry_price), int(max(cash, 0.0) / unit_outlay))
            if qty <= 0:
                diagnostic["zero_quantity_rejections"] += 1
                continue
            buy_cost = compute_zerodha_cost(entry_price * qty, "BUY")
            outlay = entry_price * qty + buy_cost
            if outlay > cash or compute_round_trip_cost(entry_price, entry_price, qty) / (risk_per_share * qty) > 0.25:
                diagnostic["cost_cash_rejections"] += 1
                continue
            cash -= outlay
            planned_idx = date_idx + holding_days
            open_positions[sym] = {
                "entry_date": today, "entry_idx": date_idx, "entry_price": entry_price,
                "signal_date": pending["signal_date"], "stop_price": stop, "qty": qty,
                "risk_per_share": risk_per_share, "buy_cost": buy_cost,
                "planned_exit_idx": planned_idx,
                "planned_exit_date": all_dates[planned_idx] if planned_idx < len(all_dates) else None,
                "last_mark": op, "last_mark_date": today, "last_mark_idx": date_idx,
            }

        # 3. Intraday stops, including on the entry date. Proceeds from these
        # fills cannot fund opening orders from earlier that same session.
        for sym, pos in sorted(list(open_positions.items())):
            if sym not in rows:
                continue
            bar = enriched_dict[sym].iloc[rows[sym]]
            op, low = positive_price(bar["open"]), positive_price(bar["low"])
            stop = pos["stop_price"]
            held = date_idx - pos["entry_idx"] + 1
            if stop is not None and op is not None and op < stop:
                close_position(sym, op * (1 - SLIPPAGE_PCT), today, "GAP_THROUGH_STOP", held)
            elif stop is not None and low is not None and low <= stop:
                close_position(sym, stop * (1 - SLIPPAGE_PCT), today, "STOP_HIT", held)
            else:
                mark = positive_price(bar["close"])
                if mark is not None:
                    pos["last_mark"], pos["last_mark_date"], pos["last_mark_idx"] = mark, today, date_idx

        # 4. At the close, queue eligible signals for their next available bar.
        # Reserve position slots, but do not inspect the future bar's price.
        for sym, i in sorted(rows.items()):
            df, sig = enriched_dict[sym], signals_dict[sym]
            if i + 1 >= len(df) or pd.isna(sig.iloc[i]) or not bool(sig.iloc[i]):
                continue
            diagnostic["raw_signal_count"] += 1
            if len(open_positions) + len(pending_entries) >= max_positions:
                diagnostic["position_limit_rejections"] += 1
                continue
            if sym in open_positions or sym in pending_entries:
                diagnostic["already_held_rejections"] += 1
                continue
            curr = df.iloc[i]
            close = positive_price(curr["close"])
            if close is None:
                continue
            atr = positive_price(curr.get("atr14")) or close * 0.02
            diagnostic["queued_signals"] += 1
            pending_entries[sym] = {"entry_date": df.iloc[i + 1]["date"], "signal_date": today, "atr": atr}

        # Track the portfolio including open trades and estimated sell costs;
        # stale symbols retain their last observed mark, never a future mark.
        marked_value = 0.0
        for pos in open_positions.values():
            turnover = pos["last_mark"] * (1 - SLIPPAGE_PCT) * pos["qty"]
            marked_value += turnover - compute_zerodha_cost(turnover, "SELL")
        equity_curve.append(cash + marked_value)

    # Backtest-only terminal liquidation, at each holding's last observed mark.
    # This estimate is not available for new orders earlier in the replay.
    for sym, pos in sorted(list(open_positions.items())):
        close_position(sym, pos["last_mark"] * (1 - SLIPPAGE_PCT), pos["last_mark_date"],
                       "END_OF_DATA", pos["last_mark_idx"] - pos["entry_idx"] + 1)
    if equity_curve:
        equity_curve[-1] = cash

    all_trades.sort(key=lambda t: (t.exit_date, t.symbol, t.entry_date))
    summary = _compute_summary(all_trades, capital, equity_curve, evaluation_start if evaluation_start is not None else (all_dates[0] if all_dates else None), all_dates[-1] if all_dates else None)
    if evaluation_start is not None:
        summary["evaluation_start"] = str(evaluation_start)
    summary.update(diagnostic)
    return all_trades, summary


def _compute_summary(trades: List[LabTradeRecord], capital: float, equity_curve: Optional[List[float]] = None, start_date: Any = None, end_date: Any = None) -> Dict[str, Any]:
    MIN_SAMPLE = 100
    n = len(trades)
    if n == 0:
        return {
            "total_trades": 0,
            "win_rate": None,
            "expectancy_r": None,
            "median_net_expectancy": None,
            "avg_win_r": None,
            "avg_loss_r": None,
            "profit_factor": None,
            "cagr_pct": None,
            "max_drawdown_pct": None,
            "sharpe_ratio": None,
            "total_pnl": 0.0,
            "total_costs": 0.0,
            "sample_ok": False,
            "sample_label": "INSUFFICIENT_SAMPLE",
            "sample_scope": "FULL_HISTORY_SCREENING_NOT_OUT_OF_SAMPLE",
            "half1_expectancy": None,
            "half2_expectancy": None,
            "half_consistency": None,
        }

    pnls = np.array([t.net_pnl for t in trades])
    r_mults = np.array([t.r_multiple for t in trades])
    costs = np.array([t.costs for t in trades])

    wins = r_mults[r_mults > 0]
    losses = r_mults[r_mults <= 0]
    win_rate = len(wins) / n if n > 0 else 0.0
    avg_win_r = float(np.mean(wins)) if len(wins) > 0 else 0.0
    avg_loss_r = float(np.mean(losses)) if len(losses) > 0 else 0.0
    expectancy_r = float(np.mean(r_mults)) if n > 0 else 0.0
    median_net_expectancy = float(np.median(r_mults)) if n > 0 else 0.0

    gross_profit = float(np.sum(pnls[pnls > 0])) if np.any(pnls > 0) else 0.0
    gross_loss = float(abs(np.sum(pnls[pnls < 0]))) if np.any(pnls < 0) else 0.0
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)

    total_pnl = float(np.sum(pnls))
    total_costs = float(np.sum(costs))

    # CAGR over the actual replay window, not the interval between entries.
    if start_date is not None and end_date is not None and end_date > start_date and capital > 0:
        years = max((end_date - start_date).days / 365.25, 0.1)
        final_val = equity_curve[-1] if equity_curve else capital + total_pnl
        cagr_pct = ((max(0.0, final_val) / capital) ** (1 / years) - 1) * 100
    else:
        cagr_pct = 0.0

    # Peak-to-trough drawdown includes initial capital and open-position marks.
    equity = np.asarray([capital, *(equity_curve if equity_curve is not None else (capital + np.cumsum(pnls)))], dtype=float)
    peak = np.maximum.accumulate(equity)
    max_dd_pct = float(np.max((peak - equity) / np.maximum(peak, 1e-12)) * 100)

    # Sharpe (annualized, rough)
    if n > 1 and np.std(r_mults) > 0:
        sharpe = float(np.mean(r_mults) / np.std(r_mults) * math.sqrt(252 / max(1, int(np.mean([t.holding_days_actual for t in trades])))))
    else:
        sharpe = 0.0

    # Half-consistency
    half = n // 2
    h1 = float(np.median(r_mults[:half])) if half > 0 else 0.0
    h2 = float(np.median(r_mults[half:])) if (n - half) > 0 else 0.0
    if max(abs(h1), abs(h2)) > 0:
        half_consistency = min(h1, h2) / max(abs(h1), abs(h2)) if h1 >= 0 and h2 >= 0 else 0.0
    else:
        half_consistency = 0.0

    sample_ok = n >= MIN_SAMPLE
    sample_label = "SUFFICIENT" if sample_ok else "INSUFFICIENT_SAMPLE"

    return {
        "total_trades": int(n),
        "win_rate": round(float(win_rate), 4),
        "expectancy_r": round(float(expectancy_r), 4),
        "median_net_expectancy": round(float(median_net_expectancy), 4),
        "avg_win_r": round(float(avg_win_r), 4),
        "avg_loss_r": round(float(avg_loss_r), 4),
        "profit_factor": round(float(profit_factor), 4),
        "cagr_pct": round(float(cagr_pct), 4),
        "max_drawdown_pct": round(float(max_dd_pct), 4),
        "sharpe_ratio": round(float(sharpe), 4),
        "total_pnl": round(float(total_pnl), 2),
        "total_costs": round(float(total_costs), 2),
        "sample_ok": bool(sample_ok),
        "sample_label": str(sample_label),
        "sample_scope": "FULL_HISTORY_SCREENING_NOT_OUT_OF_SAMPLE",
        "half1_expectancy": round(float(h1), 4),
        "half2_expectancy": round(float(h2), 4),
        "half_consistency": round(float(half_consistency), 4),
    }
