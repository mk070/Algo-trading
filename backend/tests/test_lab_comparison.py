"""Private comparison synthetic regressions; no application DB or provider use."""
import datetime as dt
import hashlib
import json
import sqlite3
import threading
import time
import zlib
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import routes_lab_compare as routes
from app.engine import swing_readiness as readiness
from app.engine.nse_deep_history import DeepWindow
from app.engine.nse_discovery import digest
from app.lab import comparison as module
from app.lab import engine,runner
from app.settings import settings


def fake_row(sid,win,qualification="ELIGIBLE_HISTORICAL_SCREEN",status="COMPLETE",net=1000.):
    return {**module._pending_row(sid,sid),"status":status,"win_pct":win,
            "qualification":qualification,"natural_net_pnl":net,"closed_trades":100,"rankable":True}


def fake_availability():
    return {"available":True,"status":"AVAILABLE","coverage":{"universe_symbols":2},
            "strategy_ids":["S01","S02","S03","S04","S05"],"settings":dict(module.SETTINGS)}


def fake_registry():
    return {s:{"id":s,"name":s,"parameters":{}} for s in fake_availability()["strategy_ids"]}


def wait_end(manager,ident):
    end=time.monotonic()+4
    while time.monotonic()<end:
        item=manager.get(ident)
        if item and item["status"] in {"COMPLETE","FAILED"}:
            return item
        time.sleep(.005)
    pytest.fail("Synthetic local worker never completed")


def test_descriptive_win_rank_separate_from_eligible_top_three_and_deterministic_ties():
    rows=[fake_row("S01",80,"BLOCKED"),fake_row("S02",60,net=500),
          fake_row("S03",60,net=900),fake_row("S04",55),fake_row("S05",50)]
    assert module._rank(rows)==["S03","S02","S04"]
    assert [r["rank"] for r in rows]==[1,3,2,4,5]
    rows[2]["status"]="FAILED"
    assert module._rank(rows)==[] and all(r["rank"] is None for r in rows)
    rows[2]["status"]="COMPLETE";rows[2]["win_pct"]=None
    assert module._rank(rows)==["S02","S04","S05"]
    rows[0]["rankable"]=False;rows[1]["closed_trades"]=0
    assert module._rank(rows)==["S04","S05"]
    assert rows[0]["rank"] is None and rows[1]["rank"] is None and rows[2]["rank"] is None


def test_fixed_three_year_window_separates_252_warmup_and_exact_end(monkeypatch):
    monkeypatch.setattr(module.derived,"is_reviewed_derived",lambda r:True)
    window=DeepWindow.build(module.TARGET,5,252)
    report={**window.metadata(),"cohort_id":module.COHORT,"scope":"fixture",
            "source_coverage_state":"PARTIAL","source_discovery_coverage_state":"PARTIAL",
            "ready_count":533,"members_count":737,"source_audit":{"unavailable":15}}
    days,start,period,coverage=module._window(report)
    assert period[-1]==module.TARGET and period[0]>=module.TARGET.replace(year=2023)
    assert days[start-1]<module.TARGET.replace(year=2023)
    assert coverage["warmup_start"]==days[start-252].isoformat()
    assert coverage["warmup_sessions"]==252 and len(period)==coverage["evaluation_sessions"]
    assert coverage["universe_symbols"]==533 and coverage["qualified_symbols"]==737
    assert coverage["data_fingerprint"] is None and coverage["history_role"]=="CONSUMED_RETROSPECTIVE_ONLY"
    with pytest.raises(module.ComparisonUnavailable):
        module._window({**report,"calendar_fingerprint":"tampered"})


def test_no_trades_has_missing_win_rate_and_no_eligibility(monkeypatch):
    days=[dt.date(2024,1,1)+dt.timedelta(days=i) for i in range(10)]
    summary={"total_trades":0,"total_pnl":0.0,"total_costs":0.0,
             "max_drawdown_pct":None,"evaluation_start":str(days[0])}
    result,reasons=module._case([],summary,days,{}, {},stress=False)
    assert result["closed_trades"]==0 and result["win_pct"] is None
    assert result["profit_factor"] is None and result["net_pnl"]==0
    assert "base:natural_exit_sample:FAIL" in reasons
    # No provider or "0%" fabricated as actual win evidence.


