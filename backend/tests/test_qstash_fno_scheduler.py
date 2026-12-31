"""Signed actual-slot and durable admission fixtures. No production, provider, or broker I/O."""
import base64
import datetime as dt
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api import routes_fno, routes_qstash_fno as route
from app.fno import scheduler_claim as sc, service, provider
from app.fno.strategy_rules import default_definitions
from app.models import SettingKV
from app.db import Base
from app.settings import settings

DAY = dt.date(2027, 1, 1)
HASH = sc.strategy_hash(default_definitions())
INTENT = sc.SlotIntent(DAY, 2, HASH)
NOW = INTENT.intended + dt.timedelta(seconds=3)
URL = "https://isolated.example.test" + route.PATH
CURRENT, NEXT = "current-fixture-" + "a"*48, "next-fixture-" + "b"*48
CONFIG = route.SlotConfig(URL, CURRENT, NEXT)


def headers(body, key=CURRENT, **overrides):
    now = int(time.time())
    payload = {"iss":"Upstash","sub":URL,"nbf":now-10,"exp":now+100,
               "body":base64.urlsafe_b64encode(hashlib.sha256(body.encode()).digest()).decode().rstrip("=")}
    payload.update(overrides)
    return {"Upstash-Signature":jwt.encode(payload, key, algorithm="HS256"),
            "Upstash-Message-Id":"msg_fixture","Upstash-Retried":"0"}


def client(config=CONFIG, clock=lambda: NOW, execute=lambda intent,clock: {"status":"FIXTURE"}):
    app = FastAPI(redirect_slashes=False)
    app.include_router(route.create_router(config_loader=lambda:config, clock=clock, execute=execute))
    return TestClient(app,base_url="https://isolated.example.test")


@pytest.fixture
def scheduler_db(tmp_path, monkeypatch):
    # Real commits/rollbacks across independent connections (the ordinary
    # mem_db fixture uses an outer transaction that a deliberate rollback ends).
    from app import db as app_db
    from app.main import app
    engine=create_engine("sqlite:///"+str(tmp_path/"scheduler.db"),connect_args={"timeout":1})
    Base.metadata.create_all(engine)
    Session=sessionmaker(bind=engine)
    monkeypatch.setattr(app_db,"SessionLocal",Session)
    def get_db():
        with Session() as db:
            yield db
    monkeypatch.setitem(app.dependency_overrides, app_db.get_db, get_db)
    with Session() as db:
        yield db
    engine.dispose()


def prepare(db):
    assert sc.configure_guarded_authority(db, {"mode":"existing"}, NOW)
    assert sc.configure_guarded_authority(db, sc.expected_authority(INTENT), NOW)


def claim(db, intent=INTENT, now=NOW, mode="qstash", writer="qstash"):
    return sc.admit(db,runtime_mode=mode,writer=writer,now=now,intent=intent,guard_enabled=True)


def test_exact_plan_body_and_calendar():
    assert sc.SlotIntent.parse(INTENT.body()) == INTENT
    assert sc.strategy_hash([{**d,"has_open_position":True} for d in default_definitions()])==HASH
    assert INTENT.intended.strftime("%H:%M")=="04:32"
    assert sc.SlotIntent(DAY, 23, HASH).intended.strftime("%H:%M")=="09:47"
    assert not INTENT.permitted(INTENT.intended-dt.timedelta(seconds=1))
    assert not INTENT.permitted(INTENT.intended+dt.timedelta(minutes=2))
    for day in (dt.date(2027,1,2),dt.date(2027,1,26),dt.date(2099,1,5)):
        with pytest.raises(ValueError): sc.SlotIntent(day,0,HASH)
    for raw in (INTENT.body()+" ", INTENT.body().replace('"slot_index":2','"slot_index":true'),
                INTENT.body().replace("04:32","04:33"), INTENT.body().replace(HASH,"invalid")):
        with pytest.raises(ValueError): sc.SlotIntent.parse(raw)


