"""Owner-only monitor coverage from persisted facts; no provider or production requests."""
import datetime as dt
import json
from fastapi.testclient import TestClient
from app.main import app
from app.settings import settings
from app.models import JobRun, SettingKV
from app.fno import monitor as fno_monitor, service as fno_service
from app.fno.archive import ARCHIVE_PREFIX
from app.lab import monitor as lab_monitor
from app.lab.models_lab import (LabStudy, LabStudyStrategy, LabEvaluation, LabPaperDaily,
                                LabPaperHolding, LabPaperTrade, LabTomorrowOrder)
from app.paper_monitor import IST, UTC, next_intended
from app.api import routes_fno, routes_lab_paper

DAY = dt.date(2026,12,28)
NOW = dt.datetime.combine(DAY,dt.time(10,5,2),IST).astimezone(UTC)
HEADER = {"Authorization":"Bearer fixture-owner-monitor-token"}
FNO_READY = {"status":"READY", "schema_status":"READY","calendar_open":True,"calendar_verified":True,
             "enabled":True,"provider_configured":True,"telegram_enabled":True,"telegram_configured":True,"alerts_enabled":True}
LAB_READY = {"status":"READY","schema_status":"READY","lab_paper_enabled":True,"legacy_paper_enabled":False,
             "lab_telegram_signals_enabled":True,"telegram_configured":True,"alerts_enabled":True}


def _row(db,key,value,at=NOW):
    db.add(SettingKV(key=key,value_json=json.dumps(value),updated_at=at))
    db.commit()


def _fno_state(db):
    state = fno_service._initial_state()
    state["last_observation"] = {"status":"READY","reason":"Completed underlying candles and fresh market observation",
                                 "as_of":(NOW-dt.timedelta(seconds=1)).isoformat(),"observed_at":NOW.isoformat(),
                                 "session_date":DAY.isoformat(),"source":"upstox","market_open":True}
    for sid,a in state["accounts"].items():
        a.update(last_status="NO_SIGNAL",last_reason="No reviewed rule trigger")
        state["candidates"].append({"strategy_id":sid,"status":"NO_SIGNAL","reason":"No reviewed rule trigger"})
    _row(db,fno_service.STATE_KEY,state)
    _row(db,ARCHIVE_PREFIX+DAY.isoformat()+":02",{"session_date":DAY.isoformat(),"slot_index":2,
         "slot_start":(NOW-dt.timedelta(minutes=20,seconds=2)).isoformat(),
         "slot_end":(NOW-dt.timedelta(minutes=5,seconds=2)).isoformat(),
         "observed_at":NOW.isoformat(),"provider_as_of":(NOW-dt.timedelta(seconds=1)).isoformat(),"source":"upstox"})


def test_fno_pre_audit_observation_not_invented_run_count(mem_db):
    _fno_state(mem_db)
    result = fno_monitor.monitor_summary(mem_db,DAY,NOW,FNO_READY)
    assert result["storage_available"]
    assert result["counts"]["verified_observations"] == 1
    assert result["counts"]["recorded_attempts"] is None and result["counts"]["completed_evaluations"] is None
    assert result["counts"]["no_signal_latest"] == 2
    assert result["timing"]["last_observation_at"] == NOW.isoformat()
    assert result["timing"]["last_attempt_at"] is None
    assert result["coverage"]["latest_state_without_attempt_audit"]
    assert any(r["kind"]=="OBSERVATION" and r["slot_index"]==2 for r in result["activity"])
    assert all(s["cash"]==20000 and s["status"]=="NO_SIGNAL" for s in result["strategies"])
    assert mem_db.query(SettingKV).count()==2
    yesterday = fno_monitor.monitor_summary(mem_db,DAY-dt.timedelta(days=1),NOW,FNO_READY)
    assert all(s["cash"] is None and s["equity"] is None for s in yesterday["strategies"])
    assert yesterday["counts"]["pending"] is None


