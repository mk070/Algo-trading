"""Synthetic wire-shaped fixtures only; no requests, provider or trade execution."""
import copy
import datetime as dt
from dataclasses import replace
from decimal import Decimal as D

import pytest

from app.providers.executable_quote_evidence import (
    IST, UPSTOX_BOOK, ANGEL_BOOK, UPSTOX_FEED, ANGEL_FEED, UPSTOX_ENDPOINT, ANGEL_ENDPOINT,
    UPSTOX_STATUS_BASE, Instrument, Capture, ProspectiveAcceptance, InvalidEvidence,
    normalize_upstox_market_status, observe_upstox_v2, observe_angel_full,
    accept_prospective_book, prospective_quote,
)

DAY=dt.date(2026,12,30)
NOW=dt.datetime.combine(DAY,dt.time(10,0),IST)
KEY="NSE_EQ|INE123A01011"
FO="NSE_FO|987654"


def capture(endpoint=UPSTOX_ENDPOINT,auth="READ_ONLY_ANALYTICS",now=NOW):
    return Capture(endpoint,auth,now-dt.timedelta(seconds=3),now-dt.timedelta(seconds=1),True,True)


def eq(**kwargs):
    return replace(Instrument(KEY,DAY,"a"*64,True,D("0.05"),1),**kwargs)


def fo(**kwargs):
    return replace(Instrument(FO,DAY,"b"*64,True,D("0.05"),65,dt.date(2027,1,12),D("25000"),"CE","NSE_INDEX|Nifty 50"),**kwargs)


def proof(segment="NSE_EQ",now=NOW):
    exchange="NSE" if segment=="NSE_EQ" else "NFO"
    raw={"status":"success","data":{"exchange":exchange,"status":"NORMAL_OPEN","last_updated":dt.datetime.combine(now.date(),dt.time(9,15),IST).isoformat()}}
    return normalize_upstox_market_status(raw,capture(UPSTOX_STATUS_BASE+exchange,now=now),segment,now)


def raw(i=KEY,at=NOW-dt.timedelta(seconds=2)):
    return {"status":"success","data":{"alias":{
        "instrument_token":i,"timestamp":at.isoformat(),"last_trade_time":"1700000000000","last_price":99999,
        "volume":3000,"oi":3000,
        "depth":{"buy":[{"price":100,"quantity":100},{"price":99.95,"quantity":200},{"price":0,"quantity":0}],
                 "sell":[{"price":100.05,"quantity":150},{"price":100.1,"quantity":200}]}}}}


def observe(payload=None,instrument=None,cap=None,market=None,now=NOW):
    i=instrument or eq()
    return observe_upstox_v2(payload or raw(i.key),i,cap or capture(now=now),market or proof(i.segment,now),now)


def acceptance(i=KEY,source=UPSTOX_BOOK,basis=UPSTOX_FEED,qty=1):
    return ProspectiveAcceptance(source,basis,dt.timedelta(seconds=20),D("0.03"),qty,qty,i)


def test_v2_top_book_distinct_provider_exchange_receipt_clocks_no_ltp_fill():
    r=observe();e=r.evidence
    assert r.status=="OBSERVED_BOOK" and e.bid==D("100") and e.ask==D("100.05")
    assert (e.bid_quantity,e.ask_quantity)==(100,150)
    assert e.clock_basis==UPSTOX_FEED and e.provider_feed_at==e.book_at and e.exchange_feed_at is None
    assert e.book_at==NOW-dt.timedelta(seconds=2) and e.capture.received_at==NOW-dt.timedelta(seconds=1)
    assert prospective_quote(r,acceptance(),NOW).status=="REJECTED"
    assert prospective_quote(r,acceptance(),NOW,enabled=True,owner_local=False).status=="REJECTED"
    q=prospective_quote(r,acceptance(),NOW,enabled=True,owner_local=True)
    assert q.status=="EVIDENCE_ACCEPTED_ONLY" and q.quote.verified
    assert q.quote.ask==D("100.05") and q.quote.instrument==KEY and q.quote.source.endswith(UPSTOX_FEED)
    assert q.reason=="NO_RULE_RISK_OR_FILL_VALIDATION" and q.evidence==e


