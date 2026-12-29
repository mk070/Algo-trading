"""Unwired, pure policy for a future prospective long-only Swing paper cohort.

No DB, provider, order-placement, or active-study integration. The caller must
certify calendar/source identity and commit state with a compare-and-swap. A
returned FILLED is a proposed paper event, not a durable trade or real execution.
"""
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ZERO = Decimal(0)


class Status(str, Enum):
    PENDING = "PENDING"
    FILLED = "FILLED"
    SKIPPED = "SKIPPED"
    UNRESOLVED = "UNRESOLVED"


@dataclass(frozen=True)
class Setup:
    study: str
    strategy: str
    revision: str
    order_key: str
    instrument: str  # exchange-qualified immutable instrument identity
    signal_session: date
    published_at: datetime
    expected_session: date
    stop: Decimal
    config_hash: str
    finalized_candle_at: datetime
    candle_manifest_hash: str


@dataclass(frozen=True)
class Session:
    date: date
    previous_session: date
    opens: datetime
    entry_cutoff: datetime  # pre-registered prospective entry window
    closes: datetime
    calendar_revision: str
    verified: bool
    previous_closes: datetime


@dataclass(frozen=True)
class Quote:
    instrument: str
    source: str
    quote_id: str
    timestamp: datetime
    received_at: datetime
    bid: Decimal
    ask: Decimal
    bid_quantity: int
    ask_quantity: int
    verified: bool


@dataclass(frozen=True)
class Account:
    study: str
    strategy: str
    config_hash: str
    version: str  # caller must CAS this and transition version together
    captured_at: datetime
    cash: Decimal
    equity: Decimal
    reserved_cash: Decimal
    open_risk: Decimal
    instruments: tuple[str, ...]
    reconciled: bool
    paper_only: bool
    entries_paused: bool


@dataclass(frozen=True)
class Limits:
    max_positions: int
    max_trade_risk: Decimal
    max_total_risk: Decimal
    max_notional: Decimal
    max_fee_fraction_of_risk: Decimal
    max_spread_fraction: Decimal
    max_age: timedelta
    cost_revision: str
    entry_slippage: Decimal  # absolute per-share adverse addition


@dataclass(frozen=True)
class Cost:
    revision: str
    quantity: int
    execution_price: Decimal
    entry_fee: Decimal
    stop_exit_fee: Decimal


@dataclass(frozen=True)
class Event:
    setup: Setup
    status: Status = Status.PENDING
    watermark: datetime | None = None  # last certified source quote time
    last_quote_id: str | None = None
    decision_at: datetime | None = None
    reason: str = "WAITING"
    fill_price: Decimal | None = None
    quantity: int = 0
    entry_fee: Decimal = ZERO
    risk: Decimal = ZERO
    account_version: str | None = None
    quote_evidence: Quote | None = None
    cost_evidence: Cost | None = None
    session_evidence: Session | None = None
    seen_quote_ids: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Decision:
    event: Event
    reason: str
    changed: bool


def _time_valid(*times: datetime) -> bool:
    return all(isinstance(t, datetime) and t.tzinfo is not None
               and t.utcoffset() is not None for t in times)


def _money(*values: Decimal) -> bool:
    return all(isinstance(v, Decimal) and v.is_finite() and v >= ZERO for v in values)


def _calendar(setup: Setup, session: Session) -> bool:
    return (
        session.verified is True and bool(session.calendar_revision)
        and session.date == setup.expected_session
        and session.previous_session == setup.signal_session < session.date
        and _time_valid(setup.finalized_candle_at, setup.published_at, session.previous_closes,
                        session.opens, session.entry_cutoff, session.closes)
        and all(t.astimezone(IST).date() == session.date
                for t in (session.opens, session.entry_cutoff, session.closes))
        and setup.published_at.astimezone(IST).date() == setup.signal_session
        and session.previous_closes.astimezone(IST).date() == setup.signal_session
        and setup.finalized_candle_at.astimezone(IST).date() == setup.signal_session
        and session.previous_closes <= setup.finalized_candle_at <= setup.published_at < session.opens < session.entry_cutoff <= session.closes
    )


