"""Synthetic reviewed derivation; no provider or original production cache access."""
import datetime as dt
import hashlib
import json
import shutil
import zlib
from pathlib import Path

import pytest

from app.engine import nse_deep_terminal_exclusions as module
from app.engine.nse_deep_history import DeepCache
from app.engine.calendars import get_expected_trading_days
from app.engine.nse_discovery import digest
from app.engine.nse_deep_backtest import run_deep_research
from app.engine.swing_readiness import evaluate_readiness


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    root=tmp_path_factory.mktemp("derived-terminal")
    source=DeepCache(root/"ancestor.sqlite3")
    source.initialize()
    expected=tuple(d.isoformat() for d in get_expected_trading_days("IN",dt.date(2021,12,24),dt.date(2026,12,24)))
    assert len(expected)==1241 and module.MOCK_DATE not in expected
    blob=zlib.compress(json.dumps([{"date":d,"open":100.,"high":101.,"low":99.,"close":100.,"volume":1000000.} for d in expected]).encode())
    meta={"version":"private-deep-daily-v1","cohort_mode":"VERIFIED_SUBSET",
          "scope":"CURRENT_QUALIFIED_VERIFIED_SUBSET_NOT_POINT_IN_TIME",
          "source_discovery_coverage_state":"PARTIAL","source_audit":{"eligible":2467,"attempted":2467,
          "qualified":737,"excluded":1715,"unavailable":15},"members_count":737,
          "start":"2021-12-24","target":"2026-12-24","evaluation_start":expected[252],
          "warmup_sessions":252,"evaluation_sessions":989,"calendar_fingerprint":digest(expected),
          "selection_bias_warning":"Prior selection bias.", "paper_study_unchanged":True}
    rows=[]
    idx=0
    for status,count in module.EXPECTED_COUNTS.items():
        if status=="DATA_ERROR":continue
        for _ in range(count):
            idx+=1
            metrics={"status":status,"ready":status=="READY","bars_count":1241,"expected_sessions":1241,
                     "missing_sessions":[],"overlap_sessions":300,"corporate_action_status":"NO_UNEXPLAINED_GAPS"}
            rows.append((module.ANCESTOR,f"SYNTHETIC|{idx:04d}",f"NAME{idx:04d}","{}",f"baseline-{idx}",status,
                         json.dumps(metrics),blob if status=="READY" else b"not-ready-private-original",None,1))
    diagnostics=[]; remaining=[]
    for identity,(symbol,count,missing) in module.EXPECTED_BAD.items():
        metrics={"status":"DATA_ERROR","ready":False,"reason":"Duplicate, unordered, invalid or non-calendar bar","bars_count":count}
        rows.append((module.ANCESTOR,identity,symbol,"{}",identity,"DATA_ERROR",json.dumps(metrics),None,1800000000.,4))
        diagnostics.append({"symbol":symbol,"identity":identity,"bar_count":count,"duplicated_dates":[],
             "noncalendar_dates":[module.MOCK_DATE],"unordered":False,"invalid_ohlcv_dates":[],"missing_sessions_count":missing})
        remaining.append({"symbol":symbol,"identity":identity,"status":"DATA_ERROR","attempts":4,"metrics":metrics})
    with source.connect(True) as db:
        db.execute("INSERT INTO cohorts VALUES (?,?)",(module.ANCESTOR,json.dumps(meta)))
        db.executemany("INSERT INTO members(cohort,identity,symbol,payload,baseline_hash,status,metrics,candles,retry_at,attempts) VALUES (?,?,?,?,?,?,?,?,?,?)",rows)
    obj={"source_cohort":module.ANCESTOR,"status":"RETRY_EXHAUSTED_REVIEW_REQUIRED","source_discovery_coverage_state":"PARTIAL",
         "coverage_state":"SUBSET_PARTIAL","summary":{"requests":3,"pending_or_retry":3,"coverage_state":"SUBSET_PARTIAL",
         "members_count":737,"ready_count":533,"status_counts":module.EXPECTED_COUNTS},
         "diagnostics":diagnostics,"remaining":remaining}
    diagnostic=root/"diagnostic.json"
    diagnostic.write_text(json.dumps(obj),encoding="utf-8")
    sha=hashlib.sha256(diagnostic.read_bytes()).hexdigest()
    dest=DeepCache(root/"derived.sqlite3")
    old=module.EXPECTED_DIAGNOSTIC_SHA
    module.EXPECTED_DIAGNOSTIC_SHA=sha
    try:
        before=hashlib.sha256(source.path.read_bytes()).hexdigest()
        result=module.derive_reviewed_snapshot(source,dest,diagnostic,sha)
        assert hashlib.sha256(source.path.read_bytes()).hexdigest()==before
        yield source,dest,diagnostic,sha,result
    finally:
        module.EXPECTED_DIAGNOSTIC_SHA=old


