"""Closed-market display uses only stored observations and releases live DB transactions."""
import datetime as dt
from types import SimpleNamespace

from fastapi.testclient import TestClient
from app.api import routes_system, routes_watchlists
from app.engine import heatmap_snapshot
from app.main import app
from app.models import DailyBar, Instrument, LatestQuote, Watchlist, WatchlistItem
from app.providers.base import Quote

DAY = dt.date(2026, 12, 24)
PRIOR = dt.date(2026, 12, 23)
STAMP = dt.datetime(2026, 12, 24, 9, 30, tzinfo=dt.timezone.utc)


def bar(sym, day, close, source="upstox", adjustment=None):
    return DailyBar(symbol=sym,date=day,open=close,high=close+1,low=close-1,close=close,
                    adj_close=close,volume=500,source=source,is_split_adjusted=adjustment is not None,
                    split_adj_close=adjustment)


def forbidden(*args, **kwargs):
    raise AssertionError("Closed snapshot must not invoke a provider")


def test_closed_nse_pairs_are_exact_bounded_and_historical(mem_db, monkeypatch):
    symbols = ["PAIR", "SOURCECHANGE", "SPLIT", "OLD", "QUOTE", "MISSING", "YAHOO", "AMBIG", "INVALID"]
    stocks = [SimpleNamespace(symbol=s,name=s,sector="Technology",industry="fixture") for s in symbols]
    monkeypatch.setattr(routes_system.universe_manager,"load_universe",lambda market: stocks)
    monkeypatch.setattr(routes_system,"is_market_open",lambda market: False)
    monkeypatch.setattr(routes_system.provider_manager,"get_quotes",forbidden)
    monkeypatch.setattr(heatmap_snapshot,"get_last_completed_trading_session",lambda market, now: DAY)
    mem_db.add_all([
        bar("PAIR", PRIOR, 100),bar("PAIR", DAY, 110),
        bar("SOURCECHANGE", PRIOR, 50, "angelone"),bar("SOURCECHANGE", DAY, 55),
        bar("SPLIT", PRIOR, 100, adjustment=50),bar("SPLIT", DAY, 51, adjustment=51),
        bar("OLD", PRIOR, 90),bar("OLD", DAY+dt.timedelta(days=1), 999),
        bar("YAHOO", PRIOR, 200, "yfinance"),bar("YAHOO", DAY, 190, "yfinance"),
        bar("AMBIG", PRIOR, 100, "yfinance"),bar("AMBIG", DAY, 200, "yfinance"),
        bar("INVALID", DAY, -5),Instrument(symbol="YAHOO", market="IN"),
        Instrument(symbol="AMBIG", market="IN"),Instrument(symbol="AMBIG", market="US"),
        LatestQuote(symbol="QUOTE", market="IN", provider="upstox", price=123, exchange_ts=STAMP,
                    received_ts=STAMP, freshness="STALE", realtime=True, day_volume=0),
        LatestQuote(symbol="MISSING", market="US", provider="alpaca_iex", price=888, exchange_ts=STAMP,
                    received_ts=STAMP, freshness="STALE", realtime=True, day_volume=0),
    ]);mem_db.flush()
    response=TestClient(app).get("/api/heatmap?market=IN")
    assert response.status_code==200,response.text
    data=response.json();rows={s["symbol"]:s for sec in data["sectors"] for s in sec["stocks"]}
    assert data["market_session_open"] is False and data["snapshot_session"]==DAY.isoformat()
    assert data["snapshot_kind"]=="COMPLETED_SESSION_HISTORY" and data["fresh_changes"]==0
    assert data["known_changes"]==2 and data["advancing"]==data["declining"]==1
    assert rows["PAIR"]["price"]==110 and rows["PAIR"]["change_pct"]==10 and rows["PAIR"]["exchange_ts"] is None
    assert rows["PAIR"]["data_session"]==DAY.isoformat() and rows["PAIR"]["is_realtime"] is False
    assert rows["YAHOO"]["change_pct"]==-5
    for sym in ("SOURCECHANGE","SPLIT","OLD","QUOTE","MISSING","AMBIG","INVALID"):
        assert rows[sym]["change_pct"] is None
    assert rows["OLD"]["price"]==90 and rows["OLD"]["data_session"]==PRIOR.isoformat()
    assert rows["QUOTE"]["price"]==123 and rows["QUOTE"]["observation_type"]=="STORED_QUOTE"
    assert rows["QUOTE"]["exchange_ts"]==STAMP.isoformat()
    for sym in ("MISSING","AMBIG","INVALID"):
        assert rows[sym]["price"] is None


