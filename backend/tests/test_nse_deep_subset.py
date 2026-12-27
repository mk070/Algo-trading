"""Explicit subset opt-in, frozen audit and shared budget; temporary data only."""
import datetime as dt
import json
from dataclasses import replace

import pytest
from app.engine.nse_deep_history import DeepCache, DeepWindow, run_deep_batch
from app.engine.nse_deep_subset import SubsetCache, freeze_verified_subset, run_verified_subset_batch, SUBSET_SCOPE
from app.engine.nse_deep_backtest import run_deep_research
from app.engine.nse_discovery import Candle, DiscoveryPolicy, ProviderFailure, parse_master, expected_sessions, qualify
from app.engine.nse_discovery_store import DiscoveryStore, RequestBudget

TARGET=dt.date(2026,12,24)
POLICY=DiscoveryPolicy()


class Clock:
    def __init__(self): self.now=1_800_000_000.
    def __call__(self): return self.now
    def sleep(self,seconds): self.now+=seconds


def item(n):
    isin=f"INE{n:06d}010"
    return parse_master([{"segment":"NSE_EQ","exchange":"NSE","instrument_type":"EQ","security_type":"NORMAL",
                          "instrument_key":f"NSE_EQ|{isin}","isin":isin,"trading_symbol":f"STOCK{n:03d}",
                          "name":f"STOCK{n:03d} LTD","lot_size":1}])[0][0]


def bars(dates,price=100.,volume=2_000_000.):
    return [Candle(d,price,price*1.01,price*.99,price,volume) for d in dates]


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setattr("app.engine.nse_deep_history.completed_session",lambda:TARGET)
    return DeepWindow.build(TARGET)


def source(tmp_path,all_attempted=True):
    clock=Clock()
    store=DiscoveryStore(tmp_path/"rolling.sqlite3",clock,clock.sleep)
    names=[item(n) for n in (1,2,3)]
    owner=store.acquire_lease()
    store.store_master(names,{"eligible_equities":len(names)},owner)
    dates=expected_sessions(TARGET,POLICY.history_days)
    full=bars(dates)
    for stock,data in [(names[0],full),(names[1],bars(dates,volume=1000)),(names[2],full[:-1])]:
        if stock==names[2] and not all_attempted:continue
        metrics=qualify(stock,data,TARGET,POLICY)
        store.record_result(stock,TARGET,POLICY,metrics,owner,history=data,
                            retry_seconds=1800 if metrics["status"]=="STALE_DATA" else None)
    store.release_lease(owner)
    return store,clock,names,full


def freeze(store,cache,window,**kwargs):
    return freeze_verified_subset(store,cache,window,policy=POLICY,expected_eligible=kwargs.get("eligible",3),
            expected_qualified=kwargs.get("qualified",1),expected_unavailable=kwargs.get("unavailable",1))


class FakeClient:
    def __init__(self,window,fail=None):
        self.window=window; self.fail=fail;self.calls=[]
    def configured(self):return True
    def fetch_history(self,item,start,end):
        self.calls.append(item.identity)
        assert start==self.window.start and end==self.window.target
        if self.fail:raise self.fail
        return bars(self.window.expected)


def test_freeze_all_attempted_audit_and_original_complete_gate(tmp_path,window):
    store,clock,names,base=source(tmp_path)
    cache=SubsetCache(tmp_path/"subset.sqlite3")
    before=store.report(TARGET,POLICY,limit=0)
    assert before["coverage_state"]=="PARTIAL"
    result=freeze(store,cache,window)
    assert result["status"]=="FROZEN" and result["requests"]==0 and result["scope"]==SUBSET_SCOPE
    assert result["source_discovery_coverage_state"]=="PARTIAL" and result["coverage_state"]=="SUBSET_PARTIAL"
    audit=result["source_audit"]
    assert (audit["eligible"],audit["attempted"],audit["qualified"],audit["excluded"],audit["unavailable"])==(3,3,1,1,1)
    assert audit["eligible_status_counts"]=={"QUALIFIED":1,"ILLIQUID":1,"STALE_DATA":1}
    assert audit["unavailable_status_counts"]=={"STALE_DATA":1}
    assert audit["unavailable_identities"]==[{"identity":names[2].identity,"status":"STALE_DATA"}]
    assert "point-in-time" in result["selection_bias_warning"]
    assert cache.baseline(result["cohort_id"],names[0].identity)==base
    assert freeze(store,cache,window)["cohort_id"]==result["cohort_id"]
    client=FakeClient(window)
    assert run_deep_batch(store,DeepCache(tmp_path/"full.sqlite3"),client,window,POLICY)["status"]=="DISCOVERY_NOT_COMPLETE"
    assert client.calls==[]
    after=store.report(TARGET,POLICY,limit=0)
    assert before["status_counts"]==after["status_counts"]
    assert after["request_budget"]["used_30min"]==0


