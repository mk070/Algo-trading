"""Visible-quote metadata paths don't request market data for hidden records."""
import datetime as dt
from unittest.mock import MagicMock
from app.api import routes_positions, routes_portfolio, routes_watchlists
from app.models import Position, Watchlist, WatchlistItem


def test_metadata_watchlist_has_no_quotes_and_preserves_default(monkeypatch, mem_db):
    book = Watchlist(name="View-only test", market="IN", source="APP_MANUAL")
    mem_db.add(book)
    mem_db.flush()
    mem_db.add_all([WatchlistItem(watchlist_id=book.id, symbol=s, exchange="NSE", status="RESOLVED") for s in ("TCS","RELIANCE")])
    mem_db.commit()
    list_id = book.id
    monkeypatch.setattr(routes_watchlists,"is_market_open",lambda *_:True)
    provider=MagicMock()
    provider.get_quotes.return_value={}
    monkeypatch.setattr(routes_watchlists,"provider_manager",provider)
    metadata=routes_watchlists.get_watchlist_items(list_id,mem_db,include_quotes=False)
    assert len(metadata["items"])==2
    assert all(row["last_price"] is None and row["dist_trigger_pct"] is None for row in metadata["items"])
    provider.get_quotes.assert_not_called()
    routes_watchlists.get_watchlist_items(list_id,mem_db)
    provider.get_quotes.assert_called_once()


def test_manual_position_metadata_never_substitutes_entry_price(monkeypatch, mem_db):
    mem_db.add(Position(symbol="INFY", market="IN", entry_date=dt.date(2026,12,20), entry_price=1500,
                        qty=10,initial_qty=10,initial_stop=1400,active_stop=1400,target1=1700,status="OPEN"))
    mem_db.commit()
    provider=MagicMock()
    provider.get_quotes.return_value={}
    monkeypatch.setattr(routes_positions,"provider_manager",provider)
    rows=routes_positions.list_positions(market="IN",db=mem_db,include_quotes=False)
    assert rows[0]["entry_price"]==1500 and rows[0]["qty"]==10
    assert rows[0]["current_price"] is None and rows[0]["unrealized_pnl"] is None
    assert rows[0]["unrealized_pct"] is None and rows[0]["unrealized_r"] is None
    provider.get_quotes.assert_not_called()
    rows=routes_positions.list_positions(market="IN",db=mem_db)
    assert rows[0]["current_price"]==1500  # preexisting default contract retained
    provider.get_quotes.assert_called_once()


def test_holdings_metadata_keeps_broker_snapshot_no_independent_quote(monkeypatch):
    provider=MagicMock()
    provider.kite.is_authenticated.return_value=True
    provider.kite.holdings.return_value=[{"tradingsymbol":"TCS","exchange":"NSE","quantity":3,"average_price":100,"last_price":110,"pnl":30}]
    provider.kite.funds.return_value={"source":"kite_personal","available_cash":20}
    provider.get_quotes.return_value={}
    monkeypatch.setattr(routes_portfolio,"provider_manager",provider)
    data=routes_portfolio.get_portfolio_valuation(include_quotes=False)
    assert data["holdings"][0]["broker_reported"]["last_price"]==110
    assert data["holdings"][0]["calculated"]["last_price"] is None
    assert data["holdings"][0]["calculated"]["pnl"] is None
    assert data["summary"]["calculated_live_value"] is None
    assert data["summary"]["calculated_live_pnl"] is None
    provider.get_quotes.assert_not_called()
    normal=routes_portfolio.get_portfolio_valuation()
    assert normal["holdings"][0]["calculated"]["last_price"]==110
    provider.get_quotes.assert_called_once()
