"""Reviewed terminal-exclusion research derivation; never modifies its ancestor.

The three discarded provider responses cannot be repaired or reconstructed.
NSE's April 26, 2025 mock was not a genuine trading session. Exclude the
entire three persistently invalid identities, not one simulated candle.
This is a local research-only snapshot, not completed source discovery.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import zlib
from pathlib import Path

from app.engine.calendars import get_expected_trading_days
from app.engine.nse_deep_history import DeepCache, _valid_bar
from app.engine.nse_discovery import Candle, digest

MODE = "DERIVED_VERIFIED_SUBSET_TERMINAL_EXCLUSIONS"
SCOPE = "CURRENT_QUALIFIED_DERIVED_TERMINAL_EXCLUSIONS_NOT_POINT_IN_TIME"
TERMINAL = "DERIVED_RESEARCH_TERMINAL"
EXCLUDED = "TERMINAL_DIAGNOSTIC_EXCLUDED"
VERSION = "private-terminal-exclusion-v1"
ANCESTOR = "b42f60a56a93cdb124ba2af3c091b1cf8e9b245cf27577a6e3029bf4185bb5bc"
MOCK_DATE = "2025-04-26"
CIRCULAR = "https://nsearchives.nseindia.com/content/circulars/CMTR67685.pdf"
EXPECTED_DIAGNOSTIC_SHA = "6643a4e96f170885e4d79d9233a9688086414d0600a1115e9ed706d40efd3151"
EXPECTED_MEMBERS = 737
EXPECTED_COUNTS = {"READY":533,"INCOMPLETE_HISTORY":194,"CORPORATE_ACTION_REVIEW":7,"DATA_ERROR":3}
EXPECTED_BAD = {
    "NSE_EQ|INE570D01018": ("ARROWGREEN",1242,0),
    "NSE_EQ|INE155Z01011": ("MACPOWER",1241,1),
    "NSE_EQ|INE0OJW01016": ("ROSSTECH",509,733),
}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _diagnostic(path, reviewed_sha):
    raw=Path(path).read_bytes()
    actual=_sha(raw)
    if actual!=reviewed_sha or actual!=EXPECTED_DIAGNOSTIC_SHA:
        raise ValueError("Diagnostic fingerprint differs from explicitly reviewed immutable evidence")
    obj=json.loads(raw)
    summary=obj.get("summary",{})
    if (obj.get("source_cohort")!=ANCESTOR or obj.get("status")!="RETRY_EXHAUSTED_REVIEW_REQUIRED"
            or obj.get("source_discovery_coverage_state")!="PARTIAL" or obj.get("coverage_state")!="SUBSET_PARTIAL"
            or summary.get("requests")!=3 or summary.get("pending_or_retry")!=3
            or summary.get("coverage_state")!="SUBSET_PARTIAL" or summary.get("members_count")!=EXPECTED_MEMBERS
            or summary.get("ready_count")!=EXPECTED_COUNTS["READY"] or summary.get("status_counts")!=EXPECTED_COUNTS):
        raise ValueError("Diagnostic summary differs from reviewed ancestor")
    diagnostics={r["identity"]:r for r in obj["diagnostics"]}
    remaining={r["identity"]:r for r in obj["remaining"]}
    if len(obj["diagnostics"])!=3 or len(obj["remaining"])!=3 or set(diagnostics)!=set(EXPECTED_BAD) or set(remaining)!=set(EXPECTED_BAD):
        raise ValueError("Only the three reviewed persistent errors may be excluded")
    for identity,(symbol,count,missing) in EXPECTED_BAD.items():
        row=diagnostics[identity]; last=remaining[identity]
        if (row.get("symbol")!=symbol or row.get("bar_count")!=count or row.get("missing_sessions_count")!=missing
                or row.get("noncalendar_dates")!=[MOCK_DATE] or row.get("duplicated_dates")!=[]
                or row.get("invalid_ohlcv_dates")!=[] or row.get("unordered") is not False
                or last.get("symbol")!=symbol or last.get("status")!="DATA_ERROR" or last.get("attempts")!=4):
            raise ValueError("Unexpected or unreviewed provider anomaly")
    if dt.date.fromisoformat(MOCK_DATE) in get_expected_trading_days("IN",dt.date.fromisoformat(MOCK_DATE),dt.date.fromisoformat(MOCK_DATE)):
        raise ValueError("Exchange session calendar changed; review instead of discarding")
    return actual,diagnostics,remaining


def _snapshot(source, diagnostic_rows):
    # One read-only ancestor snapshot, without opening a writer or touching its lease.
    with source.connect() as db:
        db.execute("BEGIN")
        meta_row=db.execute("SELECT metadata FROM cohorts WHERE id=?",(ANCESTOR,)).fetchone()
        if not meta_row:
            raise ValueError("Original reviewed frozen cohort absent")
        meta=json.loads(meta_row[0])
        rows=[dict(row) for row in db.execute("""SELECT identity,symbol,payload,baseline_hash,status,metrics,candles,retry_at,attempts
            FROM members WHERE cohort=? ORDER BY identity""",(ANCESTOR,))]
    counts={}
    for row in rows:
        counts[row["status"]]=counts.get(row["status"],0)+1
    pending=[r for r in rows if r["status"]=="PENDING" or r["retry_at"] is not None]
    if (meta.get("cohort_mode")!="VERIFIED_SUBSET" or meta.get("source_discovery_coverage_state")!="PARTIAL"
            or meta.get("members_count")!=EXPECTED_MEMBERS or len(rows)!=EXPECTED_MEMBERS
            or counts!=EXPECTED_COUNTS or {r["identity"] for r in pending}!=set(EXPECTED_BAD)):
        raise ValueError("Ancestor changed or is not exactly the reviewed partial cohort")
    audit=meta.get("source_audit",{})
    if tuple(audit.get(k) for k in ("eligible","attempted","qualified","excluded","unavailable"))!=(2467,2467,737,1715,15):
        raise ValueError("Original frozen source audit changed")
    if any(r["status"]!="DATA_ERROR" or r["attempts"]!=4 or r["candles"] is not None
           or r["symbol"]!=diagnostic_rows[r["identity"]]["symbol"]
           or json.loads(r["metrics"])!=diagnostic_rows[r["identity"]]["metrics"] for r in pending):
        raise ValueError("Diagnostic evidence does not match persisted unresolved ancestor rows")
    expected=tuple(d.isoformat() for d in get_expected_trading_days("IN",dt.date.fromisoformat(meta["start"]),dt.date.fromisoformat(meta["target"])))
    if len(expected)!=1241 or digest(expected)!=meta.get("calendar_fingerprint") or MOCK_DATE in expected:
        raise ValueError("Frozen common calendar is not the exact reviewed 1241 sessions")
    ready=[r for r in rows if r["status"]=="READY"]
    for row in ready:
        metrics=json.loads(row["metrics"])
        if (not row["candles"] or metrics.get("ready") is not True or metrics.get("status")!="READY"
                or metrics.get("bars_count")!=metrics.get("expected_sessions")
                or metrics.get("bars_count")!=len(expected) or metrics.get("missing_sessions")!=[]
                or metrics.get("overlap_sessions",0)<252
                or metrics.get("corporate_action_status")!="NO_UNEXPLAINED_GAPS"):
            raise ValueError("A purported READY record no longer has verified complete history")
        try:
            bars=[Candle(**c) for c in json.loads(zlib.decompress(row["candles"]))]
        except (ValueError,TypeError,zlib.error) as exc:
            raise ValueError("READY candle payload invalid") from exc
        if tuple(c.date for c in bars)!=expected or not all(_valid_bar(c) for c in bars):
            raise ValueError("READY candle calendar or OHLCV failed revalidation")
    # Bind exact original row state (including non-ready evidence) to the derived ID.
    material=[{**{k:v for k,v in row.items() if k!="candles"},
               "history_blob_sha256":_sha(row["candles"]) if row["candles"] is not None else None}
              for row in rows]
    return meta,rows,digest(material),counts


def derive_reviewed_snapshot(source, destination, diagnostic, reviewed_sha):
    if source.path.resolve()==destination.path.resolve():
        raise ValueError("Derived cache must not be the original private cache")
    sha,diagnostics,remaining=_diagnostic(diagnostic,reviewed_sha)
    original,rows,snapshot_hash,counts=_snapshot(source,remaining)
    metadata={**original,"cohort_mode":MODE,"scope":SCOPE,"derivation_version":VERSION,
              "ancestor_cohort_id":ANCESTOR,"ancestor_coverage_state":"SUBSET_PARTIAL",
              "ancestor_pending_or_retry":3,"ancestor_status_counts":counts,
              "ancestor_snapshot_sha256":snapshot_hash,"diagnostic_sha256":sha,
              "ready_blob_hashes_sha256":digest([(r["identity"],_sha(r["candles"])) for r in rows if r["status"]=="READY"]),
              "member_identity_hashes_sha256":digest([(r["identity"],r["symbol"],r["payload"],r["baseline_hash"]) for r in rows]),
              "documented_mock_date":MOCK_DATE,"documented_mock_source":CIRCULAR,
              "derived_terminal_excluded_count":3,"derived_terminal_exclusions":[
                  {"identity":identity,"symbol":diagnostics[identity]["symbol"],
                   "ancestor_status":"DATA_ERROR","ancestor_attempts":4,
                   "diagnostics":diagnostics[identity],"ancestor_metrics":remaining[identity]["metrics"],
                   "reason":"Entire invalid identity excluded; original provider response not retained, no candle sanitized or reconstituted"}
                  for identity in sorted(EXPECTED_BAD)],
              "selection_bias_warning":(original["selection_bias_warning"]+
                 " Three persistently invalid identities additionally excluded in this derived research-only snapshot; "
                 "ancestor remains partial. READY survivors only; no market-readiness or full-coverage claim."),
              "selection_bias_original_scope":original["scope"],
              "no_provider_calls":True}
    cohort=digest(metadata)
    if destination.path.exists():
        # Never overwrite a different research file.
        try:
            existing=destination.report(cohort)
        except (ValueError,OSError) as exc:
            raise ValueError("Destination exists but is not the same derived snapshot") from exc
        if not verify_derived_content(destination,cohort,existing):
            raise ValueError("Existing derived snapshot failed terminal audit")
        return {"status":"EXISTING_DERIVED_RESEARCH_SNAPSHOT",**existing}
    destination.initialize()
    with destination.connect(write=True) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO cohorts VALUES (?,?)",(cohort,json.dumps(metadata,allow_nan=False)))
        derived_rows=[]
        for row in rows:
            status=row["status"]
            metrics=row["metrics"]
            if row["identity"] in EXPECTED_BAD:
                status=EXCLUDED
                metrics=json.dumps({"status":EXCLUDED,"ready":False,"ancestor_status":"DATA_ERROR",
                                    "reason":"Reviewed terminal exclusion after documented non-calendar mock anomaly; no price repair",
                                    "diagnostic_sha256":sha,"mock_date":MOCK_DATE,"mock_source":CIRCULAR},allow_nan=False)
            derived_rows.append((cohort,row["identity"],row["symbol"],row["payload"],row["baseline_hash"],status,
                                metrics,row["candles"] if status=="READY" else None,None,row["attempts"]))
        db.executemany("""INSERT INTO members(cohort,identity,symbol,payload,baseline_hash,status,metrics,candles,retry_at,attempts)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",derived_rows)
    report=destination.report(cohort)
    if not verify_derived_content(destination,cohort,report):
        raise ValueError("Derived snapshot terminal audit failed")
    return {"status":"DERIVED_RESEARCH_SNAPSHOT_CREATED",**report}


