"""Synthetic audit fixtures only; no DB, provider, orders or market samples."""
import copy
import datetime as dt
import hashlib

import pytest

from scripts.fno_forward_audit import audit_forward
from scripts.fno_strategist import adverse, fee
from app.fno.research import IST
from test_fno_readiness import DAY, SID, archive_slot, trade


def report(archive, events, **kwargs):
    return audit_forward(archive, events, start=DAY, through=DAY,
                         export_as_of="2026-12-07T18:00:00+05:30", **kwargs)


def test_missing_does_not_become_zero_trade_performance_or_zero_open_risk():
    r = report([], [])
    assert r["archive"] == {"expected_slots":24, "verified_unique_slots":0, "unobserved_slots":24,
                            "coverage":0, "invalid_rows":0, "ambiguous_duplicate_slots":0}
    assert r["observed_quote_economics"]["modeled_full_premium_plus_both_fees_inr"] is None
    assert r["account_state"] is None and r["attempt_audit"] is None
    assert r["outcomes"]["closed_interval_only_peak_combined_full_risk_inr"] is None
    assert not r["real_money_ready"]


def test_price_only_and_all_quote_gates_distinct_and_exit_slots_not_entry_opportunities():
    cheap, expensive, late = [archive_slot(i) for i in (0,1,23)]
    for c in expensive["contracts"]:
        c.update(bid=210.8, ask=210.85)
    cheap["contracts"][0]["ask_size"] = 1
    r=report([cheap,expensive,late],[])
    c=r["observed_quote_economics"]["counts"]
    assert c["pre_entry_cutoff_slots"]==2 and c["exit_observation_slots"]==1
    assert c["contracts_observed_before_entry_cutoff"]==4
    assert c["within_cap_price_only"]==2 and c["above_cap_price_only"]==2
    assert c["passes_all_observed_entry_quote_gates_at_initial_cash"]==1
    assert r["observed_quote_economics"]["observed_gate_reasons"]["INSUFFICIENT_EXECUTABLE_ASK_DEPTH"]==1
    assert r["outcomes"]["event_counts"]["ENTRY"]==0


def test_exact_matching_rejection_and_immutable_archive_key():
    slot=archive_slot(2)
    c=slot["contracts"][0]
    c.update(bid=210.8,ask=210.85)
    price=adverse(c["ask"],c["tick_size"],True)
    fees=round(fee(price,65,"BUY")+fee(price,65,"SELL"),2)
    risk=round(price*65+fees,2)
    identity=hashlib.sha256(f"fno-paper-v1|{SID}|REJECTED|candidate".encode()).hexdigest()
    e={"event_id":identity,"strategy_id":SID,"strategy_revision":1,"strategy_template":"OPENING_RANGE",
       "strategy_parameters":{"opening_bars":2},"session_date":DAY.isoformat(),"event_type":"REJECTED","signal_key":"candidate",
       "observed_at":slot["observed_at"],"contract":copy.deepcopy(c),"quantity":65,"price":price,"fees":fees,
       "total_risk":risk,"reason":"ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP"}
    r=report([slot],[e])
    assert r["outcomes"]["provenance_and_lifecycle_counts"]["REJECTED_CAP_ARITHMETIC_VERIFIED"]==1
    assert r["outcomes"]["verified_cap_rejection_full_risk_inr"]["min"]==risk
    e["total_risk"]+=1
    r=report([slot],[e])
    assert r["outcomes"]["provenance_and_lifecycle_counts"]["REJECTED_CAP_NOT_VERIFIED_AT_INITIAL_CASH"]==1
    bad=report([{"key":"fno_paper:v1:sample:BAD:02","value_json":slot}],[e])
    assert bad["archive"]["invalid_rows"]==1 and bad["archive"]["verified_unique_slots"]==0
    assert bad["outcomes"]["provenance_and_lifecycle_counts"]["REJECTED_EXACT_ARCHIVE_UNAVAILABLE"]==1


def test_dedup_ambiguous_archive_slot_excluded_not_counted_or_cherry_picked():
    a=archive_slot(0)
    b=copy.deepcopy(a); b["contracts"][0]["ask"]=25
    r=report([a,b,a],[])
    assert r["archive"]["ambiguous_duplicate_slots"]==1
    assert r["archive"]["verified_unique_slots"]==0


