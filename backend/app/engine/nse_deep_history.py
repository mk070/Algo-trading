"""Opt-in, private deep daily-history research. Never feeds scanner/paper.

The short-window discovery database is read-only for data; its existing lease,
request ledger and cooldown metadata are the sole shared coordination writes.
All long-window raw candles and results live in a separate SQLite database.
A current-qualified survivor cohort is not a historical point-in-time universe.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sqlite3
import zlib
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd

from app.engine.calendars import NSE_TRADING_HOLIDAYS, get_expected_trading_days
from app.engine.nse_discovery import (
    Candle, DiscoveryPolicy, MasterInstrument, ProviderFailure, UpstoxDiscoveryClient,
    _split_normalized, completed_session, digest,
)
from app.engine.nse_discovery_store import DiscoveryStore, RequestBudget, discovery_path

VERSION = "private-deep-daily-v1"
SCOPE = "CURRENT_QUALIFIED_SURVIVORS_NOT_POINT_IN_TIME"
PRICE_BASIS = "UPSTOX_RETURNED_OHLCV_OVERLAP_CHECKED_NOT_EXHAUSTIVE_CA_AUDIT"
TRANSIENT = {"FETCH_ERROR", "RATE_LIMITED", "AUTH_REQUIRED", "DATA_ERROR", "STALE_DATA"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS cohorts(
 id TEXT PRIMARY KEY, metadata TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members(
 cohort TEXT NOT NULL, identity TEXT NOT NULL, symbol TEXT NOT NULL,
 payload TEXT NOT NULL, baseline_hash TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'PENDING', metrics TEXT, candles BLOB,
 retry_at REAL, attempts INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(cohort,identity)
);
"""


@dataclass(frozen=True)
class DeepWindow:
    target: dt.date
    start: dt.date
    evaluation_start: dt.date
    expected: tuple[str, ...]
    warmup_sessions: int

    @classmethod
    def build(cls, target: dt.date, years: int = 5, warmup: int = 252):
        if not 3 <= years <= 5 or not 252 <= warmup <= 400:
            raise ValueError("Deep research uses 3-5 calendar years and 252-400 independent warmup sessions")
        if target > completed_session():
            raise ValueError("Only completed NSE sessions are supported")
        try:
            start = target.replace(year=target.year-years)
        except ValueError:
            start = target.replace(year=target.year-years, day=28)
        if not all(any(d.year == year for d in NSE_TRADING_HOLIDAYS)
                   for year in range(start.year, target.year+1)):
            raise ValueError("Calendar years are not verified in the repository")
        expected = tuple(d.isoformat() for d in get_expected_trading_days("IN", start, target))
        if len(expected) < warmup+252 or expected[-1] != target.isoformat():
            raise ValueError("Window must end on a completed NSE session and contain warmup plus evaluation")
        return cls(target, start, dt.date.fromisoformat(expected[warmup]), expected, warmup)

    def metadata(self):
        return {"version": VERSION, "scope": SCOPE, "source": "Upstox V3 daily",
                "price_basis": PRICE_BASIS, "start": self.start.isoformat(),
                "target": self.target.isoformat(), "evaluation_start": self.evaluation_start.isoformat(),
                "warmup_sessions": self.warmup_sessions, "evaluation_sessions": len(self.expected)-self.warmup_sessions,
                "calendar_fingerprint": digest(self.expected), "paper_study_unchanged": True}


def _hash(bars):
    return digest([asdict(c) for c in bars])


def _instrument(payload):
    parsed = json.loads(payload)
    return MasterInstrument(**{**parsed, "aliases": tuple(parsed["aliases"])})


def _valid_bar(c):
    return (all(math.isfinite(getattr(c,k)) for k in ("open","high","low","close","volume"))
            and min(c.open,c.high,c.low,c.close)>0 and c.volume>=0
            and c.low<=min(c.open,c.close) and c.high>=max(c.open,c.close))


