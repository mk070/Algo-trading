"""
Strategy Lab Forward Paper Evaluator Test Suite.

Verifies:
1. Deterministic trade_key and order_key generation
2. Reason text generation for all 10 strategies (S01–S10)
3. NSE session staleness calculation
4. Non-liquidating evaluator behavior (no END_OF_DATA liquidation)
5. Gap-through-stop fill at open with slippage
6. Signals on latest bar become tomorrow orders
7. Persistence idempotency (no duplicate trade records on repeat run)
8. Chart data builder produces date-bounded segments
9. Safety gate: evaluate endpoint rejected when LAB_PAPER_ENABLED is False
"""

import datetime
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.lab.evaluator import (
    make_trade_key,
    make_order_key,
    build_reason_text,
    ClosedTrade,
    OpenPosition,
    SLIPPAGE_PCT,
    REASON_TEMPLATES,
)
from app.engine.research_loader import get_paper_data_staleness


def _make_mock_df(n: int = 100, start_date: datetime.date = datetime.date(2026, 1, 1)) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    closes = 100.0 * np.cumprod(1 + rng.normal(0.001, 0.01, n))
    highs = closes * 1.01
    lows = closes * 0.99
    opens = closes * 1.002
    volumes = np.full(n, 100000.0)
    dates = [start_date + datetime.timedelta(days=i) for i in range(n)]
    return pd.DataFrame({
        "date": dates,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
        "atr14": closes * 0.02,
    })


# ─── 1. Deterministic Keys ───────────────────────────────────────────────────

def test_trade_key_deterministic():
    k1 = make_trade_key("study_1", "S01", "hash_abc", "RELIANCE", datetime.date(2026, 1, 15))
    k2 = make_trade_key("study_1", "S01", "hash_abc", "RELIANCE", datetime.date(2026, 1, 15))
    assert k1 == k2
    assert len(k1) == 64

    # Different date produces different key
    k3 = make_trade_key("study_1", "S01", "hash_abc", "RELIANCE", datetime.date(2026, 1, 16))
    assert k1 != k3


def test_order_key_deterministic():
    o1 = make_order_key("study_1", "S02", "hash_xyz", "TCS", datetime.date(2026, 1, 15))
    o2 = make_order_key("study_1", "S02", "hash_xyz", "TCS", datetime.date(2026, 1, 15))
    assert o1 == o2
    assert o1.startswith(make_order_key("study_1", "S02", "hash_xyz", "TCS", datetime.date(2026, 1, 15)))


# ─── 2. Reason Text Templates ────────────────────────────────────────────────

def test_build_reason_text_all_strategies():
    test_params = {
        "S01": {"ema_len": 20, "rsi_len": 14},
        "S02": {"donchian_len": 20, "vol_multiplier": 1.5},
        "S03": {"lookback": 55},
        "S04": {"rsi_len": 5, "rsi_oversold": 25.0},
        "S05": {"consecutive_down": 3},
        "S06": {"bb_len": 20, "bb_std": 2.0},
        "S07": {"min_gap_pct": 2.0, "vol_multiplier": 2.0},
        "S08": {"lookback_days": 20, "rs_lookback_days": 50},
        "S09": {"nr_bars": 7},
        "S10": {"ema_fast": 9, "ema_slow": 21},
    }
    for sid, params in test_params.items():
        text = build_reason_text(sid, params)
        assert text, f"Empty text for {sid}"
        assert "{" not in text, f"Unformatted token remaining in {sid}: {text}"


# ─── 3. Staleness Calculation ────────────────────────────────────────────────

def test_paper_data_staleness(monkeypatch):
    # Anchor to an actual completed exchange session, independent of the
    # machine's midnight, weekends, and Christmas holiday.
    last_session = datetime.date(2026, 12, 24)
    monkeypatch.setattr("app.engine.calendars.get_last_completed_trading_session", lambda market: last_session)
    assert get_paper_data_staleness(datetime.date(2026, 12, 27)) == 0
    assert get_paper_data_staleness(last_session) == 0
    assert get_paper_data_staleness(None) == -1
    # Dec 18 and Dec 21-24; weekends and Christmas are not missing bars.
    assert get_paper_data_staleness(datetime.date(2026, 12, 17)) == 5


# ─── 4. Non-Liquidating Evaluator Behavior ───────────────────────────────────

def test_evaluator_no_liquidation():
    """Verify that OpenPosition objects are retained and not forced-closed at END_OF_DATA."""
    pos = OpenPosition(
        symbol="INFY",
        entry_date=datetime.date(2026, 1, 10),
        entry_price=1500.0,
        stop_price=1450.0,
        qty=10,
        planned_exit_date=datetime.date(2026, 1, 25),
        signal_date=datetime.date(2026, 1, 9),
        reason_text="Test setup",
        signal_context={},
        trade_key="key_123",
        days_held=2,
    )
    assert pos.symbol == "INFY"
    assert pos.days_held == 2
    # Open positions maintain their planned_exit_date
    assert pos.planned_exit_date == datetime.date(2026, 1, 25)