def test_signature_body_subject_and_window():
    execute=Mock(return_value={"status":"FIXTURE"})
    c=client(execute=execute)
    body=INTENT.body()
    for key in (CURRENT,NEXT):
        assert c.post(route.PATH,content=body,headers=headers(body,key)).json()["status"]=="FIXTURE"
    assert execute.call_count==2
    for h, raw, code in (({},body,401),(headers(body,key="z"*64),body,401),
                        (headers(body,sub=URL+"/"),body,401),(headers(body),body+" ",401),
                        ({**headers(body),"Upstash-Schedule-Id":"cron"},body,400)):
        assert c.post(route.PATH,content=raw,headers=h).status_code==code
    bad=body.replace("04:32","04:33")
    assert c.post(route.PATH,content=bad,headers=headers(bad)).status_code==400
    assert c.post(route.PATH+"?clock=2027",content=body,headers=headers(body)).status_code==400
    assert client(None,execute=execute).post(route.PATH,content=body,headers=headers(body)).status_code==404
    for at in (INTENT.intended-dt.timedelta(seconds=1),INTENT.intended+dt.timedelta(minutes=2),NOW+dt.timedelta(days=1)):
        assert client(clock=lambda:at,execute=execute).post(route.PATH,content=body,headers=headers(body)).json()["status"]=="SLOT_OUTSIDE_WINDOW"
    assert execute.call_count==2


def test_mode_default_existing_and_durable_exclusivity(scheduler_db):
    assert sc.admit(scheduler_db,runtime_mode="existing",writer="existing",now=NOW).status=="GUARD_DISABLED"
    assert sc.admit(scheduler_db,runtime_mode="existing",writer="existing",now=NOW,guard_enabled=True).status=="WRITER_NOT_AUTHORIZED"
    assert scheduler_db.query(SettingKV).count()==0
    assert claim(scheduler_db).status=="WRITER_NOT_AUTHORIZED"
    assert not sc.configure_guarded_authority(scheduler_db,sc.expected_authority(INTENT),NOW)
    assert sc.configure_guarded_authority(scheduler_db, {"mode":"existing"}, NOW)
    legacy=sc.admit(scheduler_db,runtime_mode="existing",writer="existing",now=NOW,guard_enabled=True)
    assert legacy.status=="CLAIMED"
    assert sc.admit(scheduler_db,runtime_mode="existing",writer="existing",now=NOW,guard_enabled=True).status=="WRITER_BUSY"
    assert not sc.configure_guarded_authority(scheduler_db,sc.expected_authority(INTENT),NOW)
    assert sc.finish(scheduler_db,legacy,NOW,{"status":"READY"})=="RECORDED"
    assert sc.configure_guarded_authority(scheduler_db,sc.expected_authority(INTENT),NOW)
    assert sc.admit(scheduler_db,runtime_mode="existing",writer="existing",now=NOW,guard_enabled=True).status=="WRITER_NOT_AUTHORIZED"
    assert claim(scheduler_db,mode="existing").status=="WRITER_NOT_AUTHORIZED"
    assert claim(scheduler_db,intent=sc.SlotIntent(DAY,2,"0"*64)).status=="WRITER_NOT_AUTHORIZED"
    first=claim(scheduler_db)
    assert first.status=="CLAIMED"
    assert claim(scheduler_db).status=="SLOT_ALREADY_CLAIMED"
    assert sc.finish(scheduler_db,first,NOW,{"status":"READY"})=="RECORDED"
    assert claim(scheduler_db).status=="SLOT_ALREADY_CLAIMED"
    assert sc.finish(scheduler_db,first,NOW,{"status":"READY"})=="RECONCILIATION_REQUIRED"


def test_ambiguous_lease_never_reclaimed_or_switched(scheduler_db):
    prepare(scheduler_db)
    first=claim(scheduler_db)
    assert sc.finish(scheduler_db,first,NOW,{"status":"DATA_UNAVAILABLE","storage_available":False})=="RECONCILIATION_REQUIRED"
    next_slot=sc.SlotIntent(DAY,3,HASH)
    assert claim(scheduler_db,intent=next_slot,now=next_slot.intended).status=="RECONCILIATION_REQUIRED"
    assert not sc.configure_guarded_authority(scheduler_db,{"mode":"existing"},next_slot.intended)
    assert claim(scheduler_db).status=="SLOT_ALREADY_CLAIMED"


