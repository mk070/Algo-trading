"""Disconnected broker must never expose or persist demo values."""
from unittest.mock import MagicMock
import pytest
from fastapi import HTTPException
from app.api import routes_portfolio


def test_disconnected_portfolio_does_not_read_demo_data(monkeypatch, mem_db):
    provider = MagicMock()
    provider.kite.is_authenticated.return_value = False
    monkeypatch.setattr(routes_portfolio, "provider_manager", provider)
    result = routes_portfolio.get_portfolio_valuation()
    assert result["summary"]["is_authenticated"] is False
    assert result["summary"]["available_cash"] is None
    assert result["summary"]["total_invested"] is None
    assert result["holdings"] == []
    for call in (lambda: routes_portfolio.sync_portfolio_now(mem_db), routes_portfolio.get_holdings,
                 lambda: routes_portfolio.track_holding_as_swing("RELIANCE", routes_portfolio.TrackSwingRequest(initial_stop=5,target1=10),mem_db)):
        with pytest.raises(HTTPException) as err:
            call()
        assert err.value.status_code == 409
    provider.kite.holdings.assert_not_called()
    provider.kite.funds.assert_not_called()
