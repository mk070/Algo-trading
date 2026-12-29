"""Synthetic prospective observation fixtures; no external providers or paper writes."""
import asyncio
import datetime as dt
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.lab import swing_shadow as shadow
from app.lab.evaluator import make_order_key
from app.lab.models_lab import LabStudy, LabStudyStrategy, LabEvaluation, LabPaperDaily, LabTomorrowOrder, LabPaperHolding
from app.main import app
from app.settings import settings

NOW=dt.datetime(2026,12,29,4,21,tzinfo=dt.timezone.utc)
PREV=dt.date(2026,12,28)
TODAY=dt.date(2026,12,29)
STUDY="shadow-fixture"
CONFIG="frozen-fixture"
KEY="NSE_EQ|INE002A01018"
KEY2="NSE_EQ|INE009A01021"


def order(symbol="FIXTURE", **changes):
    values=dict(study_id=STUDY,strategy_id="S01",config_hash=CONFIG,symbol=symbol,
        signal_date=PREV,data_through_date=PREV,planned_entry=100.,stop_price=95.,research_qty=2,
        practical_qty=2,status="PENDING",signal_context_json=json.dumps({"paper_setup_lifecycle":{"next_session":str(TODAY)}}))
    values.update(changes)
    values["order_key"]=make_order_key(values["study_id"],values["strategy_id"],values["config_hash"],
                                        values["symbol"],values["signal_date"])
    return LabTomorrowOrder(**values)


def holding(symbol="FIXTURE", **changes):
    values=dict(study_id=STUDY,strategy_id="S01",symbol=symbol,entry_date=PREV,
                entry_price=90.,stop_price=85.,qty=2,avg_cost=90.,invested_cost=180.)
    values.update(changes)
    return LabPaperHolding(**values)


@pytest.fixture
def seeded(mem_db):
    mem_db.add(LabStudy(id=STUDY,name="Shadow fixture",status="ACTIVE",start_date=PREV,
        planned_end_date=dt.date(2027,1,1),capital=20000.,strategies_json="[]",is_test=False))
    mem_db.add(LabStudyStrategy(study_id=STUDY,strategy_id="S01",holding_days=7,config_hash=CONFIG,parameters_json="{}"))
    mem_db.add(LabEvaluation(id="eval",study_id=STUDY,status="DONE",data_through_date=PREV,
        started_at=NOW-dt.timedelta(days=1),completed_at=NOW-dt.timedelta(days=1)))
    mem_db.add(LabPaperDaily(study_id=STUDY,strategy_id="S01",session_date=PREV,cash=19820.,
        invested_value=180.,total_equity=20000.,peak_equity=20000.,open_positions=1))
    mem_db.add(order())
    mem_db.add(holding())
    mem_db.commit()
    return mem_db


def test_scope_exact_prior_published_pending_and_unique_cohort_holding(seeded):
    seeded.add(order("OLD",signal_date=PREV-dt.timedelta(days=4),data_through_date=PREV-dt.timedelta(days=4)))
    seeded.add(order("WRONG",config_hash="wrong"))
    seeded.add(order("OTHER",signal_context_json=json.dumps({"paper_setup_lifecycle":{"next_session":"2026-12-30"}})))
    seeded.add(order("BSE:BAD"))
    seeded.commit()
    plan=shadow.load_plan(seeded,STUDY,NOW)
    assert plan.status=="READY" and plan.excluded_count==4 and plan.data_through_date==str(PREV)
    assert {t.kind for t in plan.targets}=={"PENDING_SETUP","RECORDED_HOLDING"}
    assert {t.symbol for t in plan.targets}=={"FIXTURE"}
    assert plan.targets[0].recorded_paper_state=="PENDING"
    assert seeded.query(LabTomorrowOrder).count()==5 and seeded.query(LabPaperHolding).count()==1


