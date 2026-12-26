import datetime
from unittest.mock import MagicMock, patch

import pytest

from app.providers.manager import ProviderManager
from app.providers.upstox_provider import UpstoxProvider


@pytest.fixture(autouse=True)
def isolate_upstox_instrument_cache(tmp_path, monkeypatch):
    """Keep mocked provider tests independent of the local instrument cache."""
    monkeypatch.setattr("app.providers.upstox_provider.DATA_DIR", tmp_path)
    # Provider routing contracts must not depend on global TTL/circuit state
    # left behind by other tests. The request layer has its own unit tests.
    monkeypatch.setattr("app.providers.manager.request_layers", {})


def test_upstox_configuration_state():
    p_empty = UpstoxProvider(token="")
    assert not p_empty.is_configured()
    assert p_empty.health().status == "NOT_CONFIGURED"

    p_placeholder = UpstoxProvider(token="your_upstox_analytics_token")
    assert not p_placeholder.is_configured()

    p_valid = UpstoxProvider(token="eyJ_valid_analytics_token")
    assert p_valid.is_configured()
    assert p_valid.health().status == "HEALTHY"


def test_upstox_quotes_equity_and_index():
    provider = UpstoxProvider(token="test-analytics-token")
    provider.instrument_map = {"RELIANCE": "NSE_EQ|INE002A01018"}

    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "status": "success",
        "data": {
            "NSE_EQ:RELIANCE": {
                "instrument_token": "NSE_EQ|INE002A01018",
                "last_price": 2540.5,
                "volume": 1234567,
                "net_change": 20.5,
                "last_trade_time": "1700000000000",
                "ohlc": {"open": 2525.0, "high": 2550.0, "low": 2515.0, "close": 2520.0},
                "depth": {
                    "buy": [{"price": 2540.0, "quantity": 10}],
                    "sell": [{"price": 2541.0, "quantity": 12}],
                },
            },
            "NSE_INDEX:Nifty 50": {
                "instrument_token": "NSE_INDEX|Nifty 50",
                "last_price": 24150.25,
                "volume": 0,
                "net_change": 150.25,
                "ohlc": {"open": 24050.0, "high": 24200.0, "low": 24010.0, "close": 24000.0},
            },
        },
    }

    with patch("app.providers.upstox_provider.requests.get", return_value=mock_resp) as mock_get:
        quotes = provider.quotes(["RELIANCE", "^NSEI"], market="IN")

    mock_get.assert_called_once()
    assert "RELIANCE" in quotes
    assert quotes["RELIANCE"].price == 2540.5
    assert quotes["RELIANCE"].prev_close == 2520.0
    assert quotes["RELIANCE"].bid == 2540.0
    assert quotes["RELIANCE"].ask == 2541.0
    assert quotes["RELIANCE"].provider == "upstox"
    assert quotes["RELIANCE"].is_realtime is True

    assert "^NSEI" in quotes
    assert quotes["^NSEI"].price == 24150.25


def test_upstox_daily_bars():
    provider = UpstoxProvider(token="test-analytics-token")
    provider.instrument_map = {"TCS": "NSE_EQ|INE467B01029"}

    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "status": "success",
        "data": {
            "candles": [
                ["2026-12-11T00:00:00+05:30", 3900.0, 3950.0, 3880.0, 3940.0, 100000, 0],
                ["2026-12-10T00:00:00+05:30", 3860.0, 3910.0, 3850.0, 3900.0, 90000, 0],
            ]
        },
    }

    with patch("app.providers.upstox_provider.requests.get", return_value=mock_resp):
        bars = provider.daily_bars(
            ["TCS"],
            start=datetime.date(2026, 12, 1),
            end=datetime.date(2026, 12, 12),
            market="IN",
        )

    assert "TCS" in bars
    df = bars["TCS"]
    assert len(df) == 2
    assert list(df["date"]) == [datetime.date(2026, 12, 10), datetime.date(2026, 12, 11)]
    assert float(df.iloc[-1]["close"]) == 3940.0
    assert df.iloc[-1]["source"] == "upstox"


def test_provider_manager_uses_upstox_primary_and_angelone_fallback():
    pm = ProviderManager()
    pm.upstox = UpstoxProvider(token="")
    assert [p.name for p in pm.get_provider_chain("IN")] == ["angelone", "yfinance"]

    pm.upstox = UpstoxProvider(token="test-analytics-token")
    chain = pm.get_provider_chain("IN")
    assert [p.name for p in chain] == ["upstox", "angelone", "yfinance"]

    pm.upstox.instrument_map = {"INFY": "NSE_EQ|INE009A01021"}
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "status": "success",
        "data": {
            "NSE_EQ:INFY": {
                "instrument_token": "NSE_EQ|INE009A01021",
                "last_price": 1820.0,
                "last_trade_time": str(int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000)),
                "volume": 500000,
                "ohlc": {"open": 1800.0, "high": 1830.0, "low": 1795.0, "close": 1805.0},
            }
        },
    }

    with patch("app.providers.upstox_provider.requests.get", return_value=mock_resp):
        quotes = pm.get_quotes(["INFY"], market="IN")

    assert "INFY" in quotes
    assert quotes["INFY"].provider == "upstox"
    assert quotes["INFY"].price == 1820.0

    # If Upstox fails, it falls back to Angel One
    pm.upstox.quotes = MagicMock(side_effect=RuntimeError("Upstox unavailable"))
    pm.angelone = MagicMock()
    pm.angelone.name = "angelone"
    pm.yfinance = MagicMock()
    pm.yfinance.name = "yfinance"
    pm.angelone.quotes.return_value = {
        "TCS": quotes["INFY"].model_copy(update={"symbol": "TCS", "provider": "angelone", "source": "angelone", "price": 3950.0, "last_price": 3950.0})
    }
    fallback_quotes = pm.get_quotes(["TCS"], market="IN")
    assert "TCS" in fallback_quotes
    assert fallback_quotes["TCS"].provider == "angelone"
    assert fallback_quotes["TCS"].price == 3950.0
    assert fallback_quotes["TCS"].freshness.value == "FRESH"
    pm.yfinance.quotes.assert_not_called()
