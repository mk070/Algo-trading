"""Owner-local aggregate history tests; only synthetic tmp_path fixtures."""
import copy
import hashlib
import json
import threading
import time

import pytest

from app.lab import comparison as module
from app.lab.comparison_history import ComparisonHistory, HistoryError

IDENT="a"*32


def store(tmp_path,**kwargs):
    return ComparisonHistory(tmp_path/"comparison_history",module.SETTINGS,module._rank,
                             module.WARNING,module.TARGET,**kwargs)


def coverage():
    return {"universe_symbols":533,"qualified_symbols":737,"incomplete_or_excluded_histories":204,
            "unknown_current_qualification":15,"source_scope":"fixture","source_coverage_state":"PARTIAL",
            "source_data_through_date":"2026-12-24","evaluation_start":"2023-12-26",
            "evaluation_end":"2026-12-24","evaluation_sessions":745,"warmup_sessions":252,
            "warmup_start":"2022-12-26","history_role":"CONSUMED_RETROSPECTIVE_ONLY",
            "coverage_validation":"FULL_READ_ONLY_HASH_AND_CALENDAR","data_fingerprint":"b"*64}


def row(sid):
    m={"win_pct":38.0,"closed_trades":100,"net_pnl":-200.0,"profit_factor":.8,
       "max_drawdown_pct":12.0,"total_costs":200.0,"natural_net_pnl":-200.0,
       "natural_profit_factor":.8,"terminal_marks":0,"mean_natural_r":-.1,"rankable":True}
    return {**m,"strategy_id":sid,"name":"Synthetic","status":"COMPLETE","stress":dict(m),
            "qualification":"BLOCKED","reasons":["base:after_cost_portfolio_pnl:FAIL"],"rank":1}


def report(ident=IDENT):
    return {"comparison_id":ident,"status":"COMPLETE","progress_pct":100,"coverage":coverage(),
            "settings":dict(module.SETTINGS),"rows":[row("S01")],"top_three_eligible_ids":[],
            "paper_only":True,"independent_validation":False,"warning":module.WARNING,"error":None}


def test_roundtrip_and_reopen_after_manager_restart(tmp_path):
    history=store(tmp_path)
    item=report()
    history.save(item)
    assert history.get(IDENT)==item
    restarted=module.Comparisons(history=store(tmp_path))
    assert restarted.get(IDENT)==item
    assert list(history.directory.iterdir())==[history.directory/f"{IDENT}.json"]


def test_original_legacy_known_hash_only_and_no_mutation(tmp_path):
    history=store(tmp_path)
    item=report()
    item["warning"]="Old in-memory warning"
    raw=json.dumps(item,indent=2).encode()
    original=tmp_path/f"compare_{IDENT}_aggregate.json"
    original.write_bytes(raw)
    with pytest.raises(HistoryError,match="hash mismatch"):
        history.import_legacy(IDENT,"f"*64)
    assert history.get(IDENT) is None and original.read_bytes()==raw
    assert history.import_legacy(IDENT,hashlib.sha256(raw).hexdigest().upper())==report()
    assert original.read_bytes()==raw
    assert history.import_legacy(IDENT,hashlib.sha256(raw).hexdigest())==report()


def test_no_clobber_and_retention_refuses_instead_of_deleting(tmp_path):
    history=store(tmp_path,max_reports=1)
    history.save(report())
    path=history.directory/f"{IDENT}.json"
    original=path.read_bytes()
    history.save(report())
    changed=report(); changed["rows"][0]["net_pnl"]=-500
    with pytest.raises(HistoryError,match="no overwrite"):
        history.save(changed)
    other=report("c"*32)
    with pytest.raises(HistoryError,match="limit"):
        history.save(other)
    assert path.read_bytes()==original and history.get("c"*32) is None


@pytest.mark.parametrize("key,value",[("status","FAILED"),("progress_pct",99),
    ("independent_validation",True),("paper_only",False),("error","failed")])
def test_incomplete_or_nonpaper_rejected(tmp_path,key,value):
    item=report(); item[key]=value
    with pytest.raises(HistoryError):store(tmp_path).save(item)


@pytest.mark.parametrize("key,value",[("data_fingerprint","wrong"),("evaluation_end","2026-12-23"),
    ("coverage_validation","METADATA_ONLY_UNTIL_RUN"),("qualified_symbols",0)])
def test_coverage_and_fingerprint_rejected(tmp_path,key,value):
    item=report(); item["coverage"][key]=value
    with pytest.raises(HistoryError):store(tmp_path).save(item)


@pytest.mark.parametrize("key,value",[("status","FAILED"),("rank",2),("reasons",["base:ledger_math:FAIL"]),
    ("win_pct",101),("profit_factor",float("nan")),("qualification","ELIGIBLE_HISTORICAL_SCREEN")])
def test_unreconciled_or_invalid_row_rejected(tmp_path,key,value):
    item=report(); item["rows"][0][key]=value
    with pytest.raises(HistoryError):store(tmp_path).save(item)