def test_fno_exact_bounded_audit_is_idempotent_and_outcome_is_not_reconstructed(mem_db, monkeypatch):
    _fno_state(mem_db)
    result = {"status":"READY","reason":"Fresh","last_run_at":NOW.isoformat(),
              "storage_available":True,"provider_market_open":True,
              "candidates":[{"strategy_id":"NIFTY_30M_OPEN_RANGE","status":"NO_SIGNAL","reason":"NO_FRESH_OPENING_RANGE_BREAKOUT"}]}
    start=NOW-dt.timedelta(seconds=2)
    finish=NOW+dt.timedelta(seconds=1)
    assert fno_monitor.record_attempt(mem_db,start,finish,result)["status"]=="STORED"
    assert fno_monitor.record_attempt(mem_db,start,finish,result)["status"]=="DUPLICATE"
    monkeypatch.setattr(fno_monitor,"MAX_ATTEMPTS_PER_DAY",1)
    assert fno_monitor.record_attempt(mem_db,start+dt.timedelta(seconds=1),finish,result)["status"]=="LIMIT_REACHED"
    summary=fno_monitor.monitor_summary(mem_db,DAY,NOW,FNO_READY)
    assert summary["counts"]["recorded_attempts"]==1 and summary["counts"]["completed_evaluations"]==1
    assert not summary["coverage"]["latest_state_without_attempt_audit"]
    assert any(r["kind"]=="STRATEGY_RESULT" and r["status"]=="NO_SIGNAL" for r in summary["activity"])
    assert len([r for r in summary["activity"] if r["kind"]=="ATTEMPT"])==1


def test_fno_cancel_and_rejection_are_actual_events_not_guessed_expiries(mem_db):
    _fno_state(mem_db)
    for i,(kind,reason) in enumerate([
        ("REJECTED","ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP"),
        ("CANCEL","Signal expired / entry cutoff; no invented or overnight fill")]):
        _row(mem_db,fno_service.EVENT_PREFIX+str(i),dict(event_id=str(i),event_type=kind,reason=reason,
             observed_at=NOW.isoformat(),session_date=DAY.isoformat(),strategy_id="NIFTY_30M_OPEN_RANGE"))
    summary=fno_monitor.monitor_summary(mem_db,DAY,NOW,FNO_READY)
    assert summary["counts"]["rejected"]==1 and summary["counts"]["cancelled"]==1
    assert summary["counts"]["expired"] is None and summary["counts"]["expired_or_cutoff"]==1
    assert any(r.get("event_type")=="REJECTED" and "CAP" in r["reason"] for r in summary["activity"])


def _swing_study(db, study_id="active", is_test=False):
    db.add(LabStudy(id=study_id,name=study_id,status="ACTIVE",start_date=DAY,capital=20000,
                    strategies_json="[]",is_test=is_test))
    db.flush()
    db.add(LabStudyStrategy(study_id=study_id,strategy_id="S01",holding_days=7,config_hash="x",parameters_json="{}"))
    db.commit()


def test_swing_no_daily_or_job_history_has_unknown_balances_not_fake_zero(mem_db):
    _swing_study(mem_db)
    _swing_study(mem_db,"test",True)
    mem_db.add(JobRun(job="eod_scan_IN",started_at=NOW,finished_at=NOW,status="SUCCESS"))
    mem_db.add(LabEvaluation(id="test-only",study_id="test",status="DONE",started_at=NOW,completed_at=NOW,data_through_date=DAY))
    mem_db.commit()
    result=lab_monitor.monitor_summary(mem_db,DAY,NOW,LAB_READY)
    assert result["storage_available"] and len(result["studies"])==1
    assert result["counts"]["recorded_attempts"] is None
    assert result["counts"]["recorded_evaluations"]==0 and result["counts"]["entries"] is None
    assert result["counts"]["no_signal_latest"] is None and result["source_data_through_date"] is None
    assert result["strategies"][0]["cash"] is None and result["strategies"][0]["realized_pnl"] is None
    assert result["job_telemetry"]["available"] is False
    assert not result["readiness"]["run_allowed"]


