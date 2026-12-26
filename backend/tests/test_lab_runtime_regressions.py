"""Offline regression tests for the paper evaluation runtime path."""
import datetime as dt
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest
from fastapi import HTTPException

from app.engine import historical_ingestion as hi
from app.engine import research_loader as loader
from app.lab import evaluator, ingest_paper
from app.lab.models_lab import LabEvaluation, LabPaperDaily, LabPaperHolding, LabPaperTrade, LabStudy
from app.lab.persist import persist_evaluation_result
from app.api.routes_lab_paper import run_nightly_evaluation
from app.settings import settings


def _bars(dates, value=100.0):
    return pd.DataFrame({"date": dates, "open": value, "high": value + 2,
                         "low": value - 1, "close": value + 1, "volume": 100000,
                         "atr14": 3.0})


def _mock_ingestion(monkeypatch, latest):
    eng = hi.HistoricalIngestionEngine()
    eng.upstox, eng.angelone, eng.yfinance = (MagicMock(), MagicMock(), MagicMock())
    monkeypatch.setattr(hi, "get_last_completed_trading_session", lambda market: latest)
    monkeypatch.setattr(hi.time, "sleep", lambda *a: None)
    layer = SimpleNamespace(execute=lambda key, fn, **kwargs: fn())
    monkeypatch.setattr(hi, "request_layers", {key: layer for key in ("upstox", "angelone", "yfinance")})
    return eng


def test_short_refresh_accepts_fresh_upstox_primary(monkeypatch):
    latest = dt.date(2026, 12, 24)
    eng = _mock_ingestion(monkeypatch, latest)
    df = _bars([dt.date(2026, 12, 22), dt.date(2026, 12, 23), latest])
    eng.upstox.daily_bars.return_value = {"TCS": df}
    result, source, err = eng.fetch_historical_bars_for_symbol("TCS", "IN", target_sessions=20)
    assert err is None and source == "upstox" and len(result) == 3
    eng.angelone.daily_bars.assert_not_called()
    eng.yfinance.daily_bars.assert_not_called()
    assert hi.SOURCE_QUALITY_TIER["upstox"] == hi.SOURCE_QUALITY_TIER["angelone"]


def test_short_refresh_falls_back_on_stale_primary(monkeypatch):
    latest = dt.date(2026, 12, 24)
    eng = _mock_ingestion(monkeypatch, latest)
    eng.upstox.daily_bars.return_value = {"TCS": _bars([dt.date(2026, 12, 23)])}
    eng.angelone.daily_bars.return_value = {"TCS": _bars([latest])}
    result, source, err = eng.fetch_historical_bars_for_symbol("TCS", "IN", target_sessions=5)
    assert err is None and source == "angelone" and result["date"].max() == latest
    eng.yfinance.daily_bars.assert_not_called()


def test_refresh_reports_zero_data_and_recovers_failed_symbol(monkeypatch):
    db = MagicMock()
    engine = MagicMock()
    engine.fetch_historical_bars_for_symbol.return_value = (None, "none", "no data")
    monkeypatch.setattr(ingest_paper, "historical_ingestion_engine", engine)
    result = ingest_paper.refresh_indian_paper_bars(db, ["TCS"])
    assert result["status"] == "NO_DATA" and result["symbols_updated"] == 0
    engine.fetch_historical_bars_for_symbol.return_value = (_bars([dt.date(2026, 12, 24)]), "upstox", None)
    engine.batch_upsert_bars.side_effect = [RuntimeError("write failed"), 1]
    result = ingest_paper.refresh_indian_paper_bars(db, ["TCS", "INFY"])
    db.rollback.assert_called_once()
    assert result["status"] == "PARTIAL" and result["symbols_updated"] == 1


def test_partial_loader_does_not_poison_global_cache_or_claim_short_history(monkeypatch):
    latest = dt.date(2026, 12, 24)
    earlier = dt.date(2026, 12, 23)
    original = {"cached_at": dt.datetime.now(dt.timezone.utc), "bars_dict": {"OTHER": _bars([latest])}, "data_through_date": latest}
    monkeypatch.setattr(loader, "_paper_bars_cache", original)
    monkeypatch.setattr("app.engine.calendars.get_last_completed_trading_session", lambda market: latest)
    db = MagicMock()
    q = db.query.return_value
    q.join.return_value = q
    q.filter.return_value = q
    q.order_by.return_value = q
    def row(symbol, day):
        return SimpleNamespace(symbol=symbol, date=day, open=100, high=103, low=98, close=102, volume=1000,
                               split_adj_open=None, split_adj_high=None, split_adj_low=None, split_adj_close=None)
    q.all.return_value = [row("TCS", dt.date(2026, 12, 22)), row("TCS", earlier), row("INFY", latest)]
    result, through = loader.load_research_bars_for_paper(db=db, symbols=["TCS", "INFY"], min_history_bars=2)
    assert list(result) == ["TCS"] and through == earlier
    assert loader._paper_bars_cache is original


