"""Read-only chart history regression: fixtures only, no external provider calls."""
import datetime as dt
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.api import routes_system
from app.engine.chart_history import clear_chart_history_cache, load_chart_history
from app.main import app
from app.models import DailyBar, Instrument
from app.providers.base import Quote, QuoteFreshness
from app.providers.upstox_provider import UpstoxProvider

NOW = dt.datetime(2026, 12, 26, 12, tzinfo=dt.timezone.utc)


class Provider:
    name = "upstox"

    def __init__(self):
        self.calls = []
        self.fail = False
        self.malformed = False

    def chart_history_bars(self, symbol, unit, interval, start, end, *, current_session=False):
        self.calls.append((symbol, unit, interval, start, end, current_session))
        if self.fail:
            raise RuntimeError("fixture no data")
        if unit == "minutes":
            stamps = [pd.Timestamp("2026-12-24T09:15:00+05:30"), pd.Timestamp("2026-12-24T09:30:00+05:30")]
            return pd.DataFrame([dict(timestamp=d, open=100, high=103, low=99, close=101, volume=10,
                                      source=self.name) for d in stamps])
        dates = pd.date_range(start, end, freq="B").date
        rows = [dict(date=d, open=100, high=103, low=99, close=101, volume=10, source=self.name) for d in dates]
        if self.malformed and rows:
            rows[-1]["high"] = 1
            rows[-2]["source"] = "yfinance"
        return pd.DataFrame(rows)


class Alternative:
    name = "yfinance"

    def __init__(self):
        self.calls = []

    def daily_bars(self, symbols, start, end, market="IN"):
        self.calls.append((symbols, start, end, market))
        dates = pd.date_range(start, end, freq="B").date
        return {symbols[0]: pd.DataFrame([dict(date=d, open=200, high=203, low=199, close=201,
                                               volume=12, source=self.name) for d in dates])}


@pytest.fixture(autouse=True)
def empty_cache():
    clear_chart_history_cache()
    yield
    clear_chart_history_cache()


def manager(*providers):
    return SimpleNamespace(get_provider_chain=lambda market: list(providers))


def test_two_source_pinned_pages_are_bounded_nonoverlapping_and_keep_warmup():
    p = Provider()
    other = Alternative()
    m = manager(p, other)
    _, first, h = load_chart_history(m, symbol="RELIANCE", market="IN", tf="1d", n=600, now=NOW)
    assert len(first) == 600 and h["source"] == "upstox"
    assert dt.date.fromisoformat(first[-1]["time"]) - dt.date.fromisoformat(first[0]["time"]) > dt.timedelta(days=730)
    assert first[0]["sma200"] is not None  # history before visible page was only indicator warmup
    _, older, o = load_chart_history(m, symbol="RELIANCE", market="IN", tf="1d", n=600, now=NOW,
                                     before=dt.date.fromisoformat(h["next_before"]), history_source=h["source"])
    assert len(older) == 600 and o["source"] == h["source"] and o["price_basis"] == h["price_basis"]
    assert older[-1]["time"] < first[0]["time"]
    assert not other.calls
    assert len(p.calls) == 2
    assert all((call[4] - call[3]).days < 3653 for call in p.calls)


def test_pinned_provider_failure_does_not_switch_sources():
    p, other = Provider(), Alternative()
    p.fail = True
    _, data, h = load_chart_history(manager(p, other), symbol="RELIANCE", market="IN", tf="1d", n=600,
                                     before=dt.date(2020, 1, 1), history_source="upstox", now=NOW)
    assert not data and h["status"] == "UNAVAILABLE" and h["source"] == "upstox"
    assert not other.calls
    # A new chart may select a different provider, never mix inside one chart.
    _, data, h = load_chart_history(manager(p, other), symbol="RELIANCE", market="IN", tf="1d", n=600, now=NOW)
    assert data and h["source"] == "yfinance" and all(c["close"] == 201 for c in data)


def test_history_input_limits_and_invalid_rows():
    p = Provider()
    p.malformed = True
    m = manager(p)
    _, data, h = load_chart_history(m, symbol="RELIANCE", market="IN", tf="1d", n=999999, now=NOW)
    assert len(data) <= 1000 and h["page_size"] == 1000
    assert all(c["high"] >= max(c["close"], c["open"]) and c["close"] == 101 for c in data)
    with pytest.raises(ValueError):
        load_chart_history(m, symbol="RELIANCE", market="IN", tf="1d", n=600, now=NOW,
                           before=dt.date(2025, 1, 1))
    with pytest.raises(ValueError):
        load_chart_history(m, symbol="RELIANCE", market="IN", tf="15m", n=600, now=NOW,
                           before=dt.date(2025, 1, 1), history_source="upstox")
    _, data, h = load_chart_history(m, symbol="RELIANCE", market="IN", tf="1d", n=600, now=NOW,
                                    before=dt.date(2000, 1, 1), history_source="upstox")
    assert not data and h["status"] == "EXHAUSTED" and not h["has_more"]