def test_metrics_win_natural_only_terminal_separate_and_stress_checks(monkeypatch):
    def fake_score(*args,**kwargs):
        return {"natural_exits":{"count":101,"net_pnl":250.,"profit_factor":1.4,"win_rate":.6},
                "all_trades":{"count":102,"net_pnl":150.,"profit_factor":1.31,"win_rate":.59},
                "daily_mtm_drawdown_pct":8.,"terminal_marks":1,"mean_natural_R":.3,
                "breadth_regime_natural_trades":{
                    **{g:{"count":30,"net_pnl":20.,"profit_factor":1.1} for g in readiness.REGIMES},
                    "UNKNOWN":{"count":0}},
                "gates":[{"gate":"natural_exit_sample","status":"PASS"},
                         {"gate":"risk_or_fee_cap_violations","status":"FAIL"}]}
    monkeypatch.setattr(readiness,"_score",fake_score)
    result,reasons=module._case([],{"total_costs":190.},[],{str(i):{} for i in range(30)}, {},stress=False)
    assert result["win_pct"]==60 and result["closed_trades"]==101 and result["terminal_marks"]==1
    assert result["natural_net_pnl"]==250 and result["net_pnl"]==150 and result["profit_factor"]==1.31
    assert reasons==["base:risk_or_fee_cap_violations:FAIL"]
    assert result["rankable"] is False
    _,stress=module._case([],{"total_costs":190.},[],{}, {},stress=True)
    assert stress==["stress:risk_or_fee_cap_violations:FAIL"]


def test_compute_reuses_one_window_for_each_strategy_and_cost_case(monkeypatch):
    period=[dt.date(2024,1,1)]
    frames={"a":pd.DataFrame({"date":period,"open":[100.]})}
    coverage={"data_fingerprint":"exact"}
    monkeypatch.setattr(module,"_registry",fake_registry)
    monkeypatch.setattr(module,"_verified_inputs",lambda:(frames,period,{}, {},coverage))
    monkeypatch.setattr(runner,"_research_data_fingerprint",lambda b:"exact")
    calls=[]
    def execute(stress):
        def run(sid,params,hold,data,capital,risk,slots,*,evaluation_start):
            calls.append((sid,stress,hold,data is frames,capital,risk,slots,evaluation_start))
            return [],{}
        return run
    monkeypatch.setattr(engine,"run_single_strategy_backtest",execute(False))
    monkeypatch.setattr(readiness,"_stress_engine",lambda:execute(True))
    monkeypatch.setattr(module,"_case",lambda *a,**kw:(
        {"win_pct":60.,"closed_trades":100,"natural_net_pnl":200.},[]))
    events=[]
    module._compute(["S01","S02"],lambda **kw:events.append(kw))
    assert len(calls)==4
    assert all(c[2:]==(7,True,20000,.5,5,period[0]) for c in calls)
    assert [c[:2] for c in calls]==[("S01",False),("S01",True),("S02",False),("S02",True)]
    assert [e["row"]["status"] for e in events if "row" in e]==["RUNNING","COMPLETE","RUNNING","COMPLETE"]
    assert events[0]["coverage"]==coverage


def test_worker_mutex_busy_and_results_retained_no_duplicate_batches(monkeypatch):
    monkeypatch.setattr(module,"_registry",fake_registry)
    started=threading.Event();release=threading.Event()
    lock=threading.Lock()
    def fake(selected,progress):
        started.set()
        assert release.wait(3)
        progress(coverage={"universe_symbols":2,"coverage_validation":"FULL_READ_ONLY_HASH_AND_CALENDAR"})
        for i,s in enumerate(selected):
            progress(row=fake_row(s,60+i),progress_pct=90)
    manager=module.Comparisons(fake,fake_availability,lock,max_jobs=1)
    answer=manager.submit(["S02","S01"])
    assert started.wait(2) and lock.locked()
    with pytest.raises(module.ComparisonBusy):
        manager.submit(["S03"])
    with pytest.raises(ValueError):
        manager.submit(["S01","S01"])
    release.set()
    result=wait_end(manager,answer["comparison_id"])
    assert result["top_three_eligible_ids"]==["S02","S01"] and result["paper_only"]
    assert not result["independent_validation"]
    end=time.monotonic()+2
    while lock.locked() and time.monotonic()<end:time.sleep(.005)
    assert not lock.locked()
    result["rows"][0]["rank"]=999
    assert manager.get(answer["comparison_id"])["rows"][0]["rank"]!=999
    new=manager.submit(["S03"])
    assert manager.get(answer["comparison_id"]) is None
    wait_end(manager,new["comparison_id"])