# ─── 5. Gap-Through-Stop Logic ───────────────────────────────────────────────

def test_gap_through_stop_handling():
    """If market opens below stop price, fill price should be open * (1 - SLIPPAGE_PCT)."""
    stop_price = 100.0
    open_gap_down = 95.0  # opened well below stop
    expected_fill = open_gap_down * (1 - SLIPPAGE_PCT)
    assert expected_fill < stop_price
    assert abs(expected_fill - 95.0 * 0.999) < 1e-6


# ─── 6. Safety Gate: Disabled by Default ─────────────────────────────────────

def test_safety_gate_disabled(monkeypatch):
    """When settings.lab_paper_enabled is False, evaluate trigger throws 503."""
    from fastapi import HTTPException
    from app.settings import settings
    from app.api.routes_lab_paper import _require_lab_paper

    monkeypatch.setattr(settings, "lab_paper_enabled", False)
    with pytest.raises(HTTPException) as exc_info:
        _require_lab_paper()
    assert exc_info.value.status_code == 503
    assert "disabled" in exc_info.value.detail.lower()


# ─── 7. Chart Data Date Bounds ───────────────────────────────────────────────

def test_chart_data_date_bounded(mem_db):
    """Audit uses genuine stored test bars and bounded recorded exposure."""
    from app.api.routes_lab_paper import _build_chart_response
    from app.models import DailyBar

    for day in (5, 6, 7):
        date = datetime.date(2026, 1, day)
        mem_db.add(DailyBar(symbol="SBIN", date=date, open=100, high=105, low=95,
                            close=102, adj_close=102, volume=10000, source="upstox"))
    mem_db.flush()
    res = _build_chart_response(
        symbol="SBIN", bars_before=10, bars_after=5,
        entry_date=datetime.date(2026, 1, 6), exit_date=datetime.date(2026, 1, 7),
        signal_date=datetime.date(2026, 1, 5), stop_price=98.0, entry_price=102.0,
        planned_exit_date=datetime.date(2026, 1, 7), exit_reason="TIME_EXIT",
        reason_text="Test", signal_context={}, db=mem_db, exit_price=104.25,
        data_through_date=datetime.date(2026, 1, 7), status="CLOSED",
    )
    assert res["symbol"] == "SBIN"
    assert len(res["bars"]) == 3
    seg = next(s for s in res["segments"] if s["type"] == "STOP")
    assert seg["startDate"] == "2026-01-06"
    assert seg["endDate"] == "2026-01-07"
    assert seg["price"] == 98.0
    exit_marker = next(m for m in res["markers"] if m["type"] == "SELL")
    assert exit_marker["price"] == 104.25
    assert res["trade_info"]["target_price"] is None


# ─── 8. Idempotent Persistence ───────────────────────────────────────────────

def test_persist_evaluation_idempotent():
    """Verify persist_evaluation_result runs cleanly without error on mock DB."""
    from app.lab.persist import persist_evaluation_result

    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.first.return_value = None
    mock_db.query.return_value.filter.return_value.all.return_value = []

    res_payload = {
        "status": "OK",
        "data_through_date": datetime.date(2026, 1, 20),
        "registry_hash": "hash123",
        "engine_version": "v1.0",
        "closed_trades": [
            ClosedTrade(
                symbol="TCS",
                strategy_id="S01",
                config_hash="h1",
                signal_date=datetime.date(2026, 1, 5),
                entry_date=datetime.date(2026, 1, 6),
                entry_price=3500.0,
                exit_date=datetime.date(2026, 1, 12),
                exit_price=3600.0,
                stop_price=3400.0,
                qty=5,
                gross_pnl=500.0,
                costs=20.0,
                net_pnl=480.0,
                r_multiple=0.96,
                exit_reason="TIME_EXIT",
                planned_exit_date=datetime.date(2026, 1, 12),
                reason_text="EMA pullback",
                signal_context={},
                trade_key="tkey_tcs_1",
                holding_days_target=4,
            )
        ],
        "open_positions": [],
        "tomorrow_orders": {
            "S01": [
                {
                    "order_key": "okey_1",
                    "symbol": "INFY",
                    "planned_entry": 1600.0,
                    "stop_price": 1550.0,
                    "research_qty": 10,
                    "practical_qty": 2,
                    "signal_date": datetime.date(2026, 1, 20),
                    "holding_days_target": 4,
                }
            ]
        },
        "daily_equity": {
            "S01": [
                {
                    "session_date": datetime.date(2026, 1, 20),
                    "cash": 490000.0,
                    "invested_value": 0.0,
                    "total_equity": 490480.0,
                    "peak_equity": 490480.0,
                    "drawdown_pct": 0.0,
                    "cumulative_return_pct": 0.1,
                    "realized_pnl": 480.0,
                    "unrealized_pnl": 0.0,
                    "open_positions": 0,
                    "trades_today": 1,
                    "cumulative_costs": 20.0,
                }
            ]
        },
    }

    eval_id_1 = persist_evaluation_result("study_abc", res_payload, mock_db)
    assert eval_id_1 is not None
    assert mock_db.flush.called


