"""No provider/production/cache calls; synthetic temporary SQLite only."""
import datetime as dt
from dataclasses import replace

import pytest

from app.engine.nse_deep_history import (
    DeepWindow, DeepCache, inspect_history, run_deep_batch, SCOPE,
)
from app.engine.nse_discovery import Candle, DiscoveryPolicy, ProviderFailure, parse_master, expected_sessions
from app.engine.nse_discovery_store import DiscoveryStore, RequestBudget

TARGET=dt.date(2026,12,24)
POLICY=DiscoveryPolicy()


class Clock:
    def __init__(self): self.now=1_800_000_000.
    def __call__(self): return self.now
    def sleep(self,seconds): self.now+=seconds


def instrument(number=1):
    isin=f"INE{number:06d}010"
    return parse_master([{"segment":"NSE_EQ","exchange":"NSE","instrument_type":"EQ","security_type":"NORMAL",
                          "instrument_key":f"NSE_EQ|{isin}","isin":isin,"trading_symbol":f"STOCK{number:03d}",
                          "name":f"STOCK{number:03d} COMPANY LTD","lot_size":1}])[0][0]


def bars(dates, price=100.):
    return [Candle(day,price,price*1.01,price*.99,price,2_000_000.) for day in dates]


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setattr("app.engine.nse_deep_history.completed_session",lambda:TARGET)
    return DeepWindow.build(TARGET)


def make_source(tmp_path,count=3,complete=True):
    clock=Clock()
    origin=DiscoveryStore(tmp_path/"source.sqlite3",clock,clock.sleep)
    instruments=[instrument(i) for i in range(1,count+1)]
    owner=origin.acquire_lease()
    origin.store_master(instruments,{"eligible_equities":count},owner)
    baseline=bars(expected_sessions(TARGET,POLICY.history_days))
    for item in instruments if complete else instruments[:-1]:
        origin.record_result(item,TARGET,POLICY,
            {"status":"QUALIFIED","qualified":True,"fresh":True,"has_data":True,
             "enough_history":True,"liquid":True,"latest_session":TARGET.isoformat()},
            owner,history=baseline)
    origin.release_lease(owner)
    return origin,clock,instruments,baseline


class FakeClient:
    def __init__(self,win,fail=None):
        self.calls=[];self.window=win;self.fail=fail
    def configured(self): return True
    def fetch_history(self,item,start,end):
        self.calls.append((item.identity,start,end))
        assert start==self.window.start and end==self.window.target
        if self.fail: raise self.fail
        return bars(self.window.expected)


def test_five_year_window_has_independent_warmup_and_verified_eval(window):
    assert window.start==dt.date(2021,12,24)
    assert window.target==TARGET
    assert window.evaluation_start.isoformat()==window.expected[252]
    assert window.metadata()["evaluation_sessions"]>900
    assert window.metadata()["scope"]==SCOPE
    assert window.metadata()["paper_study_unchanged"]


def test_full_window_and_missingness_no_fill(window):
    old=bars(expected_sessions(TARGET,POLICY.history_days))
    all_bars=bars(window.expected)
    result=inspect_history(instrument(),all_bars,old,window,POLICY)
    assert result["status"]=="READY" and result["overlap_sessions"]==len(old)
    edited=all_bars[5:250]+all_bars[251:]
    result=inspect_history(instrument(),edited,old,window,POLICY)
    assert result["status"]=="INCOMPLETE_HISTORY"
    assert result["missing_warmup"]==6 and result["missing_evaluation"]==0
    assert result["missing_sessions"]==list(window.expected[:5])+[window.expected[250]]
    assert not result["ready"]


def test_overlap_basis_and_corporate_action_fail_closed(window):
    old=bars(expected_sessions(TARGET,POLICY.history_days))
    base=bars(window.expected)
    revised=base[:-1]+[replace(base[-1],volume=2_001_000.)]
    assert inspect_history(instrument(),revised,old,window,POLICY)["status"]=="OVERLAP_REVIEW"
    gap=bars(window.expected[:20],200.)+base[20:]
    assert inspect_history(instrument(),gap,old,window,POLICY)["status"]=="CORPORATE_ACTION_REVIEW"
    assert inspect_history(instrument(),base[:-1],old,window,POLICY)["status"]=="STALE_DATA"


def test_complete_source_batch_resumes_no_duplicate_requests_or_mutation(tmp_path,window):
    origin,clock,instruments,baseline=make_source(tmp_path)
    cache=DeepCache(tmp_path/"deep.sqlite3")
    client=FakeClient(window)
    budget=RequestBudget(per_batch=2)
    before=origin.report(TARGET,POLICY,limit=0)
    a=run_deep_batch(origin,cache,client,window,POLICY,budget)
    assert a["status"]=="BATCH_BUDGET" and a["requests"]==2 and a["pending_or_retry"]==1
    b=run_deep_batch(origin,cache,client,window,POLICY,budget)
    assert b["cohort_id"]==a["cohort_id"] and b["ready_count"]==3 and b["coverage_state"]=="COMPLETE"
    c=run_deep_batch(origin,cache,client,window,POLICY,budget)
    assert c["requests"]==0 and len(client.calls)==3
    assert len({call[0] for call in client.calls})==3
    assert origin.history(instruments[0].identity)==baseline
    assert origin.report(TARGET,POLICY,limit=0)["status_counts"]==before["status_counts"]
    assert origin.report(TARGET,POLICY,limit=0)["request_budget"]["used_30min"]==3
    report=cache.research_inputs(c["cohort_id"])
    assert set(report["bars_by_identity"])=={x.identity for x in instruments}
    assert report["evaluation_start"]==window.evaluation_start
    assert all(len(f)==len(window.expected) for f in report["bars_by_identity"].values())


