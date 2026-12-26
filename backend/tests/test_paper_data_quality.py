"""Synthetic offline reproductions of NSE provider basis and holiday anomalies."""
import datetime as dt
import pandas as pd
from app.engine import research_loader as loader
from app.models import DailyBar
from app.lab.models_lab import LabStudy, LabStudyStrategy, LabPaperHolding, LabPaperTrade, LabTomorrowOrder
from app.lab.evaluator import evaluate_study

LATEST = dt.date(2026, 12, 24)

def test_nse_quality_filters_and_quarantines_without_deleting(mem_db, monkeypatch):
    monkeypatch.setattr("app.engine.calendars.get_last_completed_trading_session", lambda _: LATEST)
    symbols = loader.get_indian_paper_universe_symbols()
    assert len(symbols) == 70
    for sym in symbols:
        for date, close, source, vol in [
            (dt.date(2026,1,14), 100, "angelone", 1000),
            (dt.date(2026,1,15), 100, "yfinance", 0),
            (dt.date(2026,1,16), 100, "angelone", 1000),
            (dt.date(2026,2,1), 101, "upstox", 1000),
            (LATEST, {"VEDL":270, "TECHM":50, "TRENT":66}.get(sym, 102), "yfinance", 1000),
        ]:
            if sym == "TATAMOTORS" and date == LATEST:
                continue
            mem_db.add(DailyBar(symbol=sym, date=date, source=source, open=close, high=close+1,
                                low=close-1,close=close,volume=vol,adj_close=close))
    mem_db.commit()
    count = mem_db.query(DailyBar).count()
    bars, through = loader.load_research_bars_for_paper(db=mem_db, min_history_bars=2)
    assert through == LATEST
    assert len(bars) == 67
    assert bars.quality_report["fresh_symbols"] == 66
    assert set(bars.quality_report["quarantined"]) == {"VEDL","TECHM","TRENT"}
    assert bars.quality_report["zero_volume_rows"] == 70
    assert dt.date(2026,2,1) in set(bars["TCS"].date)
    assert dt.date(2026,1,15) not in set(bars["TCS"].date)
    assert mem_db.query(DailyBar).count() == count

def test_adjusted_basis_and_closed_session_not_mixed():
    row = dict(date=dt.date(2026,1,14),open=100,high=101,low=99,close=100,volume=100,source="upstox")
    bad = dict(row, split_adj_close=50)
    closed = dict(row, date=dt.date(2026,1,15))
    bars = loader._screen_indian_bars({"TCS":[row,closed], "VEDL":[bad]})
    assert list(bars) == ["TCS"]
    assert bars.quality_report["closed_session_rows"] == 1
    assert "adjusted/raw" in bars.quality_report["quarantined"]["VEDL"]

def test_quarantined_hold_and_trade_history_preserved(mem_db, monkeypatch):
    mem_db.add(LabStudy(id="quality", name="quality", start_date=LATEST, status="ACTIVE", strategies_json="[]", is_test=True))
    mem_db.add(LabStudyStrategy(study_id="quality",strategy_id="S01",holding_days=7,config_hash="frozen",parameters_json="{}"))
    mem_db.add(LabPaperHolding(study_id="quality",strategy_id="S01",symbol="VEDL",qty=1,entry_date=LATEST,entry_price=100,stop_price=95,avg_cost=100,invested_cost=100))
    mem_db.add(LabPaperTrade(study_id="quality",strategy_id="S01",symbol="TRENT",side="BUY",qty=1,exec_date=LATEST,fill_price=100,gross_turnover=100,net_cash_delta=-100))
    mem_db.add(LabTomorrowOrder(order_key="pending",study_id="quality",strategy_id="S01",config_hash="frozen",symbol="TECHM",signal_date=LATEST,planned_entry=100,status="PENDING"))
    mem_db.commit()
    bars = loader.PaperBars({"TCS":pd.DataFrame([dict(date=LATEST,open=100,high=101,low=99,close=100,volume=100)])},
                            quality_report={"quarantined":{"VEDL":"price basis", "TRENT":"price basis", "TECHM":"price basis"}})
    def forbidden(*args, **kwargs):
        raise AssertionError("must not evaluate or fabricate fills")
    monkeypatch.setattr("app.lab.evaluator._evaluate_strategy", forbidden)
    result = evaluate_study("quality",mem_db,preloaded_bars=bars,preloaded_data_through_date=LATEST)
    assert result["status"] == "PARTIAL_STALE"
    assert set(result["stale_symbols"]) == {"VEDL","TRENT","TECHM"}
    assert result["open_positions"][0].is_stale_data
    assert result["closed_trades"] == []
    assert mem_db.query(LabPaperHolding).count() == mem_db.query(LabPaperTrade).count() == mem_db.query(LabTomorrowOrder).count() == 1
