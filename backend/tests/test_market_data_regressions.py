"""Offline market-data regressions. No live broker calls or database writes."""
import datetime
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
import requests

from app.providers.angelone_provider import AngelOneProvider
from app.providers.base import IneligibleQuoteError, Quote, QuoteFreshness
from app.providers.manager import ProviderManager
from app.providers.request_layer import CircuitBreakerOpenError, ProviderRateLimitError, ProviderRequestLayer
from app.providers.upstox_provider import UpstoxProvider
from app.providers.yfinance_provider import YFinanceProvider


@pytest.fixture(autouse=True)
def isolated_instrument_cache(tmp_path, monkeypatch):
    monkeypatch.setattr("app.providers.upstox_provider.DATA_DIR", tmp_path)
    monkeypatch.setattr("app.providers.angelone_provider.DATA_DIR", tmp_path)
    monkeypatch.setattr(AngelOneProvider, "_next_call", {})
    monkeypatch.setattr(AngelOneProvider, "_rate_limited_until", 0.0)


def make_quote(provider, *, age=0, freshness=QuoteFreshness.FRESH, realtime=True):
    now = datetime.datetime.now(datetime.timezone.utc)
    return Quote(symbol="TCS", price=100, provider=provider, exchange_ts=now-datetime.timedelta(seconds=age), received_ts=now, freshness=freshness, realtime=realtime)


def make_provider(name, quote):
    provider = MagicMock()
    provider.name = name
    provider.quotes.return_value = {"TCS": quote}
    return provider


def test_stale_primary_does_not_block_fresh_fallback():
    pm = ProviderManager()
    primary = make_provider("test_primary", make_quote("test_primary", age=60))
    fallback = make_provider("test_fallback", make_quote("test_fallback"))
    with patch.object(pm, "get_provider_chain", return_value=[primary, fallback]):
        quotes = pm.get_decision_quotes(["TCS"])
    assert quotes["TCS"].provider == "test_fallback"
    fallback.quotes.assert_called_once()


def test_unavailable_receipt_timestamp_is_not_promoted_by_manager():
    pm = ProviderManager()
    primary = make_provider("test_primary", make_quote("test_primary", freshness=QuoteFreshness.UNAVAILABLE))
    delayed = make_provider("test_delayed", make_quote("test_delayed", freshness=QuoteFreshness.DELAYED, realtime=False))
    with patch.object(pm, "get_provider_chain", return_value=[primary, delayed]):
        quotes = pm.get_quotes(["TCS"])
    assert quotes["TCS"].provider == "test_delayed"
    assert quotes["TCS"].freshness == QuoteFreshness.DELAYED
    with pytest.raises(IneligibleQuoteError):
        quotes["TCS"].to_decision_quote()


def test_database_delayed_quote_does_not_block_fresh_provider():
    pm = ProviderManager()
    db = MagicMock()
    row = MagicMock()
    row.symbol, row.market, row.price, row.provider = "TCS", "IN", 100.0, "yfinance"
    row.exchange_ts = row.received_ts = datetime.datetime.now(datetime.timezone.utc)
    row.realtime, row.freshness, row.day_volume = False, "DELAYED", 0.0
    row.open = row.high = row.low = row.close = 100.0
    db.query.return_value.filter.return_value.all.return_value = [row]
    fallback = make_provider("test_fallback", make_quote("test_fallback"))
    with patch.object(pm, "get_provider_chain", return_value=[fallback]), patch.object(pm, "save_latest_quotes_to_db"):
        q = pm.get_decision_quotes(["TCS"], db=db)["TCS"]
    assert q.provider == "test_fallback"


def test_upstox_timestamp_absent_is_not_a_decision_quote():
    provider = UpstoxProvider(token="test")
    provider.instrument_map = {"TCS": "NSE_EQ|TEST"}
    resp = MagicMock()
    resp.json.return_value = {"data": {"TCS": {"instrument_token":"NSE_EQ|TEST", "last_price":100}}}
    with patch("app.providers.upstox_provider.requests.get", return_value=resp):
        q = provider.quotes(["TCS"])["TCS"]
    assert q.freshness == QuoteFreshness.UNAVAILABLE
    with pytest.raises(IneligibleQuoteError):
        q.to_decision_quote()