def test_partial_discovery_and_shared_lease_never_call_provider(tmp_path,window):
    origin,clock,instruments,base=make_source(tmp_path,complete=False)
    cache=DeepCache(tmp_path/"deep.sqlite3")
    client=FakeClient(window)
    out=run_deep_batch(origin,cache,client,window,POLICY)
    assert out["status"]=="DISCOVERY_NOT_COMPLETE" and client.calls==[] and not cache.path.exists()
    owner=origin.acquire_lease()
    try:
        assert run_deep_batch(origin,cache,client,window,POLICY)["status"]=="BUSY"
        assert client.calls==[]
    finally: origin.release_lease(owner)
    with pytest.raises(ValueError,match="separate"):
        run_deep_batch(origin,DeepCache(origin.path),client,window,POLICY)


def test_shared_budget_and_cooldown_honor_existing_ledger(tmp_path,window):
    origin,clock,instruments,base=make_source(tmp_path)
    owner=origin.acquire_lease()
    origin.reserve_request(instruments[0],TARGET,RequestBudget(),owner)
    origin.release_lease(owner)
    cache=DeepCache(tmp_path/"deep.sqlite3")
    client=FakeClient(window)
    out=run_deep_batch(origin,cache,client,window,POLICY,RequestBudget(rolling_30min=1))
    assert out["status"]=="ROLLING_REQUEST_BUDGET" and client.calls==[]
    clock.now+=1801
    client.fail=ProviderFailure("RATE_LIMITED","rate limit",120,True)
    out=run_deep_batch(origin,cache,client,window,POLICY)
    assert out["status"]=="RATE_LIMITED" and out["requests"]==1
    client.fail=None
    out=run_deep_batch(origin,cache,client,window,POLICY)
    assert out["status"]=="RATE_LIMIT_COOLDOWN" and len(client.calls)==1
    assert origin.report(TARGET,POLICY,limit=0)["status_counts"]=={"QUALIFIED":3}


def test_membership_has_no_fixed_seventy_cap(tmp_path,window):
    cache=DeepCache(tmp_path/"deep.sqlite3")
    cache.initialize()
    items=[(instrument(i),"fixture") for i in range(1,90)]
    cohort=cache.cohort(window,POLICY,items)
    report=cache.report(cohort)
    assert report["members_count"]==89 and report["status_counts"]=={"PENDING":89}



def test_plan_cli_never_constructs_client_or_creates_cache(tmp_path, window, capsys, monkeypatch):
    import json, sys
    from app.engine import nse_deep_history as module
    monkeypatch.setattr(module,"UpstoxDiscoveryClient",lambda:pytest.fail("plan must not construct a provider"))
    source=tmp_path/"absent-source.sqlite3"
    cache=tmp_path/"absent-deep.sqlite3"
    monkeypatch.setattr(sys,"argv",["deep","--target",TARGET.isoformat(),"--source",str(source),"--cache",str(cache)])
    module.main()
    out=json.loads(capsys.readouterr().out)
    assert out["status"]=="PLAN_ONLY" and out["requests"]==0
    assert not source.exists() and not cache.exists()


def test_retry_waiting_and_paginated_member_diagnostics(tmp_path,window):
    origin,clock,instruments,base=make_source(tmp_path,count=1)
    cache=DeepCache(tmp_path/"deep.sqlite3")
    client=FakeClient(window,ProviderFailure("FETCH_ERROR","fixture failure",300))
    first=run_deep_batch(origin,cache,client,window,POLICY)
    assert first["status"]=="WAITING_RETRY" and first["pending_or_retry"]==1
    second=run_deep_batch(origin,cache,client,window,POLICY)
    assert second["status"]=="WAITING_RETRY" and second["requests"]==0
    items=cache.details(first["cohort_id"])
    assert items[0]["metrics"]["reason"]=="fixture failure" and items[0]["attempts"]==1
    assert len(client.calls)==1
    clock.now+=301
    client.fail=None
    third=run_deep_batch(origin,cache,client,window,POLICY)
    assert third["ready_count"]==1 and third["coverage_state"]=="COMPLETE"
    assert cache.details(first["cohort_id"])[0]["attempts"]==2


def test_deep_replay_uses_separate_warmup_development_and_holdout(tmp_path,window):
    from app.engine.nse_deep_backtest import run_deep_research
    origin,clock,instruments,base=make_source(tmp_path,count=1)
    cache=DeepCache(tmp_path/"deep.sqlite3")
    client=FakeClient(window)
    cohort=run_deep_batch(origin,cache,client,window,POLICY)["cohort_id"]
    report=run_deep_research(cache,cohort,7)
    assert len(report["strategies"])==10 and report["ready_symbols"]==1
    assert report["development"][0]==window.evaluation_start.isoformat()
    assert report["development"][1]<report["holdout"][0] and report["holdout"][1]==TARGET.isoformat()
    assert all(s["development"]["evaluation_start"]==report["development"][0] and s["holdout"]["evaluation_start"]==report["holdout"][0] for s in report["strategies"])
    assert len(client.calls)==1