def inspect_history(instrument, bars, baseline, window, policy):
    """Audit only; never blend/rebase or forward-fill vendor prices."""
    metrics = {"bars_count":len(bars), "expected_sessions":len(window.expected),
               "first_session":bars[0].date if bars else None, "last_session":bars[-1].date if bars else None,
               "missing_sessions":[], "missing_warmup":0, "missing_evaluation":0,
               "overlap_sessions":0, "corporate_action_status":"NOT_CHECKED",
               "price_basis":PRICE_BASIS, "ready":False}
    def result(status, reason):
        return {**metrics,"status":status,"reason":reason}
    if not bars:
        return result("NO_DATA","Successful provider response contained no bars")
    dates = [c.date for c in bars]
    expected = set(window.expected)
    if dates != sorted(set(dates)) or not set(dates)<=expected or not all(_valid_bar(c) for c in bars):
        return result("DATA_ERROR","Duplicate, unordered, invalid or non-calendar bar")
    missing = sorted(expected-set(dates))
    metrics.update(missing_sessions=missing,
                   missing_warmup=sum(d<window.evaluation_start.isoformat() for d in missing),
                   missing_evaluation=sum(d>=window.evaluation_start.isoformat() for d in missing))
    if dates[-1]!=window.target.isoformat():
        return result("STALE_DATA","Latest completed session missing")
    old = {c.date:c for c in baseline if window.start.isoformat()<=c.date<=window.target.isoformat()}
    new = {c.date:c for c in bars}
    overlap = sorted(old.keys() & new.keys())
    metrics["overlap_sessions"]=len(overlap)
    if len(old)<policy.min_history or len(overlap)!=len(old):
        return result("OVERLAP_REVIEW","Full short-window overlap is required; missing or insufficient baseline")
    for day in overlap:
        if any(not math.isclose(getattr(new[day],k),getattr(old[day],k),rel_tol=1e-9,abs_tol=1e-6)
               for k in ("open","high","low","close","volume")):
            return result("OVERLAP_REVIEW",f"OHLCV revision or basis mismatch on {day}; no merge performed")
    _, action_status, reason = _split_normalized(bars, instrument.symbol, policy)
    metrics["corporate_action_status"]=action_status
    if reason or action_status=="KNOWN_SPLIT_NORMALIZED":
        return result("CORPORATE_ACTION_REVIEW",
                      reason or "Known raw split requires independently validated historical execution and share/volume basis")
    if missing:
        return result("INCOMPLETE_HISTORY","Real calendar gaps or pre-listing dates; excluded from common-window cohort")
    metrics["ready"]=True
    return result("READY","Full warmup and evaluation calendar; overlap consistent, corporate-action screen non-exhaustive")


