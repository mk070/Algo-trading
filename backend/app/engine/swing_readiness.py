"""Private offline Swing readiness evidence; absolutely no real-order decision.

Read only a named completed five-year cache. This protocol is fixed before the
evaluation, evaluates every registered seven-day rule, and never promotes a
strategy. It is deliberately not a real-money authorization mechanism.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import math
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from app.engine import nse_deep_history
from app.lab import engine as production_engine, signals
from app.engine import indicators
from app.lab.registry import load_registry_yaml
from app.virtual_capital import VIRTUAL_CAPITAL_INR

VERSION = "swing-readiness-research-v1"
REGISTRY_HASH = "e3b7b169d4adc139248ffd4fb58cdc32f3c9fc801c352402aaf84d360f0b1ab3"
ENGINE_HASHES = {
    "engine": "f6591cc0f867c66660cbd58603d7d8178f7a2092de0ea8f18b57c351fb9bef97",
    "signals": "4c7e00d9362fcf3d3d69cb4d8ec1f1b87aab914f7eb2205e7e124fd5f8211293",
    "indicators": "a1b1cae0a6b32db64a4a44e669bdcedc10301c0e60e94b26f4a2301af081b29c",
}
PARAMETERS = {
    "capital_inr": 20000, "risk_pct": 0.5, "max_positions": 5, "holding_sessions": 7,
    "development_fraction": 0.70, "embargo_sessions": 8, "min_warmup_sessions": 252,
    "min_natural_closed_trades_each_period": 100, "base_profit_factor_min": 1.30,
    "base_mtm_drawdown_max_pct": 10.0, "stress_profit_factor_min": 1.10,
    "stress_mtm_drawdown_max_pct": 15.0, "stress_fee_multiplier": 1.25,
    "stress_slippage_per_side_pct": 0.20, "trade_qty_max_daily_volume_fraction": 0.001,
    "breadth_sma_sessions": 200, "breadth_min_symbols": 30,
    "breadth_weak_max": 0.35, "breadth_favorable_min": 0.65,
    "min_natural_trades_per_regime_holdout": 20,
}
REGIMES = ("WEAK", "MIXED", "FAVORABLE")
NATURAL_EXITS = {"TIME_EXIT", "STOP_HIT", "GAP_THROUGH_STOP"}
UNRESOLVED = [
    {"gate":"point_in_time_universe","status":"MISSING","reason":"Current-qualified survivors omit failed/delisted names; omitted unavailable identities may be non-random."},
    {"gate":"historical_selection_audit","status":"MISSING","reason":"Complete prior trial ledger and pristine untouched test period are not established; do not claim CSCV/PBO or Deflated Sharpe statistics."},
    {"gate":"corporate_actions_and_execution","status":"MISSING","reason":"Price/overlap screening is not exhaustive corporate-action or historical spread/depth/fill verification. Broker charges and taxes require independent verification."},
    {"gate":"independent_forward_paper","status":"MISSING","reason":"Require a prospectively locked rule and at least 100 natural closed paper trades over at least 90 completed market sessions, positive net/PF>=1.3 and <=10% MTM drawdown, with audited actual timestamps, no resets and recorded costs."},
    {"gate":"real_money_review","status":"MISSING","reason":"No explicit independent capital, risk, operational, regulatory or order-execution review; no order authorization."},
]


def _digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


def registry_digest(registry):
    return _digest(registry)


def engine_hashes():
    return {name:hashlib.sha256(Path(m.__file__).read_text(encoding="utf-8-sig").encode()).hexdigest()
            for name,m in (("engine",production_engine),("signals",signals),("indicators",indicators))}


def protocol():
    return {"version":VERSION, "registry_hash":REGISTRY_HASH, "engine_hashes":ENGINE_HASHES,
            "rules":dict(PARAMETERS), "protocol_hash":_digest([VERSION,REGISTRY_HASH,ENGINE_HASHES,PARAMETERS]),
            "statistical_claim": "No statistical significance or guarantee; fixed conservative research screens."}


def _gate(name, value, predicate, criterion):
    return {"gate":name,"value":value,"criterion":criterion,
            "status":"MISSING" if value is None else ("PASS" if predicate(value) else "FAIL")}


def _finite(value):
    try:
        number=float(value)
        return number if math.isfinite(number) else None
    except (ValueError,TypeError,OverflowError):
        return None


def _profit_factor(pnls):
    profit=sum(v for v in pnls if v>0)
    loss=-sum(v for v in pnls if v<0)
    # No finite denominator is not enough evidence, even if there were no losses.
    return profit/loss if loss>0 else None


def _metrics(pnls):
    return {"count":len(pnls),"net_pnl":round(sum(pnls),2),
            "profit_factor":_profit_factor(pnls),
            "win_rate":sum(v>0 for v in pnls)/len(pnls) if pnls else None}


def _date(value):
    return pd.Timestamp(value).date()


def _validate_dataset(data):
    """No silent missing symbol rows, duplicate dates, invalid prices or shorter windows."""
    meta=data["metadata"]
    raw=data["bars_by_identity"]
    target=dt.date.fromisoformat(meta["target"])
    start=dt.date.fromisoformat(meta["start"])
    warmup=meta["warmup_sessions"]
    if warmup!=PARAMETERS["min_warmup_sessions"]:
        raise ValueError("Require exactly the protocol's independent 252 warmup sessions")
    window=nse_deep_history.DeepWindow.build(target,5,warmup)
    if (start!=window.start or meta["calendar_fingerprint"]!=window.metadata()["calendar_fingerprint"]
            or meta["evaluation_start"]!=window.evaluation_start.isoformat()
            or _date(data["evaluation_start"])!=window.evaluation_start
            or len(window.expected)-warmup!=meta["evaluation_sessions"]):
        raise ValueError("Five-year window or independent warmup provenance invalid")
    if not raw or len(raw)!=meta["ready_count"]:
        raise ValueError("Ready symbol count differs from verified complete inputs")
    days=[dt.date.fromisoformat(d) for d in window.expected]
    columns=["open","high","low","close","volume"]
    validated={}
    volumes={}
    above=[]
    for identity, raw_frame in sorted(raw.items()):
        frame=raw_frame.loc[:,["date",*columns]].copy()
        frame["date"]=pd.to_datetime(frame["date"],errors="raise").dt.date
        if frame["date"].tolist()!=days:
            raise ValueError("Input dates must match the entire frozen common calendar in order")
        frame[columns]=frame[columns].astype(float)
        v=frame[columns].to_numpy()
        o,h,l,c,vol=v.T
        if (not np.isfinite(v).all() or (v[:,:4]<=0).any() or (vol<0).any()
                or (l>np.minimum(o,c)).any() or (h<np.maximum(o,c)).any()):
            raise ValueError("Nonfinite or impossible OHLCV in verified input")
        validated[identity]=frame
        volumes[identity]=frame.set_index("date")["volume"].to_dict()
        sma=frame["close"].rolling(PARAMETERS["breadth_sma_sessions"]).mean()
        above.append((frame["close"]>sma).where(sma.notna(),np.nan).astype(float).to_numpy())
    breadth=np.asarray(above)[:,PARAMETERS["breadth_sma_sessions"]-1:].mean(axis=0)
    regime_by_date={}
    for date,fraction in zip(days[PARAMETERS["breadth_sma_sessions"]-1:],breadth):
        if not math.isfinite(fraction):
            continue
        regime_by_date[date]=("WEAK" if fraction<=PARAMETERS["breadth_weak_max"] else
            "FAVORABLE" if fraction>=PARAMETERS["breadth_favorable_min"] else "MIXED")
    return validated,days,volumes,regime_by_date,window.evaluation_start


def _periods(days,evaluation_start):
    evaluation=[d for d in days if d>=evaluation_start]
    split=int(len(evaluation)*PARAMETERS["development_fraction"])
    held_start=split+PARAMETERS["embargo_sessions"]
    if split<252 or len(evaluation)-held_start<100:
        raise ValueError("Insufficient development/embargo/holdout sessions")
    return {"development":evaluation[:split], "embargo":evaluation[split:held_start], "holdout":evaluation[held_start:]}


def severe_fee_capacity():
    """Prove the severe 2x-fee cash-delivery capacity floor analytically."""
    fee_floor=2*production_engine.DP_FLAT_SELL*(1+production_engine.GST_PCT)
    risk_budget=PARAMETERS["capital_inr"]*PARAMETERS["risk_pct"]/100
    maximum_allowed=0.25*risk_budget
    return {"mode":"2x modeled fees; analytical capacity floor, not a replay",
            "minimum_sell_dp_plus_gst_inr":round(fee_floor,2),
            "maximum_allowed_round_trip_fee_inr":round(maximum_allowed,2),
            "blocks_every_entry_under_existing_fee_gate":fee_floor>maximum_allowed,
            "warning":"Do not increase fixed risk/capital or remove cost gate to manufacture fills."}


def _stress_engine():
    """Load the same audited runner in a separate in-process module namespace.

    Change only that namespace's cost and slippage functions/constants. This
    reruns sizing, fills, fee rejections, stops and equity drawdown under stress;
    it does not mutate the production engine module or its strategy definitions.
    """
    name="app.lab._offline_swing_readiness_stress"
    spec=importlib.util.spec_from_file_location(name,production_engine.__file__)
    if spec is None or spec.loader is None or name in sys.modules:
        raise RuntimeError("Cannot create isolated stress execution namespace")
    shadow=importlib.util.module_from_spec(spec)
    sys.modules[name]=shadow
    try:
        spec.loader.exec_module(shadow)
    finally:
        del sys.modules[name]
    original=shadow.compute_zerodha_cost
    shadow.compute_zerodha_cost=lambda turnover,side: PARAMETERS["stress_fee_multiplier"]*original(turnover,side)
    shadow.SLIPPAGE_PCT=PARAMETERS["stress_slippage_per_side_pct"]/100.0
    return shadow.run_single_strategy_backtest


def _score(trades, summary, period, volume_lookup, regimes, *, stress, holdout):
    all_pnl=[]
    natural_pnl=[]
    rs=[]
    grouped=defaultdict(list)
    forced=0
    bad_dates=0
    bad_liquidity=0
    bad_math=0
    bad_risk=0
    positions=[]
    period_index={day:i for i,day in enumerate(period)}
    for trade in trades:
        try:
            entry,exit,signal=map(_date,(trade.entry_date,trade.exit_date,trade.signal_date))
            duration=period_index[exit]-period_index[entry] if exit in period_index and entry in period_index else -1
            holding=PARAMETERS["holding_sessions"]
            if (entry not in period_index or exit not in period_index or signal not in period_index
                    or period_index[entry]!=period_index[signal]+1 or duration<0 or duration>holding
                    or trade.exit_reason not in NATURAL_EXITS|{"END_OF_DATA"}
                    or (trade.exit_reason=="TIME_EXIT" and duration!=holding)
                    or (trade.exit_reason=="END_OF_DATA" and (exit!=period[-1] or duration>=holding))):
                bad_dates+=1
            else:
                positions.append((entry,exit,trade.exit_reason))
            qty=_finite(trade.qty)
            entry_vol=volume_lookup.get(trade.symbol,{}).get(entry)
            exit_vol=volume_lookup.get(trade.symbol,{}).get(exit)
            if (qty is None or qty<=0 or qty!=int(qty) or entry_vol is None or exit_vol is None
                    or qty>PARAMETERS["trade_qty_max_daily_volume_fraction"]*min(entry_vol,exit_vol)):
                bad_liquidity+=1
            net, gross, fees, r, ep, xp=map(_finite,(trade.net_pnl,trade.gross_pnl,trade.costs,trade.r_multiple,
                                                     trade.entry_price,trade.exit_price))
            if (None in (net,gross,fees,r,ep,xp) or qty is None or fees<0 or ep<=0 or xp<=0
                    or abs(gross-fees-net)>0.03 or abs((xp-ep)*qty-gross)>0.05+0.00011*qty):
                bad_math+=1
                continue
            stop=_finite(trade.stop_price)
            if trade.stop_price is None and trade.strategy_id=="S04":
                per_share_risk=ep*0.02
            elif stop is not None and 0<stop<ep:
                per_share_risk=ep-stop
            else:
                per_share_risk=0
            available_risk=PARAMETERS["capital_inr"]*PARAMETERS["risk_pct"]/100
            est_fee=production_engine.compute_round_trip_cost(ep,ep,int(qty))
            if stress:
                est_fee*=PARAMETERS["stress_fee_multiplier"]
            # Recorded fill prices are rounded; tiny comparison tolerance is not a sizing change.
            if (qty!=int(qty) or qty<=0 or per_share_risk<=0 or ep*qty>PARAMETERS["capital_inr"]*0.20+0.02
                    or qty*per_share_risk>available_risk+0.01 or est_fee>0.25*qty*per_share_risk+0.01):
                bad_risk+=1
            all_pnl.append(net)
            if trade.exit_reason=="END_OF_DATA":
                forced+=1
            else:
                natural_pnl.append(net)
                rs.append(r)
                grouped[regimes.get(signal,"UNKNOWN")].append(net)
        except (ValueError,TypeError,AttributeError,OverflowError):
            bad_math+=1
    whole, natural=_metrics(all_pnl),_metrics(natural_pnl)
    mtm_dd=_finite(summary.get("max_drawdown_pct"))
    expected_net=_finite(summary.get("total_pnl"))
    consistent=(summary.get("total_trades")==len(trades)==len(all_pnl) and expected_net is not None
                and abs(expected_net-whole["net_pnl"])<=0.02+len(trades)*0.005 and summary.get("evaluation_start")==str(period[0]))
    peak_slots=max((sum(e==day or (e<day and (x>day or (x==day and reason in {"STOP_HIT","END_OF_DATA"})))
                        for e,x,reason in positions) for day in period),default=0)
    ratio=PARAMETERS["stress_profit_factor_min" if stress else "base_profit_factor_min"]
    max_dd=PARAMETERS["stress_mtm_drawdown_max_pct" if stress else "base_mtm_drawdown_max_pct"]
    gates=[
        _gate("natural_exit_sample",natural["count"],lambda x:x>=PARAMETERS["min_natural_closed_trades_each_period"],">=100 natural closed trades; exclude terminal marks"),
        _gate("after_cost_portfolio_pnl",whole["net_pnl"],lambda x:x>0,">0 INR including terminal valuations"),
        _gate("after_cost_natural_pnl",natural["net_pnl"],lambda x:x>0,">0 INR excluding terminal valuations"),
        _gate("after_cost_portfolio_profit_factor",whole["profit_factor"],lambda x:x>=ratio,f">={ratio}; finite, actual positive and negative net trades"),
        _gate("after_cost_natural_profit_factor",natural["profit_factor"],lambda x:x>=ratio,f">={ratio}; exclude terminal valuations"),
        _gate("natural_mean_expectancy_R",sum(rs)/len(rs) if rs else None,lambda x:x>0,">0 R"),
        _gate("daily_mtm_drawdown_pct",mtm_dd,lambda x:0<=x<=max_dd,f"0..{max_dd}% of marked equity"),
        _gate("invalid_trade_dates_or_boundary",bad_dates,lambda x:x==0,"0; close signal, next session entry, exits within period"),
        _gate("invalid_liquidity_trades",bad_liquidity,lambda x:x==0,"0; each fill <=0.1% of observed daily traded shares on entry and exit; not depth/spread"),
        _gate("risk_or_fee_cap_violations",bad_risk,lambda x:x==0,"0; fixed risk <=INR100 and allocation <=INR4000; fee gate <=25% initial trade risk"),
        _gate("maximum_concurrent_open_slots",peak_slots,lambda x:x<=PARAMETERS["max_positions"],"<=5 opening/intraday slots"),
        _gate("ledger_math",bad_math,lambda x:x==0,"0 invalid nonfinite prices, quantities, P&L or fee arithmetic"),
        _gate("portfolio_summary_reconciles",consistent,lambda x:x is True,"True; reconcile ledger and declared evaluation start"),
    ]
    regime_summary={regime:_metrics(grouped[regime]) for regime in (*REGIMES,"UNKNOWN")}
    if holdout and not stress:
        gates.append(_gate("regime_proxy_symbols",len(volume_lookup),
                           lambda x:x>=PARAMETERS["breadth_min_symbols"],">=30 symbols for survivor breadth proxy"))
        gates.append(_gate("unclassified_natural_trades",regime_summary["UNKNOWN"]["count"],lambda x:x==0,"0"))
        for regime in REGIMES:
            m=regime_summary[regime]
            gates.extend([
                _gate(f"{regime}_sample",m["count"],lambda x:x>=PARAMETERS["min_natural_trades_per_regime_holdout"],">=20 natural holdout trades"),
                _gate(f"{regime}_pnl",m["net_pnl"],lambda x:x>0,">0 INR"),
                _gate(f"{regime}_profit_factor",m["profit_factor"],lambda x:x>=1.0,">=1.0 finite"),
            ])
    return {"period":[str(period[0]),str(period[-1])],"sessions":len(period),
            "stress":stress,"all_trades":whole,"natural_exits":natural,"terminal_marks":forced,
            "daily_mtm_drawdown_pct":mtm_dd,"mean_natural_R":sum(rs)/len(rs) if rs else None,
            "breadth_regime_natural_trades":regime_summary,"gates":gates,
            "historical_gates_pass":all(g["status"]=="PASS" for g in gates)}


def _blocked(report, reason):
    return {"protocol":protocol(),"real_money_ready":False,"status":"NOT_READY",
            "research_status":reason,"coverage":report,"strategies":[],"unresolved_live_gates":UNRESOLVED,"severe_2x_fee_capacity":severe_fee_capacity()}


def evaluate_readiness(cache,cohort,*,allow_verified_subset=False,allow_derived_subset=False,evaluate=False):
    """Read only the named cohort. Costly historical replays require explicit evaluate."""
    report=cache.report(cohort)
    subset=report.get("cohort_mode")=="VERIFIED_SUBSET"
    derived=report.get("cohort_mode")=="DERIVED_VERIFIED_SUBSET_TERMINAL_EXCLUSIONS"
    if derived:
        if not allow_derived_subset:
            return _blocked(report,"EXPLICIT_DERIVED_SUBSET_OPT_IN_REQUIRED")
        from app.engine.nse_deep_terminal_exclusions import is_reviewed_derived
        complete=is_reviewed_derived(report)
    elif subset and not allow_verified_subset:
        return _blocked(report,"EXPLICIT_VERIFIED_SUBSET_OPT_IN_REQUIRED")
    elif subset:
        complete=report.get("coverage_state")=="SUBSET_COMPLETE" and report.get("source_discovery_coverage_state")=="PARTIAL"
    else:
        complete=report.get("coverage_state")=="COMPLETE"
    if not complete or report.get("pending_or_retry")!=0:
        return _blocked(report,"BACKFILL_INCOMPLETE")
    ready, members=report.get("ready_count"),report.get("members_count")
    counts=report.get("status_counts")
    if (type(ready) is not int or type(members) is not int or ready<=0 or ready>members
            or not isinstance(counts,dict) or any(type(x) is not int or x<0 for x in counts.values())
            or sum(counts.values())!=members or counts.get("READY",0)!=ready):
        return _blocked(report,"NO_VERIFIED_COMPLETE_INPUTS_OR_INCONSISTENT_COUNTS")
    allowed_statuses={"READY","NO_DATA","OVERLAP_REVIEW","CORPORATE_ACTION_REVIEW","INCOMPLETE_HISTORY"}
    if derived:
        allowed_statuses.add("TERMINAL_DIAGNOSTIC_EXCLUDED")
    if not set(counts)<=allowed_statuses:
        return _blocked(report,"UNRESOLVED_OR_UNKNOWN_MEMBER_STATES")
    if subset:
        audit=report.get("source_audit",{})
        keys=("eligible","attempted","qualified","excluded","unavailable")
        if (not isinstance(audit,dict) or any(type(audit.get(k)) is not int or audit[k]<0 for k in keys)
                or audit["eligible"]!=audit["attempted"] or audit["qualified"]!=members
                or audit["qualified"]+audit["excluded"]+audit["unavailable"]!=audit["eligible"]
                or audit["unavailable"]<=0
                or report.get("scope")!="CURRENT_QUALIFIED_VERIFIED_SUBSET_NOT_POINT_IN_TIME"):
            return _blocked(report,"FROZEN_SUBSET_SOURCE_AUDIT_INCONSISTENT")
    if not evaluate:
        return _blocked(report,"PLAN_ONLY_EXPLICIT_EVALUATE_REQUIRED")
    registry=load_registry_yaml()
    if registry_digest(registry)!=REGISTRY_HASH or VIRTUAL_CAPITAL_INR!=PARAMETERS["capital_inr"]:
        return _blocked(report,"LOCKED_REGISTRY_OR_CAPITAL_CHANGED")
    if engine_hashes()!=ENGINE_HASHES:
        return _blocked(report,"LOCKED_SIGNAL_EXECUTION_OR_INDICATOR_CODE_CHANGED")
    if derived:
        from app.engine.nse_deep_terminal_exclusions import verify_derived_content
        if not verify_derived_content(cache,cohort,report):
            return _blocked(report,"DERIVED_CONTENT_FINGERPRINT_CHANGED")
    data=cache.research_inputs(cohort)
    if any(data["metadata"].get(k)!=report.get(k) for k in
           ("coverage_state","source_audit","target","calendar_fingerprint","ready_count","members_count","status_counts")):
        return _blocked(report,"FROZEN_COHORT_REPORT_CHANGED")
    bars,days,volumes,regimes,start=_validate_dataset(data)
    periods=_periods(days,start)
    dev={s:frame[frame["date"]<=periods["development"][-1]].copy() for s,frame in bars.items()}
    stress_runner=_stress_engine()
    results=[]
    for strategy in registry:
        if not strategy.get("enabled",True):
            continue
        sid=strategy["id"]
        params=strategy.get("parameters",{})
        if PARAMETERS["holding_sessions"] not in params.get("holding_days",[]):
            raise ValueError("Locked seven-session candidate absent")
        outputs={}
        for period_name,frame in (("development",dev),("holdout",bars)):
            period=periods[period_name]
            for stress,runner in ((False,production_engine.run_single_strategy_backtest),(True,stress_runner)):
                trades,summary=runner(sid,params,PARAMETERS["holding_sessions"],frame,
                                      PARAMETERS["capital_inr"],PARAMETERS["risk_pct"],PARAMETERS["max_positions"],
                                      evaluation_start=period[0])
                outputs[period_name+("_stress" if stress else "")]=_score(
                    trades,summary,period,volumes,regimes,stress=stress,holdout=period_name=="holdout")
        pass_only=all(s["historical_gates_pass"] for s in outputs.values())
        results.append({"strategy_id":sid,"name":strategy["name"],"parameters":params,"period_results":outputs,
                        "research_status":"HISTORICAL_SCREEN_PASS_ONLY" if pass_only else "FAILED_HISTORICAL_GATES",
                        "real_money_ready":False})
    return {"protocol":protocol(),"scope":report.get("scope"),"cohort_id":cohort,"coverage":report,
            "real_money_ready":False,"status":"NOT_READY",
            "research_status":"HISTORICAL_SCREEN_ONLY","periods":{k:[str(v[0]),str(v[-1])] for k,v in periods.items()},
            "period_session_counts":{k:len(v) for k,v in periods.items()},
            "terminal_liquidation":"Marked end-of-period values included in net and excluded from sample; reset cash, no carry across embargo.",
            "stress_model":"Independent full execution rerun, 1.25x fees and 20 bps per side; still historical daily-bar assumptions.",
            "severe_2x_fee_capacity": severe_fee_capacity(),
            "regime_model":"Retrospective survivor-cohort share above trailing 200-session SMA at signal close; not independent Nifty index regimes.",
            "unresolved_live_gates":UNRESOLVED,"strategies":results}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache",type=Path,required=True)
    parser.add_argument("--cohort",required=True)
    parser.add_argument("--verified-subset",action="store_true",help="Explicit survivor-subset research opt-in")
    parser.add_argument("--derived-subset",action="store_true",help="Explicit reviewed terminal-exclusion research snapshot opt-in")
    parser.add_argument("--evaluate",action="store_true",help="Explicitly run all fixed historical and stress experiments; no provider calls")
    args=parser.parse_args()
    try:
        result=evaluate_readiness(nse_deep_history.DeepCache(args.cache),args.cohort,
                                  allow_verified_subset=args.verified_subset,allow_derived_subset=args.derived_subset,evaluate=args.evaluate)
    except (ValueError,RuntimeError,KeyError,OSError,sqlite3.Error) as exc:
        result=_blocked(None,"EVIDENCE_INPUT_OR_PROTOCOL_ERROR")
        result["error"]=str(exc)[:300]
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
