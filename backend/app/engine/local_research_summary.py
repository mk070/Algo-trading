"""Aggregate-only local private NSE research card; never an operational scan."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path

from app.engine.nse_discovery import DiscoveryPolicy, digest
from app.engine.nse_discovery_store import DiscoveryStore

EXCLUSIONS = {"NO_DATA","INSUFFICIENT_HISTORY (<252 bars)","HISTORY_GAPS","ILLIQUID",
              "PRICE_FLOOR","UNAFFORDABLE","VOLATILITY_CAP","CORPORATE_ACTION_REVIEW"}


def _unavailable(reason):
    # No numeric zero when the source itself is missing, stale or inaccessible.
    return {"status":"UNAVAILABLE","reason":reason,"scope":"LOCAL_PRIVATE_RESEARCH_ONLY",
            "hosted_sync_ready":False,"trade_ready":False,"deep":{"status":"UNAVAILABLE"}}


def _derived_summary(path: Path, target: str, expected_audit: dict):
    if not path.exists():
        return {"status":"UNAVAILABLE"}
    try:
        with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=3) as db:
            db.row_factory=sqlite3.Row
            db.execute("BEGIN")
            for row in db.execute("SELECT id,metadata FROM cohorts ORDER BY id"):
                meta=json.loads(row["metadata"])
                if (meta.get("cohort_mode")!="DERIVED_VERIFIED_SUBSET_TERMINAL_EXCLUSIONS"
                        or meta.get("derivation_version")!="private-terminal-exclusion-v1"
                        or meta.get("source_discovery_coverage_state")!="PARTIAL"
                        or meta.get("ancestor_coverage_state")!="SUBSET_PARTIAL"
                        or meta.get("target")!=target or digest(meta)!=row["id"]):
                    continue
                audit=meta.get("source_audit",{})
                if any(audit.get(k)!=v for k,v in expected_audit.items()):
                    continue
                member_meta=meta.get("members_count")
                counts={r[0]:r[1] for r in db.execute("SELECT status,count(*) FROM members WHERE cohort=? GROUP BY status",(row["id"],))}
                pending=db.execute("SELECT count(*) FROM members WHERE cohort=? AND (status='PENDING' OR retry_at IS NOT NULL)",(row["id"],)).fetchone()[0]
                if (member_meta!=audit.get("qualified") or sum(counts.values())!=member_meta or pending!=0
                        or set(counts)-{"READY","INCOMPLETE_HISTORY","OVERLAP_REVIEW","CORPORATE_ACTION_REVIEW","NO_DATA","TERMINAL_DIAGNOSTIC_EXCLUDED"}
                        or counts.get("TERMINAL_DIAGNOSTIC_EXCLUDED")!=meta.get("derived_terminal_excluded_count")):
                    continue
                ready=counts.get("READY",0)
                if ready<=0:
                    continue
                # Compact audit counts only: no blob or member/identity data loaded.
                return {"status":"AVAILABLE","coverage_state":"DERIVED_RESEARCH_TERMINAL",
                        "source_coverage_state":"PARTIAL","ancestor_coverage_state":"SUBSET_PARTIAL",
                        "as_of":target,"verified_long_histories":ready,"research_members":member_meta,
                        "incomplete_history":counts.get("INCOMPLETE_HISTORY",0),
                        "corporate_action_review":counts.get("CORPORATE_ACTION_REVIEW",0),
                        "terminal_exclusions":counts.get("TERMINAL_DIAGNOSTIC_EXCLUDED",0)}
    except (sqlite3.Error,OSError,ValueError,TypeError):
        pass
    return {"status":"UNAVAILABLE"}


def local_research_summary(store=None):
    """Read the newest stored current-policy audit, not tomorrow's presumed data."""
    store=store or DiscoveryStore()
    policy=DiscoveryPolicy.configured()
    if not store.path.exists():
        return _unavailable("Private local research cache not found")
    try:
        with store.connect() as db:
            row=db.execute("""SELECT MAX(r.target_session) FROM results r JOIN instruments m ON r.identity=m.identity
                WHERE m.active=1 AND m.eligible=1 AND r.signature=m.signature AND r.policy_signature=?""",(policy.signature,)).fetchone()
        if not row or not row[0]:
            return _unavailable("No dated verified current-policy research audit")
        target=dt.date.fromisoformat(row[0])
        report=store.report(target=target,policy=policy,limit=0)
        if report.get("coverage_state") not in {"PARTIAL","COMPLETE"} or report.get("master_stale"):
            return _unavailable("Stored research audit is unavailable or its source identity master is stale")
        pipeline={s["stage"]:s["count"] for s in report["pipeline"]}
        eligible=report["equities_eligible"]; attempted=pipeline["Attempted for session"]
        qualified=report["status_counts"].get("QUALIFIED",0)
        excluded=sum(report["status_counts"].get(k,0) for k in EXCLUSIONS)
        unavailable=attempted-qualified-excluded
        unattempted=eligible-attempted
        if eligible<=0 or not 0<=qualified<=attempted<=eligible or unavailable<0 or unattempted<0:
            return _unavailable("Research counts did not reconcile")
        audit={"eligible":eligible,"attempted":attempted,"qualified":qualified,"excluded":excluded,"unavailable":unavailable}
        return {"status":"AVAILABLE","scope":"LOCAL_PRIVATE_RESEARCH_ONLY","as_of":target.isoformat(),
                "coverage_state":report["coverage_state"],**audit,"unattempted":unattempted,
                "hosted_sync_ready":False,"trade_ready":False,
                "deep":_derived_summary(store.path.with_name("deep_verified_terminal_exclusions.sqlite3"),target.isoformat(),audit)}
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError):
        return _unavailable("Private research source inaccessible or could not be verified")