def test_competing_independent_connections_only_one_claim(tmp_path):
    dbfile=tmp_path/"isolated.db"
    engine=create_engine("sqlite:///"+str(dbfile),connect_args={"timeout":1})
    Base.metadata.create_all(engine)
    Session=sessionmaker(bind=engine)
    try:
        with Session() as db: prepare(db)
        barrier=Barrier(2)
        def compete():
            with Session() as db:
                barrier.wait(timeout=5)
                return claim(db).status
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(compete),pool.submit(compete)]
            results=[f.result(timeout=5) for f in futures]
        assert results.count("CLAIMED")==1
        with Session() as db:
            assert claim(db).status=="SLOT_ALREADY_CLAIMED"
            assert db.get(SettingKV,INTENT.key) is not None
    finally:
        engine.dispose()


def test_actual_signed_dispatch_invokes_reviewed_engine_once(scheduler_db,monkeypatch):
    prepare(scheduler_db)
    monkeypatch.setattr(settings,"fno_scheduler_mode","qstash")
    monkeypatch.setattr(settings,"fno_scheduler_guard_enabled",True)
    monkeypatch.setattr(settings,"fno_paper_enabled",True)
    monkeypatch.setattr(settings,"fno_risk_monitor_enabled",False)
    approved=Mock(return_value={"status":"READY","storage_available":True,
                                "monitor_audit_status":"STORED","accounts":[{"private":"MUST_NOT_LEAK"}]})
    monkeypatch.setattr(routes_fno,"run_paper_job",approved)
    c=client(execute=route.dispatch)
    body=INTENT.body()
    one=c.post(route.PATH,content=body,headers=headers(body))
    assert one.json()["status"]=="ATTEMPT_RETURNED"
    assert "MUST_NOT_LEAK" not in one.text
    assert c.post(route.PATH,content=body,headers={**headers(body),"Upstash-Message-Id":"another"}).json()["status"]=="SLOT_ALREADY_CLAIMED"
    assert approved.call_count==1
    assert approved.call_args.kwargs["scheduled_slot"]==INTENT


def test_legacy_endpoint_blocks_when_durable_authority_is_qstash(scheduler_db,monkeypatch):
    from app.main import app
    prepare(scheduler_db)
    monkeypatch.setattr(settings,"app_token","fixture-owner-1234")
    monkeypatch.setattr(settings,"fno_scheduler_mode","existing")
    monkeypatch.setattr(settings,"fno_scheduler_guard_enabled",True)
    monkeypatch.setattr(routes_fno,"run_paper_job",Mock(side_effect=AssertionError("not called")))
    c=TestClient(app)
    result=c.post("/api/fno/run",headers={"Authorization":"Bearer fixture-owner-1234"})
    assert result.json()["status"]=="SCHEDULER_BLOCKED"
    assert result.json()["reason"]=="WRITER_NOT_AUTHORIZED"
    assert c.get("/api/fno/scheduler-status").status_code==401
    assert c.get("/api/fno/scheduler-status",headers={"Authorization":"Bearer fixture-owner-1234"}).json()["authority"]["mode"]=="qstash"


def test_engine_rejects_changed_rule_or_expired_slot_before_network(mem_db,monkeypatch):
    monkeypatch.setattr(settings,"fno_paper_enabled",True)
    get=Mock(side_effect=AssertionError("provider not called"))
    monkeypatch.setattr(provider,"get_snapshot",get)
    bad=sc.SlotIntent(DAY,2,"0"*64)
    assert service.run_paper_signals(mem_db,now=NOW,scheduled_slot=bad)["status"]=="SLOT_REJECTED"
    actual=sc.SlotIntent(DAY,2,sc.strategy_hash(service.strategy_definitions(mem_db)))
    assert service.run_paper_signals(mem_db,now=NOW+dt.timedelta(minutes=3),scheduled_slot=actual)["status"]=="SLOT_REJECTED"
    assert mem_db.query(SettingKV).count()==0
    get.assert_not_called()


