from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import pytest

from app.lab.prospective_policy import (
    Account, Cost, Event, IST, Limits, Quote, RiskObservation, Session, Setup,
    Status, evaluate_entry, observe_open_risk,
)


def t(day, hour, minute, second=0):
    return datetime(2026, 12, day, hour, minute, second, tzinfo=IST)


@pytest.fixture
def inputs():
    setup = Setup("study", "S01", "v1", "published-order", "NSE_EQ|ISIN",
                  date(2026, 12, 28), t(28, 17, 15), date(2026, 12, 29),
                  D("96"), "frozen", t(28, 16, 0), "manifest")
    session = Session(date(2026, 12, 29), date(2026, 12, 28), t(29, 9, 15),
                      t(29, 9, 30), t(29, 15, 30), "official-v1", True, t(28,15,30))
    quote = Quote(setup.instrument, "verified-book", "q1", t(29, 9, 16, 0),
                  t(29, 9, 16, 1), D("99.9"), D("100"), 50, 50, True)
    now = t(29, 9, 16, 2)
    account = Account("study", "S01", "frozen", "a1", now, D("20000"), D("20000"),
                      D("0"), D("0"), (), True, True, False)
    limits = Limits(5, D("100"), D("500"), D("4000"), D(".25"), D(".01"),
                    timedelta(seconds=5), "fees-v1", D(".05"))
    cost = Cost("fees-v1", 20, D("100.05"), D("2"), D("2"))
    return dict(state=Event(setup), supplied_setup=setup, session=session, quote=quote,
                account=account, limits=limits, cost=cost, now=now)


def test_exact_published_prospective_paper_proposal(inputs):
    result = evaluate_entry(**inputs)
    assert result.changed and result.event.status == Status.FILLED
    assert result.event.fill_price == D("100.05")
    assert result.event.risk == D("85.00")
    assert result.event.quantity == 20 and result.event.account_version == "a1"
    assert result.event.quote_evidence == inputs["quote"]
    assert result.event.cost_evidence == inputs["cost"]
    assert result.event.session_evidence == inputs["session"]
    assert result.event.decision_at > result.event.watermark


@pytest.mark.parametrize("field,value", [("order_key","unpublished"),("revision","v2"),
    ("config_hash","other"),("instrument","NSE_EQ|OTHER"),("candle_manifest_hash","revised")])
def test_exact_lineage_required(inputs, field, value):
    inputs["supplied_setup"] = replace(inputs["supplied_setup"], **{field:value})
    result = evaluate_entry(**inputs)
    assert not result.changed and result.reason == "SETUP_IDENTITY_MISMATCH"


@pytest.mark.parametrize("field,value", [("verified",False),("date",date(2026,12,30)),
    ("previous_session",date(2026,12,27)),("calendar_revision","")])
def test_no_calendar_guess(inputs, field, value):
    inputs["session"] = replace(inputs["session"], **{field:value})
    assert evaluate_entry(**inputs).reason == "EXPECTED_SESSION_UNVERIFIED"


def test_missing_expected_session_never_shift_fill(inputs):
    session = inputs["session"]
    inputs["session"] = None
    inputs["now"] = t(30,9,16)
    assert evaluate_entry(**inputs).reason == "EXPECTED_SESSION_UNVERIFIED"
    inputs["session"] = session
    result = evaluate_entry(**inputs)
    assert result.event.status == Status.UNRESOLVED
    assert result.event.fill_price is None


@pytest.mark.parametrize("field,value", [("timestamp",t(29,9,15,30)),("received_at",t(29,9,17)),
    ("instrument","wrong"),("bid",D("0")),("ask",D("1000")),("ask_quantity",0),
    ("verified",False),("quote_id","")])
def test_invalid_quote_is_never_fill(inputs, field, value):
    inputs["quote"] = replace(inputs["quote"], **{field:value})
    outcome = evaluate_entry(**inputs)
    assert not outcome.changed and outcome.event.status == Status.PENDING


def test_ltp_ohlc_or_missing_quote_no_fill(inputs):
    inputs["quote"] = {"price": 100, "price_kind": "LAST_TRADED_PRICE_NOT_EXECUTABLE"}
    assert evaluate_entry(**inputs).reason == "QUOTE_MISSING_STALE_OR_INEXECUTABLE"
    inputs["quote"] = None
    assert evaluate_entry(**inputs).reason == "QUOTE_MISSING_STALE_OR_INEXECUTABLE"


def test_no_backdated_quote_or_decision(inputs):
    inputs["quote"] = replace(inputs["quote"], timestamp=t(29,9,14,59))
    inputs["now"] = t(29,9,15,1)
    inputs["quote"] = replace(inputs["quote"], received_at=inputs["now"])
    inputs["account"] = replace(inputs["account"], captured_at=inputs["now"])
    assert evaluate_entry(**inputs).reason == "QUOTE_OUTSIDE_EXPECTED_WINDOW"
    inputs["state"] = replace(inputs["state"], decision_at=t(29,9,16))
    assert evaluate_entry(**inputs).reason == "NON_MONOTONIC_DECISION_TIME"


