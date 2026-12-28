import datetime as dt
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
from app.main import app
from app.models import Instrument, FundamentalSnapshot, DailyBar
from app.engine.value_radar import value_radar_engine
from app.engine.fundamentals_engine import fundamentals_engine
from app.engine.calendars import get_expected_trading_days
from app.scheduler import jobs

def seed(db, symbol, **kwargs):
    db.add(Instrument(market="IN",symbol=symbol,active=True,sector="Technology",universe_tier="Small"))
    if kwargs:
        db.add(FundamentalSnapshot(symbol=symbol,market="IN",source="verified_fixture",
                                    as_of=dt.date(2026,12,1),completeness="PARTIAL",**kwargs))
    db.commit()

def snapshot(db, symbol, **extra):
    params=dict(pe=10.0,sector_median_pe=20.0,roce=20.0,profit_yoy=20.0,revenue_yoy=20.0)
    params.update(extra)
    seed(db,symbol,**params)

def test_inventory_empty_fundamentals_actual_endpoint(mem_db):
    seed(mem_db,"ALPHA")
    seed(mem_db,"BETA")
    mem_db.add(Instrument(symbol="ABCD",market="US",active=True))
    mem_db.commit()
    with patch.object(value_radar_engine,"_persisted_technical",wraps=value_radar_engine._persisted_technical) as technical:
        res=TestClient(app).get("/api/value-radar",params={"market":"IN"})
    assert res.status_code==200
    summary=res.json()["summary"]
    assert summary["inventory_count"]==2 and summary["evaluated_valuation"]==0
    assert summary["with_fundamentals"]==0 and summary["no_fundamentals"]==2
    assert summary["status"]=="NOT_EVALUATED" and summary["latest_snapshot_as_of"] is None
    assert all(summary["excluded_"+stage] is None and summary["passed_"+stage] is None for stage in ("valuation","quality","growth","stabilizing"))
    assert res.json()["ideas"]==[]
    # No symbols qualify; no SQL inside technical helper.
    assert technical.call_args.args[1]==[]

def test_missing_stage_does_not_become_rejection_or_pass(mem_db):
    snapshot(mem_db,"NO_GROWTH",profit_yoy=None)
    snapshot(mem_db,"NO_VALUATION",sector_median_pe=None)
    snapshot(mem_db,"EXPENSIVE",pe=40)
    snapshot(mem_db,"NO_BARS")
    result=value_radar_engine.evaluate_universe(db=mem_db)
    s=result["summary"]
    assert s["inventory_count"]==4 and s["with_fundamentals"]==4
    assert s["evaluated_valuation"]==3 and s["excluded_valuation"]==1 and s["unknown_valuation"]==1
    assert s["unknown_growth"]==1 and s["passed_growth"]==1
    assert s["unknown_stabilizing"]==1 and s["excluded_stabilizing"] is None
    assert result["ideas"]==[]

def test_genuine_completed_persisted_bars_only(mem_db, monkeypatch):
    completed=dt.date(2026,12,24)
    monkeypatch.setattr("app.engine.value_radar.get_last_completed_trading_session",lambda _: completed)
    days=get_expected_trading_days("IN",completed-dt.timedelta(days=400),completed)[-200:]
    assert len(days)==200
    for symbol, dates, source in (("FRESH",days,"upstox"),("STALE",days[:-1],"upstox"),("AMBIGUOUS",days,"yfinance")):
        snapshot(mem_db,symbol)
        for day in dates:
            mem_db.add(DailyBar(symbol=symbol,date=day,open=100,high=101,low=99,close=100,adj_close=100,volume=1000,source=source))
    mem_db.commit()
    res=value_radar_engine.evaluate_universe(db=mem_db)
    assert [r["symbol"] for r in res["ideas"]]==["FRESH"]
    assert res["summary"]["passed_stabilizing"]==1 and res["summary"]["unknown_stabilizing"]==2

def test_bank_pe_not_pb_and_absolute_margin_not_delta():
    lights=fundamentals_engine.evaluate_traffic_lights("BANK",{"pe":10,"sector_median_pe":20,"op_margin":25},sector="Banking")["lights"]
    d={l["metric"]:l["status"] for l in lights}
    assert d["Valuation: P/B vs sector median"]=="UNKNOWN"
    assert d["Operating margin change"]=="UNKNOWN"

def test_auto_source_unimplemented_no_db_or_loop():
    db=MagicMock()
    import pytest
    with pytest.raises(RuntimeError,match="not implemented"):
        jobs.job_refresh_fundamentals_weekly(db)
    assert db.mock_calls==[]