def test_scope_fail_closed_stale_kill_and_capacity(seeded):
    assert shadow.load_plan(seeded,STUDY,NOW.replace(hour=12)).status=="MARKET_CLOSED"
    evaluation=seeded.query(LabEvaluation).one()
    evaluation.status="PARTIAL_STALE";seeded.flush()
    assert shadow.load_plan(seeded,STUDY,NOW).reason=="PRIOR_FINALIZED_EVALUATION_NOT_CERTIFIED"
    evaluation.status="DONE"
    seeded.query(LabStudy).one().kill_switch_triggered=True;seeded.flush()
    plan=shadow.load_plan(seeded,STUDY,NOW)
    assert len(plan.targets)==1 and plan.targets[0].kind=="RECORDED_HOLDING" and plan.excluded_count==1
    for i in range(shadow.MAX_ROWS):seeded.add(holding("S"+str(i)))
    seeded.flush()
    assert shadow.load_plan(seeded,STUDY,NOW).reason=="TARGET_ROW_CAP_EXCEEDED_NO_SAMPLING"


def test_missing_prior_ledger_or_holding_mismatch_is_not_ready(seeded):
    ledger=seeded.query(LabPaperDaily).one()
    ledger.open_positions=0;seeded.flush()
    assert shadow.load_plan(seeded,STUDY,NOW).reason=="PRIOR_HOLDING_LEDGER_MISMATCH"
    seeded.delete(ledger);seeded.flush()
    assert shadow.load_plan(seeded,STUDY,NOW).reason=="PRIOR_DAILY_COHORT_LEDGER_INCOMPLETE"


def tick(**changes):
    return {**dict(type="quote",provider="upstox",market="IN",symbol="FIXTURE",instrument_key=KEY,
        freshness="FRESH",realtime=True,market_session_open=True,feed_mode="ltpc",price=101.,
        exchange_ts=NOW.isoformat(),provider_ts=NOW.isoformat(),received_ts=NOW.isoformat()),**changes}


@pytest.mark.parametrize("changes", [
    {"provider":"yahoo"},{"market":"US"},{"symbol":"OTHER"},{"instrument_key":KEY2},
    {"freshness":"STALE"},{"realtime":False},{"market_session_open":False},{"feed_mode":"other"},
    {"price":float("nan")},{"price":0},{"exchange_ts":"2026-12-29T04:21:00"},
    {"exchange_ts":(NOW-dt.timedelta(seconds=1)).isoformat()},
    {"received_ts":(NOW-dt.timedelta(seconds=1)).isoformat()},
    {"provider_ts":(NOW+dt.timedelta(seconds=3)).isoformat()},
    {"exchange_ts":(NOW+dt.timedelta(seconds=4)).isoformat()},
])
def test_reject_invalid_or_prestart_quotes(changes):
    assert shadow.verify_quote(tick(**changes),"FIXTURE",KEY,NOW,NOW) is None


def test_fresh_exact_quote_not_executable_and_duplicate_rejected():
    fact=shadow.verify_quote(tick(),"FIXTURE",KEY,NOW,NOW)
    assert fact["price"]==101 and fact["price_kind"]=="LAST_TRADED_PRICE_NOT_EXECUTABLE"
    assert shadow.verify_quote(tick(),"FIXTURE",KEY,NOW,NOW,previous_trade=NOW) is None
    assert shadow.verify_quote(tick(),"FIXTURE",KEY,NOW,NOW+dt.timedelta(seconds=21)) is None


class FakeHub:
    def __init__(self, events):
        self.events=events;self.subscribed=[];self.unsubscribed=[]
    def subscribe(self,symbol,market,key,loop,*,mode):
        assert market=="IN" and mode=="ltpc"
        q=asyncio.Queue()
        for e in self.events.get(symbol,[]):q.put_nowait(e)
        sub=SimpleNamespace(queue=q,symbol=symbol)
        self.subscribed.append((symbol,key,sub))
        return sub
    def unsubscribe(self,sub):
        self.unsubscribed.append(sub)


class FakeResolver:
    def __init__(self, keys):
        self.keys=keys;self.calls=[]
    def resolve(self,symbol,market,*,lookup):
        assert market=="IN" and lookup is False
        self.calls.append(symbol)
        if symbol not in self.keys:raise shadow.StreamUnavailable("INSTRUMENT_NOT_CACHED")
        return self.keys[symbol]