def test_incomplete_or_globally_failed_batch_cannot_offer_any_rank(monkeypatch):
    monkeypatch.setattr(module,"_registry",fake_registry)
    def broken(selected,progress):
        progress(row=fake_row("S01",70))
        progress(row=fake_row("S02",None,"BLOCKED","FAILED"))
    manager=module.Comparisons(broken,fake_availability,threading.Lock())
    result=wait_end(manager,manager.submit(["S01","S02"])["comparison_id"])
    assert result["status"]=="FAILED" and result["top_three_eligible_ids"]==[]
    assert all(r["qualification"]=="BLOCKED" and r["rank"] is None for r in result["rows"])

    def invalid_source(selected,progress):
        progress(row=fake_row("S01",80))
        raise RuntimeError("PRIVATE_PATH_OR_PROVIDER_DATA")
    manager=module.Comparisons(invalid_source,fake_availability,threading.Lock())
    result=wait_end(manager,manager.submit(["S01"])["comparison_id"])
    assert result["status"]=="FAILED" and result["top_three_eligible_ids"]==[]
    assert result["rows"][0]["qualification"]=="BLOCKED"
    assert "PRIVATE_PATH_OR_PROVIDER_DATA" not in str(result)


def test_existing_execution_lock_prevents_competing_legacy_backtest(monkeypatch):
    monkeypatch.setattr(module,"_registry",fake_registry)
    lock=threading.Lock()
    with lock:
        manager=module.Comparisons(lambda *a:pytest.fail("Busy worker started"),fake_availability,lock)
        with pytest.raises(module.ComparisonBusy):manager.submit(["S01"])


def test_exact_ready_blob_read_only_binding_rejects_tampering(tmp_path,monkeypatch):
    day=dt.date(2024,1,1); data=[{"date":day.isoformat(),"open":100.}]
    packed=zlib.compress(json.dumps(data).encode())
    meta={"cohort_mode":"DERIVED_VERIFIED_SUBSET_TERMINAL_EXCLUSIONS",
          "evaluation_start":day.isoformat(),"ready_blob_hashes_sha256":digest([("a",hashlib.sha256(packed).hexdigest())])}
    cohort=digest(meta)
    path=tmp_path/"cache.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript("CREATE TABLE cohorts(id TEXT,metadata TEXT);"
                         "CREATE TABLE members(cohort TEXT,identity TEXT,status TEXT,retry_at REAL,candles BLOB);")
        db.execute("INSERT INTO cohorts VALUES (?,?)",(cohort,json.dumps(meta)))
        db.execute("INSERT INTO members VALUES (?,?,?,?,?)",(cohort,"a","READY",None,packed))
    monkeypatch.setattr(module,"COHORT",cohort)
    monkeypatch.setattr(module,"_cache_path",lambda:path)
    coverage={"universe_symbols":1}
    monkeypatch.setitem(module.SETTINGS,"warmup_sessions",0)
    monkeypatch.setattr(module,"_window",lambda r:([day],0,[day],coverage))
    monkeypatch.setattr(module.derived,"verify_derived_content",lambda *a:True)
    def validate(inputs):
        raw=inputs["bars_by_identity"]["a"].copy();raw["date"]=[day]
        return {"a":raw},[day],{}, {},day
    monkeypatch.setattr(readiness,"_validate_dataset",validate)
    before=path.read_bytes()
    assert module._verified_inputs()[4]["coverage_validation"]=="FULL_READ_ONLY_HASH_AND_CALENDAR"
    assert path.read_bytes()==before
    with sqlite3.connect(path) as db:db.execute("UPDATE members SET candles=?",(b"tampered",))
    with pytest.raises(module.ComparisonUnavailable,match="blob snapshot"):
        module._verified_inputs()