def test_swing_daily_trade_job_evaluation_and_holding_exact(mem_db):
    _swing_study(mem_db)
    completed=dt.datetime.combine(DAY,dt.time(17,20),IST).astimezone(UTC)
    mem_db.add(LabEvaluation(id="eval",study_id="active",status="DONE",started_at=completed,completed_at=completed,
                             data_through_date=DAY,trade_count=1,open_count=1,equity_row_count=1))
    mem_db.add(LabPaperDaily(study_id="active",strategy_id="S01",session_date=DAY,cash=15000,invested_value=5100,
                             total_equity=20100,peak_equity=20100,realized_pnl=75,unrealized_pnl=25,open_positions=1,trades_today=1))
    mem_db.add(LabPaperTrade(study_id="active",strategy_id="S01",symbol="SBIN",side="SELL",qty=1,exec_date=DAY,
                            fill_price=100,gross_turnover=100,net_cash_delta=99,net_pnl=75,trade_key="unique",created_at=completed))
    mem_db.add(LabPaperHolding(study_id="active",strategy_id="S01",symbol="TCS",qty=1,entry_date=DAY,
                              entry_price=5000,avg_cost=5000,invested_cost=5000,unrealized_pnl=25))
    mem_db.add(LabTomorrowOrder(order_key="next",study_id="active",strategy_id="S01",config_hash="x",
                               symbol="INFY",signal_date=DAY,planned_entry=100,signal_reason="actual next session candidate"))
    mem_db.commit()
    result={"status":"OK","evaluated":1,"successful":1,"data_through_date":DAY.isoformat(),
            "results":[{"study_id":"active","status":"OK","evaluation_id":"eval"}]}
    assert lab_monitor.record_swing_attempt(mem_db,"nightly",completed,completed,result)["status"]=="STORED"
    assert lab_monitor.record_swing_attempt(mem_db,"nightly",completed,completed,result)["status"]=="DUPLICATE"
    summary=lab_monitor.monitor_summary(mem_db,DAY,completed,LAB_READY)
    assert summary["storage_available"] and summary["readiness"]["run_allowed"]
    assert summary["counts"]["recorded_attempts"]==1 and summary["counts"]["recorded_evaluations"]==1
    assert summary["counts"]["completed_evaluations"]==1 and summary["counts"]["exits"]==1
    assert summary["counts"]["entries"] is None and summary["counts"]["open_entries_on_selected_day"]==1
    assert summary["source_data_through_date"]==DAY.isoformat()
    assert summary["strategies"][0]["cash"]==15000 and summary["strategies"][0]["equity"]==20100
    assert summary["strategies"][0]["realized_pnl"]==75 and summary["strategies"][0]["pending_orders"][0]["symbol"]=="INFY"
    holding=next(a for a in summary["activity"] if a.get("event_type")=="OPEN_HOLDING")
    assert holding["holding_id"] and holding["at"] is None
    exit=next(a for a in summary["activity"] if a.get("event_type")=="EXIT")
    assert exit["trade_id"] and exit["persisted_at"]==completed.isoformat() and exit["time_basis"]=="persisted_at"


def test_monitor_api_owner_protected_read_only_and_next_schedule(mem_db,monkeypatch):
    monkeypatch.setattr(settings,"app_token","fixture-owner-monitor-token")
    monkeypatch.setattr(routes_fno,"_now",lambda:NOW)
    monkeypatch.setattr(routes_fno,"readiness",lambda response,db:FNO_READY)
    monkeypatch.setattr(routes_lab_paper,"get_job_readiness",lambda db:LAB_READY)
    client=TestClient(app)
    before=mem_db.query(SettingKV).count()
    for path in ("/api/fno/monitor","/api/lab/monitor"):
        assert client.get(path).status_code==401
        assert client.get(path,headers=HEADER).status_code==200
        assert client.get(path,headers=HEADER).headers["cache-control"].startswith("private, no-store")
    assert mem_db.query(SettingKV).count()==before
    assert mem_db.query(JobRun).count()==0
    assert next_intended(NOW,intraday=True)==dt.datetime.combine(DAY,dt.time(10,17),IST).astimezone(UTC).isoformat()
    assert next_intended(NOW,intraday=False)==dt.datetime.combine(DAY,dt.time(17,15),IST).astimezone(UTC).isoformat()


def test_fno_route_best_effort_audit_does_not_change_actual_outcome(mem_db,monkeypatch):
    monkeypatch.setattr(settings,"app_token","fixture-owner-monitor-token")
    monkeypatch.setattr(routes_fno,"_now",lambda:NOW)
    monkeypatch.setattr(routes_fno,"_run_paper_impl",lambda now,db:{"status":"READY","reason":"actual outcome"})
    def fail(*args):
        raise RuntimeError("telemetry unavailable")
    monkeypatch.setattr(fno_monitor,"record_attempt",fail)
    r=TestClient(app).post("/api/fno/run",headers=HEADER)
    assert r.status_code==200 and r.json()["status"]=="READY" and r.json()["monitor_audit_status"]=="UNAVAILABLE"


