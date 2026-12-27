"""Offline, owner-private F&O evidence scorecard. Never calls a provider or broker.

Consumes complete authorized JSON exports of existing paper events and prospective
quote samples (or their SettingKV wrappers), an explicit session calendar, and a
frozen rule manifest. Outputs aggregates only, never quotes or trade identifiers.
No readiness result authorizes a real trade or changes any paper account.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from scripts.fno_strategist import ledger_report, fee
from app.fno.research import IST, OPEN, MIN15, CAPITAL, MIN_TRADES, stamp, num, unwrap, make_bar
from app.fno.strategy_rules import validate_parameters
from app.engine.calendars import NSE_TRADING_HOLIDAYS, get_expected_trading_days, get_session_hours, get_last_completed_continuous_session

POLICY = {
    "minimum_verified_closed_pairs": MIN_TRADES, "minimum_distinct_trade_sessions": MIN_TRADES,
    "minimum_trade_weeks": 20, "minimum_slot_coverage": .95, "minimum_complete_session_coverage": .90,
    "minimum_profit_factor": 1.3, "maximum_closed_drawdown_pct_starting_capital": 20.0,
    "minimum_each_regime_cell": 15, "minimum_trades_each_chronological_half": 50,
    "bootstrap_replicates": 2000, "bootstrap_seed": 1226, "stress_extra_fee_fraction": .25,
    "stress_additional_ticks_per_side": 2,
}
REGIMES = ("trend_high", "trend_low", "range_high", "range_low")
IDENTITY_FIELDS = ("instrument_key", "expiry", "strike", "option_type", "lot_size", "tick_size")


def _gate(passed, value, requirement):
    return {"status": "PASS" if passed is True else "FAIL" if passed is False else "UNAVAILABLE", "value": value, "requirement": requirement}


def _valid_archive(raw):
    """Validate observed paired quote provenance, not trade eligibility."""
    row = unwrap(raw)
    day = dt.date.fromisoformat(row["session_date"])
    slot = row["slot_index"]
    if (row.get("version") != "upstox-nifty-atm-15m-slot-v1" or row.get("kind") != "prospective_sampled_top_of_book"
            or row.get("source") != "upstox" or row.get("underlying") != "NIFTY"
            or row.get("underlying_candle_source") not in {"upstox", "angelone"}
            or row.get("spot_and_option_quote_source") != "upstox" or type(slot) is not int or not 0 <= slot < 24):
        raise ValueError("unsupported archive provenance")
    start = dt.datetime.combine(day, OPEN, IST) + slot*MIN15
    bar = make_bar(row["completed_underlying_candle"])
    observed, spot_time, provider_time = (stamp(row[k]) for k in ("observed_at", "spot_timestamp", "provider_as_of"))
    if (bar.start != start or stamp(row["slot_start"]) != start or stamp(row["slot_end"]) != bar.end
            or not bar.end <= observed < bar.end+MIN15 or observed.date() != day or observed.time() >= dt.time(15,30)
            or not 0 <= (observed-spot_time).total_seconds() <= 20 or not 0 <= (observed-provider_time).total_seconds() <= 60
            or num(row["spot"]) <= 0):
        raise ValueError("invalid slot/timestamp provenance")
    contracts = row["contracts"]
    if not isinstance(contracts, list) or len(contracts) != 2 or {c["option_type"] for c in contracts} != {"CE", "PE"}:
        raise ValueError("missing exact CE/PE pair")
    a,b = contracts
    if a["instrument_key"] == b["instrument_key"] or any(a[k] != b[k] for k in ("expiry", "strike")):
        raise ValueError("mismatched pair")
    for c in contracts:
        quote = stamp(c["quote_timestamp"])
        if (not re.fullmatch(r"NSE_FO\|[0-9]+", c["instrument_key"]) or not 7 <= (dt.date.fromisoformat(c["expiry"])-day).days <= 21
                or quote.date()!=day or not 0 <= (observed-quote).total_seconds() <= 20
                or any(num(c[k]) <= 0 for k in ("lot_size", "bid_size", "ask_size", "tick_size", "strike", "bid"))
                or any(not num(c[k]).is_integer() for k in ("lot_size", "bid_size", "ask_size", "volume"))
                or num(c["ask"]) < num(c["bid"]) or min(num(c["volume"]),num(c["oi"])) < 0):
            raise ValueError("invalid recorded quote")
    return day, slot, bar, row


def _archive_inventory(rows, sessions, start, through):
    by_day = defaultdict(dict); invalid = duplicates = 0
    allowed = set(sessions)
    for raw in rows:
        try:
            day, slot, bar, row = _valid_archive(raw)
            if day not in allowed:
                raise ValueError("archive outside supplied completed session calendar")
            if slot in by_day[day]:
                duplicates += 1
                continue
            by_day[day][slot] = (bar,row)
        except (KeyError,TypeError,ValueError,ArithmeticError,AttributeError):
            invalid += 1
    study = [d for d in sessions if start <= d <= through]
    valid_slots = sum(len(by_day[d]) for d in study)
    complete = {d for d in allowed if set(by_day[d]) == set(range(24))}
    complete_study = len(set(study)&complete)
    result = {"expected_sessions": len(study), "expected_slots": len(study)*24, "valid_slots":valid_slots,
              "complete_sessions":complete_study, "incomplete_sessions":len(study)-complete_study,
              "slot_coverage":valid_slots/(len(study)*24) if study else None,
              "full_session_coverage":complete_study/len(study) if study else None,
              "invalid_rows":invalid,"duplicate_slots":duplicates}
    regimes = {}
    for i, day in enumerate(sessions):
        previous = sessions[i-5:i] if i>=5 else []
        if day not in study or len(previous)!=5 or any(d not in complete for d in previous):
            continue
        # Lagged complete 24-slot observations end 15:15, not exchange EOD.
        # These fixed proxies never depend on the current day's outcome.
        bars = [[by_day[d][j][0] for j in range(24)] for d in previous]
        change = bars[-1][-1].close / bars[0][0].open - 1
        avg_range = mean((max(b.high for b in row)-min(b.low for b in row))/row[0].open for row in bars)
        regimes[day] = ("trend" if abs(change)>=.01 else "range") + ("_high" if avg_range>=.01 else "_low")
    return result, by_day, regimes


def _week_bootstrap(trades):
    blocks = defaultdict(list)
    for day, value, *_ in trades:
        iso=day.isocalendar(); blocks[(iso.year,iso.week)].append(value)
    weeks=list(blocks.values())
    if len(trades)<MIN_TRADES or len(weeks)<POLICY["minimum_trade_weeks"]:
        return len(weeks),None
    rng=random.Random(POLICY["bootstrap_seed"])
    samples=[]
    for _ in range(POLICY["bootstrap_replicates"]):
        selected=[rng.choice(weeks) for _ in weeks]
        samples.append(sum(map(sum,selected))/sum(map(len,selected)))
    samples.sort()
    return len(weeks),[samples[int(.025*(len(samples)-1))],samples[int(.975*(len(samples)-1))]]


def _matched_signal(signal, by_day):
    try:
        day=dt.date.fromisoformat(signal["session_date"])
        at=stamp(signal["observed_at"])
        c=signal["contract"]
        for _, row in by_day[day].values():
            if stamp(row["observed_at"])!=at:
                continue
            for quote in row["contracts"]:
                if (all(quote[k]==c[k] for k in IDENTITY_FIELDS) and stamp(quote["quote_timestamp"])==stamp(c["quote_timestamp"])
                        and all(quote[k]==c[k] for k in ("bid","ask","bid_size","ask_size","volume","oi"))
                        and abs(num(c["strike"])-num(row["spot"]))/num(row["spot"])<=.0025):
                    return True
    except (KeyError,TypeError,ValueError,ArithmeticError):
        return False
    return False


def _trade_metrics(trades):
    ordered=sorted(trades,key=lambda x:x[0]); values=[x[1] for x in ordered]; stress=[x[2] for x in ordered]
    count=len(values); grosswin=sum(x for x in values if x>0); grossloss=-sum(x for x in values if x<0)
    equity=peak=CAPITAL; max_dd=0; streak=worst_streak=0
    for pnl in values:
        equity+=pnl; peak=max(peak,equity); max_dd=max(max_dd,peak-equity)
        streak=streak+1 if pnl<0 else 0; worst_streak=max(worst_streak,streak)
    weeks,interval=_week_bootstrap(ordered)
    return {"verified_closed_pairs":count,"distinct_trade_sessions":len({x[0] for x in ordered}),"trade_weeks":weeks,
            "net_pnl":round(sum(values),2) if count else None,"mean_net_per_pair":mean(values) if count else None,
            "median_net_per_pair":median(values) if count else None,"net_win_rate":sum(v>0 for v in values)/count if count else None,
            "profit_factor":grosswin/grossloss if grossloss else None,"net_winning_pairs":sum(v>0 for v in values),"net_losing_pairs":sum(v<0 for v in values),
            "closed_drawdown_pct_starting_capital":100*max_dd/CAPITAL if count else None,"worst_closed_pair_net":min(values) if count else None,
            "longest_closed_loss_streak":worst_streak if count else None,"week_block_bootstrap_95pct_mean_net":interval,
            "stress_mean_net":mean(stress) if count else None,"stress_net_total":sum(stress) if count else None,
            "observed_signal_archive_matches":sum(x[3] for x in ordered)}


def scorecard(events, archive, sessions, plan, state=None):
    """One exact revision. Explicit calendar may include pre-start warmup dates."""
    start=dt.date.fromisoformat(plan["oos_start"]); through=dt.date.fromisoformat(plan["through"])
    sid=plan["strategy_id"]; revision=plan["revision"]; template=plan["template"]
    if not isinstance(sid,str) or not sid or type(revision) is not int or revision<1 or plan.get("initial_capital")!=CAPITAL:
        raise ValueError("invalid frozen strategy identity/capital")
    params=validate_parameters(template,plan["parameters"])
    if sessions!=sorted(set(sessions)) or any(d>through for d in sessions):
        raise ValueError("session calendar must be explicit, sorted, unique, completed through cutoff")
    planned_before=bool(plan.get("registered_at") and stamp(plan["registered_at"]) < dt.datetime.combine(start,OPEN,IST) and re.fullmatch(r"[0-9a-f]{40}",str(plan.get("code_commit",""))))
    inventory,by_day,regimes=_archive_inventory(archive,sessions,start,through)
    study=[d for d in sessions if start<=d<=through]
    calendar_complete=None
    if plan.get("export_as_of") and through>=start:
        exported_at=stamp(plan["export_as_of"])
        first=min(sessions[0],start) if sessions else start
        known_years={d.year for d in NSE_TRADING_HOLIDAYS}
        if all(y in known_years for y in range(first.year,exported_at.year+1)):
            expected=[d for d in get_expected_trading_days("IN",first,through)
                      if d.weekday()<5 and get_session_hours("IN",d)[:2]==(OPEN,dt.time(15,30))]
            calendar_complete=(through<=get_last_completed_continuous_session("IN",exported_at) and sessions==expected)
    selected=[]; input_invalid=revision_mismatches=0
    for raw in events:
        try:
            e=unwrap(raw)
            if e["strategy_id"]!=sid:
                continue
            day=dt.date.fromisoformat(e["session_date"])
            if not start<=day<=through:
                continue
            if e["strategy_revision"]!=revision or e.get("strategy_template")!=template or e.get("strategy_parameters")!=params:
                revision_mismatches+=1
                continue
            if day not in study or e["event_type"] not in {"SIGNAL","ENTRY","EXIT","CANCEL","REJECTED","REVIEW_REQUIRED"}:
                raise ValueError("event outside supplied session scope")
            expected=hashlib.sha256(f"fno-paper-v1|{sid}|{e['event_type']}|{e['signal_key']}".encode()).hexdigest()
            if e["event_id"]!=expected or ("key" in raw and raw["key"]!="fno_paper:v1:event:"+expected):
                raise ValueError("event identity mismatch")
            selected.append(e)
        except (KeyError,TypeError,ValueError,ArithmeticError,AttributeError):
            input_invalid+=1
    by_signal=defaultdict(list)
    for e in selected: by_signal[e["signal_key"]].append(e)
    audit=None
    if selected:
        try:
            audit=ledger_report(selected)["strategies"][0]
        except (KeyError,TypeError,ValueError,ArithmeticError): input_invalid+=1
    unresolved=len(audit["unresolved_signal_keys"]) if audit else 0
    invalid=len(audit["invalid_pairs"]) if audit else 0
    bad=set(audit["unresolved_signal_keys"])|{i["signal_key"] for i in audit["invalid_pairs"]} if audit else set(by_signal)
    event_counts=Counter(e["event_type"] for e in selected)
    candidate_days=Counter(e["session_date"] for e in selected if e["event_type"] in {"SIGNAL","REJECTED"})
    duplicate_candidate_days=sum(n>1 for n in candidate_days.values())
    # Count unresolved signalled-but-never-entered/closed/cancelled records too.
    dangling_signals=0; trades=[]
    for key, rows in by_signal.items():
        counts=Counter(e["event_type"] for e in rows)
        if counts["SIGNAL"] and not counts["ENTRY"] and not counts["CANCEL"]: dangling_signals+=1
        if key in bad or not counts["SIGNAL"]==counts["ENTRY"]==counts["EXIT"]==1: continue
        signal, entry, exit_=(next(e for e in rows if e["event_type"]==kind) for kind in ("SIGNAL","ENTRY","EXIT"))
        qty=entry["quantity"]; p0,p1=num(entry["price"]),num(exit_["price"])
        c0,c1=entry["contract"],exit_["contract"]
        slip0=max(2*num(c0["tick_size"]),p0-num(c0["ask"])); slip1=max(2*num(c1["tick_size"]),num(c1["bid"])-p1)
        x0,x1=p0+slip0,max(0,p1-slip1)
        stress=(x1-x0)*qty-1.25*(fee(x0,qty,"BUY")+(fee(x1,qty,"SELL") if x1>0 else num(exit_["fees"])))
        trades.append((dt.date.fromisoformat(entry["session_date"]),num(exit_["net_pnl"]),stress,_matched_signal(signal,by_day)))
    if audit and len(trades)!=audit["verified_closed_paper_pairs"]:
        raise ValueError("closed pair reconciliation mismatch")
    metrics=_trade_metrics(trades)
    count=metrics["verified_closed_pairs"]; regime_counts=Counter(regimes.get(day,"unclassified") for day,*_ in trades)
    midpoint=study[len(study)//2] if study else None
    first=[v for d,v,*_ in trades if midpoint and d<midpoint]; second=[v for d,v,*_ in trades if midpoint and d>=midpoint]
    halves=[{"count":len(v),"mean_net":mean(v) if v else None} for v in (first,second)]
    acc=state.get("accounts",{}).get(sid) if isinstance(state,dict) else None
    account_reconciled=None; open_position=None; pending_signal=None
    if isinstance(acc,dict):
        open_position=bool(acc.get("open_position")); pending_signal=bool(acc.get("pending_signal"))
        try:
            account_reconciled=(not open_position and not pending_signal and acc.get("initial_capital")==CAPITAL and acc.get("revision")==revision
                                and acc.get("parameters")==params and abs(num(acc["realized_pnl"])-sum(t[1] for t in trades))<=.01
                                and abs(num(acc["cash"])-(CAPITAL+sum(t[1] for t in trades)))<=.01)
        except (KeyError,TypeError,ValueError): account_reconciled=False
    def threshold(value, test): return test(value) if value is not None else None
    gates={
        "declared_prestart_manifest":_gate(planned_before,planned_before,"declared timestamp before OOS and exact commit; authenticity still requires independent review"),
        "calendar_completeness":_gate(calendar_complete,calendar_complete,"verified NSE regular-session calendar, every session in declared period, cutoff completed at export"),
        "archive_integrity":_gate(inventory["invalid_rows"]==inventory["duplicate_slots"]==0,inventory["invalid_rows"]+inventory["duplicate_slots"],"zero invalid or duplicate slots"),
        "archive_coverage":_gate(threshold(inventory["slot_coverage"],lambda v:v>=.95 and inventory["full_session_coverage"]>=.90),inventory,"at least 95% expected slots and 90% full sessions"),
        "ledger_integrity":_gate(input_invalid==revision_mismatches==invalid==duplicate_candidate_days==0,{"malformed":input_invalid,"revision_mismatch":revision_mismatches,"invalid_pairs":invalid,"duplicate_candidate_days":duplicate_candidate_days},"zero invalid, changed-revision or duplicate-session candidates"),
        "sample_size":_gate(count>=MIN_TRADES and metrics["distinct_trade_sessions"]>=MIN_TRADES,count,f"{MIN_TRADES}+ genuine quote-backed closed paper pairs on distinct OOS market sessions"),
        "unresolved_risk":_gate(False if unresolved+dangling_signals or open_position or pending_signal else True if account_reconciled is True else None,{"unresolved_pairs":unresolved,"uncancelled_signals":dangling_signals,"open_position":open_position,"pending_signal":pending_signal},"no unresolved, open or pending risk; complete initialized account evidence"),
        "account_reconciliation":_gate(account_reconciled,account_reconciled,"fixed capital, no added funds, current revision, cash and realized net agree with complete export"),
        "signal_quote_provenance":_gate(metrics["observed_signal_archive_matches"]==count if count else None,metrics["observed_signal_archive_matches"],"all closed pairs match same-time archive signal bid/ask/spot and near-ATM identity"),
        "net_expectancy":_gate(threshold(metrics["mean_net_per_pair"],lambda v:v>0),metrics["mean_net_per_pair"],"positive net mean after modeled fees and adverse slippage"),
        "profit_factor":_gate(threshold(metrics["profit_factor"],lambda v:v>=1.3),metrics["profit_factor"],"at least 1.3 with observed losses; no undefined infinite PF"),
        "closed_drawdown_lower_bound":_gate(threshold(metrics["closed_drawdown_pct_starting_capital"],lambda v:v<=20),metrics["closed_drawdown_pct_starting_capital"],"at most 20% starting capital; closed-only lower bound, not full mark-to-market drawdown"),
        "week_block_uncertainty":_gate(threshold(metrics["week_block_bootstrap_95pct_mean_net"],lambda v:v[0]>0),metrics["week_block_bootstrap_95pct_mean_net"],"150+ pairs, 20+ trade weeks; lower 95% week-block bootstrap bound > 0"),
        "chronological_stability":_gate(all(h["count"]>=50 and h["mean_net"]>0 for h in halves),halves,"at least 50 closed pairs and positive net expectancy in each chronological calendar half"),
        "lagged_regime_coverage":_gate(all(regime_counts[r]>=15 for r in REGIMES),dict(regime_counts),"at least 15 closed pairs in each lagged trend/range × high/low volatility proxy"),
        "stress_net":_gate(threshold(metrics["stress_mean_net"],lambda v:v>0),metrics["stress_mean_net"],"positive mean after max(two extra ticks, existing adverse slippage) per side and 25% extra fees"),
    }
    return {"kind":"FNO_MANUAL_READINESS_SCORECARD_V1","paper_only":True,"real_money_ready":False,
            "assessment":"INDEPENDENT_REVIEW_REQUIRED" if all(g["status"]=="PASS" for g in gates.values()) else "NOT_READY",
            "strategy_id":sid,"revision":revision,"oos_start":start.isoformat(),"through":through.isoformat(),"policy":POLICY,
            "event_counts":dict(event_counts),"metrics":metrics,"archive_coverage":inventory,"gates":gates,
            "unavailable_mandatory_reviews":["Authenticate complete source export and pre-start registration; a manifest timestamp alone proves neither.",
                "Full timeline of marked equity/open risk, intratrade and concurrent-account drawdown; current sparse archive and ledger do not prove these.",
                "Reconcile scheduled evaluations, missed runs, no-signal / rejected opportunities and matched controls on same sessions; an archived quote is not an evaluation log.",
                "Independent reproducibility, leakage/multiple-testing, operational reliability, current charges, eligibility and manual broker workflow review."],
            "limitations":["Quote-backed simulated entries and exits, never actual broker fills.","No current or historical underlying-direction result contributes to option-P&L sample.","Metrics computed only on verified pairs; missing outcomes are not zero P&L.","Lagged regime proxy uses 24 archived 15-minute completed bars ending 15:15, not official daily close."]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("events","archive","plan","sessions"):
        parser.add_argument("--"+key+"-json",required=True,type=Path)
    parser.add_argument("--state-json",type=Path)
    args=parser.parse_args()
    try:
        files={k:getattr(args,k+"_json").read_bytes() for k in ("events","archive","plan","sessions")}
        if args.state_json: files["state"]=args.state_json.read_bytes()
        payload={k:json.loads(v.decode("utf-8-sig")) for k,v in files.items()}
        if not all(isinstance(payload[k],list) for k in ("events","archive","sessions")):
            raise ValueError("expected event/archive/session arrays")
        result=scorecard(payload["events"],payload["archive"],[dt.date.fromisoformat(d) for d in payload["sessions"]],payload["plan"],payload.get("state"))
        result["input_sha256"]={k:hashlib.sha256(v).hexdigest() for k,v in files.items()}
        print(json.dumps(result,indent=2,allow_nan=False))
    except (OSError,KeyError,TypeError,ValueError,ArithmeticError) as exc:
        parser.exit(2,"Readiness input rejected; verify private export and manifest ("+type(exc).__name__+").\n")


if __name__=="__main__": main()