def test_live_heatmap_provider_runs_without_db_and_busy_falls_back(mem_db,monkeypatch):
    stock=SimpleNamespace(symbol="PAIR",name="PAIR",sector="Technology",industry="fixture")
    monkeypatch.setattr(routes_system.universe_manager,"load_universe",lambda market:[stock])
    monkeypatch.setattr(routes_system,"is_market_open",lambda market:True)
    monkeypatch.setattr(heatmap_snapshot,"get_last_completed_trading_session",lambda market,now:DAY)
    mem_db.add_all([bar("PAIR",PRIOR,100),bar("PAIR",DAY,101)]);mem_db.flush()
    def provider(symbols,market,db):
        assert db is None
        return {"PAIR":Quote(symbol="PAIR",market="IN",source="upstox",price=101,change_pct=1,exchange_ts=STAMP,received_ts=STAMP)}
    monkeypatch.setattr(routes_system.provider_manager,"get_quotes",provider)
    client=TestClient(app);data=client.get("/api/heatmap?market=IN").json()
    assert data["snapshot_kind"]=="MARKET_QUOTES" and data["known_changes"]==1
    lock=routes_system._heatmap_live_locks["IN"];assert lock.acquire(blocking=False)
    monkeypatch.setattr(routes_system.provider_manager,"get_quotes",forbidden)
    try:
        data=client.get("/api/heatmap?market=IN").json()
        assert data["snapshot_kind"]=="COMPLETED_SESSION_HISTORY" and data["fresh_changes"]==0
        assert data["market_session_open"] is True and data["known_changes"]==1
    finally:
        lock.release()


def test_watchlist_closed_snapshot_and_live_db_connection_released(mem_db,monkeypatch):
    wl=Watchlist(name="Display",market="IN");mem_db.add(wl);mem_db.flush();wl_id=wl.id
    mem_db.add_all([WatchlistItem(watchlist_id=wl_id,symbol="PAIR"),bar("PAIR",PRIOR,100),bar("PAIR",DAY,101)]);mem_db.flush()
    monkeypatch.setattr(heatmap_snapshot,"get_last_completed_trading_session",lambda market,now:DAY)
    monkeypatch.setattr(routes_watchlists,"get_last_completed_trading_session",lambda market:DAY)
    monkeypatch.setattr(routes_watchlists,"is_market_open",lambda market:False)
    monkeypatch.setattr(routes_watchlists.provider_manager,"get_quotes",forbidden)
    client=TestClient(app);response=client.get(f"/api/watchlists/{wl_id}/items")
    assert response.status_code==200,response.text
    item=response.json()["items"][0];assert item["last_price"]==101 and item["data_session"]==DAY.isoformat()
    assert item["day_change_pct"]==1 and item["is_realtime"] is False
    monkeypatch.setattr(routes_watchlists,"is_market_open",lambda market:True)
    def provider(symbols,market,db):
        assert db is None and not mem_db.in_transaction()
        return {"PAIR":Quote(symbol="PAIR",market="IN",source="upstox",price=102,change_pct=2,exchange_ts=STAMP,received_ts=STAMP)}
    monkeypatch.setattr(routes_watchlists.provider_manager,"get_quotes",provider)
    response=client.get(f"/api/watchlists/{wl_id}/items")
    assert response.status_code==200,response.text
    assert response.json()["items"][0]["last_price"]==102
