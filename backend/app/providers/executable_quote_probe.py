"""Disabled, owner-local one-batch capability proof. No transport supplied here.

An explicitly authorized caller may inject a single-request Analytics GET
transport and real clock. At most two already-verified instruments, one status
GET per represented segment and one V2 FULL batch, no retries, no raw logging,
no rule evaluation, no paper or real fill, no persistence or scheduler.
"""
from __future__ import annotations

from app.providers.executable_quote_evidence import (
    IST, UPSTOX_ENDPOINT, UPSTOX_STATUS_BASE, InvalidEvidence, Instrument,
    regular_session, validate_instrument, normalize_upstox_market_status,
    observe_upstox_v2,
)


def one_batch_book_proof(instruments, capture_get, clock, *, enabled=False, owner_local=False, expected_session=None):
    """capture_get(endpoint, params) returns (raw HTTPS JSON, trusted Capture).

    The caller supplies a no-retry uncached transport using the existing read-
    only Analytics Token and actual request/receipt clocks, not a mock in a
    live proof. This never authenticates credentials or transport by itself.
    """
    base={"paper_only":True,"provider_calls_attempted":0,"provider_returns_observed":0,
          "records":[],"observed_book_count":0,"execution_or_rule_validation":False}
    if enabled is not True or owner_local is not True:
        return {**base,"status":"DISABLED"}
    now=clock()
    if not regular_session(now) or now.astimezone(IST).date()!=expected_session:
        return {**base,"status":"OUTSIDE_EXPLICIT_PROOF_SESSION"}
    if not isinstance(instruments,(tuple,list)) or not 1<=len(instruments)<=2 or not all(isinstance(i,Instrument) for i in instruments):
        return {**base,"status":"INVALID_BOUNDED_INSTRUMENT_SCOPE"}
    try:
        for i in instruments:
            validate_instrument(i,expected_session)
        if len({i.key for i in instruments})!=len(instruments):
            raise InvalidEvidence("DUPLICATE_EXACT_INSTRUMENT")
    except InvalidEvidence as exc:
        return {**base,"status":"IDENTITY_UNAVAILABLE","reason":str(exc)}
    markets={}
    def call(endpoint,params):
        if not regular_session(clock()) or clock().astimezone(IST).date()!=expected_session:
            raise InvalidEvidence("PROOF_SESSION_ENDED")
        base["provider_calls_attempted"]+=1
        payload,capture=capture_get(endpoint,params)
        base["provider_returns_observed"]+=1
        return payload,capture
    try:
        for segment in sorted({i.segment for i in instruments}):
            exchange="NSE" if segment=="NSE_EQ" else "NFO"
            status,cap=call(UPSTOX_STATUS_BASE+exchange,{})
            markets[segment]=normalize_upstox_market_status(status,cap,segment,clock())
        payload,capture=call(UPSTOX_ENDPOINT,{"instrument_key":",".join(i.key for i in instruments)})
        for i in instruments:
            r=observe_upstox_v2(payload,i,capture,markets[i.segment],clock())
            e=r.evidence
            base["observed_book_count"]+=int(e is not None)
            # No prices, raw response, credentials, instrument keys or exact
            # contract metadata in a status/proof summary.
            base["records"].append({"segment":i.segment,"status":r.status,"reason":r.reason,
                "clock_basis":e.clock_basis if e else None,"exchange_feed_time_present":e.exchange_feed_at is not None if e else False,
                "provider_feed_time_present":e.provider_feed_at is not None if e else False,
                "receipt_time_present":e is not None,"tick_metadata_verified":e.tick_verified if e else False,
                "top_depth_at_least_one_lot_each_side":e.bid_quantity>=i.lot and e.ask_quantity>=i.lot if e else None})
        return {**base,"status":"PROOF_OBSERVATION_COMPLETE" if base["observed_book_count"] else "NO_VALID_BOOK_OBSERVATION"}
    except InvalidEvidence as exc:
        return {**base,"status":"PROOF_UNAVAILABLE","reason":str(exc)}
    except Exception:
        # No provider/SDK exception strings; never retry an ambiguous request.
        return {**base,"status":"PROOF_UNAVAILABLE","reason":"TRUSTED_TRANSPORT_UNAVAILABLE_NO_RETRY"}