def test_bounded_sampler_reuses_symbol_and_records_only_verified_evidence(seeded):
    plan=shadow.load_plan(seeded,STUDY,NOW)
    hub=FakeHub({"FIXTURE":[tick(symbol="OTHER"),tick(),tick()]})
    resolver=FakeResolver({"FIXTURE":KEY})
    result=asyncio.run(shadow.sample_plan(plan,clock=lambda:NOW,stream_hub=hub,instrument_resolver=resolver,duration=.04))
    assert resolver.calls==["FIXTURE"] and len(hub.subscribed)==len(hub.unsubscribed)==1
    assert result["observed_target_count"]==2 and result["coverage"]=="ALL_TARGETS_SAMPLED"
    for row in result["records"]:
        assert row["sample_count"]==1 and row["state"]=="PRICE_OBSERVED"
        assert row["last"]["entry_relation"]=="AT_OR_ABOVE_ENTRY_REFERENCE"
        assert row["candidate_validation"]==row["risk_validation"]=="NOT_EVALUATED"
        assert row["last"]["price_kind"]=="LAST_TRADED_PRICE_NOT_EXECUTABLE"
    assert seeded.query(LabTomorrowOrder).one().status=="PENDING"
    assert seeded.query(LabPaperHolding).count()==1


def test_missing_cached_identity_and_empty_feed_are_not_no_signal(seeded):
    plan=shadow.load_plan(seeded,STUDY,NOW)
    hub=FakeHub({})
    result=asyncio.run(shadow.sample_plan(plan,clock=lambda:NOW,stream_hub=hub,instrument_resolver=FakeResolver({}),duration=.02))
    assert result["coverage"]=="NO_OBSERVATIONS" and not hub.subscribed
    assert all(r["state"]=="NO_OBSERVATION" and r["reason"]=="INSTRUMENT_NOT_CACHED" for r in result["records"])
    result=asyncio.run(shadow.sample_plan(plan,clock=lambda:NOW,stream_hub=hub,instrument_resolver=FakeResolver({"FIXTURE":KEY}),duration=.02))
    assert result["observed_target_count"]==0 and len(hub.unsubscribed)==1


def test_duplicate_instrument_key_mapping_never_subscribes(seeded):
    seeded.add(order("SECOND"));seeded.flush()
    plan=shadow.load_plan(seeded,STUDY,NOW)
    hub=FakeHub({})
    result=asyncio.run(shadow.sample_plan(plan,clock=lambda:NOW,stream_hub=hub,instrument_resolver=FakeResolver({"FIXTURE":KEY,"SECOND":KEY}),duration=.02))
    assert not hub.subscribed and result["coverage"]=="NO_OBSERVATIONS"
    assert all(r["reason"]=="AMBIGUOUS_CACHED_IDENTITY" for r in result["records"])


def test_observer_cooldown_and_read_only_status(seeded):
    observer=shadow.ShadowObserver()
    plan=shadow.load_plan(seeded,STUDY,NOW)
    load=MagicMock(return_value=plan)
    sample=AsyncMock(return_value={"status":"SAMPLE_FINISHED","study_id":STUDY,"records":[]})
    assert observer.status(STUDY)["status"]=="NO_SAMPLE"
    result=asyncio.run(observer.sample(STUDY,clock=lambda:NOW,loader=load,sampler=sample))
    assert result["status"]=="SAMPLE_FINISHED" and observer.status(STUDY)==result
    assert observer.status("other-study")["status"]=="NO_SAMPLE"
    assert asyncio.run(observer.sample(STUDY,clock=lambda:NOW,loader=load,sampler=sample))["status"]=="COOLDOWN"
    load.assert_called_once();sample.assert_awaited_once()