def test_short_intraday_series_stays_intraday_and_never_fabricates_indicators():
    _, data, h = load_chart_history(manager(Provider()), symbol="RELIANCE", market="IN",
                                    tf="15m", n=500, now=NOW)
    assert len(data) == 2 and all(isinstance(c["time"], int) for c in data)
    assert not h["has_more"] and h["next_before"] is None
    assert data[0]["ema50"] is None


def add_bar(db, symbol, date, source, price):
    db.add(DailyBar(symbol=symbol, date=date, source=source, open=price, high=price+1,
                    low=price-1, close=price, adj_close=price, volume=100))
    db.flush()


def test_persisted_fallback_never_blends_sources_and_rejects_ambiguous_yahoo(mem_db):
    add_bar(mem_db, "RELIANCE", dt.date(2026,12,22), "angelone", 90)
    add_bar(mem_db, "RELIANCE", dt.date(2026,12,23), "upstox", 100)
    add_bar(mem_db, "RELIANCE", dt.date(2026,12,24), "yfinance", 999)
    _, bars, h = load_chart_history(manager(), symbol="RELIANCE", market="IN", tf="1d",
                                    n=600, db=mem_db, now=NOW)
    assert h["source"] == "persisted:upstox" and [b["close"] for b in bars] == [100]
    _, bars, h = load_chart_history(manager(), symbol="RELIANCE", market="US", tf="1d",
                                    n=600, db=mem_db, now=NOW)
    assert not bars and h["status"] == "UNAVAILABLE"
    mem_db.add(Instrument(symbol="RELIANCE", market="IN"))
    mem_db.flush()
    _, bars, h = load_chart_history(manager(), symbol="RELIANCE", market="IN", tf="1d",
                                    n=600, db=mem_db, now=NOW)
    assert h["source"] == "persisted:yfinance" and [b["close"] for b in bars] == [999]


def test_latest_quote_is_separate_old_page_skips_quote_and_overlay(monkeypatch):
    p = Provider()
    m = manager(p)
    calls = []
    def quotes(*args, **kwargs):
        calls.append(kwargs)
        assert kwargs.get("db") is None
        return {"RELIANCE": Quote(symbol="RELIANCE", market="IN", price=999, provider="angelone",
                                  exchange_ts=dt.datetime(2026,12,24,10,tzinfo=dt.timezone.utc),
                                  received_ts=NOW, freshness=QuoteFreshness.STALE)}
    m.get_quotes = quotes
    monkeypatch.setattr(routes_system, "provider_manager", m)
    client = TestClient(app)
    response = client.get("/api/bars/RELIANCE?market=IN&tf=1d&n=50")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["current_price"] == 999 and body["feed_status"] == "STALE"
    assert body["bars"][-1]["close"] == 101 and body["history"]["source"] == "upstox"
    older = client.get("/api/bars/RELIANCE", params={"market":"IN","tf":"1d","n":50,
                     "before":body["history"]["next_before"],"history_source":body["history"]["source"]})
    assert older.status_code == 200, older.text
    assert older.json()["strategy_overlay"] is None and older.json()["current_price"] is None
    assert len(calls) == 1
    assert client.get("/api/bars/NSE:RELIANCE?market=US").status_code == 422


def test_upstox_chart_history_calls_official_v3_endpoint(monkeypatch):
    provider = UpstoxProvider(token="fixture-local-token")
    monkeypatch.setattr(provider, "_ensure_instruments", lambda: None)
    monkeypatch.setattr(provider, "get_instrument_key", lambda symbol: "NSE_EQ|INE002A01018")
    calls = []
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {"status":"success","data":{"candles":[["2025-01-01T00:00:00+05:30",100,104,99,101,123,0]]}}
    def get(url, **kwargs):
        calls.append(url)
        return Response()
    monkeypatch.setattr("app.providers.upstox_provider.requests.get",get)
    frame = provider.chart_history_bars("RELIANCE","days",1,dt.date(2020,1,1),dt.date(2025,1,1))
    assert calls == ["https://api.upstox.com/v3/historical-candle/NSE_EQ%7CINE002A01018/days/1/2025-01-01/2020-01-01"]
    assert frame.iloc[0]["date"] == dt.date(2025,1,1)
    assert frame.iloc[0]["close"] == 101