def test_duplicate_and_out_of_order_quotes(inputs):
    inputs["cost"] = None
    first = evaluate_entry(**inputs)
    assert first.event.status == Status.PENDING and first.changed
    inputs["state"] = first.event
    assert evaluate_entry(**inputs).reason == "DUPLICATE_QUOTE"
    inputs["quote"] = replace(inputs["quote"], quote_id="different", timestamp=t(29,9,15,59))
    assert evaluate_entry(**inputs).reason == "QUOTE_OUT_OF_ORDER"


def test_terminal_is_idempotent(inputs):
    first = evaluate_entry(**inputs)
    inputs["state"] = first.event
    inputs["now"] += timedelta(days=1)
    second = evaluate_entry(**inputs)
    assert not second.changed and second.event is first.event


@pytest.mark.parametrize("field,value", [("reconciled",False),("paper_only",False),
    ("version",""),("captured_at",t(29,9,15)),("config_hash","other")])
def test_no_unauthorized_or_unreconciled_entry(inputs, field, value):
    inputs["account"] = replace(inputs["account"], **{field:value})
    assert evaluate_entry(**inputs).event.status == Status.PENDING


@pytest.mark.parametrize("field,value", [("cash",D("2000")),("reserved_cash",D("19000")),
    ("open_risk",D("450")),("instruments",("NSE_EQ|ISIN",)),
    ("instruments",("a","b","c","d","e"))])
def test_risk_capacity_fail_closed(inputs, field, value):
    inputs["account"] = replace(inputs["account"], **{field:value})
    outcome = evaluate_entry(**inputs)
    assert outcome.event.status == Status.SKIPPED and outcome.event.fill_price is None


def test_wrong_cost_revision_or_unmatched_slippage(inputs):
    inputs["cost"] = replace(inputs["cost"], revision="not-frozen")
    outcome = evaluate_entry(**inputs)
    assert outcome.event.status == Status.PENDING and outcome.reason == "COST_OR_SIZE_EVIDENCE_INVALID"
    inputs["cost"] = replace(inputs["cost"], revision="fees-v1", execution_price=D("100"))
    assert evaluate_entry(**inputs).reason == "COST_OR_SIZE_EVIDENCE_INVALID"


def test_depth_and_fee_cap(inputs):
    inputs["quote"] = replace(inputs["quote"], ask_quantity=1)
    assert evaluate_entry(**inputs).event.status == Status.SKIPPED
    inputs["quote"] = replace(inputs["quote"], ask_quantity=50)
    inputs["cost"] = replace(inputs["cost"], entry_fee=D("25"))
    assert evaluate_entry(**inputs).event.status == Status.SKIPPED


def test_pause_does_not_suspend_open_risk(inputs):
    inputs["account"] = replace(inputs["account"], entries_paused=True,
                                instruments=("NSE_EQ|ISIN",))
    assert evaluate_entry(**inputs).reason == "NEW_ENTRIES_PAUSED"
    quote = replace(inputs["quote"], bid=D("95.90"), ask=D("96"))
    kwargs = dict(session=inputs["session"], stop=D("96"), max_age=inputs["limits"].max_age,
                  max_spread_fraction=inputs["limits"].max_spread_fraction)
    observed = observe_open_risk(RiskObservation(quote.instrument), quote, inputs["now"], **kwargs)
    assert observed.status == "STOP_REVIEW" and observed.last_valid_bid == D("95.90")
    stale = observe_open_risk(observed, None, inputs["now"], **kwargs)
    assert stale.status == "STALE_OR_UNVERIFIED_RISK" and stale.last_valid_bid == observed.last_valid_bid
    assert stale.watermark == observed.watermark

def test_candle_must_be_finalized_after_prior_verified_close(inputs):
    setup = replace(inputs["supplied_setup"], finalized_candle_at=t(28, 9, 30))
    inputs["supplied_setup"] = setup
    inputs["state"] = Event(setup)
    assert evaluate_entry(**inputs).reason == "EXPECTED_SESSION_UNVERIFIED"


def test_zero_fee_evidence_and_unverified_shadow_not_valid(inputs):
    inputs["cost"] = replace(inputs["cost"], entry_fee=D(0), stop_exit_fee=D(0))
    assert evaluate_entry(**inputs).reason == "COST_OR_SIZE_EVIDENCE_INVALID"
    inputs["quote"] = {"price": 100, "price_kind": "LAST_TRADED_PRICE_NOT_EXECUTABLE"}
    assert evaluate_entry(**inputs).reason == "QUOTE_MISSING_STALE_OR_INEXECUTABLE"


def test_open_risk_closed_session_preserves_mark_not_fill(inputs):
    q = inputs["quote"]
    kwargs = dict(session=inputs["session"], stop=D("96"),
                  max_age=inputs["limits"].max_age,
                  max_spread_fraction=inputs["limits"].max_spread_fraction)
    state = observe_open_risk(RiskObservation(q.instrument), q, inputs["now"], **kwargs)
    closed = observe_open_risk(state, q, t(29,15,30), **kwargs)
    assert closed.status == "STALE_OR_UNVERIFIED_RISK"
    assert closed.last_valid_bid == q.bid
    assert observe_open_risk(closed, q, inputs["now"], **kwargs) == closed