def is_reviewed_derived(report):
    """Shared explicit opt-in consumer guard; never treats original as COMPLETE."""
    expected={**EXPECTED_COUNTS,EXCLUDED:3}
    del expected["DATA_ERROR"]
    exclusions=report.get("derived_terminal_exclusions",[])
    audit=report.get("source_audit",{})
    return (report.get("cohort_mode")==MODE and report.get("scope")==SCOPE
            and report.get("coverage_state")==TERMINAL
            and report.get("source_discovery_coverage_state")=="PARTIAL"
            and report.get("ancestor_cohort_id")==ANCESTOR and report.get("ancestor_coverage_state")=="SUBSET_PARTIAL"
            and report.get("ancestor_pending_or_retry")==3 and report.get("ancestor_status_counts")==EXPECTED_COUNTS
            and report.get("diagnostic_sha256")==EXPECTED_DIAGNOSTIC_SHA
            and report.get("documented_mock_date")==MOCK_DATE and report.get("documented_mock_source")==CIRCULAR
            and report.get("members_count")==EXPECTED_MEMBERS and report.get("ready_count")==EXPECTED_COUNTS["READY"]
            and report.get("pending_or_retry")==0 and report.get("status_counts")==expected
            and report.get("derived_terminal_excluded_count")==3 and len(exclusions)==3
            and {r.get("identity") for r in exclusions}==set(EXPECTED_BAD)
            and tuple(audit.get(k) for k in ("eligible","attempted","qualified","excluded","unavailable"))==(2467,2467,737,1715,15))