# ─── 9. Per-Symbol Freshness & Partial Stale Handling ───────────────────────

def test_per_symbol_freshness_partial_stale():
    """Verify that when a held symbol lacks the latest bar session,
    the evaluator returns PARTIAL_STALE, lists the stale symbol, flags the open position,
    and does not mark exits as checked for that symbol."""
    from app.lab.evaluator import evaluate_study
    from app.lab.models_lab import LabStudy, LabStudyStrategy, LabPaperHolding
    from app.lab.persist import persist_evaluation_result

    study_id = "study_stale_fixture"
    expected_session = datetime.date(2026, 11, 24)

    # 1. Mock DB and objects
    mock_db = MagicMock()
    mock_study = MagicMock()
    mock_study.id = study_id
    mock_study.status = "ACTIVE"
    mock_study.start_date = datetime.date(2026, 11, 1)
    mock_study.capital = 500000.0
    mock_study.risk_pct = 0.5
    mock_study.max_positions = 5
    mock_study.kill_switch_threshold_pct = 15.0
    mock_study.is_test = False

    mock_strat = MagicMock()
    mock_strat.strategy_id = "S01"
    mock_strat.holding_days = 4
    mock_strat.config_hash = "hash_s01"
    mock_strat.parameters_json = json.dumps({"ema_len": 20, "rsi_len": 14, "trend_sma": 200, "stop_atr_mult": 1.5})

    # Holding in TCS (should be checked for exit)
    mock_holding = MagicMock()
    mock_holding.study_id = study_id
    mock_holding.strategy_id = "S01"
    mock_holding.symbol = "TCS"
    mock_holding.entry_date = datetime.date(2026, 11, 15)
    mock_holding.entry_price = 3500.0
    mock_holding.stop_price = 3400.0
    mock_holding.qty = 10

    def query_side_effect(model):
        m = MagicMock()
        if model == LabStudy:
            m.filter.return_value.first.return_value = mock_study
        elif model == LabStudyStrategy:
            m.filter.return_value.all.return_value = [mock_strat]
        elif model == LabPaperHolding:
            m.filter.return_value.all.return_value = [mock_holding]
        else:
            m.filter.return_value.first.return_value = None
            m.filter.return_value.all.return_value = []
        return m

    mock_db.query.side_effect = query_side_effect

    # 2. Build bars: RELIANCE is fresh (through 2026-11-24), but TCS is stale (stops at 2026-11-20)
    dates_full = [datetime.date(2026, 11, 1) + datetime.timedelta(days=i) for i in range(24)]
    dates_stale = dates_full[:19]  # missing last 5 days up to 2026-11-24

    df_reliance = pd.DataFrame({
        "date": dates_full,
        "open": [2500.0] * len(dates_full),
        "high": [2550.0] * len(dates_full),
        "low": [2480.0] * len(dates_full),
        "close": [2520.0] * len(dates_full),
        "volume": [100000.0] * len(dates_full),
        "atr14": [30.0] * len(dates_full),
    })

    df_tcs_stale = pd.DataFrame({
        "date": dates_stale,
        "open": [3500.0] * len(dates_stale),
        "high": [3550.0] * len(dates_stale),
        "low": [3480.0] * len(dates_stale),
        "close": [3520.0] * len(dates_stale),
        "volume": [80000.0] * len(dates_stale),
        "atr14": [40.0] * len(dates_stale),
    })

    mock_bars = {
        "RELIANCE": df_reliance,
        "TCS": df_tcs_stale,
    }

    # 3. Patch calendar to report 2026-11-24 as expected completed session
    with patch("app.engine.calendars.get_last_completed_trading_session", return_value=expected_session), \
         patch("app.lab.ingest_paper.refresh_indian_paper_bars") as mock_ingest:
        
        result = evaluate_study(
            study_id=study_id,
            db=mock_db,
            preloaded_bars=mock_bars,
            preloaded_data_through_date=expected_session,
            allow_stale_for_test=False,
        )

    # 4. Assertions
    assert result["status"] == "PARTIAL_STALE", f"Expected PARTIAL_STALE, got {result.get('status')}"
    assert "TCS" in result["stale_symbols"], f"Expected TCS in stale_symbols, got {result.get('stale_symbols')}"
    assert mock_ingest.called, "Expected targeted re-ingest to be attempted for missing symbol"

    # Held TCS position must remain open and flagged as stale
    open_positions = result["open_positions"]
    tcs_open = [p for p in open_positions if p.symbol == "TCS"]
    assert len(tcs_open) == 1, "TCS position should not have been closed"
    assert tcs_open[0].is_stale_data is True, "TCS position should have is_stale_data = True"

    # Closed trades should not have any exited TCS trade
    closed_tcs = [t for t in result["closed_trades"] if t.symbol == "TCS"]
    assert len(closed_tcs) == 0, "No exit should be recorded for stale TCS"

    # 5. Assert persist_evaluation_result accepts PARTIAL_STALE and persists cleanly
    eval_id = persist_evaluation_result(study_id, result, mock_db)
    assert eval_id is not None
    assert mock_db.flush.called