def test_original_remains_partial_derived_audit_and_exact_terminal_exclusions(synthetic):
    source,dest,diagnostic,sha,result=synthetic
    before=source.report(module.ANCESTOR)
    assert before["coverage_state"]=="SUBSET_PARTIAL" and before["pending_or_retry"]==3
    assert result["coverage_state"]==module.TERMINAL and result["ancestor_coverage_state"]=="SUBSET_PARTIAL"
    assert result["source_discovery_coverage_state"]=="PARTIAL" and result["ready_count"]==533
    assert result["status_counts"]=={"READY":533,"INCOMPLETE_HISTORY":194,"CORPORATE_ACTION_REVIEW":7,module.EXCLUDED:3}
    assert result["diagnostic_sha256"]==sha and result["documented_mock_source"]==module.CIRCULAR
    assert module.verify_derived_content(dest,result["cohort_id"],result)
    with dest.connect() as db:
        assert db.execute("SELECT count(*) FROM members WHERE status<>'READY' AND candles IS NOT NULL").fetchone()[0]==0
        excluded={r[0] for r in db.execute("SELECT identity FROM members WHERE status=?",(module.EXCLUDED,))}
    assert excluded==set(module.EXPECTED_BAD)
    assert all(r["ancestor_attempts"]==4 for r in result["derived_terminal_exclusions"])


def test_original_and_default_consumers_refuse_derived_snapshot(synthetic):
    source,dest,diag,sha,result=synthetic
    with pytest.raises(ValueError,match="Complete"):
        run_deep_research(source,module.ANCESTOR,7,allow_verified_subset=True)
    with pytest.raises(ValueError,match="derived subset opt-in"):
        run_deep_research(dest,result["cohort_id"],7,allow_verified_subset=True)
    assert evaluate_readiness(dest,result["cohort_id"],allow_verified_subset=True,evaluate=True)["research_status"]=="EXPLICIT_DERIVED_SUBSET_OPT_IN_REQUIRED"
    plan=evaluate_readiness(dest,result["cohort_id"],allow_derived_subset=True)
    assert plan["research_status"]=="PLAN_ONLY_EXPLICIT_EVALUATE_REQUIRED" and plan["real_money_ready"] is False


def test_idempotent_existing_snapshot_and_derived_blob_tamper(synthetic,tmp_path):
    source,dest,diag,sha,result=synthetic
    # Copy to a separate temporary file before mutation; the original synthetic
    # derived and ancestor remain unchanged.
    clone=DeepCache(tmp_path/"tamper.sqlite3")
    shutil.copyfile(dest.path,clone.path)
    with clone.connect(True) as db:
        db.execute("UPDATE members SET candles=? WHERE identity='SYNTHETIC|0001'",(b"corrupt",))
    report=clone.report(result["cohort_id"])
    assert not module.verify_derived_content(clone,result["cohort_id"],report)
    with pytest.raises(ValueError,match="derived subset opt-in"):
        run_deep_research(clone,result["cohort_id"],7,allow_derived_subset=True)
    scored=evaluate_readiness(clone,result["cohort_id"],allow_derived_subset=True,evaluate=True)
    assert scored["research_status"]=="DERIVED_CONTENT_FINGERPRINT_CHANGED" and not scored["real_money_ready"]
    with pytest.raises(ValueError,match="terminal audit"):
        module.derive_reviewed_snapshot(source,clone,diag,sha)


def test_unreviewed_diagnostic_or_same_cache_rejected(synthetic,tmp_path,monkeypatch):
    source,dest,diag,sha,result=synthetic
    with pytest.raises(ValueError,match="must not"):
        module.derive_reviewed_snapshot(source,source,diag,sha)
    missing=DeepCache(tmp_path/"must-not-exist.sqlite3")
    with pytest.raises(ValueError,match="fingerprint"):
        module.derive_reviewed_snapshot(source,missing,diag,"0"*64)
    assert not missing.path.exists()
    obj=json.loads(diag.read_bytes());obj["diagnostics"][0]["noncalendar_dates"]=["2025-04-27"]
    altered=tmp_path/"altered.json";altered.write_text(json.dumps(obj),encoding="utf-8")
    altered_sha=hashlib.sha256(altered.read_bytes()).hexdigest()
    monkeypatch.setattr(module,"EXPECTED_DIAGNOSTIC_SHA",altered_sha)
    with pytest.raises(ValueError,match="Un"):
        module.derive_reviewed_snapshot(source,missing,altered,altered_sha)
    assert not missing.path.exists()


def test_cli_no_implicit_derive(monkeypatch,tmp_path):
    import sys
    output=tmp_path/"new.sqlite3"
    monkeypatch.setattr(sys,"argv",["derive","--source","absent","--destination",str(output),"--diagnostic","absent","--diagnostic-sha256","unused"])
    with pytest.raises(SystemExit):module.main()
    assert not output.exists()