class DeepCache:
    def __init__(self, path):
        self.path=Path(path)

    @contextmanager
    def connect(self, write=False):
        if write:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            db=sqlite3.connect(str(self.path),timeout=10)
        else:
            db=sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True,timeout=10)
        db.row_factory=sqlite3.Row
        try:
            yield db
            if write:
                db.commit()
        except BaseException:
            if write: db.rollback()
            raise
        finally:
            db.close()

    def initialize(self):
        with self.connect(True) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    def cohort(self, window, policy, source_rows):
        metadata={**window.metadata(),"policy_signature":policy.signature,
                  "members_count":len(source_rows)}
        cohort_id=digest([metadata, [(i.identity,i.signature,h) for i,h in source_rows]])
        with self.connect(True) as db:
            db.execute("INSERT OR IGNORE INTO cohorts VALUES (?,?)", (cohort_id,json.dumps(metadata)))
            db.executemany("INSERT OR IGNORE INTO members(cohort,identity,symbol,payload,baseline_hash) VALUES (?,?,?,?,?)",
                           [(cohort_id,i.identity,i.symbol,json.dumps(asdict(i)),h) for i,h in source_rows])
        return cohort_id

    def pending(self, cohort, now):
        with self.connect() as db:
            return db.execute("""SELECT * FROM members WHERE cohort=? AND
                (status='PENDING' OR (retry_at IS NOT NULL AND retry_at<=?))
                ORDER BY attempts,symbol,identity""",(cohort,now)).fetchall()

    def save(self, cohort, identity, metrics, bars, retry_at=None):
        payload=zlib.compress(json.dumps([asdict(c) for c in bars],allow_nan=False).encode(),6) if bars else None
        with self.connect(True) as db:
            db.execute("""UPDATE members SET status=?,metrics=?,candles=?,retry_at=?,attempts=attempts+1
                WHERE cohort=? AND identity=?""",
                (metrics["status"],json.dumps(metrics,allow_nan=False),payload,retry_at,cohort,identity))

    def report(self, cohort):
        """Compact aggregate metadata only; no raw OHLCV in the result."""
        with self.connect() as db:
            row=db.execute("SELECT metadata FROM cohorts WHERE id=?",(cohort,)).fetchone()
            if row is None: raise ValueError("Unknown cohort")
            counts={r[0]:r[1] for r in db.execute("SELECT status,count(*) FROM members WHERE cohort=? GROUP BY status",(cohort,))}
            retry=db.execute("SELECT count(*) FROM members WHERE cohort=? AND (status='PENDING' OR retry_at IS NOT NULL)",(cohort,)).fetchone()[0]
        metadata=json.loads(row[0])
        # A terminal backfill is not complete market coverage. Subset metadata
        # preserves source PARTIAL and uses deliberately distinct state labels.
        if metadata.get("cohort_mode")=="DERIVED_VERIFIED_SUBSET_TERMINAL_EXCLUSIONS":
            state="DERIVED_RESEARCH_TERMINAL" if retry==0 else "DERIVED_RESEARCH_INCOMPLETE"
        else:
            prefix="SUBSET_" if metadata.get("cohort_mode")=="VERIFIED_SUBSET" else ""
            state=prefix+("COMPLETE" if retry==0 else "PARTIAL")
        return {**metadata,"cohort_id":cohort,"status_counts":counts,"ready_count":counts.get("READY",0),
                "pending_or_retry":retry,"coverage_state":state}

    def details(self, cohort, limit=100, offset=0):
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("Page size must be 1-500")
        with self.connect() as db:
            rows=db.execute("""SELECT identity,symbol,status,metrics,attempts FROM members
                WHERE cohort=? ORDER BY symbol,identity LIMIT ? OFFSET ?""",(cohort,limit,offset)).fetchall()
        return [{"identity":r["identity"],"symbol":r["symbol"],"status":r["status"],
                 "metrics":json.loads(r["metrics"]) if r["metrics"] else None,
                 "attempts":r["attempts"]} for r in rows]

    def research_inputs(self, cohort):
        """Explicit research-only inputs and separate warmup boundary; caller MUST enforce it."""
        report=self.report(cohort)
        frames={}
        with self.connect() as db:
            for row in db.execute("SELECT identity,candles FROM members WHERE cohort=? AND status='READY' ORDER BY identity",(cohort,)):
                frames[row["identity"]]=pd.DataFrame(json.loads(zlib.decompress(row["candles"])))
        return {"metadata":report,"bars_by_identity":frames,
                "evaluation_start":dt.date.fromisoformat(report["evaluation_start"])}


def _source_members(origin, target, policy):
    with origin.connect() as db:
        rows=db.execute("""SELECT m.payload,h.candles FROM instruments m
            JOIN results r ON m.identity=r.identity JOIN history h ON m.identity=h.identity
            WHERE m.active=1 AND m.eligible=1 AND r.status='QUALIFIED' AND r.qualified=1
            AND r.fresh=1 AND r.has_data=1 AND r.enough_history=1
            AND r.signature=m.signature AND r.target_session=? AND r.policy_signature=?
            ORDER BY m.identity""",(target.isoformat(),policy.signature)).fetchall()
    return [(_instrument(row["payload"]),_hash([Candle(**c) for c in json.loads(zlib.decompress(row["candles"]))])) for row in rows]


