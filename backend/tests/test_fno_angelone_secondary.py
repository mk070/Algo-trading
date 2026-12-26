"""Offline secondary source/identity diagnostics and homogeneous fallback tests."""
import datetime as dt
from unittest.mock import MagicMock

import pytest

from app.fno import secondary as s
from app.fno import provider as p
from app.fno.service import _snapshot_provenance
from test_fno_upstox_provider import provider_fixture, NOW, ATM_CALL, ATM_PUT


def _contract(key, side):
    return {"instrument_key":key,"expiry":"2027-01-05","strike":25000.0,"option_type":side,
            "lot_size":65,"tick_size":0.05,"bid":99.95,"ask":100.05,"quote_timestamp":NOW.isoformat()}


def _data():
    contracts=[_contract(ATM_CALL,"CE"),_contract(ATM_PUT,"PE")]
    master={"101":{"token":"101","trading_symbol":"NIFTY05JAN2725000CE","expiry":"2027-01-05","strike":25000.0,"option_type":"CE","lot_size":65,"tick_size":0.05},
            "102":{"token":"102","trading_symbol":"NIFTY05JAN2725000PE","expiry":"2027-01-05","strike":25000.0,"option_type":"PE","lot_size":65,"tick_size":0.05}}
    rows=[{"symbolToken":s.INDEX_TOKEN,"exchange":"NSE","exchFeedTime":NOW.isoformat()}]
    for record in master.values():
        rows.append({"symbolToken":record["token"],"exchange":"NFO","tradingSymbol":record["trading_symbol"],"exchFeedTime":NOW.isoformat(),"depth":{"buy":[{"price":99.95,"quantity":65}],"sell":[{"price":100.05,"quantity":65}]}})
    provider=MagicMock();provider.is_configured.return_value=True;provider.is_authenticated.return_value=True
    provider._paced_api_call.return_value={"status":True,"data":{"fetched":rows}}
    adapter=s.AngelOneFNOSecondary(provider,enabled=True)
    adapter._load_master=MagicMock(return_value=master)
    snapshot={"status":"READY","market_open":True,"contracts":contracts}
    return adapter,provider,snapshot,master,rows


def test_exact_secondary_identity_fresh_diagnostic_has_no_raw_prices_or_tokens():
    adapter,provider,snapshot,master,rows=_data()
    result=adapter.compare(snapshot,NOW)
    assert result["status"]=="VERIFIED",result
    assert (result["identity_matches"],result["fresh_quotes"],result["compared_quotes"],result["max_mid_difference_pct"])==(2,2,2,0)
    assert "NSE_FO|" not in str(result) and "99.95" not in str(result)
    assert snapshot["contracts"][0]["bid"]==99.95
    provider._ensure_session.assert_not_called()


def test_mismatched_lot_or_expiry_never_calls_secondary_full_quote():
    adapter,provider,snapshot,master,rows=_data()
    master["101"]["lot_size"]=50
    result=adapter.compare(snapshot,NOW)
    assert result["status"]=="IDENTITY_MISMATCH" and result["identity_matches"]==1
    provider._paced_api_call.assert_not_called()


def test_stale_and_divergent_secondary_diagnostics_do_not_change_primary():
    adapter,provider,snapshot,master,rows=_data()
    rows[1]["exchFeedTime"]=(NOW-dt.timedelta(minutes=5)).isoformat()
    assert adapter.compare(snapshot,NOW)["status"]=="STALE_DATA"
    rows[1]["exchFeedTime"]=NOW.isoformat()
    rows[1]["depth"]={"buy":[{"price":109.95,"quantity":65}],"sell":[{"price":110.05,"quantity":65}]}
    result=adapter.compare(snapshot,NOW)
    assert result["status"]=="DIVERGENT_QUOTES" and result["max_mid_difference_pct"]==10.0
    assert snapshot["contracts"][0]["ask"]==100.05