def client(monkeypatch,host="127.0.0.1"):
    monkeypatch.setattr(settings,"env","development")
    monkeypatch.setattr(settings,"app_token","private-comparison-test-token")
    for key in ("RENDER","RENDER_SERVICE_ID","RENDER_INSTANCE_ID","VERCEL"):
        monkeypatch.delenv(key,raising=False)
    app=FastAPI();app.include_router(routes.router,prefix="/api/lab")
    return TestClient(app,client=(host,12345))


AUTH={"Authorization":"Bearer private-comparison-test-token"}


def test_owner_loopback_and_hosted_availability_and_no_invalid_requests(monkeypatch):
    c=client(monkeypatch)
    monkeypatch.setattr(module,"availability",fake_availability)
    calls=[]
    monkeypatch.setattr(module.comparisons,"submit",lambda ids:calls.append(ids) or {"comparison_id":"fixture","status":"PENDING"})
    assert c.get("/api/lab/compare/availability").status_code==401
    assert c.get("/api/lab/compare/availability",headers=AUTH).json()["available"]
    assert c.get("/api/lab/compare/availability",headers=AUTH).headers["cache-control"]=="private, no-store"
    assert c.post("/api/lab/compare",headers=AUTH,json={"strategy_ids":["S01","S01"]}).status_code==422
    assert c.post("/api/lab/compare",headers=AUTH,json={"strategy_ids":["SM04"]}).status_code==422
    assert c.post("/api/lab/compare",headers=AUTH,json={"strategy_ids":["S01"],"capital":99999}).status_code==422
    assert c.post("/api/lab/compare",headers=AUTH,json={"strategy_ids":["S01"]}).status_code==202
    assert calls==[["S01"]]
    assert c.get("/api/lab/compare/expired",headers=AUTH).status_code==404
    remote=client(monkeypatch,host="192.0.2.1")
    assert not remote.get("/api/lab/compare/availability",headers=AUTH).json()["available"]
    assert remote.post("/api/lab/compare",headers=AUTH,json={"strategy_ids":["S01"]}).status_code==404
    monkeypatch.setattr(settings,"env","production")
    assert not c.get("/api/lab/compare/availability",headers=AUTH).json()["available"]
    assert c.post("/api/lab/compare",headers=AUTH,json={"strategy_ids":["S01"]}).status_code==404
    assert calls==[["S01"]]


def test_busy_returns_409_without_automatic_paper_write(monkeypatch):
    c=client(monkeypatch)
    def busy(ids):raise module.ComparisonBusy("Worker busy")
    monkeypatch.setattr(module.comparisons,"submit",busy)
    result=c.post("/api/lab/compare",headers=AUTH,json={"strategy_ids":["S01"]})
    assert result.status_code==409

def test_comparable_negative_low_sample_row_can_rank_but_is_blocked(monkeypatch):
    def fake_score(*args,**kwargs):
        return {"natural_exits":{"count":15,"net_pnl":-100.,"profit_factor":.8,"win_rate":.8},
                "all_trades":{"count":15,"net_pnl":-100.,"profit_factor":.8,"win_rate":.8},
                "daily_mtm_drawdown_pct":25.,"terminal_marks":0,"mean_natural_R":-.1,
                "breadth_regime_natural_trades":{
                    **{g:{"count":5,"net_pnl":-30.,"profit_factor":.8} for g in readiness.REGIMES},
                    "UNKNOWN":{"count":0}},
                "gates":[{"gate":name,"status":"PASS"} for name in (
                   "invalid_trade_dates_or_boundary","risk_or_fee_cap_violations",
                   "maximum_concurrent_open_slots","ledger_math","portfolio_summary_reconciles")]
                  + [{"gate":"natural_exit_sample","status":"FAIL"},
                     {"gate":"after_cost_portfolio_pnl","status":"FAIL"}]}
    monkeypatch.setattr(readiness,"_score",fake_score)
    result,reasons=module._case([],{"total_costs":190.},[],{str(i):{} for i in range(30)}, {},stress=False)
    assert result["rankable"] is True and result["closed_trades"]==15 and reasons
    row={**module._pending_row("S01","S01"),**result,"status":"COMPLETE","qualification":"BLOCKED"}
    assert module._rank([row])==[] and row["rank"]==1