def _quote_ok(quote: Quote, instrument: str, now: datetime,
              max_age: timedelta, max_spread_fraction: Decimal) -> bool:
    return (
        isinstance(quote, Quote) and quote.verified is True and quote.instrument == instrument and bool(quote.source)
        and bool(quote.quote_id) and _time_valid(now, quote.timestamp, quote.received_at)
        and timedelta(0) <= now - quote.timestamp <= max_age
        and quote.timestamp <= quote.received_at <= now
        and _money(quote.bid, quote.ask, max_spread_fraction)
        and ZERO < quote.bid <= quote.ask
        and (quote.ask - quote.bid) / quote.bid <= max_spread_fraction
        and type(quote.bid_quantity) is int and type(quote.ask_quantity) is int
        and quote.bid_quantity > 0 and quote.ask_quantity > 0
    )


def evaluate_entry(state: Event, supplied_setup: Setup, session: Session | None,
                   quote: Quote | None, account: Account, limits: Limits,
                   cost: Cost | None, now: datetime) -> Decision:
    """One prospective entry transition. No inference from OHLC/LTP is allowed.

    Rejected/unverified quote observations never authorize an order. A caller
    may retry until the verified cutoff, then finalize UNRESOLVED without a fill.
    The explicit proposed quantity/cost must match the certified executable ask
    plus the frozen adverse slippage, and account evidence must be fresh.
    """
    def unchanged(reason):
        return Decision(state, reason, False)

    def changed(event):
        return Decision(event, event.reason, True)

    if state.status != Status.PENDING:
        return unchanged("TERMINAL_ALREADY_RECORDED")
    setup = state.setup
    if (supplied_setup != setup or not all((setup.study, setup.strategy, setup.revision,
                                           setup.order_key, setup.instrument, setup.config_hash, setup.candle_manifest_hash))):
        return unchanged("SETUP_IDENTITY_MISMATCH")
    if not _time_valid(now) or (state.decision_at is not None and now < state.decision_at):
        return unchanged("NON_MONOTONIC_DECISION_TIME")
    if account.paper_only is not True:
        return unchanged("PAPER_ONLY_REQUIRED")
    if (account.study, account.strategy, account.config_hash) != (
            setup.study, setup.strategy, setup.config_hash):
        return unchanged("ACCOUNT_IDENTITY_MISMATCH")
    if not isinstance(session, Session) or not _calendar(setup, session):
        return unchanged("EXPECTED_SESSION_UNVERIFIED")
    if now >= session.entry_cutoff:
        return changed(replace(state, status=Status.UNRESOLVED, decision_at=now,
                               reason="EXPECTED_ENTRY_WINDOW_MISSED",
                               session_evidence=session))
    if now < session.opens:
        return unchanged("ENTRY_WINDOW_NOT_OPEN")
    if account.entries_paused:
        return changed(replace(state, status=Status.SKIPPED, decision_at=now,
                               reason="NEW_ENTRIES_PAUSED", account_version=account.version,
                               session_evidence=session))
    if (account.reconciled is not True or not account.version or not _time_valid(account.captured_at)
            or limits.max_age <= timedelta(0)
            or not timedelta(0) <= now - account.captured_at <= limits.max_age
            or not _money(account.cash, account.equity, account.reserved_cash,
                          account.open_risk, setup.stop, limits.max_trade_risk,
                          limits.max_total_risk, limits.max_notional,
                          limits.max_fee_fraction_of_risk, limits.max_spread_fraction,
                          limits.entry_slippage)
            or account.equity <= ZERO
            or account.reserved_cash > account.cash or account.cash > account.equity
            or type(limits.max_positions) is not int or limits.max_positions <= 0
            or len(set(account.instruments)) != len(account.instruments)
            or not limits.cost_revision):
        return unchanged("ACCOUNT_OR_LIMITS_UNRECONCILED")
    if not quote or not _quote_ok(quote, setup.instrument, now, limits.max_age,
                                 limits.max_spread_fraction):
        return unchanged("QUOTE_MISSING_STALE_OR_INEXECUTABLE")
    identity = (quote.source, quote.quote_id)
    if identity in state.seen_quote_ids:
        return unchanged("DUPLICATE_QUOTE")
    if state.watermark is not None and quote.timestamp <= state.watermark:
        return unchanged("QUOTE_OUT_OF_ORDER")
    if not session.opens <= quote.timestamp <= now < session.entry_cutoff:
        return unchanged("QUOTE_OUTSIDE_EXPECTED_WINDOW")
    observed = replace(state, watermark=quote.timestamp, last_quote_id=quote.quote_id,
                       decision_at=now, quote_evidence=quote, session_evidence=session,
                       seen_quote_ids=state.seen_quote_ids + (identity,))
    price = quote.ask + limits.entry_slippage
    if (not isinstance(cost, Cost) or cost.revision != limits.cost_revision
            or type(cost.quantity) is not int or cost.quantity <= 0
            or not _money(cost.execution_price, cost.entry_fee, cost.stop_exit_fee)
            or cost.execution_price != price or cost.entry_fee + cost.stop_exit_fee <= ZERO):
        return changed(replace(observed, reason="COST_OR_SIZE_EVIDENCE_INVALID"))
    n = cost.quantity
    risk = (price - setup.stop) * n + cost.entry_fee + cost.stop_exit_fee
    notional = price * n
    if (
        setup.stop >= price or setup.stop <= ZERO
        or n > quote.ask_quantity
        or setup.instrument in account.instruments
        or len(account.instruments) >= limits.max_positions
        or notional > limits.max_notional
        or notional + cost.entry_fee > account.cash - account.reserved_cash
        or risk > limits.max_trade_risk or risk + account.open_risk > limits.max_total_risk
        or cost.entry_fee + cost.stop_exit_fee > (price - setup.stop) * n * limits.max_fee_fraction_of_risk
    ):
        return changed(replace(observed, status=Status.SKIPPED,
                               reason="RISK_CAPACITY_OR_COST_REJECTED",
                               cost_evidence=cost, account_version=account.version))
    return changed(replace(observed, status=Status.FILLED, reason="PROPOSED_PAPER_FILL",
                           fill_price=price, quantity=n, entry_fee=cost.entry_fee, risk=risk,
                           account_version=account.version, cost_evidence=cost))