def test_noncontemporaneous_primary_quote_is_not_compared():
    adapter,provider,snapshot,master,rows=_data()
    snapshot["contracts"][0]["quote_timestamp"]=(NOW-dt.timedelta(minutes=2)).isoformat()
    result=adapter.compare(snapshot,NOW)
    assert result["status"]=="NOT_SIMULTANEOUS" and result["compared_quotes"]==1


def test_auth_failure_cooldown_prevents_login_loop():
    provider=MagicMock();provider.is_configured.return_value=True;provider.is_authenticated.return_value=False;provider._ensure_session.return_value=False
    adapter=s.AngelOneFNOSecondary(provider,enabled=True)
    first=NOW.astimezone(s.IST).date()-dt.timedelta(days=10)
    with pytest.raises(s.SecondaryUnavailable,match="AUTH_UNAVAILABLE"):
        adapter.underlying_candles(first,NOW)
    with pytest.raises(s.SecondaryUnavailable,match="AUTH_COOLDOWN"):
        adapter.underlying_candles(first,NOW)
    provider._ensure_session.assert_called_once()
    provider._fetch_candles_raw.assert_not_called()


def test_underlying_only_fallback_requires_complete_homogeneous_candles():
    provider,expected=provider_fixture(stale_candles=True)
    provider.secondary=MagicMock(enabled=True)
    provider.secondary.underlying_candles.return_value=[[x.isoformat(),25000,25020,24995,25010,0] for x in expected]
    result=provider.get_snapshot(NOW)
    assert result["status"]=="READY",result
    assert result["source"]=="upstox" and result["candles_source"]=="angelone"
    assert {row["source"] for row in result["completed_candles"]}=={"angelone"}
    assert {c["instrument_key"] for c in result["contracts"]}=={ATM_CALL,ATM_PUT}
    provider.secondary.underlying_candles.assert_called_once()


def test_partial_secondary_cannot_patch_missing_primary_candle():
    provider,expected=provider_fixture(stale_candles=True)
    provider.secondary=MagicMock(enabled=True)
    provider.secondary.underlying_candles.return_value=[[expected[-1].isoformat(),25000,25020,24995,25010,0]]
    result=provider.get_snapshot(NOW)
    assert result["status"]=="STALE_DATA" and result["contracts"]==[]
    assert result["candles_source"] is None


def test_healthy_primary_never_calls_secondary_underlying():
    provider,_=provider_fixture()
    provider.secondary=MagicMock(enabled=True)
    result=provider.get_snapshot(NOW)
    assert result["status"]=="READY" and result["candles_source"]=="upstox"
    provider.secondary.underlying_candles.assert_not_called()


def test_streamed_master_and_paise_normalization():
    row={"exch_seg":"NFO","name":"NIFTY","instrumenttype":"OPTIDX","expiry":"05JAN2027","symbol":"NIFTY05JAN2725000CE","token":"101","lotsize":"65","strike":"2500000","tick_size":"5.000000"}
    import json
    payload=json.dumps([row,{"name":"OTHER"}]).encode()
    parsed=list(s._iter_master_array([payload[i:i+13] for i in range(0,len(payload),13)]))
    assert parsed==[row,{"name":"OTHER"}]
    record=s._master_contract(parsed[0],NOW.astimezone(s.IST).date())
    assert record["strike"]==25000 and record["tick_size"]==0.05 and record["lot_size"]==65


def test_secondary_opt_in_disabled_is_safe_and_provenance_sanitized(monkeypatch):
    monkeypatch.delenv("FNO_ANGELONE_SECONDARY_ENABLED",raising=False)
    provider=MagicMock()
    adapter=s.AngelOneFNOSecondary(provider)
    assert adapter.diagnostic_for({"status":"READY","market_open":True})["status"]=="DISABLED"
    provider.is_configured.assert_not_called()
    status=_snapshot_provenance({"candles_source":"angelone","secondary":{"source":"angelone","status":"UNAVAILABLE","reason":"Bearer secret","auth_token":"secret","identity_matches":999,"compared_quotes":1}})
    assert status["candles_source"]=="angelone" and status["secondary"]["identity_matches"]==0 and status["secondary"]["compared_quotes"]==1
    assert "secret" not in str(status)