@pytest.mark.parametrize("case,reason",[
    ("ltp_only","LTP_OR_DEPTH_UNAVAILABLE"),("missing_timestamp","INVALID_BOOK_CLOCK"),
    ("naive_clock","INVALID_BOOK_CLOCK"),("seconds_clock","INVALID_BOOK_CLOCK"),
    ("future","STALE_OR_FUTURE_BOOK_CLOCK"),("stale","STALE_OR_FUTURE_BOOK_CLOCK"),
    ("wrong_key","MISSING_OR_DUPLICATE_EXACT_QUOTE_IDENTITY"),("duplicate_key","MISSING_OR_DUPLICATE_EXACT_QUOTE_IDENTITY"),
    ("empty_depth","NO_EXECUTABLE_DEPTH"),("fractional_quantity","INVALID_BOOK_QUANTITY"),
    ("bool_price","INVALID_BOOK_NUMBER"),("off_tick","OFF_TICK_BOOK_PRICE"),
    ("crossed","CROSSED_OR_LOCKED_BOOK"),("locked","CROSSED_OR_LOCKED_BOOK"),
    ("duplicate_price","AMBIGUOUS_DUPLICATE_PRICE_LEVEL"),("half_padding","INVALID_BOOK_LEVEL"),
])
def test_reject_incomplete_or_bad_wire_books(case,reason):
    p=raw(); row=p["data"]["alias"]
    if case=="ltp_only":row.pop("depth")
    elif case=="missing_timestamp":row.pop("timestamp")
    elif case=="naive_clock":row["timestamp"]="2026-12-30T10:00:00"
    elif case=="seconds_clock":row["timestamp"]=int(NOW.timestamp())
    elif case=="future":row["timestamp"]=(NOW+dt.timedelta(seconds=1)).isoformat()
    elif case=="stale":row["timestamp"]=(NOW-dt.timedelta(seconds=21)).isoformat()
    elif case=="wrong_key":row["instrument_token"]="NSE_EQ|INE123A01010"
    elif case=="duplicate_key":p["data"]["second"]=copy.deepcopy(row)
    elif case=="empty_depth":row["depth"]["sell"]=[{"price":0,"quantity":0}]
    elif case=="fractional_quantity":row["depth"]["buy"][0]["quantity"]=1.5
    elif case=="bool_price":row["depth"]["buy"][0]["price"]=True
    elif case=="off_tick":row["depth"]["buy"][0]["price"]=100.011
    elif case=="crossed":row["depth"]["buy"][0]["price"]=101
    elif case=="locked":row["depth"]["buy"][0]["price"]=100.05
    elif case=="duplicate_price":row["depth"]["buy"][1]["price"]=100
    elif case=="half_padding":row["depth"]["buy"][2]["quantity"]=5
    r=observe(p)
    assert r.status=="UNAVAILABLE" and r.reason==reason and r.evidence is None


def test_no_response_generated_v3_and_cached_capture_or_fake_auth():
    for c in (replace(capture(),endpoint="https://api.upstox.com/v3/market-quote/quotes"),
              replace(capture(),uncached=False),replace(capture(),auth_scope="TRADING_TOKEN"),replace(capture(),tls_response_verified=False)):
        assert observe(cap=c).reason=="UNVERIFIED_CAPTURE_SOURCE"
    assert observe(cap=replace(capture(),received_at=NOW+dt.timedelta(seconds=1))).reason=="STALE_OR_NONCAUSAL_RECEIPT"
    assert observe(cap=replace(capture(),request_started_at=NOW-dt.timedelta(seconds=21))).reason=="STALE_OR_NONCAUSAL_RECEIPT"


def test_book_only_tick_gap_does_not_become_policy_quote():
    r=observe(instrument=eq(tick=None)); assert r.status=="OBSERVED_DEPTH_UNCERTIFIED_TICK"
    assert r.evidence and not r.evidence.tick_verified
    assert prospective_quote(r,acceptance(),NOW,enabled=True,owner_local=True).reason=="EXECUTABLE_BOOK_EVIDENCE_UNAVAILABLE"
    assert observe(instrument=eq(metadata_session=DAY-dt.timedelta(days=1))).reason=="CURRENT_MASTER_NOT_VERIFIED"
    assert observe(instrument=eq(master_verified=False)).reason=="CURRENT_MASTER_NOT_VERIFIED"


