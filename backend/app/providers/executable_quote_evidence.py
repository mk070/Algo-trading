"""Owner-local, unwired executable-book observation adapter. No I/O or orders.

The caller is responsible for authenticating a TLS market-data response, exact
instrument master and local clocks. These pure validators deliberately do not
convert a generic LTP Quote, current chart frame, OHLC, or REST response clock
into executable bid/ask evidence. No active strategy imports this module.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from app.engine.calendars import NSE_TRADING_HOLIDAYS, get_session_hours, is_exchange_holiday

IST = ZoneInfo("Asia/Kolkata")
UTC = dt.timezone.utc
UPSTOX_BOOK = "UPSTOX_V2_FULL_BOOK"
ANGEL_BOOK = "ANGEL_FULL_BOOK"
UPSTOX_FEED = "PROVIDER_FEED_UPDATE"
ANGEL_FEED = "EXCHANGE_FEED_UPDATE"
UPSTOX_ENDPOINT = "https://api.upstox.com/v2/market-quote/quotes"
UPSTOX_STATUS_BASE = "https://api.upstox.com/v2/market/status/"
ANGEL_ENDPOINT = "https://apiconnect.angelone.in/rest/secure/angelbroking/market/v1/quote"
_EQ = re.compile(r"NSE_EQ\|IN[A-Z0-9]{9}[0-9]\Z")
_FO = re.compile(r"NSE_FO\|[0-9]{1,20}\Z")
_TOKEN = re.compile(r"[0-9]{1,20}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
ZERO = Decimal(0)


class InvalidEvidence(ValueError):
    """Only stable reason codes; never leak broker payload or credentials."""


def require(condition, reason):
    if not condition:
        raise InvalidEvidence(reason)


def aware(value):
    return isinstance(value, dt.datetime) and value.tzinfo is not None and value.utcoffset() is not None


def regular_session(at):
    if not aware(at):
        return False
    local=at.astimezone(IST); day=local.date()
    if day.weekday()>=5 or not any(d.year==day.year for d in NSE_TRADING_HOLIDAYS) or is_exchange_holiday("IN",day):
        return False
    try:
        start,end,_=get_session_hours("IN",day)
        return (start,end)==(dt.time(9,15),dt.time(15,30)) and start<=local.time()<end
    except ValueError:
        return False


def money(value):
    if type(value) not in (Decimal,int,float,str):
        raise InvalidEvidence("INVALID_BOOK_NUMBER")
    try:
        x=Decimal(str(value))
    except InvalidOperation:
        raise InvalidEvidence("INVALID_BOOK_NUMBER") from None
    require(x.is_finite() and ZERO<=x<=Decimal("1000000000"),"INVALID_BOOK_NUMBER")
    return x


def whole(value):
    n=money(value)
    require(n==n.to_integral_value(),"INVALID_BOOK_QUANTITY")
    return int(n)


def stamp(value, *, angel=False):
    """Explicitly documented epoch-ms/offset ISO; Angel's documented IST format.

    Never infer seconds from magnitude, use an LTP clock, or replace a missing
    clock with local receipt. No timezone-free timestamps except Angel format.
    """
    try:
        if type(value) is int or (isinstance(value,str) and value.isdigit()):
            ms=int(value)
            require(1_000_000_000_000<=ms<=9_999_999_999_999,"INVALID_BOOK_CLOCK")
            return dt.datetime.fromtimestamp(ms/1000,UTC)
        if isinstance(value,str):
            value=value.strip()
            if angel:
                try:
                    return dt.datetime.strptime(value,"%d-%b-%Y %H:%M:%S").replace(tzinfo=IST).astimezone(UTC)
                except ValueError:
                    pass
            parsed=dt.datetime.fromisoformat(value.replace("Z","+00:00"))
            require(aware(parsed),"INVALID_BOOK_CLOCK")
            return parsed.astimezone(UTC)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    raise InvalidEvidence("INVALID_BOOK_CLOCK")


@dataclass(frozen=True)
class Instrument:
    key: str  # exact canonical NSE_EQ|ISIN or NSE_FO|contract token
    metadata_session: dt.date
    metadata_hash: str  # owner-certified exact resolved master digest
    master_verified: bool
    tick: Decimal | None
    lot: int
    expiry: dt.date | None = None
    strike: Decimal | None = None
    option_type: str | None = None
    underlying_key: str | None = None
    angel_exchange: str | None = None
    angel_token: str | None = None
    angel_trading_symbol: str | None = None
    angel_identity_verified: bool = False
    cas_eligible: bool | None = None

    @property
    def segment(self):
        return self.key.split("|",1)[0]


def validate_instrument(i, session, *, angel=False):
    require(isinstance(i,Instrument) and isinstance(i.key,str) and (_EQ.fullmatch(i.key) or _FO.fullmatch(i.key)),"UNSUPPORTED_OR_AMBIGUOUS_NSE_IDENTITY")
    require(type(i.metadata_session) is dt.date and i.metadata_session==session and i.master_verified is True
            and isinstance(i.metadata_hash,str) and _HASH.fullmatch(i.metadata_hash),"CURRENT_MASTER_NOT_VERIFIED")
    require(type(i.lot) is int and i.lot>0,"INVALID_LOT_METADATA")
    require(i.tick is None or isinstance(i.tick,Decimal) and money(i.tick)>ZERO,"INVALID_TICK_METADATA")
    if i.segment=="NSE_EQ":
        require(i.lot==1 and all(x is None for x in (i.expiry,i.strike,i.option_type,i.underlying_key))
                and (i.cas_eligible is None or type(i.cas_eligible) is bool),"INVALID_EQUITY_METADATA")
    else:
        require(type(i.expiry) is dt.date and i.expiry>session and isinstance(i.strike,Decimal) and money(i.strike)>ZERO
                and i.option_type in ("CE","PE") and i.underlying_key=="NSE_INDEX|Nifty 50" and i.cas_eligible is None,"INVALID_OR_EXPIRED_NIFTY_CONTRACT_METADATA")
    if angel:
        expected="NSE" if i.segment=="NSE_EQ" else "NFO"
        require(i.angel_identity_verified is True and i.angel_exchange==expected and isinstance(i.angel_token,str)
                and _TOKEN.fullmatch(i.angel_token) and isinstance(i.angel_trading_symbol,str)
                and 0<len(i.angel_trading_symbol)<=100,"ANGEL_CROSS_MASTER_IDENTITY_UNVERIFIED")


@dataclass(frozen=True)
class Capture:
    endpoint: str
    auth_scope: str
    request_started_at: dt.datetime
    received_at: dt.datetime
    uncached: bool
    tls_response_verified: bool


def capture_ok(c, endpoint, auth_scope, now, max_age):
    require(isinstance(max_age,dt.timedelta) and dt.timedelta(0)<max_age<=dt.timedelta(seconds=20),"INVALID_EVIDENCE_AGE_POLICY")
    require(isinstance(c,Capture) and c.endpoint==endpoint and c.auth_scope==auth_scope and c.uncached is True and c.tls_response_verified is True,"UNVERIFIED_CAPTURE_SOURCE")
    require(aware(c.request_started_at) and aware(c.received_at) and aware(now)
            and all(regular_session(t) for t in (c.request_started_at,c.received_at,now))
            and all(t.astimezone(IST).date()==now.astimezone(IST).date() for t in (c.request_started_at,c.received_at)),"NOT_REGULAR_CONTINUOUS_SESSION")
    require(c.request_started_at<=c.received_at<=now and now-c.request_started_at<=max_age,"STALE_OR_NONCAUSAL_RECEIPT")


@dataclass(frozen=True)
class MarketOpenProof:
    segment: str
    status_updated_at: dt.datetime
    capture: Capture
    source: str = "UPSTOX_V2_MARKET_STATUS"
    cas_status: str | None = None
    cas_status_updated_at: dt.datetime | None = None


def normalize_upstox_market_status(payload, capture, segment, now, *, max_age=dt.timedelta(seconds=20)):
    """Status transition time may be session-open; receipt must be fresh.

    This status is exchange-state evidence, not evidence of a book update.
    """
    require(segment in ("NSE_EQ","NSE_FO"),"UNSUPPORTED_MARKET_SEGMENT")
    exchange="NSE" if segment=="NSE_EQ" else "NFO"
    capture_ok(capture,UPSTOX_STATUS_BASE+exchange,"READ_ONLY_ANALYTICS",now,max_age)
    require(isinstance(payload,dict) and payload.get("status")=="success" and isinstance(payload.get("data"),dict),"MARKET_STATUS_UNAVAILABLE")
    m=payload["data"]
    require(m.get("exchange") in (exchange,segment) and m.get("status")=="NORMAL_OPEN","MARKET_NOT_NORMAL_OPEN")
    at=stamp(m.get("last_updated"))
    require(regular_session(at) and at.astimezone(IST).date()==now.astimezone(IST).date()
            and at<=capture.received_at,"MARKET_STATUS_CLOCK_UNVERIFIED")
    cas_status,cas_at=None,None
    if segment=="NSE_EQ" and m.get("cas_eligible_status") is not None:
        cas=m["cas_eligible_status"]
        require(isinstance(cas,dict) and cas.get("status") in ("NORMAL_OPEN","NORMAL_CLOSE","PRE_OPEN_START","PRE_OPEN_END","CLOSING_START","CLOSING_END","CTS_CLOSE","CAS_LM_START","CAS_M_STOP","CAS_STOP"),"CAS_STATUS_UNVERIFIED")
        cas_status=cas["status"]; cas_at=stamp(cas.get("last_updated"))
        require(cas_at<=capture.received_at,"CAS_STATUS_CLOCK_UNVERIFIED")
    return MarketOpenProof(segment,at,capture,cas_status=cas_status,cas_status_updated_at=cas_at)


def _proof_ok(proof,segment,now,max_age):
    require(isinstance(proof,MarketOpenProof) and proof.source=="UPSTOX_V2_MARKET_STATUS" and proof.segment==segment,"MARKET_OPEN_PROOF_MISSING_OR_MISMATCHED")
    exchange="NSE" if segment=="NSE_EQ" else "NFO"
    capture_ok(proof.capture,UPSTOX_STATUS_BASE+exchange,"READ_ONLY_ANALYTICS",now,max_age)
    require(regular_session(proof.status_updated_at) and proof.status_updated_at.astimezone(IST).date()==now.astimezone(IST).date()
            and proof.status_updated_at<=proof.capture.received_at,"MARKET_STATUS_CLOCK_UNVERIFIED")


def _continuous_for_security(i,proof,*times):
    # Current Indian equities may enter CAS at 15:15. Before any verified
    # non-CAS flag, use the conservative continuous window only. A current
    # CAS close/auction indication blocks eligible or unknown securities.
    if i.segment!="NSE_EQ" or i.cas_eligible is False:
        return
    require(all(t.astimezone(IST).time()<dt.time(15,15) for t in times),"CAS_ELIGIBLE_OR_UNKNOWN_AFTER_1515")
    if proof.cas_status_updated_at is not None:
        require(aware(proof.cas_status_updated_at) and proof.cas_status_updated_at<=proof.capture.received_at,"CAS_STATUS_CLOCK_UNVERIFIED")
        if proof.cas_status_updated_at.astimezone(IST).date()==times[0].astimezone(IST).date():
            require(proof.cas_status=="NORMAL_OPEN","CAS_CONTINUOUS_STATE_UNVERIFIED")
    else:
        require(proof.cas_status is None,"CAS_STATUS_CLOCK_UNVERIFIED")

def _levels(rows,tick):
    require(isinstance(rows,list) and 0<len(rows)<=5,"MISSING_OR_INVALID_BOOK_DEPTH")
    values={}
    for row in rows:
        require(isinstance(row,dict),"INVALID_BOOK_LEVEL")
        price,size=money(row.get("price")),whole(row.get("quantity"))
        if price==ZERO and size==0:  # explicit provider padding, never executable
            continue
        require(price>ZERO and size>0,"INVALID_BOOK_LEVEL")
        require(tick is None or price%tick==ZERO,"OFF_TICK_BOOK_PRICE")
        require(price not in values,"AMBIGUOUS_DUPLICATE_PRICE_LEVEL")
        values[price]=size
    require(bool(values),"NO_EXECUTABLE_DEPTH")
    return values


@dataclass(frozen=True)
class BookEvidence:
    instrument: Instrument
    source: str
    clock_basis: str
    book_at: dt.datetime
    exchange_feed_at: dt.datetime | None
    provider_feed_at: dt.datetime | None
    capture: Capture
    market: MarketOpenProof
    decision_at: dt.datetime
    quote_id: str
    bid: Decimal
    ask: Decimal
    bid_quantity: int
    ask_quantity: int
    tick_verified: bool
    volume: int | None
    open_interest: Decimal | None


@dataclass(frozen=True)
class Observation:
    status: str
    reason: str
    evidence: BookEvidence | None = None


def _book_id(i,source,book_at,bid,ask,bid_qty,ask_qty,volume,oi):
    # Receipt/decision may differ in a repeated HTTP response; identity must not.
    material=[source,i.key,i.metadata_hash,book_at.isoformat(),str(bid.normalize()),str(ask.normalize()),
              bid_qty,ask_qty,volume,str(oi.normalize()) if oi is not None else None]
    return hashlib.sha256(json.dumps(material,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def _normalize_book(raw,i,capture,proof,now,source,max_age):
    basis=UPSTOX_FEED if source==UPSTOX_BOOK else ANGEL_FEED
    book_at=stamp(raw.get("timestamp")) if source==UPSTOX_BOOK else stamp(raw.get("exchFeedTime"),angel=True)
    # Upstox V2 timestamp is provider feed-update; Angel explicitly exposes
    # exchange feed time. Do NOT fill the other clock from LTT or receipt.
    provider_at=book_at if source==UPSTOX_BOOK else None
    exchange_at=book_at if source==ANGEL_BOOK else None
    require(regular_session(book_at) and book_at.astimezone(IST).date()==now.astimezone(IST).date(),"BOOK_OUTSIDE_EXPECTED_SESSION")
    require(book_at<=capture.received_at<=now and now-book_at<=max_age,"STALE_OR_FUTURE_BOOK_CLOCK")
    _continuous_for_security(i,proof,book_at,capture.received_at,now)
    require(not any(raw.get(k) not in (None,0,0.0,"0","0.0") for k in ("iep","ieq","iiqTotal","iiqMarket")),"INDICATIVE_AUCTION_VALUES_NOT_EXECUTABLE")
    require(isinstance(raw.get("depth"),dict),"LTP_OR_DEPTH_UNAVAILABLE")
    bids=_levels(raw["depth"].get("buy"),i.tick); asks=_levels(raw["depth"].get("sell"),i.tick)
    bid,ask=max(bids),min(asks)
    require(bid<ask,"CROSSED_OR_LOCKED_BOOK")
    # Preserve normalized F&O liquidity inputs; the rule/risk engine must
    # independently test quantity, volume/OI, expiry, IV/risk and affordability.
    volume_field="volume" if source==UPSTOX_BOOK else "tradeVolume"
    oi_field="oi" if source==UPSTOX_BOOK else "opnInterest"
    volume=whole(raw.get(volume_field)) if i.segment=="NSE_FO" or volume_field in raw else None
    oi=money(raw.get(oi_field)) if i.segment=="NSE_FO" else None
    key=_book_id(i,source,book_at,bid,ask,bids[bid],asks[ask],volume,oi)
    evidence=BookEvidence(i,source,basis,book_at,exchange_at,provider_at,capture,proof,now,key,bid,ask,bids[bid],asks[ask],i.tick is not None,volume,oi)
    return Observation("OBSERVED_BOOK" if i.tick is not None else "OBSERVED_DEPTH_UNCERTIFIED_TICK",
                       "VALID_CLOCK_AND_DEPTH" if i.tick is not None else "CURRENT_TICK_METADATA_UNAVAILABLE",evidence)


def observe_upstox_v2(payload,instrument,capture,market,now,*,max_age=dt.timedelta(seconds=20)):
    """Pure normalization of exact original V2 RAW full quote response."""
    try:
        capture_ok(capture,UPSTOX_ENDPOINT,"READ_ONLY_ANALYTICS",now,max_age)
        validate_instrument(instrument,now.astimezone(IST).date())
        _proof_ok(market,instrument.segment,now,max_age)
        require(isinstance(payload,dict) and payload.get("status")=="success" and isinstance(payload.get("data"),dict),"FULL_QUOTE_RESPONSE_UNAVAILABLE")
        matches=[row for row in payload["data"].values() if isinstance(row,dict) and row.get("instrument_token")==instrument.key]
        require(len(matches)==1,"MISSING_OR_DUPLICATE_EXACT_QUOTE_IDENTITY")
        return _normalize_book(matches[0],instrument,capture,market,now,UPSTOX_BOOK,max_age)
    except (InvalidEvidence, ArithmeticError, TypeError, AttributeError) as exc:
        return Observation("UNAVAILABLE",str(exc) if isinstance(exc,InvalidEvidence) else "INVALID_NUMERIC_EVIDENCE")


def observe_angel_full(payload,instrument,capture,market,now,*,max_age=dt.timedelta(seconds=20)):
    """Pure normalization, no login or secondary-provider execution fallback.

    Exact current cross-master identity is required; independent Upstox exchange
    status is explicit; a future policy must deliberately accept this source.
    """
    try:
        capture_ok(capture,ANGEL_ENDPOINT,"OWNER_AUTHORIZED_MARKET_DATA_ONLY",now,max_age)
        validate_instrument(instrument,now.astimezone(IST).date(),angel=True)
        _proof_ok(market,instrument.segment,now,max_age)
        require(isinstance(payload,dict) and payload.get("status") is True and isinstance(payload.get("data"),dict),"FULL_QUOTE_RESPONSE_UNAVAILABLE")
        rows=payload["data"].get("fetched")
        require(isinstance(rows,list),"FULL_QUOTE_RESPONSE_UNAVAILABLE")
        matches=[r for r in rows if isinstance(r,dict) and r.get("exchange")==instrument.angel_exchange and str(r.get("symbolToken"))==instrument.angel_token]
        require(len(matches)==1 and matches[0].get("tradingSymbol")==instrument.angel_trading_symbol,"MISSING_OR_DUPLICATE_EXACT_QUOTE_IDENTITY")
        return _normalize_book(matches[0],instrument,capture,market,now,ANGEL_BOOK,max_age)
    except (InvalidEvidence, ArithmeticError, TypeError, AttributeError) as exc:
        return Observation("UNAVAILABLE",str(exc) if isinstance(exc,InvalidEvidence) else "INVALID_NUMERIC_EVIDENCE")


@dataclass(frozen=True)
class ProspectiveAcceptance:
    """Must be explicitly pre-registered; no weakening of active study limits."""
    source: str
    clock_basis: str
    max_age: dt.timedelta
    max_spread_fraction: Decimal
    required_bid_quantity: int
    required_ask_quantity: int
    expected_instrument: str


@dataclass(frozen=True)
class PolicyResult:
    status: str
    reason: str
    quote: object | None = None
    evidence: BookEvidence | None = None


def accept_prospective_book(observation, acceptance, now, *, enabled=False, owner_local=False, previous=None):
    """Disabled-by-default quote evidence policy, not execution or rule/risk validation.

    This does not evaluate rules, size, freeze fee/stop risk, call a ledger,
    change strategy state or assert a broker fill. Retain full BookEvidence
    alongside Quote; Quote.timestamp is the explicitly registered book clock.
    """
    try:
        require(enabled is True and owner_local is True,"OWNER_LOCAL_PROSPECTIVE_ADAPTER_DISABLED")
        require(isinstance(acceptance,ProspectiveAcceptance) and isinstance(acceptance.max_age,dt.timedelta)
                and dt.timedelta(0)<acceptance.max_age<=dt.timedelta(seconds=20)
                and isinstance(acceptance.max_spread_fraction,Decimal) and money(acceptance.max_spread_fraction)<=1
                and type(acceptance.required_bid_quantity) is int and type(acceptance.required_ask_quantity) is int
                and min(acceptance.required_bid_quantity,acceptance.required_ask_quantity)>0,"INVALID_PROSPECTIVE_EVIDENCE_POLICY")
        require(isinstance(observation,Observation) and observation.status=="OBSERVED_BOOK" and isinstance(observation.evidence,BookEvidence),"EXECUTABLE_BOOK_EVIDENCE_UNAVAILABLE")
        e=observation.evidence
        require(e.instrument.key==acceptance.expected_instrument and e.source==acceptance.source and e.clock_basis==acceptance.clock_basis,"SOURCE_CLOCK_OR_INSTRUMENT_POLICY_MISMATCH")
        require(regular_session(now),"NOT_REGULAR_CONTINUOUS_SESSION")
        validate_instrument(e.instrument,now.astimezone(IST).date(),angel=e.source==ANGEL_BOOK)
        require(e.tick_verified is True and e.instrument.tick is not None,"TICK_METADATA_UNAVAILABLE")
        require(e.source in (UPSTOX_BOOK,ANGEL_BOOK),"UNSUPPORTED_EXECUTABLE_BOOK_SOURCE")
        if e.source==UPSTOX_BOOK:
            require(e.clock_basis==UPSTOX_FEED and e.provider_feed_at==e.book_at and e.exchange_feed_at is None,"BOOK_CLOCK_PROVENANCE_MISMATCH")
            capture_ok(e.capture,UPSTOX_ENDPOINT,"READ_ONLY_ANALYTICS",now,acceptance.max_age)
        else:
            require(e.clock_basis==ANGEL_FEED and e.exchange_feed_at==e.book_at and e.provider_feed_at is None,"BOOK_CLOCK_PROVENANCE_MISMATCH")
            capture_ok(e.capture,ANGEL_ENDPOINT,"OWNER_AUTHORIZED_MARKET_DATA_ONLY",now,acceptance.max_age)
        _proof_ok(e.market,e.instrument.segment,now,acceptance.max_age)
        _continuous_for_security(e.instrument,e.market,e.book_at,e.capture.received_at,now)
        require(regular_session(e.book_at) and e.book_at.astimezone(IST).date()==now.astimezone(IST).date()
                and e.book_at<=e.capture.received_at<=e.decision_at<=now and now-e.book_at<=acceptance.max_age,"STALE_OR_NONCAUSAL_BOOK")
        require(isinstance(e.quote_id,str) and _HASH.fullmatch(e.quote_id) and ZERO<money(e.bid)<money(e.ask)
                and e.bid%e.instrument.tick==ZERO and e.ask%e.instrument.tick==ZERO,"INVALID_BOOK_EVIDENCE")
        require(type(e.bid_quantity) is int and type(e.ask_quantity) is int and e.bid_quantity>=acceptance.required_bid_quantity
                and e.ask_quantity>=acceptance.required_ask_quantity,"INSUFFICIENT_EXECUTABLE_TOP_LEVEL_DEPTH")
        require(acceptance.required_bid_quantity%e.instrument.lot==0 and acceptance.required_ask_quantity%e.instrument.lot==0,"REQUEST_NOT_WHOLE_LOT")
        # Same spread definition as the prospective Swing policy; FO current
        # engine's own mid-spread or narrower policy must be checked separately.
        require((e.ask-e.bid)/e.bid<=acceptance.max_spread_fraction,"BOOK_SPREAD_EXCEEDS_POLICY")
        if e.instrument.segment=="NSE_FO":
            require(type(e.volume) is int and e.volume>=0 and isinstance(e.open_interest,Decimal) and money(e.open_interest)>=ZERO,"FNO_VOLUME_OR_OI_EVIDENCE_UNAVAILABLE")
        require(e.quote_id==_book_id(e.instrument,e.source,e.book_at,e.bid,e.ask,e.bid_quantity,e.ask_quantity,e.volume,e.open_interest),"BOOK_EVIDENCE_ID_MISMATCH")
        if previous is not None:
            require(isinstance(previous,BookEvidence) and previous.instrument.key==e.instrument.key and previous.source==e.source,"WATERMARK_PROVENANCE_MISMATCH")
            require(e.quote_id!=previous.quote_id,"DUPLICATE_BOOK_OBSERVATION")
            require(e.book_at>previous.book_at,"OUT_OF_ORDER_OR_CONFLICTING_BOOK_CLOCK")
        return PolicyResult("EVIDENCE_ACCEPTED_ONLY","NO_RULE_RISK_OR_FILL_VALIDATION",None,e)
    except (InvalidEvidence, ArithmeticError, AttributeError, TypeError) as exc:
        return PolicyResult("REJECTED",str(exc) if isinstance(exc,InvalidEvidence) else "INVALID_PROSPECTIVE_EVIDENCE")

def prospective_quote(observation, acceptance, now, *, enabled=False, owner_local=False, previous=None):
    """Swing-only policy bridge. F&O must retain its own full-premium risk model."""
    r=accept_prospective_book(observation,acceptance,now,enabled=enabled,owner_local=owner_local,previous=previous)
    if r.status!="EVIDENCE_ACCEPTED_ONLY":
        return r
    e=r.evidence
    if e.instrument.segment!="NSE_EQ":
        return PolicyResult("REJECTED","SWING_POLICY_QUOTE_CANNOT_EXECUTE_FNO",None,e)
    from app.lab.prospective_policy import Quote
    # Source label records the accepted clock basis; preserve full evidence at
    # the trust boundary. No stop/cash/fees, fill, or account state is changed.
    q=Quote(e.instrument.key,e.source+":"+e.clock_basis,e.quote_id,e.book_at,e.capture.received_at,
            e.bid,e.ask,e.bid_quantity,e.ask_quantity,True)
    return PolicyResult("EVIDENCE_ACCEPTED_ONLY","NO_RULE_RISK_OR_FILL_VALIDATION",q,e)