def _replay(monkeypatch):
    dates = list(pd.bdate_range("2026-01-01", periods=60).date)
    df = _bars(dates)
    # Scheduled time exit occurs at the open, before a later intraday stop touch.
    df.loc[53, "low"] = 90.0
    def signal(frame, params):
        return pd.Series([i in (50, 58) for i in range(len(frame))], index=frame.index)
    monkeypatch.setitem(evaluator.SIGNAL_FUNCTIONS, "S01", signal)
    db = MagicMock()
    args = dict(strategy_id="S01", config_hash="hash", holding_days=2, params={}, bars_dict={"TCS": df},
                study_id="runtime-test", study_start=dates[49], capital=100000.0, risk_pct=0.5,
                max_positions=5, kill_threshold=0.10, data_through_date=dates[-1], reason_text_template="test", db=db)
    result = evaluator._evaluate_strategy(**args)
    assert evaluator._evaluate_strategy(**args) == result
    db.query.assert_not_called()  # deterministic replay does not seed an end-of-period holding
    closed, opened, orders, daily = result
    assert len(closed) == 1 and len(opened) == 1 and not orders
    assert closed[0].entry_date == dates[51] and closed[0].exit_date == dates[53]
    assert closed[0].exit_reason == "TIME_EXIT"
    assert opened[0].entry_date == dates[59] and opened[0].strategy_id == "S01"
    rows = {row["session_date"]: row for row in daily}
    assert rows[dates[50]]["cash"] == 100000.0 and rows[dates[50]]["open_positions"] == 0
    assert rows[dates[58]]["open_positions"] == 0
    assert rows[dates[53]]["total_equity"] == pytest.approx(100000 + closed[0].net_pnl, abs=0.01)
    assert all(row["cash"] >= 0 for row in daily)
    return dates, result


def test_replay_uses_actual_entry_session_and_no_phantom_cash(monkeypatch):
    _replay(monkeypatch)


def test_holdings_and_daily_rows_idempotent_partial_stale_preserves_state(monkeypatch, mem_db):
    dates, (closed, opened, orders, daily) = _replay(monkeypatch)
    mem_db.add(LabStudy(id="runtime-test", name="offline regression", start_date=dates[49], strategies_json="[]", capital=100000, is_test=True))
    mem_db.flush()
    payload = {"status": "OK", "data_through_date": dates[-1], "closed_trades": closed,
               "open_positions": opened, "tomorrow_orders": {"S01": orders}, "daily_equity": {"S01": daily}}
    persist_evaluation_result("runtime-test", payload, mem_db)
    first = mem_db.query(LabPaperHolding).one()
    first_id, qty = first.id, first.qty
    assert first.strategy_id == "S01" and first.symbol == "TCS"
    persist_evaluation_result("runtime-test", payload, mem_db)
    assert mem_db.query(LabPaperHolding).one().id == first_id
    assert mem_db.query(LabPaperTrade).count() == 1
    assert mem_db.query(LabPaperDaily).count() == len(daily)
    incomplete = {"status": "PARTIAL_STALE", "data_through_date": dates[-1], "stale_symbols": ["TCS"]}
    persist_evaluation_result("runtime-test", incomplete, mem_db)
    assert mem_db.query(LabPaperHolding).one().qty == qty
    assert mem_db.query(LabPaperTrade).count() == 1
    assert mem_db.query(LabPaperDaily).count() == len(daily)
    assert mem_db.query(LabEvaluation).filter_by(status="PARTIAL_STALE").one().equity_row_count == 0


def test_nightly_no_active_real_studies_skips_ingestion(monkeypatch, mem_db):
    monkeypatch.setattr(settings, "lab_paper_enabled", True)
    refresh = MagicMock()
    monkeypatch.setattr(ingest_paper, "refresh_indian_paper_bars", refresh)
    mem_db.add(LabStudy(id="fixture", name="test-only", start_date=dt.date(2026, 12, 21), strategies_json="[]", is_test=True))
    mem_db.flush()
    result = run_nightly_evaluation(db=mem_db)
    assert result["status"] == "NO_ACTIVE_STUDIES" and result["successful"] == 0
    refresh.assert_not_called()
    with pytest.raises(HTTPException) as error:
        run_nightly_evaluation(db=mem_db, study_id="missing")
    assert error.value.status_code == 404