def test_upstox_explicit_bse_equity_not_mapped_to_nse():
    provider = UpstoxProvider(token="test")
    provider.instrument_map = {"TCS": "NSE_EQ|TEST"}
    assert provider.get_instrument_key("BSE:TCS") is None
    assert provider.get_instrument_key("TCS.BO") is None
    assert provider.get_instrument_key("TCS.NS") == "NSE_EQ|TEST"


def test_angelone_legacy_exchange_collision_does_not_pass_wrong_token():
    provider = AngelOneProvider()
    provider.instrument_map = {"TCS":{"token":"bse-token", "exch_seg":"BSE"}}
    assert provider.get_token("TCS") == "11536"  # verified NSE fallback, not BSE cache
    assert provider.get_token("BSE:TCS") == "bse-token"
    provider.instrument_map["NSE:TCS"] = {"token":"nse-token", "exch_seg":"NSE"}
    assert provider.get_token("TCS") == "nse-token"


def test_angelone_payload_rate_limit_stops_additional_calls():
    first = MagicMock(return_value={"status": False, "message": "Too many requests"})
    with pytest.raises(ProviderRateLimitError):
        AngelOneProvider._paced_api_call("historical", 0.55, first)
    second = MagicMock()
    with pytest.raises(ProviderRateLimitError):
        AngelOneProvider._paced_api_call("historical", 0.55, second)
    second.assert_not_called()


def test_provider_layer_honors_http_retry_after_without_retrying():
    layer = ProviderRequestLayer("test", cooldown_sec=1)
    response = requests.Response()
    response.status_code = 429
    response.headers["Retry-After"] = "120"
    fetch = MagicMock(side_effect=requests.HTTPError("rate limit", response=response))
    with pytest.raises(ProviderRateLimitError):
        layer.execute("k", fetch, max_retries=2)
    fetch.assert_called_once()
    with pytest.raises(CircuitBreakerOpenError):
        layer.execute("other", fetch, max_retries=2)
    assert fetch.call_count == 1
    assert layer.get_metrics()["success_rate"] == 0


def test_yfinance_daily_end_contract_is_inclusive_and_original_symbol_preserved():
    provider = YFinanceProvider()
    data = pd.DataFrame({"Open":[100],"High":[101],"Low":[99],"Close":[100],"Volume":[10]}, index=pd.DatetimeIndex(["2026-12-24"], name="Date"))
    with patch("app.providers.yfinance_provider.yf.download", return_value=data) as download:
        bars = provider.daily_bars(["TCS.NS"], datetime.date(2026,12,20), datetime.date(2026,12,24))
    assert download.call_args.kwargs["end"] == "2026-12-25"
    assert "TCS.NS" in bars
    assert provider._normalize_symbol("BSE:TCS") == "TCS.BO"


def test_yfinance_does_not_fabricate_price_when_quotes_fail():
    with patch("app.providers.yfinance_provider.yf.Ticker", side_effect=RuntimeError("unavailable")):
        assert YFinanceProvider().quotes(["TCS"]) == {}


def test_smartapi_sdk_raw_headers_and_auth_response_never_reach_handlers(caplog):
    from types import SimpleNamespace
    from app.providers.angelone_provider import _guard_sdk_logging
    original_file_and_stream_logger = MagicMock()
    sdk = SimpleNamespace(logger=original_file_and_stream_logger, log=original_file_and_stream_logger)
    _guard_sdk_logging(sdk)
    with caplog.at_level("DEBUG"):
        sdk.logger.error("Too many requests. Headers: {'Authorization': 'Bearer secret-jwt', 'X-PrivateKey': 'secret-key'}, Request: {'password': 'secret-pin', 'totp': '987654'}", exc_info=True)
        sdk.log.debug("Response: %s", {"jwtToken": "secret-response", "refreshToken": "secret-refresh"})
        sdk.logger.error("Symbol token not found in scrip master; X-PrivateKey=another-secret")
    assert not original_file_and_stream_logger.mock_calls
    assert "rate limited" in caplog.text
    assert "instrument token mismatch" in caplog.text
    for secret in ("secret-jwt", "secret-key", "secret-pin", "987654", "secret-response", "secret-refresh", "another-secret"):
        assert secret not in caplog.text


