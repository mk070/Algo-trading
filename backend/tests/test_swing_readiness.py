"""Synthetic private-scorecard tests; no provider, production database or orders."""
import datetime as dt
import json
from dataclasses import replace
from types import SimpleNamespace

import pandas as pd
import pytest

from app.engine import swing_readiness as module
from app.engine.nse_deep_history import DeepWindow
from app.lab import engine


@pytest.fixture
def window(monkeypatch):
    target=dt.date(2026,12,24)
    monkeypatch.setattr("app.engine.nse_deep_history.completed_session",lambda:target)
    return DeepWindow.build(target)


class FakeCache:
    def __init__(self,window,state="SUBSET_COMPLETE",ready=1):
        self.window=window
        self.report_value={**window.metadata(),"cohort_mode":"VERIFIED_SUBSET",
            "scope":"CURRENT_QUALIFIED_VERIFIED_SUBSET_NOT_POINT_IN_TIME",
            "source_discovery_coverage_state":"PARTIAL","source_audit":{"eligible":3,"attempted":3,"qualified":1,"excluded":1,"unavailable":1},
            "members_count":1,"ready_count":ready,"pending_or_retry":int(state!="SUBSET_COMPLETE"),
            "coverage_state":state,"status_counts":{"READY":ready} if ready else {"PENDING":1}}
        self.input_calls=0

    def report(self,cohort): return self.report_value
    def research_inputs(self,cohort):
        self.input_calls+=1
        days=[dt.date.fromisoformat(d) for d in self.window.expected]
        frame=pd.DataFrame({"date":days,"open":100.,"high":101.,"low":99.,"close":100.,"volume":1_000_000.})
        return {"metadata":self.report_value,"bars_by_identity":{"NSE_EQ|INE000001010":frame},
                "evaluation_start":self.window.evaluation_start}


def test_partial_no_optin_and_plan_never_load_raw_inputs(window):
    cache=FakeCache(window,state="SUBSET_PARTIAL",ready=0)
    assert module.evaluate_readiness(cache,"fixture",evaluate=True)["research_status"]=="EXPLICIT_VERIFIED_SUBSET_OPT_IN_REQUIRED"
    result=module.evaluate_readiness(cache,"fixture",allow_verified_subset=True,evaluate=True)
    assert result["research_status"]=="BACKFILL_INCOMPLETE" and not result["real_money_ready"]
    assert cache.input_calls==0 and result["strategies"]==[]
    cache=FakeCache(window)
    plan=module.evaluate_readiness(cache,"fixture",allow_verified_subset=True)
    assert plan["research_status"]=="PLAN_ONLY_EXPLICIT_EVALUATE_REQUIRED" and not plan["real_money_ready"]
    assert cache.input_calls==0
    cache.report_value["source_audit"]["attempted"]=2
    assert module.evaluate_readiness(cache,"fixture",allow_verified_subset=True,evaluate=True)["research_status"]=="FROZEN_SUBSET_SOURCE_AUDIT_INCONSISTENT"
    assert cache.input_calls==0


def test_calendar_warmup_and_embargo_boundaries(window):
    cache=FakeCache(window)
    validated,days,volume,regime,start=module._validate_dataset(cache.research_inputs("x"))
    periods=module._periods(days,start)
    assert len(periods["embargo"])==8
    assert periods["development"][0]==window.evaluation_start
    assert periods["development"][-1]<periods["embargo"][0]<periods["holdout"][0]
    assert periods["holdout"][-1]==window.target
    assert all(v=="WEAK" for v in regime.values())  # close==SMA; strictly above is False
    data=cache.research_inputs("x")
    frame=next(iter(data["bars_by_identity"].values()))
    data["bars_by_identity"]={"fixture":frame.iloc[1:]}
    with pytest.raises(ValueError,match="common calendar"):module._validate_dataset(data)


def _trade(period,index,net=5,reason="TIME_EXIT",symbol="fixture"):
    signal=period[index]
    entry=period[index+1]
    end_index=index+8 if reason=="TIME_EXIT" else len(period)-1
    exit=period[end_index]
    fee=2.
    price=100.
    qty=1
    return SimpleNamespace(entry_date=entry,exit_date=exit,signal_date=signal,qty=qty,
            entry_price=price,exit_price=price+net+fee,stop_price=50.,strategy_id="S01",
            gross_pnl=net+fee,costs=fee,net_pnl=net,r_multiple=net/50,exit_reason=reason,symbol=symbol)


def _find_gate(result,key):
    return next(i for i in result["gates"] if i["gate"]==key)


def test_negative_results_and_terminal_marks_never_pass_historical_gate(window):
    days=[dt.date.fromisoformat(d) for d in window.expected][252:552]
    trades=[_trade(days,i,net=-4) for i in range(100)]
    volumes={"fixture":dict.fromkeys(days,1_000_000.)}
    summary={"max_drawdown_pct":4.,"total_pnl":-400.,"total_trades":100,"evaluation_start":str(days[0])}
    result=module._score(trades,summary,days,volumes,{},stress=False,holdout=False)
    assert _find_gate(result,"natural_exit_sample")["status"]=="PASS"
    assert _find_gate(result,"after_cost_portfolio_pnl")["status"]=="FAIL"
    assert not result["historical_gates_pass"]
    trades=[_trade(days,i,net=5) for i in range(99)]+[_trade(days,len(days)-2,net=5,reason="END_OF_DATA")]
    summary={**summary,"total_pnl":500.}
    result=module._score(trades,summary,days,volumes,{},stress=False,holdout=False)
    assert result["terminal_marks"]==1 and result["all_trades"]["count"]==100
    assert result["natural_exits"]["count"]==99
    assert _find_gate(result,"natural_exit_sample")["status"]=="FAIL"
    assert not result["historical_gates_pass"]