def test_market_status_segment_state_and_regular_hours_fail_closed():
    assert observe(market=proof("NSE_FO")).reason=="MARKET_OPEN_PROOF_MISSING_OR_MISMATCHED"
    payload={"status":"success","data":{"exchange":"NSE","status":"CLOSING_START","last_updated":NOW.isoformat()}}
    with pytest.raises(InvalidEvidence):normalize_upstox_market_status(payload,capture(UPSTOX_STATUS_BASE+"NSE"),"NSE_EQ",NOW)
    for now in (dt.datetime.combine(DAY,dt.time(15,35),IST),dt.datetime(2027,1,2,10,tzinfo=IST)):
        assert observe_upstox_v2(raw(),eq(),capture(now=now),proof(),now).reason=="NOT_REGULAR_CONTINUOUS_SESSION"
    stale=replace(proof(),capture=replace(proof().capture,request_started_at=NOW-dt.timedelta(seconds=21)))
    assert observe(market=stale).reason=="STALE_OR_NONCAUSAL_RECEIPT"


def test_fno_exact_instrument_lot_liquidity_and_no_swing_risk_conversion():
    r=observe(instrument=fo());assert r.evidence.volume==3000 and r.evidence.open_interest==D("3000")
    a=acceptance(FO,qty=65)
    p=accept_prospective_book(r,a,NOW,enabled=True,owner_local=True)
    assert p.status=="EVIDENCE_ACCEPTED_ONLY" and p.quote is None
    assert prospective_quote(r,a,NOW,enabled=True,owner_local=True).reason=="SWING_POLICY_QUOTE_CANNOT_EXECUTE_FNO"
    assert accept_prospective_book(r,acceptance(FO,qty=1),NOW,enabled=True,owner_local=True).reason=="REQUEST_NOT_WHOLE_LOT"
    assert observe(instrument=fo(expiry=DAY)).reason=="INVALID_OR_EXPIRED_NIFTY_CONTRACT_METADATA"
    data=raw(FO);data["data"]["alias"].pop("oi")
    assert observe(data,fo()).reason=="INVALID_BOOK_NUMBER"


def test_angel_raw_clock_uses_exchfeed_not_exchtrade_exact_master_and_policy_opt_in():
    i=fo(angel_exchange="NFO",angel_token="123456",angel_trading_symbol="NIFTY_SYNTH_CE",angel_identity_verified=True)
    row=raw(FO)["data"]["alias"]
    row.update(exchange="NFO",symbolToken="123456",tradingSymbol="NIFTY_SYNTH_CE",exchFeedTime="30-Dec-2026 09:59:58",
               exchTradeTime="30-Dec-2026 09:40:00",tradeVolume=3000,opnInterest=3000)
    a={"status":True,"data":{"fetched":[row]}}
    c=capture(ANGEL_ENDPOINT,"OWNER_AUTHORIZED_MARKET_DATA_ONLY")
    r=observe_angel_full(a,i,c,proof("NSE_FO"),NOW)
    assert r.status=="OBSERVED_BOOK" and r.evidence.exchange_feed_at==NOW-dt.timedelta(seconds=2)
    assert r.evidence.provider_feed_at is None and r.evidence.clock_basis==ANGEL_FEED
    assert accept_prospective_book(r,acceptance(FO,qty=65),NOW,enabled=True,owner_local=True).reason=="SOURCE_CLOCK_OR_INSTRUMENT_POLICY_MISMATCH"
    assert accept_prospective_book(r,acceptance(FO,ANGEL_BOOK,ANGEL_FEED,65),NOW,enabled=True,owner_local=True).status=="EVIDENCE_ACCEPTED_ONLY"
    assert observe_angel_full(a,replace(i,angel_identity_verified=False),c,proof("NSE_FO"),NOW).reason=="ANGEL_CROSS_MASTER_IDENTITY_UNVERIFIED"
    row["tradingSymbol"]="WRONG"
    assert observe_angel_full(a,i,c,proof("NSE_FO"),NOW).reason=="MISSING_OR_DUPLICATE_EXACT_QUOTE_IDENTITY"