def test_fno_failed_state_does_not_become_verified_provider_observation(mem_db):
    state=fno_service._initial_state()
    state["last_observation"]={"status":"STALE_DATA","reason":"No fresh quote","observed_at":NOW.isoformat(),
                               "session_date":DAY.isoformat(),"source":"upstox","market_open":True}
    _row(mem_db,fno_service.STATE_KEY,state)
    result=fno_monitor.monitor_summary(mem_db,DAY,NOW,FNO_READY)
    assert result["timing"]["last_observation_at"] is None
    assert result["timing"]["last_evaluation_at"]==NOW.isoformat()
    assert result["counts"]["verified_observations"]==0 and result["counts"]["recorded_attempts"] is None


def test_fno_real_route_persists_attempt_and_monitor_reads_it(mem_db,monkeypatch):
    monkeypatch.setattr(settings,"app_token","fixture-owner-monitor-token")
    monkeypatch.setattr(routes_fno,"_now",lambda:NOW)
    monkeypatch.setattr(routes_fno,"readiness",lambda response,db:FNO_READY)
    result={"status":"READY","reason":"Fresh","last_run_at":NOW.isoformat(),
            "storage_available":True,"provider_market_open":True,"candidates":[]}
    monkeypatch.setattr(routes_fno,"_run_paper_impl",lambda now,db:result)
    client=TestClient(app)
    response=client.post("/api/fno/run",headers=HEADER)
    assert response.status_code==200 and response.json()["monitor_audit_status"]=="STORED"
    summary=client.get("/api/fno/monitor",headers=HEADER).json()
    assert summary["counts"]["recorded_attempts"]==1 and summary["counts"]["completed_evaluations"]==1


def test_swing_nightly_audit_outcome_and_failed_audit_does_not_change_result(mem_db,monkeypatch):
    monkeypatch.setattr(settings,"app_token","fixture-owner-monitor-token")
    monkeypatch.setattr(settings,"lab_paper_enabled",True)
    monkeypatch.setattr(routes_lab_paper,"_run_nightly_evaluation",lambda db,sid:{"status":"OK","evaluated":1,"successful":1,"results":[]})
    client=TestClient(app)
    response=client.post("/api/lab/jobs/nightly",headers=HEADER)
    assert response.status_code==200 and response.json()["monitor_audit_status"]=="STORED"
    assert mem_db.query(JobRun).filter(JobRun.job=="lab_paper_nightly").count()==1
    monkeypatch.setattr(lab_monitor,"record_swing_attempt",lambda *args: {"status":"UNAVAILABLE","reason":"audit failed"})
    response=client.post("/api/lab/jobs/nightly",headers=HEADER)
    assert response.status_code==200 and response.json()["status"]=="OK" and response.json()["monitor_audit_status"]=="UNAVAILABLE"


def test_fno_event_day_immutable_after_later_telegram_claim(mem_db):
    _fno_state(mem_db)
    changed_tomorrow = NOW + dt.timedelta(days=1)
    event = {"event_id":"stable-event", "event_type":"SIGNAL", "reason":"actual candidate",
             "strategy_id":"NIFTY_30M_OPEN_RANGE", "observed_at":NOW.isoformat(),
             "session_date":DAY.isoformat(), "telegram_status":"DELIVERED"}
    _row(mem_db,fno_service.EVENT_PREFIX+event["event_id"],event,at=changed_tomorrow)
    chosen=fno_monitor.monitor_summary(mem_db,DAY,changed_tomorrow,FNO_READY)
    assert chosen["storage_available"] and chosen["counts"]["signals"]==1
    actual=[a for a in chosen["activity"] if a.get("kind")=="EVENT"]
    assert len(actual)==1 and actual[0]["event_id"]=="stable-event"
    assert actual[0]["at"]==NOW.isoformat() and actual[0]["telegram_status"]=="DELIVERED"
    next_day=fno_monitor.monitor_summary(mem_db,DAY+dt.timedelta(days=1),changed_tomorrow,FNO_READY)
    assert next_day["storage_available"] and next_day["counts"]["signals"]==0
    assert not any(a.get("kind")=="EVENT" for a in next_day["activity"])