def _finish_shared_request(origin, owner, request_id, status, cooldown=None):
    """Only shared lease/request metadata, never discovery results or history."""
    with origin.connect(write=True) as db:
        db.execute("BEGIN IMMEDIATE")
        origin._renew_lease(db,owner)
        db.execute("UPDATE request_ledger SET outcome=? WHERE id=?",("DEEP_"+status,request_id))
        if cooldown is not None:
            origin._set_meta(db,"cooldown_until",origin.clock()+max(60.0,cooldown))


def run_deep_batch(origin, cache, client, window, policy=None, budget=None):
    policy=policy or DiscoveryPolicy.configured()
    budget=budget or RequestBudget()
    if origin.path.resolve()==cache.path.resolve():
        raise ValueError("Long history requires a separate cache")
    if not origin.path.exists():
        return {"status":"MASTER_NOT_READY","requests":0}
    owner=origin.acquire_lease()
    if owner is None:
        return {"status":"BUSY","requests":0}
    made=0
    try:
        report=origin.report(window.target,policy,limit=0)
        # Prioritize the entire current qualification worker; never compete with
        # an incomplete discovery batch even while it is sleeping between budgets.
        if report["coverage_state"]!="COMPLETE":
            return {"status":"DISCOVERY_NOT_COMPLETE","discovery_state":report["coverage_state"],"requests":0}
        if not client.configured():
            return {"status":"AUTH_REQUIRED","requests":0}
        try:
            source_rows=_source_members(origin,window.target,policy)
        except (ValueError, TypeError, zlib.error):
            return {"status":"SOURCE_INCONSISTENT","requests":0}
        if len(source_rows)!=report["status_counts"].get("QUALIFIED",0):
            return {"status":"SOURCE_INCONSISTENT","requests":0}
        cache.initialize()
        cohort=cache.cohort(window,policy,source_rows)
        status="NO_PENDING_IDENTITIES"
        for row in cache.pending(cohort,origin.clock()):
            if made>=budget.per_batch:
                status="BATCH_BUDGET"
                break
            instrument=_instrument(row["payload"])
            baseline=origin.history(instrument.identity)
            if _hash(baseline)!=row["baseline_hash"]:
                status="SOURCE_CHANGED"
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
            # Charge and finish the shared request before writing the separate cache.
            # A crash before cache persistence leaves the reservation counted; never
            # forget the request budget or overwrite the rolling discovery result.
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
    parser.add_argument("--target",required=True,type=dt.date.fromisoformat)
    parser.add_argument("--years",type=int,default=5,choices=(3,4,5))
    parser.add_argument("--batch",type=int,default=30)
    parser.add_argument("--source",type=Path,default=discovery_path())
    parser.add_argument("--cache",type=Path)
    parser.add_argument("--run",action="store_true",help="Explicitly authorize a bounded read-only historical batch")
    parser.add_argument("--report-cohort",help="Read the saved compact report, never request history")
    parser.add_argument("--details",action="store_true",help="Include up to 100 saved member diagnostics")
    parser.add_argument("--offset",type=int,default=0)
    args=parser.parse_args()
    cache=DeepCache(args.cache or args.source.with_name("deep_research.sqlite3"))
    if cache.path.resolve()==args.source.resolve():
        raise ValueError("Long history requires a separate cache")
    if args.report_cohort:
        result=cache.report(args.report_cohort)
        if args.details:
            result["items"]=cache.details(args.report_cohort,offset=args.offset)
        print(json.dumps(result,indent=2))
        return
    window=DeepWindow.build(args.target,args.years)
    if not args.run:
        print(json.dumps({**window.metadata(),"status":"PLAN_ONLY","requests":0},indent=2))
        return
    print(json.dumps(run_deep_batch(DiscoveryStore(args.source),cache,UpstoxDiscoveryClient(),window,
                                    budget=RequestBudget(per_batch=args.batch)),indent=2))


if __name__=="__main__":
    main()