def test_engine_rechecks_wall_clock_after_network_and_before_commit(mem_db,monkeypatch):
    monkeypatch.setattr(settings,"fno_paper_enabled",True)
    monkeypatch.setattr(settings,"fno_telegram_enabled",False)
    monkeypatch.setattr(settings,"alerts_enabled",False)
    original=service.aware_time
    clock=[NOW]
    monkeypatch.setattr(service,"aware_time",lambda value=None: original(value) if value is not None else clock[0])
    actual=sc.SlotIntent(DAY,2,sc.strategy_hash(service.strategy_definitions(mem_db)))
    def fetch(**kwargs):
        clock[0]=actual.intended+dt.timedelta(minutes=3)
        return {"status":"DATA_UNAVAILABLE"}
    monkeypatch.setattr(provider,"get_snapshot",fetch)
    assert service.run_paper_signals(mem_db,scheduled_slot=actual)["status"]=="SLOT_REJECTED"
    assert mem_db.query(SettingKV).count()==0

@pytest.mark.parametrize("followup_case", ["fresh","stale","changed"])
def test_signed_route_real_engine_fixture_only_records_signal_not_entry(scheduler_db,monkeypatch,followup_case):
    fresh_followup=followup_case=="fresh"
    from app.fno.archive import ARCHIVE_PREFIX
    from app.fno import engine
    prepare(scheduler_db)
    monkeypatch.setattr(settings,"fno_scheduler_mode","qstash")
    monkeypatch.setattr(settings,"fno_scheduler_guard_enabled",True)
    monkeypatch.setattr(settings,"fno_risk_monitor_enabled",False)
    monkeypatch.setattr(settings,"fno_paper_enabled",True)
    monkeypatch.setattr(settings,"fno_telegram_enabled",False)
    monkeypatch.setattr(settings,"alerts_enabled",False)
    monkeypatch.setattr(settings,"upstox_analytics_token","test-token")
    clock=[NOW]
    monkeypatch.setattr(routes_fno,"_now",lambda:clock[0])
    original=service.aware_time
    monkeypatch.setattr(service,"aware_time",lambda value=None: original(value) if value is not None else clock[0])
    bars=[]
    for day in (dt.date(2026,12,29),dt.date(2026,12,30),dt.date(2026,12,31),DAY):
        for i in range(25):
            start=dt.datetime.combine(day,dt.time(9,15),engine.IST)+dt.timedelta(minutes=15*i)
            if start+dt.timedelta(minutes=15)>NOW: break
            close=25080 if day==DAY and i>=2 else 25000
            bars.append(dict(timestamp=start.isoformat(),open=close,high=close+10,low=close-10,close=close))
    def contract(key,side):
        return dict(instrument_key=key,expiry="2027-01-12",strike=25100,option_type=side,lot_size=65,
                    tick_size=.05,bid=19.7,ask=20,bid_size=650,ask_size=650,volume=1000,oi=2000,
                    selection_eligible=True,quote_timestamp=(NOW-dt.timedelta(seconds=1)).isoformat())
    data=dict(status="READY",source="upstox",candles_source="upstox",market_open=True,as_of=NOW.isoformat(),
              underlying="NIFTY",spot=25080,spot_timestamp=(NOW-dt.timedelta(seconds=1)).isoformat(),
              completed_candles=bars,contracts=[contract("NSE_FO|123","CE"),contract("NSE_FO|124","PE")])
    def fetch(**kwargs):
        current=clock[0]
        quotes=data["contracts"] if current==NOW or not fresh_followup else [
            {**c,"quote_timestamp":(current-dt.timedelta(seconds=1)).isoformat()} for c in data["contracts"]]
        return {**data,"as_of":current.isoformat(),"spot_timestamp":(current-dt.timedelta(seconds=1)).isoformat(),"contracts":quotes}
    get=Mock(side_effect=fetch)
    monkeypatch.setattr(provider,"get_snapshot",get)
    c=client(clock=lambda:clock[0],execute=route.dispatch)
    body=INTENT.body()
    receipt=c.post(route.PATH,content=body,headers=headers(body))
    assert receipt.json()["status"]=="ATTEMPT_RETURNED", receipt.text
    assert receipt.json()["result_status"]=="READY", receipt.text
    assert scheduler_db.query(SettingKV).filter(SettingKV.key.startswith(ARCHIVE_PREFIX)).count()==1
    state=service._read_state(scheduler_db)
    assert any(a.get("pending_signal") for a in state["accounts"].values())
    assert all(a.get("open_position") is None for a in state["accounts"].values())
    assert c.post(route.PATH,content=body,headers=headers(body)).json()["status"]=="SLOT_ALREADY_CLAIMED"
    assert get.call_count==1
    follow=sc.SlotIntent(DAY,2,HASH,"followup")
    # A signed but early follow-up cannot execute.
    assert c.post(route.PATH,content=follow.body(),headers=headers(follow.body())).json()["status"]=="SLOT_OUTSIDE_WINDOW"
    if followup_case=="changed":
        row,state=service._locked_state(scheduler_db)
        for account in state["accounts"].values():
            if account.get("pending_signal"):
                account["pending_signal"]["contract"]["instrument_key"]="NSE_FO|999"
        row.value_json=service._json(state)
        scheduler_db.commit()
    clock[0]=follow.intended+dt.timedelta(seconds=2)
    result=c.post(route.PATH,content=follow.body(),headers=headers(follow.body()))
    assert result.json()["status"]=="ATTEMPT_RETURNED", result.text
    assert result.json()["result_status"]==("FOLLOWUP_NO_PENDING" if followup_case=="changed" else "FOLLOWUP_OBSERVED"), result.text
    state=service._read_state(scheduler_db)
    if fresh_followup:
        assert any(a.get("open_position") for a in state["accounts"].values())
        assert all(a.get("pending_signal") is None for a in state["accounts"].values())
    else:
        assert all(a.get("open_position") is None for a in state["accounts"].values())
    assert scheduler_db.query(SettingKV).filter(SettingKV.key.startswith(ARCHIVE_PREFIX)).count()==1
    assert c.post(route.PATH,content=follow.body(),headers=headers(follow.body())).json()["status"]=="SLOT_ALREADY_CLAIMED"
    assert get.call_count==(1 if followup_case=="changed" else 2)


