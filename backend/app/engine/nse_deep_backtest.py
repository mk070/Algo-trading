"""Read-only private five-year cohort replay: predeclared rules, chronological holdout.

Never connects to providers, creates a paper study, or saves raw candles elsewhere.
"""
import argparse
import datetime as dt
import json
from pathlib import Path

import pandas as pd
from app.engine.nse_deep_history import DeepCache, SCOPE
from app.lab.engine import run_single_strategy_backtest
from app.lab.registry import load_registry_yaml
from app.virtual_capital import VIRTUAL_CAPITAL_INR


def run_deep_research(cache, cohort, holding=7, *, allow_verified_subset=False, allow_derived_subset=False):
    if holding not in (4,7,10,15):
        raise ValueError("Choose a preregistered holding window")
    metadata=cache.report(cohort)
    is_subset=metadata.get("cohort_mode")=="VERIFIED_SUBSET"
    is_derived=metadata.get("cohort_mode")=="DERIVED_VERIFIED_SUBSET_TERMINAL_EXCLUSIONS"
    if is_derived:
        from app.engine.nse_deep_terminal_exclusions import verify_derived_content
        if not allow_derived_subset or not verify_derived_content(cache,cohort,metadata):
            raise ValueError("Explicit reviewed derived subset opt-in and unchanged content required")
    elif is_subset:
        if not allow_verified_subset:
            raise ValueError("Explicit verified subset opt-in required for this research-only cohort")
        if metadata["coverage_state"]!="SUBSET_COMPLETE" or metadata.get("source_discovery_coverage_state")!="PARTIAL":
            raise ValueError("Complete the explicitly frozen verified subset backfill before measuring performance")
    elif metadata["coverage_state"]!="COMPLETE":
        raise ValueError("Complete private long-history cohort before measuring performance")
    data=cache.research_inputs(cohort)
    if data["metadata"]!=metadata:
        raise ValueError("Research cohort report changed before replay")
    bars=data["bars_by_identity"]
    if not bars or (is_derived and len(bars)!=metadata["ready_count"]):
        raise ValueError("No verified complete-coverage symbols or READY member count mismatch for this cohort")
    evaluation_start=data["evaluation_start"]
    for frame in bars.values():
        frame["date"]=pd.to_datetime(frame["date"]).dt.date
    days=sorted(next(iter(bars.values()))["date"].tolist())
    eval_days=[d for d in days if d>=evaluation_start]
    split=int(len(eval_days)*0.70)
    if split<252 or len(eval_days)-split<100:
        raise ValueError("Insufficient predeclared development and holdout period")
    holdout_start=eval_days[split]
    development={key:frame[frame["date"]<holdout_start].copy() for key,frame in bars.items()}
    results=[]
    for strategy in load_registry_yaml():
        if not strategy.get("enabled",True):continue
        sid=strategy["id"]
        if holding not in strategy.get("parameters",{}).get("holding_days",[4,7,10,15]):continue
        params=strategy.get("parameters",{})
        # Parameters fixed before both periods. No selection based on holdout.
        _, dev=run_single_strategy_backtest(sid,params,holding,development,VIRTUAL_CAPITAL_INR,0.5,5,evaluation_start=evaluation_start)
        _, hold=run_single_strategy_backtest(sid,params,holding,bars,VIRTUAL_CAPITAL_INR,0.5,5,evaluation_start=holdout_start)
        results.append({"strategy_id":sid,"name":strategy["name"],"parameters":params,"development":dev,"holdout":hold})
    return {"scope":metadata.get("scope",SCOPE),"cohort_id":cohort,"ready_symbols":len(bars),"coverage":metadata,"capital_per_strategy":VIRTUAL_CAPITAL_INR,"risk_pct":0.5,"max_positions":5,"holding_days":holding,"development":[str(evaluation_start),str(eval_days[split-1])],"holdout":[str(holdout_start),str(eval_days[-1])],"warning":(metadata["selection_bias_warning"]+" No paper promotion or guaranteed performance." if is_subset or is_derived else "Current-qualified survivor cohort, not a point-in-time universe; no paper promotion or guaranteed performance."),"strategies":results}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache",type=Path,required=True)
    parser.add_argument("--cohort",required=True)
    parser.add_argument("--holding",type=int,default=7,choices=(4,7,10,15))
    parser.add_argument("--verified-subset",action="store_true",help="Explicit opt-in only for completed frozen subset research")
    parser.add_argument("--derived-subset",action="store_true",help="Explicit opt-in to the reviewed terminal-exclusion research snapshot")
    args=parser.parse_args()
    print(json.dumps(run_deep_research(DeepCache(args.cache),args.cohort,args.holding,allow_verified_subset=args.verified_subset,allow_derived_subset=args.derived_subset),indent=2,allow_nan=False,default=str))


if __name__=="__main__":
    main()
