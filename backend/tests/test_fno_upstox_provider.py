"""Mocked read-only F&O provider tests; no broker or real database calls."""
import datetime as dt
from unittest.mock import MagicMock, patch

import requests

from app.fno import provider as p
from app.providers.request_layer import ProviderRequestLayer


NOW = dt.datetime(2026, 12, 28, 10, 31, tzinfo=p.IST).astimezone(p.UTC)
DAY = NOW.astimezone(p.IST).date()
FIRST = DAY - dt.timedelta(days=p.HISTORY_DAYS)
ATM_CALL, ATM_PUT = "NSE_FO|101", "NSE_FO|102"
NEXT_CALL, NEXT_PUT = "NSE_FO|103", "NSE_FO|104"
LATER_CALL, LATER_PUT = "NSE_FO|105", "NSE_FO|106"
HELD = "NSE_FO|107"


def metadata(key, option_type, strike, days=8, **kwargs):
    return {"instrument_key":key,"segment":"NSE_FO","exchange":"NSE","underlying_key":p.UNDERLYING_KEY,"underlying_type":"INDEX","underlying_symbol":"NIFTY","expiry":(DAY+dt.timedelta(days=days)).isoformat(),"instrument_type":option_type,"strike_price":strike,"lot_size":65,"minimum_lot":65,"tick_size":5.0,**kwargs}


def raw_book(key, timestamp=NOW, **kwargs):
    return {"instrument_token":key,"timestamp":timestamp.isoformat() if timestamp else None,"last_trade_time":str(int(NOW.timestamp()*1000)),"last_price":100.0,"volume":1000,"oi":2000,"depth":{"buy":[{"price":99.95,"quantity":65},{"price":99.9,"quantity":130},{"price":0,"quantity":0}],"sell":[{"price":100.05,"quantity":130},{"price":100.1,"quantity":65}]},**kwargs}


def spot_book(timestamp=NOW):
    return {"instrument_token":p.UNDERLYING_KEY,"timestamp":timestamp.isoformat() if timestamp else None,"last_price":25010.0}


def provider_fixture(*, stale_candles=False, stale_atm=False, market_state="NORMAL_OPEN", invalid_depth=False, stale_spot=False):
    provider = p.UpstoxFNOProvider(token="fake-token")
    expected = p._expected_slots(FIRST, DAY, NOW)
    assert len(expected) > p.MIN_WARMUP_BARS
    candles = [[x.isoformat(), 25000, 25020, 24995, 25010, 0, 0] for x in expected]
    historical = [x for x in candles if dt.datetime.fromisoformat(x[0]).astimezone(p.IST).date() < DAY]
    current = [x for x in candles if dt.datetime.fromisoformat(x[0]).astimezone(p.IST).date() == DAY]
    if stale_candles:
        current.pop()
    # The current forming bar must be filtered, even with plausible data.
    current.append([(expected[-1]+p.CANDLE_INTERVAL).isoformat(), 25000, 99999, 24995, 99998, 0, 0])
    contracts = [metadata(ATM_CALL,"CE",25000),metadata(ATM_PUT,"PE",25000),metadata(NEXT_CALL,"CE",25050),metadata(NEXT_PUT,"PE",25050),metadata(LATER_CALL,"CE",25000,15),metadata(LATER_PUT,"PE",25000,15),metadata(HELD,"CE",25200,2),metadata("NSE_FO|999","CE",25000,underlying_key="NSE_INDEX|Nifty Bank")]
    keys = [ATM_CALL,ATM_PUT,NEXT_CALL,NEXT_PUT,LATER_CALL,LATER_PUT,HELD]
    books = {key:raw_book(key) for key in keys}
    if stale_atm:
        books[ATM_CALL] = raw_book(ATM_CALL, None)
    if invalid_depth:
        books[ATM_PUT]["depth"]["sell"][0]["quantity"] = 0
    def api(path, params=None):
        if path == "/v2/market/status/NFO":
            return {"exchange":"NFO","status":market_state,"last_updated":int(NOW.timestamp()*1000)}
        if path.startswith("/v3/historical-candle/intraday/"):
            return {"candles":list(reversed(current))}
        if path.startswith("/v3/historical-candle/"):
            return {"candles":list(reversed(historical))}
        if path == "/v2/option/contract":
            return contracts
        if path == "/v2/market-quote/quotes":
            return {key:(spot_book(None if stale_spot else NOW) if key==p.UNDERLYING_KEY else books[key]) for key in params["instrument_key"].split(",") if key==p.UNDERLYING_KEY or key in books}
        raise AssertionError(path)
    provider._get = MagicMock(side_effect=api)
    return provider, expected


