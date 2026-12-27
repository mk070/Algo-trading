"""Offline regressions: no provider traffic, credentials or orders."""
import datetime as dt
from types import SimpleNamespace
from fastapi.testclient import TestClient
from app.main import app
from app.models import Scan, Signal, Watchlist, WatchlistItem
from app.providers.base import Quote
from app.api import routes_system, routes_watchlists

UTC = dt.timezone.utc
STAMP = dt.datetime(2026, 12, 24, 9, 30, tzinfo=UTC)


def quote(symbol, **kwargs):
    return Quote(symbol=symbol, market="IN", source="fixture", price=100, exchange_ts=STAMP,
                 received_ts=STAMP, **kwargs)


def test_heatmap_null_change_unknown_coverage_and_sources(monkeypatch):
    stocks = [SimpleNamespace(symbol=s, name=s, sector=sector, industry="Fixture") for s, sector in
              [("UP", "Tech"), ("MISS", "Tech"), ("FLAT", "Tech"), ("DOWN", "Tech"), ("UNKNOWN", "Other")]]
    monkeypatch.setattr(routes_system, "is_market_open", lambda market: True)
    monkeypatch.setattr(routes_system.universe_manager, "load_universe", lambda market: stocks)
    monkeypatch.setattr(routes_system.provider_manager, "get_quotes", lambda *a, **k: {
        "UP": quote("UP", change_pct=2, day_volume=450),
        "FLAT": quote("FLAT", change_pct=0, day_volume=0),
        "DOWN": quote("DOWN", change_pct=-1, freshness="DELAYED", realtime=False),
        "UNKNOWN": quote("UNKNOWN", open=80, change_pct=None),
    })
    result = TestClient(app).get("/api/heatmap?market=IN")
    assert result.status_code == 200
    data = result.json()
    assert (data["advancing"], data["declining"], data["unchanged"], data["unavailable"]) == (1, 1, 1, 2)
    assert data["known_changes"] == 3 and data["fresh_changes"] == 2
    tech, other = data["sectors"]
    assert tech["average_change_pct"] == 0.33 and tech["known_changes"] == 3
    assert other["average_change_pct"] is None and other["is_positive"] is None
    rows = {st["symbol"]: st for sector in data["sectors"] for st in sector["stocks"]}
    assert rows["MISS"]["price"] is None and rows["MISS"]["change_pct"] is None
    assert rows["UNKNOWN"]["change_pct"] is None and rows["UNKNOWN"]["price"] == 100
    assert rows["FLAT"]["change_pct"] == 0 and rows["FLAT"]["volume"] is None
    assert rows["UP"]["quote_source"] == "fixture" and rows["UP"]["exchange_ts"] == STAMP.isoformat()
    assert rows["DOWN"]["freshness"] == "DELAYED" and rows["DOWN"]["is_realtime"] is False


def test_heatmap_empty_universe_has_consistent_schema(monkeypatch):
    monkeypatch.setattr(routes_system.universe_manager, "load_universe", lambda market: [])
    def forbidden(*a, **k):
        raise AssertionError("No provider call for empty universe")
    monkeypatch.setattr(routes_system.provider_manager, "get_quotes", forbidden)
    data = TestClient(app).get("/api/heatmap?market=US").json()
    assert data["sectors"] == [] and data["total_stocks"] == data["known_changes"] == data["unavailable"] == 0


def test_watchlist_missing_quotes_blocked_and_historical_not_ready(mem_db, monkeypatch):
    latest = STAMP.date()
    monkeypatch.setattr(routes_watchlists, "get_last_completed_trading_session", lambda market: latest)
    monkeypatch.setattr(routes_watchlists, "is_market_open", lambda market: True)
    wl = Watchlist(name="Fixture", market="IN")
    mem_db.add(wl); mem_db.flush()
    scan = Scan(market="IN", session_date=latest, regime="Bullish")
    old_scan = Scan(market="IN", session_date=latest-dt.timedelta(days=1), regime="Bullish")
    mem_db.add_all([scan, old_scan]); mem_db.flush()
    for sym in ["MISSING", "BLOCK", "OLD", "VALID", "DELAY"]:
        mem_db.add(WatchlistItem(watchlist_id=wl.id, symbol=sym))
    def signal(sym, state, scan_id, age):
        return Signal(symbol=sym, market="IN", setup="VCP", state=state, scan_id=scan_id,
                      trigger=105, stop=90, entry_zone_high=106, target1=120, qty=1,
                      risk_amount=15, cost_estimate=1, cost_in_r=.1, rs_rank=.8, score=.9, atr=2,
                      created_at=STAMP-dt.timedelta(minutes=age), valid_until=latest+dt.timedelta(days=2), reasons_json='["Fixture detail"]')
    mem_db.add_all([signal("BLOCK", "VALID_SETUP", scan.id, 5), signal("BLOCK", "BLOCKED", scan.id, 0),
                   signal("OLD", "APPROACHING", old_scan.id, 2), signal("VALID", "VALID_SETUP", scan.id, 1),
                   signal("DELAY", "APPROACHING", scan.id, 0)])
    mem_db.flush()
    monkeypatch.setattr(routes_watchlists.provider_manager, "get_quotes", lambda *a, **k: {
        "BLOCK": quote("BLOCK", change_pct=None, open=95),
        "OLD": quote("OLD", change_pct=1),
        "VALID": quote("VALID", prev_close=100, day_volume=10),
        "DELAY": quote("DELAY", change_pct=2, freshness="DELAYED", realtime=False),
    })
    result = TestClient(app).get(f"/api/watchlists/{wl.id}/items")
    assert result.status_code == 200, result.text
    rows = {r["symbol"]:r for r in result.json()["items"]}
    missing=rows["MISSING"]
    assert missing["last_price"] is missing["day_change_pct"] is missing["day_volume"] is missing["rs_rank"] is None
    blocked=rows["BLOCK"]
    assert blocked["filter_category"] == "BLOCKED" and blocked["trigger"] is None and blocked["day_change_pct"] is None
    assert rows["OLD"]["filter_category"] == "NO_SETUP" and rows["OLD"]["trigger"] is None and rows["OLD"]["signal_freshness"] == "HISTORICAL"
    assert rows["VALID"]["filter_category"] == "VALID_SETUP" and rows["VALID"]["day_change_pct"] == 0 and rows["VALID"]["day_volume"] == 10
    assert rows["VALID"]["quote_source"] == "fixture" and rows["VALID"]["exchange_ts"] == STAMP.isoformat()
    assert rows["DELAY"]["filter_category"] == "VALID_SETUP" and rows["DELAY"]["dist_trigger_pct"] is None