def test_fno_event_selected_by_exact_ist_midnight_even_with_offset(mem_db):
    observed=dt.datetime.combine(DAY,dt.time(23,59,59,999999),IST)
    next_day=DAY+dt.timedelta(days=1)
    rollover=dt.datetime.combine(next_day,dt.time(0,0),IST)
    for sid,stamp in (("before-midnight",observed),("after-midnight",rollover)):
        _row(mem_db,fno_service.EVENT_PREFIX+sid,{"event_id":sid,"event_type":"CANCEL","observed_at":stamp.isoformat(),
                                                  "session_date":DAY.isoformat(),"strategy_id":"NIFTY_30M_OPEN_RANGE"},
             at=rollover.astimezone(UTC))
    for day,event_id,stamp in ((DAY,"before-midnight",observed),(next_day,"after-midnight",rollover)):
        result=fno_monitor.monitor_summary(mem_db,day,rollover.astimezone(UTC),FNO_READY)
        assert result["storage_available"] and result["counts"]["cancelled"]==1
        actual=[r for r in result["activity"] if r.get("kind")=="EVENT"]
        assert len(actual)==1 and actual[0]["event_id"]==event_id
        assert actual[0]["at"]==stamp.astimezone(UTC).isoformat()


def test_fno_corrupt_event_timestamp_fails_closed_instead_of_zero(mem_db):
    _row(mem_db,fno_service.EVENT_PREFIX+"naive-clock",{"event_id":"naive-clock","event_type":"EXIT",
              "strategy_id":"NIFTY_30M_OPEN_RANGE","observed_at":"2026-12-28T10:05:02"})
    result=fno_monitor.monitor_summary(mem_db,DAY,NOW,FNO_READY)
    assert not result["storage_available"] and result["counts"]["exits"] is None


def test_fno_event_history_cap_reports_incomplete_not_partial_total(mem_db,monkeypatch):
    monkeypatch.setattr(fno_monitor,"MAX_EVENTS_PER_DAY",1)
    for i in range(2):
        _row(mem_db,fno_service.EVENT_PREFIX+str(i),{"event_id":str(i),"event_type":"EXIT",
             "strategy_id":"NIFTY_30M_OPEN_RANGE","observed_at":(NOW+dt.timedelta(seconds=i)).isoformat()})
    result=fno_monitor.monitor_summary(mem_db,DAY,NOW,FNO_READY)
    assert result["storage_available"] and result["counts"]["exits"] is None
    assert result["coverage"]["activity_truncated"]
    assert len([r for r in result["activity"] if r.get("kind")=="EVENT"])==1


def test_fno_event_identity_mismatch_fails_closed(mem_db):
    _row(mem_db,fno_service.EVENT_PREFIX+"wrong-key",{"event_id":"different-id","event_type":"EXIT",
              "strategy_id":"NIFTY_30M_OPEN_RANGE","observed_at":NOW.isoformat()})
    result=fno_monitor.monitor_summary(mem_db,DAY,NOW,FNO_READY)
    assert not result["storage_available"] and result["counts"]["exits"] is None


def test_fno_postgres_event_filter_compiles_with_jsonb_and_timezone_aware_cast():
    from sqlalchemy import select
    from sqlalchemy.dialects import postgresql
    raw,parsed,valid=fno_monitor._event_time_expression("postgresql")
    compiled=str(select(SettingKV.key).where(valid,parsed>=NOW,parsed<NOW+dt.timedelta(days=1)).compile(dialect=postgresql.dialect()))
    assert "JSONB" in compiled and "->>" in compiled
    assert "TIMESTAMP WITH TIME ZONE" in compiled and "updated_at" not in compiled


def test_risk_monitor_status_is_private_read_only_and_does_not_claim_stream(mem_db, monkeypatch):
    monkeypatch.setattr(settings,'app_token','fixture-owner-monitor-token')
    monkeypatch.setattr(settings,'fno_risk_monitor_enabled',False)
    client=TestClient(app)
    assert client.get('/api/fno/risk-monitor-status').status_code==401
    r=client.get('/api/fno/risk-monitor-status',headers=HEADER)
    assert r.status_code==200
    data=r.json()
    assert not data['enabled'] and not data['always_on'] and not data['durable_coverage'] and data['paper_only']
    assert data['last_check'] is None
    assert mem_db.query(SettingKV).count()==0
