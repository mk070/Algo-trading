"""Private local, bounded India Swing comparison (not an order or study API).

Exact reviewed derived cohort, same three-calendar-year retrospective window,
252 completed-session warmup, same frozen registry and execution assumptions.
Returns only aggregate metrics; never writes research, paper, or production DB,
never contacts a provider. Completed reconciled aggregate results persist locally; no auto promotion.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import logging
import math
import sqlite3
import threading
import uuid
import zlib
from pathlib import Path
from typing import Callable

import pandas as pd

from app.engine import nse_deep_terminal_exclusions as derived
from app.engine import swing_readiness as readiness
from app.engine.nse_deep_history import DeepCache, DeepWindow
from app.engine.nse_discovery import digest
from app.engine.nse_discovery_store import discovery_path
from app.lab import engine, runner
from app.lab.comparison_history import ComparisonHistory
from app.settings import DATA_DIR
from app.lab.registry import load_registry_yaml
from app.virtual_capital import VIRTUAL_CAPITAL_INR

logger=logging.getLogger(__name__)

COHORT = "041d2c10332e9212b051eabd7384db14b1fb9b75bf3766e02aa9bfc2277d375d"
TARGET = dt.date(2026,12,24)
MAX_JOBS = 4
MAX_STRATEGIES = 10
SETTINGS = {
    "registry_hash":readiness.REGISTRY_HASH,"readiness_protocol_hash":readiness.protocol()["protocol_hash"],
    "years":3,"capital":20000,"risk_pct":0.5,"max_positions":5,"holding_days":7,
    "warmup_sessions":252,"base_slippage_pct":0.10,"stress_slippage_pct":0.20,
    "stress_fee_multiple":1.25,"min_natural_closed_trades":100,
    "base_profit_factor_min":1.30,"stress_profit_factor_min":1.10,
    "base_drawdown_max_pct":10.0,"stress_drawdown_max_pct":15.0,
    "max_notional_per_fill":4000,"max_initial_risk_per_fill":100,
    "max_fee_fraction_of_initial_risk":0.25,
}
WARNING = (
    "Paper research only. Current-qualified survivor cohort, not historical point-in-time NSE membership. "
    "The three-year window is previously consumed retrospective history, not independent holdout or real-money evidence. "
    "Win % is natural closed trades with positive net P&L after modeled costs; end-of-period marks are not wins or samples. "
    "Overall net P&L, portfolio PF and drawdown include modeled terminal marks. "
    "Historical rank is by natural base win % among complete comparable reconciled rows, not profit ranking or eligibility. Paper-review shortlist is separately restricted to base and stress historical gate passers. "
    "No active study or real-money permission is created; independent prospective data, execution and risk evidence remain missing. "
    "Completed reconciled comparisons may be reopened by ID on this owner-local workspace; unfinished results do not survive a restart."
)


class ComparisonUnavailable(ValueError):
    pass


class ComparisonBusy(RuntimeError):
    pass


def _registry():
    registry=load_registry_yaml()
    if (VIRTUAL_CAPITAL_INR!=SETTINGS["capital"] or
        readiness.registry_digest(registry)!=readiness.REGISTRY_HASH or
        readiness.engine_hashes()!=readiness.ENGINE_HASHES):
        raise ComparisonUnavailable("Frozen strategy registry or execution/indicator version changed; review snapshot consistency.")
    by_id={s["id"]:s for s in registry if s.get("enabled",True)}
    if not by_id or any(sid not in engine.SIGNAL_FUNCTIONS or SETTINGS["holding_days"] not in s["parameters"].get("holding_days",[])
                        for sid,s in by_id.items()):
        raise ComparisonUnavailable("Enabled registry is not compatible with the fixed holding horizon.")
    return by_id


def _cache_path() -> Path:
    # Same authorized local corpus as the existing private research card.
    return discovery_path().with_name("deep_verified_terminal_exclusions.sqlite3")


def _window(report):
    if not derived.is_reviewed_derived(report) or report.get("cohort_id")!=COHORT or report.get("target")!=TARGET.isoformat():
        raise ComparisonUnavailable("Exact reviewed private source cohort is not available.")
    source_window=DeepWindow.build(TARGET,5,SETTINGS["warmup_sessions"])
    if (source_window.metadata()["calendar_fingerprint"]!=report.get("calendar_fingerprint")
        or source_window.start.isoformat()!=report.get("start")):
        raise ComparisonUnavailable("Reviewed calendar or source window differs.")
    days=[dt.date.fromisoformat(d) for d in source_window.expected]
    calendar_start=TARGET.replace(year=TARGET.year-SETTINGS["years"])
    start=next(i for i,d in enumerate(days) if d>=calendar_start)
    warmup=SETTINGS["warmup_sessions"]
    if start<warmup or len(days)-start<252:
        raise ComparisonUnavailable("Three-year window lacks a separate complete warmup.")
    period=days[start:]
    return days, start, period, {
        "universe_symbols":report["ready_count"],"qualified_symbols":report["members_count"],
        "incomplete_or_excluded_histories":report["members_count"]-report["ready_count"],
        "unknown_current_qualification":report["source_audit"]["unavailable"],
        "source_scope":report["scope"],"source_coverage_state":report["source_discovery_coverage_state"],
        "source_data_through_date":period[-1].isoformat(),"evaluation_start":period[0].isoformat(),
        "evaluation_end":period[-1].isoformat(),"evaluation_sessions":len(period),
        "warmup_sessions":warmup,"warmup_start":days[start-warmup].isoformat(),
        "history_role":"CONSUMED_RETROSPECTIVE_ONLY",
        "coverage_validation":"METADATA_ONLY_UNTIL_RUN",
        "data_fingerprint":None,
    }


def availability():
    """Cheap metadata availability. Full raw content verification happens once per run."""
    base={"available":False,"status":"UNAVAILABLE","coverage":None,"settings":dict(SETTINGS),
          "strategy_ids":[],"paper_only":True,"independent_validation":False,"warning":WARNING}
    try:
        registry=_registry()
        base["strategy_ids"]=sorted(registry)
        path=_cache_path()
        if not path.is_file():
            return {**base,"reason":"Private reviewed long-history cache not present on this workspace."}
        report=DeepCache(path).report(COHORT)
        _,_,_,coverage=_window(report)
        return {**base,"available":True,"status":"AVAILABLE","coverage":coverage}
    except (ComparisonUnavailable,ValueError,RuntimeError,KeyError,OSError,sqlite3.Error):
        return {**base,"reason":"Private source, calendar or registry verification unavailable; no guessed coverage."}


def _verified_inputs():
    path=_cache_path()
    if not path.is_file():
        raise ComparisonUnavailable("Private reviewed cache missing.")
    cache=DeepCache(path)
    report=cache.report(COHORT)
    full_days,start,period,coverage=_window(report)
    if not derived.verify_derived_content(cache,COHORT,report):
        raise ComparisonUnavailable("Private cohort content fingerprint mismatch.")
    # Read and authenticate the READY blobs in one read-only SQLite snapshot.
    # This binds the actual values passed to the engine, not merely the result
    # of a previous verification connection, to the reviewed immutable hash.
    with cache.connect() as db:
        db.execute("BEGIN")
        meta=db.execute("SELECT metadata FROM cohorts WHERE id=?",(COHORT,)).fetchone()
        rows=db.execute("SELECT identity,candles FROM members WHERE cohort=? AND status='READY' ORDER BY identity",(COHORT,)).fetchall()
        if (not meta or digest(json.loads(meta[0]))!=COHORT or
            len(rows)!=report["ready_count"] or
            digest([(r["identity"],hashlib.sha256(r["candles"]).hexdigest()) for r in rows])!=report["ready_blob_hashes_sha256"]):
            raise ComparisonUnavailable("Exact READY blob snapshot differs from verified content.")
        inputs={"metadata":report,"bars_by_identity":{
            r["identity"]:pd.DataFrame(json.loads(zlib.decompress(r["candles"]))) for r in rows},
            "evaluation_start":dt.date.fromisoformat(report["evaluation_start"])}
    # The reviewed helper rejects any missing/duplicated/invalid individual
    # histories; no strategy can see a different universe or fallback source.
    bars,days,volume_lookup,regimes,_=readiness._validate_dataset(inputs)
    if days!=full_days or len(bars)!=coverage["universe_symbols"]:
        raise ComparisonUnavailable("Verified common source calendar or universe count changed.")
    warmup=SETTINGS["warmup_sessions"]
    frames={key:frame.iloc[start-warmup:].copy() for key,frame in bars.items()}
    expected=full_days[start-warmup:]
    if any(frame["date"].tolist()!=expected for frame in frames.values()):
        raise ComparisonUnavailable("Three-year warmup/calendar vector mismatch.")
    # Fingerprint exact input rows; raw identities and prices never returned.
    fingerprint=runner._research_data_fingerprint(frames)
    coverage={**coverage,"coverage_validation":"FULL_READ_ONLY_HASH_AND_CALENDAR",
              "data_fingerprint":fingerprint}
    # Score only dates in the exact evaluation period. Previous 252 bars are
    # solely indicator warmup. All data comes from one snapshot.
    return frames,period,volume_lookup,regimes,coverage


def _pending_row(sid,name):
    return {"strategy_id":sid,"name":name,"status":"PENDING","win_pct":None,
            "closed_trades":None,"net_pnl":None,"profit_factor":None,"max_drawdown_pct":None,
            "total_costs":None,"natural_net_pnl":None,"natural_profit_factor":None,
            "terminal_marks":None,"stress":None,"qualification":"PENDING",
            "reasons":[],"rank":None,"rankable":False}


def _case(trades,summary,period,volumes,regimes,*,stress):
    # The strict existing readiness scorecard checks after-cost economics,
    # natural sample >=100, portfolio/natural PF, MTM DD, causal dates,
    # modeled risk/cash/cost, actual-day liquidity, slots and reconciliation.
    # Regime diagnostics use its same 20-trade/positive/PF>=1 checks, labeled
    # retrospective coverage rather than an independent holdout result.
    evidence=readiness._score(trades,summary,period,volumes,regimes,stress=stress,holdout=False)
    natural=evidence["natural_exits"]
    whole=evidence["all_trades"]
    result={
        "win_pct":100*natural["win_rate"] if natural["win_rate"] is not None else None,
        "closed_trades":natural["count"],
        "net_pnl":whole["net_pnl"],
        "profit_factor":whole["profit_factor"],
        "max_drawdown_pct":evidence["daily_mtm_drawdown_pct"],
        "total_costs":readiness._finite(summary.get("total_costs")),
        "natural_net_pnl":natural["net_pnl"],
        "natural_profit_factor":natural["profit_factor"],
        "terminal_marks":evidence["terminal_marks"],
        "mean_natural_r":evidence["mean_natural_R"],
    }
    reasons=[f"{'stress' if stress else 'base'}:{g['gate']}:{g['status']}"
             for g in evidence["gates"] if g["status"]!="PASS"]
    if not stress:
        # Retain strict all-regime evidence requirement for eligibility; do not
        # call retrospective regimes an independent historical test.
        groups=evidence["breadth_regime_natural_trades"]
        if len(volumes)<readiness.PARAMETERS["breadth_min_symbols"]:
            reasons.append("base:regime_proxy_symbols:FAIL")
        if groups["UNKNOWN"]["count"]:
            reasons.append("base:unclassified_natural_trades:FAIL")
        for regime in readiness.REGIMES:
            grp=groups[regime]
            if grp["count"]<readiness.PARAMETERS["min_natural_trades_per_regime_holdout"]:
                reasons.append(f"base:{regime}_sample:FAIL")
            if grp["net_pnl"]<=0:
                reasons.append(f"base:{regime}_pnl:FAIL")
            if grp["profit_factor"] is None or grp["profit_factor"]<1.0:
                reasons.append(f"base:{regime}_profit_factor:FAIL")
    if result["total_costs"] is None or result["total_costs"]<0:
        reasons.append(f"{'stress' if stress else 'base'}:total_costs:MISSING")
    # Historical win-rank is descriptive, not a reward for passing the
    # profitability/sample/regime/drawdown/liquidity screen. However an
    # unreconciled ledger or structurally invalid execution is not comparable.
    integrity={"invalid_trade_dates_or_boundary","risk_or_fee_cap_violations",
               "maximum_concurrent_open_slots","ledger_math","portfolio_summary_reconciles"}
    gate_status={g["gate"]:g["status"] for g in evidence["gates"]}
    comparable_metrics=("win_pct","net_pnl","profit_factor","max_drawdown_pct",
                        "total_costs","natural_net_pnl","natural_profit_factor")
    result["rankable"]=(result["closed_trades"]>0
        and all(gate_status.get(g)=="PASS" for g in integrity)
        and all(readiness._finite(result[k]) is not None for k in comparable_metrics)
        and result["total_costs"]>=0)
    return result,reasons


def _rank(rows):
    """Descriptive comparable win rank; separate all-gate paper-review shortlist."""
    for row in rows:
        row["rank"]=None
    if any(row["status"]!="COMPLETE" for row in rows):
        return []
    comparable=[r for r in rows if r.get("rankable") is True
                and r["win_pct"] is not None and math.isfinite(r["win_pct"])
                and r["closed_trades"]>0 and readiness._finite(r["natural_net_pnl"]) is not None]
    # Win% is the user's requested historical ordering, not automatic
    # selection. Sample/return/drawdown/market-liquidity/stress failures can
    # remain descriptively ranked if the base evidence itself reconciles.
    # Break ties by net expectancy (natural P&L/closed trades), then fixed id.
    comparable.sort(key=lambda r:(-r["win_pct"],-r["natural_net_pnl"]/r["closed_trades"],r["strategy_id"]))
    for index,row in enumerate(comparable,start=1):
        row["rank"]=index
    eligible=[r for r in comparable if r["qualification"]=="ELIGIBLE_HISTORICAL_SCREEN"]
    return [r["strategy_id"] for r in eligible[:3]]


def _compute(selected,progress:Callable):
    registry=_registry()
    frames,period,volumes,regimes,coverage=_verified_inputs()
    stress_runner=readiness._stress_engine()
    progress(coverage=coverage,progress_pct=5)
    num=len(selected)
    # Use the same immutable source and frozen params for each sequential
    # execution; verify no change before issuing any ranks.
    for index,sid in enumerate(selected):
        strat=registry[sid]
        params=dict(strat["parameters"])
        row=_pending_row(sid,strat["name"])
        progress(row={**row,"status":"RUNNING"},progress_pct=5+int(90*index/num))
        try:
            cases={}
            reasons=[]
            for stress,execute in ((False,engine.run_single_strategy_backtest),(True,stress_runner)):
                trades,summary=execute(sid,params,SETTINGS["holding_days"],frames,
                   SETTINGS["capital"],SETTINGS["risk_pct"],SETTINGS["max_positions"],
                   evaluation_start=period[0])
                result,problems=_case(trades,summary,period,volumes,regimes,stress=stress)
                cases["stress" if stress else "base"]=result
                reasons.extend(problems)
                if not stress:
                    progress(progress_pct=5+int(90*(index+.5)/num))
            row={**row,**cases["base"],"stress":cases["stress"],"status":"COMPLETE",
                 "qualification":"BLOCKED" if reasons else "ELIGIBLE_HISTORICAL_SCREEN",
                 "reasons":reasons}
        except Exception as exc:
            logger.warning('Private comparison row failed (%s).',type(exc).__name__)
            # Do not expose exception strings or private symbol/price/path data.
            row={**row,"status":"FAILED","qualification":"BLOCKED",
                 "reasons":["RESEARCH_EXECUTION_OR_EVIDENCE_ERROR"]}
        progress(row=row,progress_pct=5+int(90*(index+1)/num))
    if runner._research_data_fingerprint(frames)!=coverage["data_fingerprint"]:
        raise ComparisonUnavailable("Source frames changed during comparison.")


class Comparisons:
    """At most one local batch, four retained aggregate results, no queue/DB."""

    def __init__(self,compute=_compute,availability_fn=availability,execution_lock=None,*,
                 max_jobs=MAX_JOBS,thread_factory=threading.Thread,history=None):
        self._jobs={}
        self._mutex=threading.Lock()
        self._execution_lock=execution_lock if execution_lock is not None else runner.backtest_execution_lock
        self._compute=compute
        self._availability=availability_fn
        self._max_jobs=max_jobs
        self._thread_factory=thread_factory
        self._history=history

    def submit(self,ids):
        if not 1<=len(ids)<=MAX_STRATEGIES or len(set(ids))!=len(ids):
            raise ValueError("Select 1 to 10 distinct registered strategies.")
        data=self._availability()
        if not data["available"]:
            raise ComparisonUnavailable(data.get("reason","Verified private data unavailable."))
        if any(sid not in data["strategy_ids"] for sid in ids):
            raise ValueError("Only enabled canonical strategy IDs on this verified snapshot are allowed.")
        with self._mutex:
            if any(j["status"] in {"PENDING","RUNNING"} for j in self._jobs.values()):
                raise ComparisonBusy("A local comparison is already running.")
            # Share the existing Strategy Lab worker exclusion lock; research
            # cannot compete with an existing legacy backtest on local CPU.
            if not self._execution_lock.acquire(blocking=False):
                raise ComparisonBusy("Backtest worker is busy. Retry after it completes.")
            try:
                registry=_registry()
                selected=sorted(ids)
                ident=uuid.uuid4().hex
                while len(self._jobs)>=self._max_jobs:
                    self._jobs.pop(next(iter(self._jobs)))
                self._jobs[ident]={
                    "comparison_id":ident,"status":"PENDING","progress_pct":0,
                    "coverage":data["coverage"],"settings":dict(SETTINGS),
                    "rows":[_pending_row(sid,registry[sid]["name"]) for sid in selected],
                    "top_three_eligible_ids":[],"paper_only":True,"independent_validation":False,
                    "warning":WARNING,"error":None,
                }
                # Start after state exists; lock ownership is deliberately
                # primitive Lock, releasable by worker in its finally block.
                thread=self._thread_factory(target=self._work,args=(ident,selected),daemon=True,
                                            name="private-swing-comparison")
                thread.start()
            except BaseException:
                self._execution_lock.release()
                if 'ident' in locals():
                    self._jobs.pop(ident,None)
                raise
        return {"comparison_id":ident,"status":"PENDING"}

    def _work(self,ident,selected):
        def progress(*,row=None,**fields):
            with self._mutex:
                job=self._jobs[ident]
                job.update(fields)
                if row is not None:
                    job["rows"]=[row if r["strategy_id"]==row["strategy_id"] else r for r in job["rows"]]
        try:
            progress(status="RUNNING")
            self._compute(selected,progress)
            with self._mutex:
                job=self._jobs[ident]
                all_complete=all(r["status"]=="COMPLETE" for r in job["rows"])
                job["status"]="COMPLETE" if all_complete else "FAILED"
                job["top_three_eligible_ids"]=_rank(job["rows"]) if all_complete else []
                job["progress_pct"]=100
                if not all_complete:
                    job["error"]="At least one strategy did not complete. No ranking is issued for an incomplete batch."
                    for row in job["rows"]:
                        row["qualification"]="BLOCKED"
                        row["rankable"]=False
                        row["reasons"].append("INCOMPLETE_COMPARISON_BATCH")
                elif self._history is not None:
                    try:
                        self._history.save(job)
                    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError) as exc:
                        logger.warning('Private comparison aggregate persistence unavailable (%s).',type(exc).__name__)
                        job["warning"] += " This result was not saved; it is available only until local restart or eviction."
        except BaseException as exc:
            logger.warning('Private comparison batch failed (%s).',type(exc).__name__)
            with self._mutex:
                job=self._jobs[ident]
                job["status"]="FAILED"
                job["top_three_eligible_ids"]=[]
                job["error"]="Private source or research execution verification failed. No comparison ranking is available."
                for row in job["rows"]:
                    if row["status"]!="COMPLETE":
                        row.update(status="FAILED",qualification="BLOCKED",
                                   reasons=["RESEARCH_BATCH_EVIDENCE_ERROR"],rank=None)
                for row in job["rows"]:
                    row["rank"]=None
                    row["qualification"]="BLOCKED"
                    row["rankable"]=False
                    if "RESEARCH_BATCH_EVIDENCE_ERROR" not in row["reasons"]:
                        row["reasons"].append("RESEARCH_BATCH_EVIDENCE_ERROR")
        finally:
            self._execution_lock.release()

    def get(self,ident):
        with self._mutex:
            item=copy.deepcopy(self._jobs.get(ident))
        if item is not None:
            return item
        return self._history.get(ident) if self._history is not None else None


history=ComparisonHistory(DATA_DIR / "nse_discovery" / "comparison_history",SETTINGS,_rank,WARNING,TARGET)
comparisons=Comparisons(history=history)