def test_followup_without_primary_pending_never_claims(scheduler_db):
    prepare(scheduler_db)
    follow=sc.SlotIntent(DAY,2,HASH,"followup")
    assert claim(scheduler_db,intent=follow,now=follow.intended).status=="NO_TIMELY_PRIMARY_PENDING"
    first=claim(scheduler_db)
    assert sc.finish(scheduler_db,first,NOW,{"status":"READY"})=="RECORDED"
    assert claim(scheduler_db,intent=follow,now=follow.intended).status=="NO_TIMELY_PRIMARY_PENDING"
    assert scheduler_db.get(SettingKV,follow.key) is None


def test_offline_publish_plan_exactly_44(monkeypatch):
    # The planner is pure; importing/running it cannot contact a provider.
    import importlib.util
    from pathlib import Path
    spec=importlib.util.spec_from_file_location("offline_plan",Path(__file__).resolve().parents[2]/"scripts/fno_qstash_slot_plan.py")
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    plan=module.build_plan(DAY,HASH)
    assert len(plan)==44 and len({p["headers"]["Upstash-Deduplication-Id"] for p in plan})==44
    assert sum(row["phase"]=="primary" for row in plan)==24
    assert sum(row["phase"]=="followup" for row in plan)==20
    for row in plan:
        intent=sc.SlotIntent.parse(row["body"])
        assert row["headers"]["Upstash-Not-Before"]==str(int(intent.intended.timestamp()))
        assert row["headers"]["Upstash-Retries"]=="0"

def test_optional_disposable_local_postgresql_concurrency(db_engine):
    import os
    if db_engine.dialect.name != "postgresql" or os.getenv("NITIARC_DISPOSABLE_PG_TEST") != "1":
        pytest.skip("Requires explicit disposable local test PostgreSQL; no production connection")
    # conftest additionally rejects non-loopback and non-test database names.
    Session=sessionmaker(bind=db_engine)
    keys=[sc.AUTHORITY_KEY,sc.ACTIVE_KEY,INTENT.key]
    with Session() as db:
        assert db.query(SettingKV).filter(SettingKV.key.in_(keys)).count()==0, "Test-only keys must be absent"
    try:
        with Session() as db: prepare(db)
        barrier=Barrier(2)
        def compete():
            with Session() as db:
                barrier.wait(timeout=5)
                return claim(db).status
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(compete),pool.submit(compete)]
            results=[f.result(timeout=5) for f in futures]
        assert results.count("CLAIMED")==1
        with Session() as db:
            assert claim(db).status=="SLOT_ALREADY_CLAIMED"
    finally:
        with Session() as db:
            db.query(SettingKV).filter(SettingKV.key.in_(keys)).delete(synchronize_session=False)
            db.commit()