def verify_derived_content(cache,cohort,report):
    if not is_reviewed_derived(report):
        return False
    with cache.connect() as db:
        db.execute("BEGIN")
        m=db.execute("SELECT metadata FROM cohorts WHERE id=?",(cohort,)).fetchone()
        if not m:
            return False
        metadata=json.loads(m[0])
        rows=db.execute("SELECT identity,symbol,payload,baseline_hash,status,candles FROM members WHERE cohort=? ORDER BY identity",(cohort,)).fetchall()
    if digest(metadata)!=cohort or metadata.get("cohort_mode")!=MODE:
        return False
    if any((r["status"]=="READY")!=(r["candles"] is not None) for r in rows):
        return False
    return ({r["identity"] for r in rows if r["status"]==EXCLUDED}==set(EXPECTED_BAD) and len(rows)==metadata["members_count"] and
        digest([(r["identity"],_sha(r["candles"])) for r in rows if r["status"]=="READY"])==metadata["ready_blob_hashes_sha256"] and
        digest([(r["identity"],r["symbol"],r["payload"],r["baseline_hash"]) for r in rows])==metadata["member_identity_hashes_sha256"])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",required=True,type=Path)
    parser.add_argument("--destination",required=True,type=Path)
    parser.add_argument("--diagnostic",required=True,type=Path)
    parser.add_argument("--diagnostic-sha256",required=True,help="Exact reviewed diagnostic SHA-256")
    parser.add_argument("--derive",action="store_true",help="Explicit create-only private derived research snapshot")
    args=parser.parse_args()
    if not args.derive:
        parser.error("--derive is required; no changes made")
    print(json.dumps(derive_reviewed_snapshot(DeepCache(args.source),DeepCache(args.destination),
                                              args.diagnostic,args.diagnostic_sha256.lower()),indent=2,allow_nan=False))


if __name__=="__main__":
    main()