def test_zero_trades_allowed_but_never_ranked(tmp_path):
    item=report()
    rr=item["rows"][0]
    rr.update(closed_trades=0,win_pct=None,rankable=False,rank=None,
              profit_factor=None,natural_profit_factor=None,max_drawdown_pct=None,
              net_pnl=0.0,natural_net_pnl=0.0,total_costs=0.0,mean_natural_r=None,
              reasons=["base:natural_exit_sample:FAIL"])
    history=store(tmp_path)
    history.save(item)
    assert history.get(IDENT)["rows"][0]["rank"] is None


def test_tampered_envelope_fails_without_overwriting(tmp_path):
    history=store(tmp_path)
    history.save(report())
    path=history.directory/f"{IDENT}.json"
    envelope=json.loads(path.read_text())
    envelope["report"]["rows"][0]["net_pnl"]=99999
    tampered=json.dumps(envelope).encode()
    path.write_bytes(tampered)
    assert history.get(IDENT) is None
    with pytest.raises(HistoryError):history.save(report())
    assert path.read_bytes()==tampered


def test_safe_id_and_settings_and_extra_raw_fields(tmp_path):
    history=store(tmp_path)
    for invalid in ("../secret","a"*31,"A"*32,"%2e%2e"):
        assert history.get(invalid) is None
    item=report()
    item["settings"]["capital"]=99999
    with pytest.raises(HistoryError):history.save(item)
    item=report();item["rows"][0]["raw_candles"]=[]
    with pytest.raises(HistoryError):history.save(item)
    assert not history.directory.exists()


def test_worker_persists_only_complete_after_rank(tmp_path,monkeypatch):
    history=store(tmp_path)
    monkeypatch.setattr(module,"_registry",lambda:{"S01":{"name":"Synthetic"}})
    def available():
        return {"available":True,"strategy_ids":["S01"],"coverage":coverage()}
    def compute(ids,progress):
        progress(row=row("S01"),coverage=coverage())
    manager=module.Comparisons(compute,available,threading.Lock(),history=history)
    ident=manager.submit(["S01"])["comparison_id"]
    deadline=time.monotonic()+3
    while time.monotonic()<deadline and manager.get(ident)["status"]!="COMPLETE":
        time.sleep(.01)
    assert history.get(ident)==manager.get(ident)

    def broken(ids,progress):
        progress(row={**row("S01"),"status":"FAILED"})
    manager=module.Comparisons(broken,available,threading.Lock(),history=history)
    failed=manager.submit(["S01"])["comparison_id"]
    deadline=time.monotonic()+3
    while time.monotonic()<deadline and manager.get(failed)["status"]!="FAILED":
        time.sleep(.01)
    assert manager.get(failed)["status"]=="FAILED"
    assert history.get(failed) is None

def test_hash_alone_cannot_validate_invalid_report(tmp_path):
    history=store(tmp_path)
    history.save(report())
    path=history.directory/f"{IDENT}.json"
    envelope=json.loads(path.read_text())
    envelope["report"]["rows"][0]["rank"]=3
    payload=json.dumps(envelope["report"],sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    envelope["sha256"]=hashlib.sha256(payload).hexdigest()
    path.write_text(json.dumps(envelope))
    assert history.get(IDENT) is None


def test_unavailable_persistence_keeps_completed_memory_but_warns(tmp_path,monkeypatch):
    history=store(tmp_path,max_reports=0)
    monkeypatch.setattr(module,"_registry",lambda:{"S01":{"name":"Synthetic"}})
    available=lambda:{"available":True,"strategy_ids":["S01"],"coverage":coverage()}
    def compute(ids,progress):
        progress(row=row("S01"),coverage=coverage())
    manager=module.Comparisons(compute,available,threading.Lock(),history=history)
    ident=manager.submit(["S01"])["comparison_id"]
    deadline=time.monotonic()+3
    while time.monotonic()<deadline and manager.get(ident)["status"]!="COMPLETE":
        time.sleep(.01)
    result=manager.get(ident)
    assert result["status"]=="COMPLETE" and "was not saved" in result["warning"]
    assert history.get(ident) is None


def test_saved_report_read_remains_owner_loopback_dev_only(tmp_path,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import routes_lab_compare as routes
    from app.settings import settings
    history=store(tmp_path)
    history.save(report())
    monkeypatch.setattr(module,"comparisons",module.Comparisons(history=history))
    monkeypatch.setattr(settings,"app_token","synthetic-owner-token")
    monkeypatch.setattr(settings,"env","development")
    for key in ("RENDER","RENDER_SERVICE_ID","RENDER_INSTANCE_ID","VERCEL"):
        monkeypatch.delenv(key,raising=False)
    app=FastAPI()
    app.include_router(routes.router,prefix="/api/lab")
    local=TestClient(app,client=("127.0.0.1",1111))
    remote=TestClient(app,client=("192.0.2.1",1111))
    url=f"/api/lab/compare/{IDENT}"
    auth={"Authorization":"Bearer synthetic-owner-token"}
    assert local.get(url).status_code==401
    response=local.get(url,headers=auth)
    assert response.status_code==200 and response.json()==report()
    assert response.headers["cache-control"]=="private, no-store"
    assert remote.get(url,headers=auth).status_code==404
    monkeypatch.setattr(settings,"env","production")
    assert local.get(url,headers=auth).status_code==404
