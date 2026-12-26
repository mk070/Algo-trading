"""Offline regressions for frozen NSE identity and live-data source selection."""
import datetime as dt
import json

from app.engine import research_loader as loader
from app.models import DailyBar, Instrument


LATEST = dt.date(2026, 12, 24)
PREVIOUS = dt.date(2026, 12, 23)


def add_bar(db, symbol, date, source, *, invalid=False):
    db.add(DailyBar(symbol=symbol, date=date, source=source, open=100.0, high=105.0,
                    low=95.0, close=102.0, adj_close=102.0, volume=1000.0,
                    split_adj_close=0.0 if invalid else None))


def setup_window(monkeypatch):
    monkeypatch.setattr("app.engine.calendars.get_last_completed_trading_session", lambda _: LATEST)


def test_metadata_empty_does_not_hide_actual_nse_bars(mem_db, monkeypatch):
    setup_window(monkeypatch)
    add_bar(mem_db, "TCS", PREVIOUS, "angelone")
    add_bar(mem_db, "TCS", LATEST, "yfinance")
    add_bar(mem_db, "INFY", PREVIOUS, "upstox")
    add_bar(mem_db, "INFY", LATEST, "upstox")
    add_bar(mem_db, "AAPL", LATEST, "yfinance")
    add_bar(mem_db, "TMPV", LATEST, "angelone")  # not in frozen equity universe
    mem_db.commit()
    assert mem_db.query(Instrument).count() == 0
    result, through = loader.load_research_bars_for_paper(db=mem_db, symbols=["TCS", "INFY", "AAPL", "TMPV"], min_history_bars=2)
    assert set(result) == {"TCS", "INFY"}
    assert through == LATEST
    assert list(result["TCS"]["date"]) == [PREVIOUS, LATEST]


def test_yfinance_needs_market_identity_and_us_conflict_is_fail_closed(mem_db, monkeypatch):
    setup_window(monkeypatch)
    add_bar(mem_db, "TCS", LATEST, "angelone")
    add_bar(mem_db, "INFY", LATEST, "yfinance")
    add_bar(mem_db, "ITC", LATEST, "alpaca_iex")
    mem_db.add(Instrument(symbol="TCS", market="IN"))
    mem_db.add(Instrument(symbol="TCS", market="US"))  # symbol/date storage cannot disambiguate
    mem_db.commit()
    result, through = loader.load_research_bars_for_paper(db=mem_db, symbols=["TCS", "INFY", "ITC"], min_history_bars=1)
    assert result == {} and through is None
    mem_db.add(Instrument(symbol="INFY", market="IN"))
    mem_db.add(Instrument(symbol="INFY", market="IN"))  # no duplicate bar from joins
    mem_db.commit()
    result, through = loader.load_research_bars_for_paper(db=mem_db, symbols=["TCS", "INFY", "ITC"], min_history_bars=1)
    assert list(result) == ["INFY"] and len(result["INFY"]) == 1 and through == LATEST


def test_invalid_or_missing_latest_never_fabricates_freshness(mem_db, monkeypatch):
    setup_window(monkeypatch)
    add_bar(mem_db, "TATAMOTORS", PREVIOUS, "angelone")
    add_bar(mem_db, "TATAMOTORS", LATEST, "yfinance", invalid=True)
    add_bar(mem_db, "TMPV", LATEST, "upstox")
    mem_db.commit()
    bars, through = loader.load_research_bars_for_paper(db=mem_db, symbols=["TATAMOTORS", "TMPV"], min_history_bars=1)
    assert list(bars) == ["TATAMOTORS"] and through == PREVIOUS
    assert bars["TATAMOTORS"].iloc[-1]["date"] == PREVIOUS


def test_no_parquet_fallback_when_database_empty(mem_db, monkeypatch):
    setup_window(monkeypatch)
    def forbidden(*args, **kwargs):
        raise AssertionError("Never load frozen parquet for production forward evaluation")
    monkeypatch.setattr(loader.pd, "read_parquet", forbidden)
    assert loader.load_research_bars_for_paper(db=mem_db, symbols=["TCS"], min_history_bars=1) == ({}, None)


def test_frozen_universe_excludes_configured_us_ticker_collision(tmp_path, monkeypatch):
    universe = tmp_path / "universe"
    universe.mkdir()
    research = tmp_path / "research"
    research.mkdir()
    (universe / "research_universe_v1.csv").write_text("symbol,market,instrument_type\nTCS,IN,EQUITY\nINFY,IN,EQUITY\nOTHER,US,EQUITY\n", encoding="utf-8")
    (universe / "sp500.csv").write_text("symbol\nTCS\n", encoding="utf-8")
    (research / "research_snapshot_manifest.json").write_text(json.dumps({"symbols":["TCS","INFY","OTHER"]}), encoding="utf-8")
    monkeypatch.setattr(loader, "DATA_DIR", tmp_path)
    assert loader.get_indian_paper_universe_symbols() == ["INFY"]
    (research / "research_snapshot_manifest.json").unlink()
    assert loader.get_indian_paper_universe_symbols() == []