@dataclass(frozen=True)
class RiskObservation:
    instrument: str
    last_valid_bid: Decimal | None = None
    watermark: datetime | None = None
    last_quote_id: str | None = None
    source: str | None = None
    status: str = "UNVERIFIED"
    decision_at: datetime | None = None
    quote_evidence: Quote | None = None
    seen_quote_ids: tuple[tuple[str, str], ...] = ()


def observe_open_risk(state: RiskObservation, quote: Quote | None, now: datetime,
                      *, session: Session | None, stop: Decimal, max_age: timedelta,
                      max_spread_fraction: Decimal) -> RiskObservation:
    """Independent surveillance, intentionally without entry-pause control.

    Records a fresh executable bid or reports stale/unverified risk. Stop breach
    is a review flag only; a separate exit transition must certify and commit it.
    """
    if not _time_valid(now) or (state.decision_at is not None and now < state.decision_at):
        return state
    if (not isinstance(session, Session) or session.verified is not True
            or not session.calendar_revision or not _time_valid(session.opens, session.closes)
            or not session.opens <= now < session.closes
            or session.date != now.astimezone(IST).date()
            or not quote or not _money(stop) or stop <= ZERO
            or not _quote_ok(quote, state.instrument, now, max_age, max_spread_fraction)):
        return replace(state, status="STALE_OR_UNVERIFIED_RISK", decision_at=now)
    if not session.opens <= quote.timestamp < session.closes:
        return replace(state, status="STALE_OR_UNVERIFIED_RISK", decision_at=now)
    if (state.watermark is not None and quote.timestamp <= state.watermark) or (
        (quote.source, quote.quote_id) in state.seen_quote_ids
    ):
        return state
    return RiskObservation(state.instrument, quote.bid, quote.timestamp, quote.quote_id,
                           quote.source, "STOP_REVIEW" if quote.bid <= stop else "OBSERVED",
                           now, quote, state.seen_quote_ids + ((quote.source, quote.quote_id),))