def test_ready_uses_completed_candles_fresh_depth_actual_lot_tick_and_nearest_pair():
    provider, expected = provider_fixture()
    result = provider.get_snapshot(NOW)
    assert result["status"] == "READY",result["reason"]
    assert result["market_open"] is True and result["underlying"] == "NIFTY"
    assert result["spot"] == 25010 and result["spot_timestamp"] == NOW.isoformat()
    assert len(result["completed_candles"]) >= p.MIN_WARMUP_BARS
    assert result["completed_candles"][-1]["timestamp"] == expected[-1].isoformat()
    assert all(row["close"] != 99998 for row in result["completed_candles"])
    assert {row["instrument_key"] for row in result["contracts"]} == {ATM_CALL,ATM_PUT}
    assert all(row["lot_size"] == 65 and row["tick_size"] == 0.05 and row["bid_size"] == 65 and row["ask_size"] == 130 and row["oi"]==2000 and row["dte"]==8 for row in result["contracts"])
    assert all(row["selection_eligible"] for row in result["contracts"])
    assert provider._get.call_count == 6
    # Next same-session call only re-fetches status/current bars/spot/full books.
    provider._get.reset_mock()
    assert provider.get_snapshot(NOW)["status"] == "READY"
    assert provider._get.call_count == 4


def test_closed_weekend_no_network_or_actionable_data():
    provider = p.UpstoxFNOProvider(token="fake")
    provider._get = MagicMock(side_effect=AssertionError("closed should not call broker"))
    result = provider.get_snapshot(dt.datetime(2026,12,26,10,30,tzinfo=p.IST),open_contract_keys=[HELD])
    assert result["status"] == "MARKET_CLOSED" and not result["market_open"]
    assert result["contracts"] == [] and result["completed_candles"] == []
    provider._get.assert_not_called()


def test_derivative_exchange_must_explicitly_be_open():
    provider,_ = provider_fixture(market_state="NORMAL_CLOSE")
    result=provider.get_snapshot(NOW)
    assert result["status"]=="MARKET_CLOSED" and not result["market_open"]
    provider._get.assert_called_once_with("/v2/market/status/NFO")


def test_missing_latest_completed_candle_returns_stale_but_valid_held_exit_quotes():
    provider,_=provider_fixture(stale_candles=True)
    result=provider.get_snapshot(NOW,open_contract_keys=[HELD])
    assert result["status"]=="STALE_DATA" and result["market_open"]
    assert result["completed_candles"]==[]
    assert len(result["contracts"])==1 and result["contracts"][0]["instrument_key"]==HELD
    assert not result["contracts"][0]["selection_eligible"]


def test_missing_atm_timestamp_no_roll_to_other_strike_or_expiry():
    provider,_=provider_fixture(stale_atm=True)
    result=provider.get_snapshot(NOW,open_contract_keys=[HELD])
    assert result["status"]=="STALE_DATA" and result["reason"]=="NO_FRESH_PAIRED_NEAR_ATM_QUOTES"
    assert {row["instrument_key"] for row in result["contracts"]}=={HELD}
    assert all(not row["selection_eligible"] for row in result["contracts"])


def test_no_fake_fill_for_missing_open_contract():
    provider,_=provider_fixture()
    unknown="NSE_FO|777777"
    result=provider.get_snapshot(NOW,instrument_keys=[HELD,unknown])
    assert result["status"]=="DATA_UNAVAILABLE"
    assert result["missing_contract_keys"]==[unknown]
    assert {row["instrument_key"] for row in result["contracts"]}=={HELD}
    assert all(not row["selection_eligible"] for row in result["contracts"])


def test_bad_depth_never_certifies_entry_from_other_contract():
    provider,_=provider_fixture(invalid_depth=True)
    result=provider.get_snapshot(NOW)
    assert result["status"]=="DATA_UNAVAILABLE"
    assert not result["contracts"]