def test_freeze_rejects_unattempted_count_change_and_stale_master(tmp_path,window):
    store,clock,names,base=source(tmp_path,False)
    cache=SubsetCache(tmp_path/"subset.sqlite3")
    assert freeze(store,cache,window)["status"]=="SUBSET_NOT_ALL_ATTEMPTED"
    assert not cache.path.exists()
    owner=store.acquire_lease()
    store.record_result(names[2],TARGET,POLICY,qualify(names[2],base[:-1],TARGET,POLICY),owner,history=base[:-1])
    store.release_lease(owner)
    result=freeze(store,cache,window,qualified=2,eligible=4)
    assert result["status"]=="REVIEWED_COUNTS_CHANGED"
    assert result["actual_counts"]=={"eligible":3,"attempted":3,"qualified":1,"excluded":1,"unavailable":1}
    assert not cache.path.exists()
    clock.now+=49*3600
    assert freeze(store,cache,window)["status"]=="SUBSET_REQUIRES_PARTIAL"


def test_frozen_membership_baselines_survive_later_source_changes(tmp_path,window):
    store,clock,names,base=source(tmp_path)
    cache=SubsetCache(tmp_path/"subset.sqlite3")
    frozen=freeze(store,cache,window)
    cohort=frozen["cohort_id"]
    owner=store.acquire_lease()
    # Previously unavailable name qualifies later; an original member's source
    # data is also refreshed. The explicitly selected cohort never changes.
    changed=bars(expected_sessions(TARGET,POLICY.history_days),price=110.)
    store.record_result(names[0],TARGET,POLICY,qualify(names[0],changed,TARGET,POLICY),owner,history=changed)
    store.record_result(names[2],TARGET,POLICY,qualify(names[2],base,TARGET,POLICY),owner,history=base)
    store.release_lease(owner)
    assert store.report(TARGET,POLICY,limit=0)["coverage_state"]=="COMPLETE"
    client=FakeClient(window)
    out=run_verified_subset_batch(store,cache,cohort,client)
    assert client.calls==[names[0].identity] and out["coverage_state"]=="SUBSET_COMPLETE"
    assert out["source_discovery_coverage_state"]=="PARTIAL" and out["source_audit"]==frozen["source_audit"]
    assert out["ready_count"]==1 and out["members_count"]==1
    assert run_verified_subset_batch(store,cache,cohort,client)["requests"]==0
    assert store.history(names[0].identity)==changed
    assert store.history(names[2].identity)==base
    assert cache.baseline(cohort,names[0].identity)==base
    # Ordinary DeepCache report cannot mislabel the subset; replay is opt-in.
    assert DeepCache(cache.path).report(cohort)["coverage_state"]=="SUBSET_COMPLETE"
    with pytest.raises(ValueError,match="Explicit verified subset"):
        run_deep_research(DeepCache(cache.path),cohort,7)
    research=run_deep_research(DeepCache(cache.path),cohort,7,allow_verified_subset=True)
    assert research["scope"]==SUBSET_SCOPE and research["ready_symbols"]==1
    assert research["coverage"]["source_audit"]["unavailable"]==1
    assert "missingness" in research["warning"]