def test_official_stale_last_trade_preferred_to_delayed_yahoo_but_not_tradeable():
    pm = ProviderManager()
    primary = make_provider("upstox", make_quote("upstox", age=3600))
    delayed = make_provider("yfinance", make_quote("yfinance", freshness=QuoteFreshness.DELAYED, realtime=False))
    with patch.object(pm, "get_provider_chain", return_value=[primary, delayed]):
        q = pm.get_quotes(["TCS"])["TCS"]
    assert q.provider == "upstox"
    assert q.freshness == QuoteFreshness.STALE
    delayed.quotes.assert_not_called()
    with pytest.raises(IneligibleQuoteError):
        q.to_decision_quote()


def test_upstox_v3_previous_close_and_no_receipt_time_promotion():
    p = UpstoxProvider(token="test")
    p.instrument_map = {"TCS": "NSE_EQ|TEST"}
    now = datetime.datetime.now(datetime.timezone.utc)
    response = MagicMock()
    response.json.return_value = {"data": {"NSE_EQ:TCS": {
        "instrument_token": "NSE_EQ|TEST", "last_price": 98,
        "timestamp": now.isoformat(), "last_trade_time": str(int((now-datetime.timedelta(days=1)).timestamp()*1000)),
        "prev_close_price": 100, "net_change": -2, "ohlc": {"close": 98}}}}
    with patch("app.providers.upstox_provider.requests.get", return_value=response) as request:
        q = p.quotes(["TCS"])["TCS"]
    assert "/v3/market-quote/quotes" in request.call_args.args[0]
    assert q.prev_close == 100 and q.close == 98 and q.change_pct == -2
    assert q.open is None and q.high is None and q.low is None
    assert q.freshness == QuoteFreshness.STALE
    del response.json.return_value["data"]["NSE_EQ:TCS"]["last_trade_time"]
    with patch("app.providers.upstox_provider.requests.get", return_value=response):
        assert p.quotes(["TCS"])["TCS"].freshness == QuoteFreshness.UNAVAILABLE


def test_angel_full_market_quotes_exact_identity_and_timestamp():
    p = AngelOneProvider()
    p.instrument_map = {"NSE:TCS": {"token":"42","exch_seg":"NSE"}, "BSE:TCS": {"token":"42","exch_seg":"BSE"}}
    p.smart_api = MagicMock()
    now = datetime.datetime.now(datetime.timezone.utc)
    p.smart_api.getMarketData.return_value = {"status":True,"data":{"fetched":[
        {"exchange":"NSE","symbolToken":"42","ltp":98,"netChange":-2,"exchTradeTime":now.isoformat(),"tradeVolume":123},
        {"exchange":"BSE","symbolToken":"42","ltp":101,"exchFeedTime":now.isoformat()},
        {"exchange":"NFO","symbolToken":"42","ltp":999,"exchTradeTime":now.isoformat()}
    ]}}
    with patch.object(p, "_ensure_session", return_value=True):
        quotes = p.quotes(["TCS","BSE:TCS"])
    p.smart_api.getMarketData.assert_called_once_with("FULL", {"NSE":["42"],"BSE":["42"]})
    assert quotes["TCS"].price == 98 and quotes["TCS"].prev_close == 100
    assert quotes["TCS"].day_volume == 123 and quotes["TCS"].freshness == QuoteFreshness.FRESH
    assert quotes["BSE:TCS"].price == 101
    assert quotes["BSE:TCS"].freshness == QuoteFreshness.UNAVAILABLE
