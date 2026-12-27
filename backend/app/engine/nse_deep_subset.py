"""Explicit frozen verified-subset research for a fully attempted PARTIAL discovery.

This does not change the ordinary COMPLETE-gated deep worker.  Freeze is an
explicit reviewed count check; run resumes the named immutable cohort only.
No market calls are made by freeze or report.  The original discovery tables
are never changed; only its shared lease, request ledger and cooldown are used.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import zlib
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from app.engine.nse_discovery import Candle, DiscoveryPolicy, ProviderFailure, digest, qualify
from app.engine.nse_discovery_store import DiscoveryStore, RequestBudget, discovery_path
from app.engine.nse_deep_history import (DeepCache, DeepWindow, TRANSIENT, _hash, _instrument,
                                         _finish_shared_request, inspect_history)

MODE = "VERIFIED_SUBSET"
SUBSET_SCOPE = "CURRENT_QUALIFIED_VERIFIED_SUBSET_NOT_POINT_IN_TIME"
EXCLUDED = {"NO_DATA", "INSUFFICIENT_HISTORY (<252 bars)", "HISTORY_GAPS", "ILLIQUID",
            "PRICE_FLOOR", "UNAFFORDABLE", "VOLATILITY_CAP", "CORPORATE_ACTION_REVIEW"}
UNAVAILABLE = TRANSIENT | {"REFETCH_REQUIRED"}
BIAS_WARNING = ("Current-qualified surviving equities only. Unavailable identities omitted at freeze; "
                "their qualification is unknown and missingness may be non-random. "
                "Neither full NSE coverage nor a historical point-in-time universe.")
BASELINE_SCHEMA = """
CREATE TABLE IF NOT EXISTS subset_baselines(
 cohort TEXT NOT NULL, identity TEXT NOT NULL, candles BLOB NOT NULL,
 PRIMARY KEY(cohort,identity)
);
"""


class SubsetCache(DeepCache):
    def initialize(self):
        super().initialize()
        with self.connect(True) as db:
            db.executescript(BASELINE_SCHEMA)

    def freeze(self, window, policy, audit, source, members, now):
        """Create a versioned immutable private snapshot with exact overlap baselines."""
        metadata = {**window.metadata(), "scope":SUBSET_SCOPE, "cohort_mode":MODE,
                    "policy_signature":policy.signature, "policy":asdict(policy),
                    "source_path_fingerprint":digest(str(source.resolve())),
                    "source_discovery_coverage_state":"PARTIAL",
                    "source_audit":audit, "selection_bias_warning":BIAS_WARNING,
                    "members_count":len(members), "frozen_at":dt.datetime.fromtimestamp(now,dt.timezone.utc).isoformat()}
        identity_material = {k:v for k,v in metadata.items() if k!="frozen_at"}
        cohort_id = digest([identity_material, [(i.identity,i.signature,_hash(bars)) for i,bars in members]])
        with self.connect(True) as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT metadata FROM cohorts WHERE id=?",(cohort_id,)).fetchone()
            if row is None:
                db.execute("INSERT INTO cohorts VALUES (?,?)",(cohort_id,json.dumps(metadata,allow_nan=False)))
                db.executemany("INSERT INTO members(cohort,identity,symbol,payload,baseline_hash) VALUES (?,?,?,?,?)",
                    [(cohort_id,i.identity,i.symbol,json.dumps(asdict(i)),_hash(bars)) for i,bars in members])
                db.executemany("INSERT INTO subset_baselines(cohort,identity,candles) VALUES (?,?,?)",
                    [(cohort_id,i.identity,zlib.compress(json.dumps([asdict(c) for c in bars],allow_nan=False).encode(),6))
                     for i,bars in members])
            else:
                existing = json.loads(row[0])
                if {k:v for k,v in existing.items() if k!="frozen_at"} != identity_material:
                    raise ValueError("Frozen snapshot metadata inconsistent")
        return cohort_id

    def baseline(self, cohort, identity):
        with self.connect() as db:
            row=db.execute("SELECT candles FROM subset_baselines WHERE cohort=? AND identity=?",(cohort,identity)).fetchone()
        if row is None:
            raise ValueError("Frozen baseline unavailable")
        return [Candle(**c) for c in json.loads(zlib.decompress(row[0]))]


def _audit_and_members(origin, window, policy, owner):
    """Only eligible active identities; all must have a current explicit attempt."""
    with origin.connect() as db:
        rows=db.execute("""SELECT m.identity,m.payload,m.signature,
            r.identity AS result_identity,r.signature AS result_signature,r.policy_signature,r.target_session,
            r.status,r.qualified,r.fresh,r.has_data,r.enough_history,r.liquid,r.latest_session,
            h.latest_session AS history_latest,h.bars_count,
            CASE WHEN r.status='QUALIFIED' THEN h.candles ELSE NULL END AS candles
            FROM instruments m LEFT JOIN results r ON m.identity=r.identity
            LEFT JOIN history h ON m.identity=h.identity
            WHERE m.active=1 AND m.eligible=1 ORDER BY m.identity""").fetchall()
    counts=Counter()
    unavailable=[]
    signatures=[]
    members=[]
    attempted=0
    for index,row in enumerate(rows):
        if index and index%100==0:
            # Long local validation must not let the shared lease expire.
            with origin.connect(write=True) as db:
                db.execute("BEGIN IMMEDIATE")
                origin._renew_lease(db,owner)
        if not (row["result_identity"] and row["result_signature"]==row["signature"]
                and row["policy_signature"]==policy.signature and row["target_session"]==window.target.isoformat()):
            raise ValueError("SUBSET_NOT_ALL_ATTEMPTED")
        attempted+=1
        status=row["status"]
        counts[status]+=1
        signatures.append((row["identity"],row["signature"],status))
        if status in UNAVAILABLE:
            if row["qualified"]:
                raise ValueError("SOURCE_INCONSISTENT")
            unavailable.append({"identity":row["identity"],"status":status})
            continue
        if status in EXCLUDED:
            if row["qualified"]:
                raise ValueError("SOURCE_INCONSISTENT")
            continue
        if status!="QUALIFIED" or not all(row[k] for k in ("qualified","fresh","has_data","enough_history","liquid")):
            raise ValueError("SOURCE_INCONSISTENT")
        item=_instrument(row["payload"])
        if (not item.eligible or item.identity!=row["identity"] or item.signature!=row["signature"]
                or item.provider_key!=f"NSE_EQ|{item.isin}" or not row["candles"]
                or row["latest_session"]!=window.target.isoformat() or row["history_latest"]!=window.target.isoformat()):
            raise ValueError("SOURCE_INCONSISTENT")
        try:
            bars=[Candle(**c) for c in json.loads(zlib.decompress(row["candles"]))]
        except (ValueError,TypeError,zlib.error) as exc:
            raise ValueError("SOURCE_INCONSISTENT") from exc
        # Re-evaluate actual short history against exactly the frozen policy.
        # Stored flags alone cannot make a missing/revised baseline eligible.
        if len(bars)!=row["bars_count"] or qualify(item,bars,window.target,policy)["status"]!="QUALIFIED":
            raise ValueError("SOURCE_INCONSISTENT")
        members.append((item,bars))
    audit={"eligible":len(rows),"attempted":attempted,"qualified":len(members),
           "excluded":sum(counts[s] for s in EXCLUDED),"unavailable":len(unavailable),
           "eligible_status_counts":dict(sorted(counts.items())),
           "unavailable_status_counts":dict(sorted(Counter(r["status"] for r in unavailable).items())),
           "unavailable_identities":unavailable,
           "eligible_audit_fingerprint":digest(signatures)}
    return audit,members


def _separate(origin,cache):
    if origin.path.resolve()==cache.path.resolve():
        raise ValueError("Verified subset requires a separate private cache")


def freeze_verified_subset(origin,cache,window,*,expected_eligible,expected_qualified,expected_unavailable,policy=None):
    """Explicit freeze only after all eligible names attempted; no provider calls."""
    _separate(origin,cache)
    policy=policy or DiscoveryPolicy.configured()
    if min(expected_eligible,expected_qualified,expected_unavailable)<=0 or expected_qualified+expected_unavailable>expected_eligible:
        raise ValueError("Review positive eligible, qualified and unavailable counts")
    if not origin.path.exists():
        return {"status":"MASTER_NOT_READY","requests":0}
    owner=origin.acquire_lease()
    if owner is None:
        return {"status":"BUSY","requests":0}
    try:
        report=origin.report(window.target,policy,limit=0)
        if report["coverage_state"]!="PARTIAL" or report.get("master_stale"):
            return {"status":"SUBSET_REQUIRES_PARTIAL","source_discovery_coverage_state":report["coverage_state"],"requests":0}
        pipeline={r["stage"]:r["count"] for r in report["pipeline"]}
        if pipeline.get("Attempted for session")!=report["equities_eligible"]:
            return {"status":"SUBSET_NOT_ALL_ATTEMPTED","requests":0}
        try:
            audit,members=_audit_and_members(origin,window,policy,owner)
        except ValueError as exc:
            status=str(exc) if str(exc) in {"SOURCE_INCONSISTENT","SUBSET_NOT_ALL_ATTEMPTED"} else "SOURCE_INCONSISTENT"
            return {"status":status,"requests":0}
        if (audit["eligible"]!=report["equities_eligible"] or audit["attempted"]!=audit["eligible"]
                or audit["qualified"]!=report["status_counts"].get("QUALIFIED",0)
                or audit["qualified"]+audit["excluded"]+audit["unavailable"]!=audit["eligible"]):
            return {"status":"SOURCE_INCONSISTENT","requests":0}
        if (audit["eligible"],audit["qualified"],audit["unavailable"])!=(expected_eligible,expected_qualified,expected_unavailable):
            return {"status":"REVIEWED_COUNTS_CHANGED","requests":0,
                    "actual_counts":{k:audit[k] for k in ("eligible","attempted","qualified","excluded","unavailable")}}
        cache.initialize()
        cohort=cache.freeze(window,policy,audit,origin.path,members,origin.clock())
        return {"status":"FROZEN","requests":0,**cache.report(cohort)}
    finally:
        origin.release_lease(owner)


def run_verified_subset_batch(origin,cache,cohort,client,budget=None):
    """Explicitly resume the frozen named subset, with original shared budget."""
    _separate(origin,cache)
    budget=budget or RequestBudget()
    if not cache.path.exists() or not origin.path.exists():
        return {"status":"FROZEN_SUBSET_NOT_READY","requests":0}
    meta=cache.report(cohort)
    if meta.get("cohort_mode")!=MODE or meta.get("source_discovery_coverage_state")!="PARTIAL":
        raise ValueError("Not an explicitly frozen verified subset")
    if meta.get("source_path_fingerprint")!=digest(str(origin.path.resolve())):
        raise ValueError("Shared request ledger source differs from the frozen source")
    policy=DiscoveryPolicy(**meta["policy"])
    target=dt.date.fromisoformat(meta["target"])
    start=dt.date.fromisoformat(meta["start"])
    window=DeepWindow.build(target,target.year-start.year,meta["warmup_sessions"])
    if window.metadata()["calendar_fingerprint"]!=meta["calendar_fingerprint"] or policy.signature!=meta["policy_signature"]:
        raise ValueError("Frozen calendar or policy fingerprint changed")
    owner=origin.acquire_lease()
    if owner is None:
        return {"status":"BUSY","requests":0,**meta}
    made=0
    try:
        if not client.configured():
            return {"status":"AUTH_REQUIRED","requests":0,**meta}
        status="NO_PENDING_IDENTITIES"
        for row in cache.pending(cohort,origin.clock()):
            if made>=budget.per_batch:
                status="BATCH_BUDGET"
                break
            instrument=_instrument(row["payload"])
            try:
                baseline=cache.baseline(cohort,instrument.identity)
                if _hash(baseline)!=row["baseline_hash"]:
                    raise ValueError("Frozen baseline changed")
            except (ValueError,TypeError,zlib.error):
                status="FROZEN_BASELINE_INVALID"
                break
            request_id,blocked=origin.reserve_request(instrument,window.target,budget,owner)
            if blocked:
                status=blocked
                break
            made+=1
            bars=[]
            retry=None
            cooldown=None
            halt=False
            try:
                bars=client.fetch_history(instrument,window.start,window.target)
                metrics=inspect_history(instrument,bars,baseline,window,policy)
                if metrics["status"] in TRANSIENT:
                    retry=origin.clock()+1800
            except ProviderFailure as exc:
                metrics={"status":exc.status,"reason":str(exc),"ready":False}
                retry=origin.clock()+max(60,exc.retry_seconds)
                cooldown=exc.retry_seconds if exc.status=="RATE_LIMITED" else None
                halt=exc.halt
            _finish_shared_request(origin,owner,request_id,metrics["status"],cooldown)
            cache.save(cohort,instrument.identity,metrics,bars if metrics["status"]!="DATA_ERROR" else [],retry)
            if halt:
                status=metrics["status"]
                break
        summary=cache.report(cohort)
        if status=="NO_PENDING_IDENTITIES" and summary["pending_or_retry"]:
            status="WAITING_RETRY"
        return {"status":status,"requests":made,**summary}
    finally:
        origin.release_lease(owner)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,default=discovery_path())
    parser.add_argument("--cache",type=Path)
    sub=parser.add_subparsers(dest="action",required=True)
    freeze=sub.add_parser("freeze",help="Explicitly freeze reviewed counts with zero provider calls")
    freeze.add_argument("--target",required=True,type=dt.date.fromisoformat)
    freeze.add_argument("--years",type=int,default=5,choices=(3,4,5))
    freeze.add_argument("--expected-eligible",required=True,type=int)
    freeze.add_argument("--expected-qualified",required=True,type=int)
    freeze.add_argument("--expected-unavailable",required=True,type=int)
    run=sub.add_parser("run",help="Explicitly request one bounded history batch for the immutable cohort")
    run.add_argument("--cohort",required=True)
    run.add_argument("--batch",type=int,default=30)
    report=sub.add_parser("report",help="Read saved diagnostics with zero provider calls")
    report.add_argument("--cohort",required=True)
    report.add_argument("--details",action="store_true")
    report.add_argument("--offset",type=int,default=0)
    args=parser.parse_args()
    origin=DiscoveryStore(args.source)
    cache=SubsetCache(args.cache or args.source.with_name("deep_verified_subset.sqlite3"))
    _separate(origin,cache)
    if args.action=="freeze":
        result=freeze_verified_subset(origin,cache,DeepWindow.build(args.target,args.years),
            expected_eligible=args.expected_eligible,expected_qualified=args.expected_qualified,
            expected_unavailable=args.expected_unavailable)
    elif args.action=="report":
        result=cache.report(args.cohort)
        if args.details:
            result["items"]=cache.details(args.cohort,offset=args.offset)
    else:
        from app.engine.nse_discovery import UpstoxDiscoveryClient
        result=run_verified_subset_batch(origin,cache,args.cohort,UpstoxDiscoveryClient(),RequestBudget(per_batch=args.batch))
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