def test_shared_lease_and_budget_and_retry_cooldown(tmp_path,window):
    store,clock,names,base=source(tmp_path)
    cache=SubsetCache(tmp_path/"subset.sqlite3")
    owner=store.acquire_lease()
    assert freeze(store,cache,window)["status"]=="BUSY"
    store.reserve_request(names[0],TARGET,RequestBudget(),owner)
    store.release_lease(owner)
    cohort=freeze(store,cache,window)["cohort_id"]
    client=FakeClient(window)
    owner=store.acquire_lease()
    try:
        assert run_verified_subset_batch(store,cache,cohort,client)["status"]=="BUSY"
    finally:store.release_lease(owner)
    assert run_verified_subset_batch(store,cache,cohort,client,RequestBudget(rolling_30min=1))["status"]=="ROLLING_REQUEST_BUDGET"
    assert client.calls==[]
    clock.now+=1801
    client.fail=ProviderFailure("RATE_LIMITED","fixture",120,True)
    result=run_verified_subset_batch(store,cache,cohort,client)
    assert result["status"]=="RATE_LIMITED" and result["requests"]==1
    client.fail=None
    assert run_verified_subset_batch(store,cache,cohort,client)["status"]=="WAITING_RETRY"
    assert len(client.calls)==1
    clock.now+=121
    result=run_verified_subset_batch(store,cache,cohort,client)
    assert result["ready_count"]==1 and result["coverage_state"]=="SUBSET_COMPLETE"
    assert store.report(TARGET,POLICY,limit=0)["status_counts"]=={"QUALIFIED":1,"ILLIQUID":1,"STALE_DATA":1}


def test_frozen_source_fingerprint_and_corrupt_baseline_fail_closed(tmp_path,window):
    store,clock,names,base=source(tmp_path)
    cache=SubsetCache(tmp_path/"subset.sqlite3")
    cohort=freeze(store,cache,window)["cohort_id"]
    client=FakeClient(window)
    other=DiscoveryStore(tmp_path/"other.sqlite3",clock,clock.sleep); other.initialize()
    with pytest.raises(ValueError,match="ledger source differs"):
        run_verified_subset_batch(other,cache,cohort,client)
    with cache.connect(True) as db:
        db.execute("UPDATE subset_baselines SET candles=? WHERE cohort=?",(b"corrupt",cohort))
    assert run_verified_subset_batch(store,cache,cohort,client)["status"]=="FROZEN_BASELINE_INVALID"
    assert client.calls==[]


def test_cli_explicit_subset_freeze_report_and_run_synthetic(tmp_path,window,monkeypatch,capsys):
    import sys
    from app.engine import nse_deep_subset as module
    store,clock,names,base=source(tmp_path)
    cache=tmp_path/"subset.sqlite3"
    monkeypatch.setattr(module,"DiscoveryStore",lambda path:store)
    monkeypatch.setattr(module.DiscoveryPolicy,"configured",classmethod(lambda cls:POLICY))
    monkeypatch.setattr("app.engine.nse_discovery.UpstoxDiscoveryClient",lambda:pytest.fail("freeze/report must not construct provider"))
    argv=["subset","--source",str(store.path),"--cache",str(cache)]
    monkeypatch.setattr(sys,"argv",argv+["freeze","--target",TARGET.isoformat(),"--expected-eligible","3",
                                          "--expected-qualified","1","--expected-unavailable","1"])
    module.main()
    result=json.loads(capsys.readouterr().out)
    assert result["status"]=="FROZEN" and result["requests"]==0
    cohort=result["cohort_id"]
    monkeypatch.setattr(sys,"argv",argv+["report","--cohort",cohort,"--details"])
    module.main()
    report=json.loads(capsys.readouterr().out)
    assert report["coverage_state"]=="SUBSET_PARTIAL" and len(report["items"])==1
    fake=FakeClient(window)
    monkeypatch.setattr("app.engine.nse_discovery.UpstoxDiscoveryClient",lambda:fake)
    monkeypatch.setattr(sys,"argv",argv+["run","--cohort",cohort,"--batch","1"])
    module.main()
    result=json.loads(capsys.readouterr().out)
    assert result["coverage_state"]=="SUBSET_COMPLETE" and fake.calls==[names[0].identity]