def test_signal_followup_coverage_exact_later_clock_and_exit_lag():
    events=trade(); slot=archive_slot(2,events[0])
    at=dt.datetime.fromisoformat(events[1]["observed_at"])
    attempt={"session_date":DAY.isoformat(),"started_at":(at-dt.timedelta(seconds=2)).isoformat(),
             "finished_at":(at+dt.timedelta(seconds=1)).isoformat(),"observation_at":at.isoformat(),"completed_evaluation":True}
    r=report([slot],events,attempts=[attempt]); o=r["outcomes"]
    assert o["provenance_and_lifecycle_counts"]["VERIFIED_CLOSED_PAIRS"]==1
    assert o["provenance_and_lifecycle_counts"]["SIGNAL_EXACT_ARCHIVE_MATCH"]==1
    assert o["followup_coverage"]["signals_with_later_recorded_attempt_observation"]==1
    assert o["late_exits"]==1 and o["observed_exit_lag_after_planned_seconds"]["max"]==1
    assert o["closed_interval_only_peak_concurrent_positions"]==1
    assert o["closed_interval_only_peak_combined_full_risk_inr"]==events[1]["total_risk"]
    late=(dt.datetime.fromisoformat(events[0]["observed_at"])+dt.timedelta(minutes=10))
    attempt={**attempt,"started_at":late.isoformat(),"finished_at":late.isoformat(),"observation_at":late.isoformat()}
    assert report([slot],events,attempts=[attempt])["outcomes"]["followup_coverage"]["signals_without_later_recorded_attempt_observation"]==1


def test_cancelled_trade_conflict_and_unresolved_entry_not_counted_as_closed():
    events=trade(); cancel=copy.deepcopy(events[-1]); cancel["event_type"]="CANCEL"
    cancel["event_id"]=hashlib.sha256(f"fno-paper-v1|{SID}|CANCEL|single".encode()).hexdigest()
    assert report([],events+[cancel])["outcomes"]["ambiguous_lifecycles"]==1
    r=report([],events[:2]); assert r["outcomes"]["unclosed_or_unresolved_signal_lifecycles"]==1
    assert r["outcomes"]["closed_interval_only_peak_combined_full_risk_inr"] is None


def test_reject_future_or_unverified_calendar():
    with pytest.raises(ValueError):
        audit_forward([],[],start=DAY,through=DAY,export_as_of="2026-12-07T10:00:00+05:30")
    with pytest.raises(ValueError):
        audit_forward([],[],start=dt.date(2099,1,1),through=dt.date(2099,1,1),export_as_of="2099-01-02T21:00:00+05:30")


def test_duplicate_attempt_cannot_prove_later_quote_and_mixed_revision_rejected():
    events=trade()
    t=dt.datetime.fromisoformat(events[1]["observed_at"])
    a={"session_date":DAY.isoformat(),"started_at":t.isoformat(),"finished_at":t.isoformat(),
       "observation_at":t.isoformat(),"completed_evaluation":True}
    r=report([],events,attempts=[a,a])
    assert r["attempt_audit"]["invalid_or_duplicate_attempts"]==1
    assert r["attempt_audit"]["recorded_attempts"]==0
    assert r["outcomes"]["followup_coverage"]["signals_without_later_recorded_attempt_observation"]==1
    events[0]["strategy_revision"]=2
    r=report([],events)
    assert r["outcomes"]["invalid_event_rows"]==1 and r["outcomes"]["provenance_and_lifecycle_counts"]["VERIFIED_CLOSED_PAIRS"]==0


def test_combined_exposure_is_closed_interval_bound_not_account_guarantee():
    one=trade(); two=copy.deepcopy(one); sid="NIFTY_15M_20BAR_EMA50"
    for e in two:
        e.update(strategy_id=sid,strategy_template="TREND_BREAKOUT",strategy_parameters={"lookback_bars":20,"ema_period":50})
        e["event_id"]=hashlib.sha256(f"fno-paper-v1|{sid}|{e['event_type']}|single".encode()).hexdigest()
    r=report([],one+two)
    assert r["outcomes"]["closed_interval_only_peak_concurrent_positions"]==2
    assert r["outcomes"]["closed_interval_only_peak_combined_full_risk_inr"]==round(2*one[1]["total_risk"],2)
    assert r["account_state"] is None
    assert r["outcomes"]["provenance_and_lifecycle_counts"]["VERIFIED_CLOSED_PAIRS"]==2


def test_state_checks_baseline_accounts_and_never_assumes_zero_if_invalid():
    state={"version":"fno-paper-v1","last_observation":{"observed_at":"2026-12-07T15:16:00+05:30"},"accounts":{}}
    from scripts.fno_forward_audit import DEFINITIONS
    for sid,d in DEFINITIONS.items():
        state["accounts"][sid]={"initial_capital":20000,"cash":20000,"realized_pnl":0,
                                "revision":d["revision"],"template":d["template"],"parameters":d["parameters"],"enabled":True,
                                "open_position":None,"pending_signal":{"total_risk":1500}}
    a=report([],[],state=state)["account_state"]
    assert a["status"]=="RECORDED_STATE" and a["combined_open_or_pending_full_risk_inr"]==3000 and a["snapshot_session_matches_through"]
    state["accounts"][SID]["pending_signal"]["total_risk"]=2001
    a=report([],[],state=state)["account_state"]
    assert a["status"]=="UNAVAILABLE" and "combined_open_or_pending_full_risk_inr" not in a