def test_zero_loss_pf_indeterminate_and_no_fake_infinite_profit():
    assert module._profit_factor([5,6]) is None
    assert module._profit_factor([5,-2])==2.5
    assert module._profit_factor([-2,-3])==0


def test_isolated_stress_full_runner_does_not_change_production_constants(monkeypatch,window):
    base_cost=engine.compute_zerodha_cost(1000,"SELL")
    base_slippage=engine.SLIPPAGE_PCT
    shadow=module._stress_engine()
    assert shadow.__globals__["compute_zerodha_cost"](1000,"SELL")==pytest.approx(1.25*base_cost)
    assert shadow.__globals__["SLIPPAGE_PCT"]==pytest.approx(.002)
    assert engine.compute_zerodha_cost(1000,"SELL")==base_cost and engine.SLIPPAGE_PCT==base_slippage
    # Run identical synthetic data with real sizing/fee logic. The conservative
    # stress may reduce fills; no parameter or capital adjustment is permitted.
    monkeypatch.setitem(engine.SIGNAL_FUNCTIONS,"S01",lambda df,params:pd.Series([True]*len(df)))
    days=[dt.date.fromisoformat(d) for d in window.expected][:320]
    frame=pd.DataFrame({"date":days,"open":100.,"high":105.,"low":95.,"close":100.,"volume":1_000_000.})
    args=("S01",{"stop_atr_mult":1.5},7,{"fixture":frame},20000,.5,5)
    trades,base=engine.run_single_strategy_backtest(*args,evaluation_start=days[252])
    stressed,report=shadow(*args,evaluation_start=days[252])
    assert base["evaluation_start"]==report["evaluation_start"]==str(days[252])
    assert base["raw_signal_count"]==report["raw_signal_count"]>0
    assert trades and stressed
    assert trades[0].entry_date==stressed[0].entry_date
    assert stressed[0].entry_price>trades[0].entry_price
    assert stressed[0].exit_price<trades[0].exit_price
    assert stressed[0].costs>trades[0].costs
    # 2x fee-cap impossibility is proven separately before scenario inspection.
    severe=module.severe_fee_capacity()
    assert severe["blocks_every_entry_under_existing_fee_gate"]
    assert severe["minimum_sell_dp_plus_gst_inr"]==31.86
    assert severe["maximum_allowed_round_trip_fee_inr"]==25.0
    assert engine.SLIPPAGE_PCT==base_slippage


def test_full_synthetic_evaluator_all_candidates_no_orders_even_if_gates_look_positive(monkeypatch,window):
    cache=FakeCache(window)
    # Simulated positive-looking outputs cannot become real readiness; every
    # candidate is evaluated in canonical order, base+stress and both periods.
    calls=[]
    def runner(sid,params,holding,bars,capital,risk,max_positions,evaluation_start):
        calls.append((sid,holding,capital,risk,max_positions,evaluation_start))
        return [],{"total_trades":0,"total_pnl":0,"max_drawdown_pct":0,"evaluation_start":str(evaluation_start)}
    monkeypatch.setattr(engine,"run_single_strategy_backtest",runner)
    monkeypatch.setattr(module,"_stress_engine",lambda:runner)
    result=module.evaluate_readiness(cache,"fixture",allow_verified_subset=True,evaluate=True)
    assert [s["strategy_id"] for s in result["strategies"]]==[f"S{i:02d}" for i in range(1,11)]
    assert len(calls)==40 and all(c[1:5]==(7,20000,.5,5) for c in calls)
    assert not result["real_money_ready"] and result["status"]=="NOT_READY"
    assert all(s["research_status"]=="FAILED_HISTORICAL_GATES" for s in result["strategies"])
    assert {g["gate"] for g in result["unresolved_live_gates"]}>={"independent_forward_paper","historical_selection_audit"}
    json.dumps(result,allow_nan=False)


def test_cli_partial_only_and_registry_change_fail_closed(monkeypatch,window,capsys):
    import sys
    partial=FakeCache(window,state="SUBSET_PARTIAL",ready=0)
    monkeypatch.setattr(module.nse_deep_history,"DeepCache",lambda path:partial)
    monkeypatch.setattr(sys,"argv",["readiness","--cache","synthetic.db","--cohort","fixture","--verified-subset","--evaluate"])
    module.main()
    report=json.loads(capsys.readouterr().out)
    assert report["research_status"]=="BACKFILL_INCOMPLETE" and partial.input_calls==0
    complete=FakeCache(window)
    monkeypatch.setattr(module,"load_registry_yaml",lambda:[])
    result=module.evaluate_readiness(complete,"fixture",allow_verified_subset=True,evaluate=True)
    assert result["research_status"]=="LOCKED_REGISTRY_OR_CAPITAL_CHANGED" and complete.input_calls==0



def test_apparent_historical_pass_still_not_ready(monkeypatch,window):
    cache=FakeCache(window)
    fake=lambda *args,**kwargs:([],{})
    monkeypatch.setattr(engine,"run_single_strategy_backtest",fake)
    monkeypatch.setattr(module,"_stress_engine",lambda:fake)
    monkeypatch.setattr(module,"_score",lambda *args,**kwargs:{"historical_gates_pass":True})
    result=module.evaluate_readiness(cache,"fixture",allow_verified_subset=True,evaluate=True)
    assert all(s["research_status"]=="HISTORICAL_SCREEN_PASS_ONLY" for s in result["strategies"])
    assert result["status"]=="NOT_READY" and result["real_money_ready"] is False
    assert all(s["real_money_ready"] is False for s in result["strategies"])
    assert all(g["status"]=="MISSING" for g in result["unresolved_live_gates"])