def test_inert_default_legacy_writer_exact_path_and_audit_no_control_rows(scheduler_db,monkeypatch):
    from app.main import app
    from app.fno import monitor
    monkeypatch.setattr(settings,"app_token","fixture-owner-no-control")
    monkeypatch.setattr(settings,"fno_scheduler_mode","existing")
    monkeypatch.setattr(settings,"fno_scheduler_guard_enabled",False)
    monkeypatch.setattr(settings,"fno_paper_enabled",True)
    monkeypatch.setattr(settings,"fno_telegram_enabled",False)
    monkeypatch.setattr(settings,"upstox_analytics_token","fixture-analytics")
    monkeypatch.setattr(routes_fno,"_now",lambda:NOW)
    run=Mock(return_value={"status":"READY","source":"upstox","storage_available":True,
                           "provider_market_open":True,"last_run_at":NOW.isoformat()})
    audit=Mock(return_value={"status":"STORED","reason":None})
    monkeypatch.setattr(service,"run_paper_signals",run)
    monkeypatch.setattr(monitor,"record_attempt",audit)
    monkeypatch.setattr(sc,"admit",Mock(side_effect=AssertionError("Default legacy must not enter guard")))
    c=TestClient(app)
    result=c.post("/api/fno/run",headers={"Authorization":"Bearer fixture-owner-no-control"})
    assert result.status_code==200 and result.json()["status"]=="READY"
    data=result.json()
    assert not any(k in data for k in ("scheduler_claim","scheduler_mode","guard_enabled"))
    assert data["monitor_audit_status"]=="STORED"
    assert run.call_count==1 and set(run.call_args.kwargs)=={"db"}
    assert audit.call_count==1
    assert scheduler_db.query(SettingKV).filter(SettingKV.key.startswith("fno_scheduler:",autoescape=True)).count()==0
    # Default legacy error response also remains the original field shape.
    run.side_effect=RuntimeError("isolated error")
    failure=c.post("/api/fno/run",headers={"Authorization":"Bearer fixture-owner-no-control"}).json()
    assert failure["status"]=="DATA_UNAVAILABLE" and "storage_available" not in failure
    assert "scheduler_claim" not in failure
    assert scheduler_db.query(SettingKV).filter(SettingKV.key.startswith("fno_scheduler:",autoescape=True)).count()==0


@pytest.mark.parametrize("mode,enabled", [("qstash",False),("unknown",False),("unknown",True)])
def test_no_mode_only_or_unknown_runtime_writer_bypass(scheduler_db,monkeypatch,mode,enabled):
    from app.main import app
    prepare(scheduler_db)
    monkeypatch.setattr(settings,"app_token","fixture-owner-block")
    monkeypatch.setattr(settings,"fno_scheduler_mode",mode)
    monkeypatch.setattr(settings,"fno_scheduler_guard_enabled",enabled)
    monkeypatch.setattr(settings,"fno_paper_enabled",True)
    monkeypatch.setenv("NITIARC_QSTASH_FNO_EVALUATION","true")
    monkeypatch.setenv("NITIARC_QSTASH_FNO_URL",URL)
    monkeypatch.setenv("QSTASH_CURRENT_SIGNING_KEY",CURRENT)
    monkeypatch.setenv("QSTASH_NEXT_SIGNING_KEY",NEXT)
    monkeypatch.setattr(routes_fno,"run_paper_job",Mock(side_effect=AssertionError("blocked")))
    assert route.SlotConfig.from_env() is None
    assert route.dispatch(INTENT,lambda:NOW)["status"]=="SCHEDULER_GUARD_BLOCKED"
    c=TestClient(app)
    data=c.post("/api/fno/run",headers={"Authorization":"Bearer fixture-owner-block"}).json()
    assert data["status"]=="SCHEDULER_BLOCKED"
    assert scheduler_db.get(SettingKV,sc.ACTIVE_KEY) is None
    preflight=c.get("/api/fno/scheduler-status",headers={"Authorization":"Bearer fixture-owner-block"}).json()
    assert preflight["guard_enabled"] is enabled and preflight["runtime_mode"]==mode
    assert preflight["full_cutover_ready"] is False