def test_policy_revalidates_age_identifiers_spread_size_and_watermark():
    r=observe();e=r.evidence
    def check(o=r,a=acceptance(),at=NOW,prev=None):return accept_prospective_book(o,a,at,enabled=True,owner_local=True,previous=prev)
    assert check(prev=e).reason=="DUPLICATE_BOOK_OBSERVATION"
    # Same source clock different price is not a distinct ordered observation.
    p=raw();p["data"]["alias"]["depth"]["sell"][0]["price"]=100.1;p["data"]["alias"]["depth"]["sell"][1]["price"]=100.15
    altered=observe(p)
    assert altered.evidence.quote_id!=e.quote_id and check(altered,prev=e).reason=="OUT_OF_ORDER_OR_CONFLICTING_BOOK_CLOCK"
    assert check(a=acceptance(qty=151)).reason=="INSUFFICIENT_EXECUTABLE_TOP_LEVEL_DEPTH"
    assert check(a=replace(acceptance(),max_spread_fraction=D("0.00001"))).reason=="BOOK_SPREAD_EXCEEDS_POLICY"
    assert check(a=replace(acceptance(),clock_basis=ANGEL_FEED)).reason=="SOURCE_CLOCK_OR_INSTRUMENT_POLICY_MISMATCH"
    assert check(at=NOW+dt.timedelta(seconds=21)).status=="REJECTED"
    forged=replace(r,evidence=replace(e,ask=D("100.10")))
    assert check(forged).reason=="BOOK_EVIDENCE_ID_MISMATCH"


def test_equity_cas_window_and_indicative_auction_values_fail_closed():
    late=dt.datetime.combine(DAY,dt.time(15,20),IST)
    data=raw(KEY,late-dt.timedelta(seconds=2))
    c=capture(now=late); m=proof(now=late)
    assert observe(data,eq(),c,m,late).reason=="CAS_ELIGIBLE_OR_UNKNOWN_AFTER_1515"
    assert observe(data,eq(cas_eligible=True),c,m,late).reason=="CAS_ELIGIBLE_OR_UNKNOWN_AFTER_1515"
    assert observe(data,eq(cas_eligible=False),c,m,late).status=="OBSERVED_BOOK"
    current_cas=replace(proof(),cas_status="CTS_CLOSE",cas_status_updated_at=NOW-dt.timedelta(seconds=8))
    assert observe(market=current_cas).reason=="CAS_CONTINUOUS_STATE_UNVERIFIED"
    p=raw();p["data"]["alias"]["iep"]=101
    assert observe(p).reason=="INDICATIVE_AUCTION_VALUES_NOT_EXECUTABLE"


def test_one_batch_proof_disabled_bounded_and_no_raw_output():
    from app.providers.executable_quote_probe import one_batch_book_proof
    calls=[]
    def getter(url,params):
        calls.append((url,params))
        if url.startswith(UPSTOX_STATUS_BASE):
            ex=url.rsplit('/',1)[1]
            return {"status":"success","data":{"exchange":ex,"status":"NORMAL_OPEN","last_updated":dt.datetime.combine(DAY,dt.time(9,15),IST).isoformat()}},capture(url)
        data=raw(KEY);data["data"]["fno"]=raw(FO)["data"]["alias"]
        return data,capture()
    assert one_batch_book_proof([eq(),fo()],getter,lambda:NOW)["status"]=="DISABLED" and calls==[]
    r=one_batch_book_proof([eq(),fo()],getter,lambda:NOW,enabled=True,owner_local=True,expected_session=DAY)
    assert r["status"]=="PROOF_OBSERVATION_COMPLETE" and r["provider_calls_attempted"]==3 and r["observed_book_count"]==2
    assert [x[0] for x in calls]==[UPSTOX_STATUS_BASE+"NSE",UPSTOX_STATUS_BASE+"NFO",UPSTOX_ENDPOINT]
    assert KEY not in str(r) and FO not in str(r) and "last_price" not in str(r)
    calls.clear()
    r=one_batch_book_proof([eq(),eq()],getter,lambda:NOW,enabled=True,owner_local=True,expected_session=DAY)
    assert r["status"]=="IDENTITY_UNAVAILABLE" and calls==[]
    r=one_batch_book_proof([eq()],getter,lambda:NOW+dt.timedelta(hours=6),enabled=True,owner_local=True,expected_session=DAY)
    assert r["status"]=="OUTSIDE_EXPLICIT_PROOF_SESSION" and calls==[]


def test_one_batch_proof_never_retries_or_proceeds_after_transport_failure():
    from app.providers.executable_quote_probe import one_batch_book_proof
    def fail(url,params):raise RuntimeError("untrusted raw error with sensitive payload")
    r=one_batch_book_proof([eq(),fo()],fail,lambda:NOW,enabled=True,owner_local=True,expected_session=DAY)
    assert r["provider_calls_attempted"]==1 and r["observed_book_count"]==0 and "sensitive" not in str(r)