def test_default_gate_and_production_never_sample(monkeypatch):
    monkeypatch.setattr(settings,"app_token","shadow-fixture-owner")
    monkeypatch.setattr(settings,"swing_shadow_observer_enabled",False)
    sample=AsyncMock(side_effect=AssertionError("unexpected sample"))
    monkeypatch.setattr(shadow.observer,"sample",sample)
    client=TestClient(app,client=("127.0.0.1",12345))
    path="/api/lab/swing-shadow/"
    assert client.get(path+"status",params={"study_id":STUDY}).status_code==401
    auth={"Authorization":"Bearer shadow-fixture-owner"}
    result=client.get(path+"status",params={"study_id":STUDY},headers=auth).json()
    assert result["status"]=="DISABLED" and result["observation_only"] and not result["enabled"]
    assert client.post(path+"sample",params={"study_id":STUDY},headers=auth).status_code==403
    monkeypatch.setattr(settings,"swing_shadow_observer_enabled",True)
    monkeypatch.setattr(settings,"env","production")
    assert client.post(path+"sample",params={"study_id":STUDY},headers=auth).status_code==403
    sample.assert_not_awaited()


def test_explicit_local_sample_is_owner_scoped_and_never_automatic(monkeypatch):
    monkeypatch.setattr(settings,"app_token","shadow-fixture-owner")
    monkeypatch.setattr(settings,"env","test")
    monkeypatch.setattr(settings,"swing_shadow_observer_enabled",True)
    sample=AsyncMock(return_value={"status":"SAMPLE_FINISHED","study_id":STUDY,"records":[]})
    status=MagicMock(return_value={"status":"NO_SAMPLE","study_id":STUDY,"records":[]})
    monkeypatch.setattr(shadow.observer,"sample",sample)
    monkeypatch.setattr(shadow.observer,"status",status)
    client=TestClient(app,client=("127.0.0.1",12345))
    auth={"Authorization":"Bearer shadow-fixture-owner"}
    path="/api/lab/swing-shadow/"
    r=client.get(path+"status",params={"study_id":STUDY},headers=auth)
    assert r.status_code==200 and r.json()["status"]=="NO_SAMPLE" and r.json()["enabled"]
    assert r.headers["cache-control"]=="private, no-store"
    sample.assert_not_awaited()
    r=client.post(path+"sample",params={"study_id":STUDY},headers=auth)
    assert r.status_code==200 and r.json()["candidate_validation"]=="NOT_EVALUATED" and not r.json()["durable"]
    sample.assert_awaited_once_with(STUDY)
    remote=TestClient(app,client=("192.0.2.10",12345))
    assert remote.post(path+"sample",params={"study_id":STUDY},headers=auth).status_code==403


def test_scope_preview_is_read_only_owner_local_no_market_demand(monkeypatch,seeded):
    monkeypatch.setattr(settings,"app_token","shadow-fixture-owner")
    monkeypatch.setattr(settings,"env","test")
    monkeypatch.setattr(settings,"swing_shadow_observer_enabled",True)
    plan=shadow.load_plan(seeded,STUDY,NOW)
    load=MagicMock(return_value=plan)
    monkeypatch.setattr(shadow,"read_plan",load)
    subscribe=MagicMock(side_effect=AssertionError("no market demand"))
    monkeypatch.setattr(shadow.hub,"subscribe",subscribe)
    client=TestClient(app,client=("127.0.0.1",12345))
    path="/api/lab/swing-shadow/scope"
    auth={"Authorization":"Bearer shadow-fixture-owner"}
    assert client.get(path,params={"study_id":STUDY}).status_code==401
    result=client.get(path,params={"study_id":STUDY},headers=auth).json()
    assert result["status"]=="READY" and result["symbols"]==["FIXTURE"] and result["target_count"]==2
    assert result["symbol_cap"]==8 and result["target_cap"]==24 and result["records"]==[]
    load.assert_called_once();subscribe.assert_not_called()
    remote=TestClient(app,client=("192.0.2.10",12345))
    assert remote.get(path,params={"study_id":STUDY},headers=auth).json()["status"]=="DISABLED"
    monkeypatch.setattr(settings,"swing_shadow_observer_enabled",False)
    assert client.get(path,params={"study_id":STUDY},headers=auth).json()["status"]=="DISABLED"
    load.assert_called_once();subscribe.assert_not_called()
