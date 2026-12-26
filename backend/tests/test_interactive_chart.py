import datetime
import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import Signal, Scan


@pytest.fixture
def client():
    return TestClient(app)


def test_chart_daily_bars_endpoint(client):
    """Test /api/bars/{symbol} returns daily bars and technical indicators."""
    resp = client.get("/api/bars/RELIANCE?market=IN&tf=1d")
    assert resp.status_code == 200
    data = resp.json()

    assert data["symbol"] == "RELIANCE"
    assert data["market"] == "IN"
    assert data["timeframe"] == "1d"
    assert "feed_status" in data
    assert "provider" in data
    assert len(data["bars"]) > 0

    latest_bar = data["bars"][-1]
    assert "time" in latest_bar
    assert "open" in latest_bar
    assert "high" in latest_bar
    assert "low" in latest_bar
    assert "close" in latest_bar
    assert "volume" in latest_bar
    # Moving Averages & Oscillators
    assert "ema20" in latest_bar
    assert "ema50" in latest_bar
    assert "sma50" in latest_bar
    assert "sma150" in latest_bar
    assert "sma200" in latest_bar
    assert "rsi14" in latest_bar
    assert "atr14" in latest_bar


def test_chart_intraday_15m_bars_endpoint(client):
    """Test /api/bars/{symbol} with 15m timeframe returns intraday candles."""
    resp = client.get("/api/bars/RELIANCE?market=IN&tf=15m")
    assert resp.status_code == 200
    data = resp.json()

    assert data["symbol"] == "RELIANCE"
    assert data["timeframe"] == "15m"
    assert len(data["bars"]) > 0

    latest_bar = data["bars"][-1]
    # For intraday bars, time must be numeric Unix timestamp in seconds
    assert isinstance(latest_bar["time"], int)
    assert latest_bar["time"] > 1000000000


def test_chart_strategy_overlay(client, isolated_db_session):
    """Test that existing strategy output (VCP / Pullback, trigger, stop, target, trend template) is visualised."""
    test_sig = Signal(
        symbol="RELIANCE",
        market="IN",
        setup="VCP",
        trigger=1350.0,
        entry_zone_high=1365.0,
        stop=1280.0,
        target1=1490.0,
        qty=10,
        risk_amount=700.0,
        cost_estimate=13500.0,
        cost_in_r=0.05,
        rs_rank=0.88,
        score=92.5,
        atr=25.0,
        state="TRIGGERED_CONFIRMED",
        reasons_json='["Tight base consolidation of 20 sessions with depth 12.0%", "Support confirmed above 50 SMA with pivot at 1340.00"]',
    )
    isolated_db_session.add(test_sig)
    isolated_db_session.flush()

    resp = client.get("/api/bars/RELIANCE?market=IN&tf=1d")
    assert resp.status_code == 200
    data = resp.json()

    overlay = data.get("strategy_overlay")
    assert overlay is not None
    assert overlay["setup"] == "VCP"
    assert overlay["trigger"] == 1350.0
    assert overlay["entry_zone_high"] == 1365.0
    assert overlay["stop"] == 1280.0
    assert overlay["target1"] == 1490.0
    assert overlay["state"] == "TRIGGERED_CONFIRMED"
    assert len(overlay["reasons"]) == 2
    assert "trend_template" in overlay


def test_chart_us_market_bars(client):
    """Test US market bars fetching (e.g. AAPL) with indicators."""
    resp = client.get("/api/bars/AAPL?market=US&tf=1d")
    assert resp.status_code == 200
    data = resp.json()

    assert data["symbol"] == "AAPL"
    assert data["market"] == "US"
    assert len(data["bars"]) > 0
    assert data["bars"][-1]["close"] > 0


def test_monitoring_signal_cannot_expose_plan_levels(client, isolated_db_session):
    # Legacy monitoring records can have numeric placeholder levels. Never
    # surface those numbers as a buy/stop/target chart plan.
    sig=Signal(symbol="RELIANCE",market="IN",setup="MONITORING",trigger=2509.1,
               entry_zone_high=2509.1,stop=2336.91,target1=2853.48,qty=0,
               risk_amount=0,cost_estimate=0,cost_in_r=0,rs_rank=.2,score=0,
               atr=10,state="NO_SETUP",reasons_json='["No qualifying setup"]')
    isolated_db_session.add(sig);isolated_db_session.flush()
    response=client.get("/api/bars/RELIANCE?market=IN&tf=1d")
    assert response.status_code==200
    overlay=response.json()["strategy_overlay"]
    assert overlay["state"]=="NO_SETUP" and not overlay["levels_valid"]
    assert all(overlay[k] is None for k in ("trigger","entry_zone_high","stop","target1"))
    assert overlay["reasons"]==["No qualifying setup"]


def test_valid_plan_overlay_uses_recorded_scan_session(client, isolated_db_session):
    scan=Scan(market="IN",session_date=datetime.date(2026,12,24),regime="BULLISH")
    isolated_db_session.add(scan);isolated_db_session.flush()
    sig=Signal(scan_id=scan.id,symbol="RELIANCE",market="IN",setup="VCP",
               trigger=1220,entry_zone_high=1230,stop=1200,target1=1260,qty=4,
               risk_amount=80,cost_estimate=4880,cost_in_r=.05,rs_rank=.8,score=80,atr=10,
               state="VALID_SETUP",reasons_json='["Recorded qualification"]')
    isolated_db_session.add(sig);isolated_db_session.flush()
    response=client.get("/api/bars/RELIANCE?market=IN&tf=1d")
    assert response.status_code==200
    overlay=response.json()["strategy_overlay"]
    assert overlay["levels_valid"] and overlay["setup_session"]=="2026-12-24"
    assert overlay["trigger"]==1220 and overlay["target1"]==1260