def test_stale_underlying_spot_with_valid_held_book_is_exit_only():
    provider,_=provider_fixture(stale_spot=True)
    result=provider.get_snapshot(NOW,open_contract_keys=[HELD])
    assert result["status"]=="STALE_DATA" and result["spot"] is None
    assert len(result["contracts"])==1 and result["contracts"][0]["instrument_key"]==HELD
    assert not result["contracts"][0]["selection_eligible"]


def test_ready_can_include_outside_dte_held_contract_for_exit_only():
    provider,_=provider_fixture()
    result=provider.get_snapshot(NOW,open_contract_keys=[HELD])
    assert result["status"]=="READY",result["reason"]
    assert {row["instrument_key"] for row in result["contracts"]}=={ATM_CALL,ATM_PUT,HELD}
    assert next(row for row in result["contracts"] if row["instrument_key"]==HELD)["selection_eligible"] is False


def test_rate_limit_fails_closed_without_retry_or_secret_exposure(monkeypatch):
    monkeypatch.setitem(p.request_layers,"upstox",ProviderRequestLayer("mock-fno",cooldown_sec=60))
    response=requests.Response();response.status_code=429;response.headers["Retry-After"]="120"
    with patch("app.fno.provider.requests.get",return_value=response) as network:
        provider=p.UpstoxFNOProvider(token="secret-token-not-real")
        result=provider.get_snapshot(NOW)
        assert result["status"]=="DATA_UNAVAILABLE" and result["reason"]=="UPSTOX_RATE_LIMIT_OR_COOLDOWN"
        assert "secret-token" not in str(result)
        assert provider.get_snapshot(NOW)["status"]=="DATA_UNAVAILABLE"
        network.assert_called_once()
        assert network.call_args.args[0]=="https://api.upstox.com/v2/market/status/NFO"
        assert network.call_args.kwargs["allow_redirects"] is False


def test_candle_filter_rejects_current_future_invalid_and_conflicting_duplicate():
    timestamp=NOW-p.CANDLE_INTERVAL
    slots={timestamp}
    row=[timestamp.isoformat(),100,110,90,105,0,0]
    assert len(p._normalized_candles([row,[NOW.isoformat(),1,1,1,1,0,0]],slots))==1
    assert p._normalized_candles([[timestamp.isoformat(),100,90,95,105,0,0]],slots)=={}
    import pytest
    with pytest.raises(p.DataUnavailable,match="CONFLICTING_DUPLICATE"):
        p._normalized_candles([row,[timestamp.isoformat(),100,110,90,103,0,0]],slots)


def test_preopen_depth_is_not_a_current_session_quote():
    opening=dt.datetime(2026,12,28,9,15,tzinfo=p.IST).astimezone(p.UTC)
    import pytest
    with pytest.raises(p.StaleData):
        p._quote_timestamp((opening-dt.timedelta(seconds=5)).isoformat(), opening+dt.timedelta(seconds=1))


def test_open_risk_snapshot_only_requests_exact_held_book_no_spot_or_candles():
    provider,_=provider_fixture()
    result=provider.get_open_risk_snapshot([HELD],now=NOW)
    assert result['risk_only'] and result['status']=='RISK_ONLY'
    assert result['market_open'] and result['spot'] is None and result['completed_candles']==[]
    assert [x['instrument_key'] for x in result['contracts']]==[HELD]
    assert result['contracts'][0]['selection_eligible'] is False
    calls=provider._get.call_args_list
    assert [c.args[0] for c in calls]==['/v2/market/status/NFO','/v2/option/contract','/v2/market-quote/quotes']
    assert calls[-1].args[1]=={'instrument_key':HELD}


def test_risk_snapshot_empty_closed_or_invalid_no_provider_call():
    provider,_=provider_fixture()
    for keys,now in [([],NOW),(['NSE_EQ|NOT_VALID'],NOW),([HELD],NOW-dt.timedelta(days=2))]:
        result=provider.get_open_risk_snapshot(keys,now=now)
        assert not result['contracts']
    provider._get.assert_not_called()


def test_risk_only_provider_does_not_share_entry_snapshot_lock():
    assert p.risk_provider is not p.fno_provider
    assert p.risk_provider._snapshot_lock is not p.fno_provider._snapshot_lock
    assert p.risk_provider.secondary is None