def test_nightly_stale_is_not_counted_as_success(monkeypatch, mem_db):
    monkeypatch.setattr(settings, "lab_paper_enabled", True)
    monkeypatch.setattr(ingest_paper, "refresh_indian_paper_bars", lambda db: {"status": "NO_DATA"})
    monkeypatch.setattr(loader, "load_research_bars_for_paper", lambda **kwargs: ({}, None))
    monkeypatch.setattr(evaluator, "evaluate_study", lambda **kwargs: {"status": "STALE_DATA", "reason": "no fresh data"})
    mem_db.add(LabStudy(id="active-study", name="offline regression", start_date=dt.date(2026, 12, 21), strategies_json="[]", is_test=False))
    mem_db.flush()
    result = run_nightly_evaluation(db=mem_db)
    assert result["status"] == "INCOMPLETE" and result["evaluated"] == 1 and result["successful"] == 0
    assert mem_db.query(LabEvaluation).filter_by(status="STALE_DATA").count() == 1



def test_replay_does_not_force_one_share_when_risk_budget_is_too_small(monkeypatch):
    dates = list(pd.bdate_range("2026-01-01", periods=55).date)
    df = _bars(dates)
    monkeypatch.setitem(evaluator.SIGNAL_FUNCTIONS, "S01", lambda frame, params: pd.Series([i == 50 for i in range(len(frame))]))
    closed, opened, orders, daily = evaluator._evaluate_strategy(
        strategy_id="S01", config_hash="hash", holding_days=2, params={}, bars_dict={"TCS": df},
        study_id="risk-test", study_start=dates[49], capital=1000.0, risk_pct=0.1,
        max_positions=5, kill_threshold=0.10, data_through_date=dates[-1], reason_text_template="test", db=MagicMock())
    assert not closed and not opened and not orders
    assert all(row["cash"] == 1000.0 for row in daily)



def test_nightly_same_session_success_skips_duplicate_fetch(monkeypatch, mem_db):
    monkeypatch.setattr(settings, "lab_paper_enabled", True)
    latest = dt.date(2026, 12, 24)
    monkeypatch.setattr("app.engine.calendars.get_last_completed_trading_session", lambda market: latest)
    refresh = MagicMock()
    monkeypatch.setattr(ingest_paper, "refresh_indian_paper_bars", refresh)
    mem_db.add(LabStudy(id="already-current", name="offline", start_date=latest, strategies_json="[]", is_test=False))
    mem_db.flush()
    mem_db.add(LabEvaluation(id="done", study_id="already-current", status="DONE", data_through_date=latest, equity_row_count=1))
    mem_db.flush()
    result = run_nightly_evaluation(db=mem_db)
    assert result["status"] == "OK" and result["successful"] == 1
    assert result["results"][0]["already_current"] is True
    refresh.assert_not_called()



def test_paper_job_readiness_is_read_only_and_excludes_test_studies(mem_db, monkeypatch):
    from app.api import routes_lab_paper as api
    from app.settings import settings

    monkeypatch.setattr(settings, "lab_paper_enabled", True)
    monkeypatch.setattr(settings, "forward_paper_trading_enabled", False)
    monkeypatch.setattr(api, "check_db_health", lambda: {"status": "HEALTHY", "schema": {"status": "READY"}})
    for sid, is_test in (("real-study", False), ("test-study", True)):
        mem_db.add(LabStudy(id=sid, name=sid, status="ACTIVE", start_date=dt.date(2026, 12, 28),
                            capital=17500, strategies_json="[]", is_test=is_test))
    mem_db.flush()
    assert api.get_job_readiness(None, mem_db)["active_studies"] == 1
    assert api.get_job_readiness("real-study", mem_db)["status"] == "READY"
    assert api.get_job_readiness("test-study", mem_db)["reason"] == "NO_ACTIVE_STUDIES"
    monkeypatch.setattr(settings, "forward_paper_trading_enabled", True)
    assert api.get_job_readiness(None, mem_db)["reason"] == "LEGACY_PAPER_ENABLED"
    monkeypatch.setattr(settings, "forward_paper_trading_enabled", False)
    monkeypatch.setattr(settings, "lab_paper_enabled", False)
    assert api.get_job_readiness(None, mem_db)["reason"] == "LAB_PAPER_DISABLED"
    monkeypatch.setattr(api, "check_db_health", lambda: {"status": "DEGRADED", "schema": {"status": "MIGRATIONS_REQUIRED"}})
    assert api.get_job_readiness(None, mem_db)["reason"] == "DATABASE_NOT_READY"
