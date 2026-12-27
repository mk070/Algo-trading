"""Offline NIFTY strategist research. No I/O except explicitly supplied local inputs/stdout.

Directional hypotheses never produce option fills. Ledger analysis accepts only
paired, auditable quote-backed paper events, never a price inferred from a bar.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path
from statistics import mean, median

# Run directly from a repo checkout as well as from the installed app.
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.fno.research import (
    IST, MIN15, OPEN, ENTRY_CUTOFF, VERSION, NAMES, CAPITAL, MIN_TRADES,
    stamp, num, Bar, make_bar, unwrap, parse_archive, parse_sessions,
    indicators, replay_session, directional_report,
)


def money(x):
    return x.quantize(Decimal(".01"), rounding=ROUND_CEILING)


def fee(price, qty, side):
    turnover = Decimal(str(price)) * qty
    common = Decimal("20") + sum(money(turnover * Decimal(rate)) for rate in ("0.0003553", "0.000001", "0.000000001"))
    return float(money(common + money(common * Decimal(".18")) +
                       money(turnover * Decimal(".0015" if side == "SELL" else ".00003"))))


def adverse(raw, tick, buy):
    raw, tick = Decimal(str(raw)), Decimal(str(tick))
    slip = max(tick, raw * Decimal(".001"))
    n = ((raw + slip if buy else raw-slip) / tick).to_integral_value(rounding=ROUND_CEILING if buy else ROUND_FLOOR)
    return float(n*tick)


def near(a, b):
    return abs(num(a)-num(b)) < .005001


def validate_fill(event, *, buy):
    c = event["contract"]
    qty = event["quantity"]
    if type(qty) is not int or qty <= 0 or qty != c["lot_size"]:
        raise ValueError("not exactly one whole lot")
    key = c["instrument_key"]
    if not isinstance(key, str) or not key.startswith("NSE_FO|") or not key[7:].isdigit() or c["option_type"] not in {"CE", "PE"}:
        raise ValueError("invalid contract")
    observed, quote = stamp(event["observed_at"]), stamp(event["quote_timestamp"])
    if stamp(c["quote_timestamp"]) != quote or not 0 <= (observed-quote).total_seconds() <= 20 or quote.date() != observed.date():
        raise ValueError("stale or inconsistent quote")
    if event["session_date"] != observed.date().isoformat() or not OPEN <= observed.time() < dt.time(15,30):
        raise ValueError("invalid session")
    if buy and observed.time() >= ENTRY_CUTOFF:
        raise ValueError("entry after cutoff")
    exp = dt.date.fromisoformat(c["expiry"])
    if (exp-observed.date()).days <= 0 or (buy and not 7 <= (exp-observed.date()).days <= 21):
        raise ValueError("invalid expiry")
    tick, bid = num(c["tick_size"]), num(c["bid"])
    if tick <= 0 or bid <= 0 or num(c["bid_size"]) < qty or num(c["strike"]) <= 0:
        raise ValueError("invalid bid depth or metadata")
    if buy:
        ask = num(c["ask"])
        if ask < bid or (ask-bid)/((ask+bid)/2)>.03 or min(num(c["ask_size"]),num(c["volume"]),num(c["oi"])) < qty:
            raise ValueError("ineligible ask depth/spread/volume/OI")
    raw = ask if buy else bid
    price = adverse(raw, tick, buy)
    # Price must match tick-rounded adverse reference, not merely lie on
    # the adverse side. Fee model frozen to the checked engine version.
    if price <= 0 or not near(price, event["price"]) or not near(fee(price,qty,"BUY" if buy else "SELL"),event["fees"]):
        raise ValueError("paper fill price or fee inconsistent with engine")
    if buy:
        risk = round(price*qty + fee(price,qty,"BUY") + fee(price,qty,"SELL"), 2)
        if risk > 2000 or not near(event["total_risk"], risk):
            raise ValueError("full premium plus estimated fees exceeds risk cap or ledger mismatch")
    return observed, quote, tuple(c[k] for k in ("instrument_key","expiry","strike","option_type","lot_size","tick_size"))


def ledger_report(rows):
    groups = defaultdict(list)
    seen = set()
    for raw in rows:
        event = unwrap(raw)
        identity = event["event_id"]
        if not isinstance(identity, str) or not identity or identity in seen:
            raise ValueError("duplicate or invalid ledger event id")
        seen.add(identity)
        revision = event["strategy_revision"]
        if type(revision) is not int or revision < 1:
            raise ValueError("missing strategy revision")
        groups[(event["strategy_id"],revision)].append(event)
    summaries = []
    for (sid, rev), group in sorted(groups.items()):
        by_signal = defaultdict(list)
        for event in group:
            by_signal[event["signal_key"]].append(event)
        pnl, unresolved, invalid, sessions = [], [], [], set()
        for key, events in by_signal.items():
            kinds = Counter(e["event_type"] for e in events)
            if not kinds["ENTRY"] and not kinds["EXIT"]:
                continue
            if not kinds["ENTRY"] == kinds["EXIT"] == kinds["SIGNAL"] == 1:
                unresolved.append(key)
                continue
            try:
                signal = next(e for e in events if e["event_type"]=="SIGNAL")
                entry = next(e for e in events if e["event_type"]=="ENTRY")
                exit_ = next(e for e in events if e["event_type"]=="EXIT")
                a, aq, ac = validate_fill(entry,buy=True)
                b, bq, bc = validate_fill(exit_,buy=False)
                s = stamp(signal["observed_at"])
                sq = stamp(signal["contract"]["quote_timestamp"])
                sc = tuple(signal["contract"][k] for k in ("instrument_key","expiry","strike","option_type","lot_size","tick_size"))
                if (not s < a < b or not sq <= s < aq <= a < bq <= b
                        or not 0 <= (s-sq).total_seconds() <= 20 or not 0 < (a-s).total_seconds() < 600
                        or not ac == bc == sc
                        or a.date()!=b.date() or s.date()!=a.date() or a.date() in sessions
                        or entry["quantity"] != exit_["quantity"] or entry["quantity"] != signal["quantity"]):
                    raise ValueError("noncausal, mismatched or duplicate-session trade")
                if stamp(exit_["entered_at"]) != a or stamp(exit_["entry_quote_at"]) != aq or not near(exit_["entry_price"],entry["price"]):
                    raise ValueError("exit entry reference mismatch")
                planned = min(a + dt.timedelta(minutes=30), dt.datetime.combine(a.date(),dt.time(15,15),IST))
                if stamp(entry["planned_exit_at"]) != planned or stamp(exit_["planned_exit_at"]) != planned:
                    raise ValueError("planned exit timing mismatch")
                stop_price = num(entry["price"])*.75
                if not near(entry["stop_price"],stop_price) or not near(exit_["stop_price"],stop_price):
                    raise ValueError("stop reference mismatch")
                reason = "OBSERVED_PREMIUM_STOP" if num(exit_["price"])<=stop_price else "TIME_EXIT"
                if exit_["reason"] != reason or (reason=="TIME_EXIT" and bq<planned):
                    raise ValueError("exit reason or timing mismatch")
                if not near(exit_["total_risk"],entry["total_risk"]):
                    raise ValueError("exit risk reference mismatch")
                if not near(exit_["total_fees"], num(entry["fees"])+num(exit_["fees"])):
                    raise ValueError("total fees inconsistent")
                net = round((num(exit_["price"])-num(entry["price"]))*entry["quantity"]-num(entry["fees"])-num(exit_["fees"]),2)
                if not near(net,exit_["net_pnl"]):
                    raise ValueError("net P&L inconsistent")
                pnl.append((a, net))
                sessions.add(a.date())
            except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                invalid.append({"signal_key": key,"reason": str(exc)})
        values = [n for _,n in sorted(pnl)]
        equity = high = CAPITAL
        drawdown = 0.0
        for n in values:
            equity += n
            high=max(high,equity)
            drawdown=max(drawdown,(high-equity)/high)
        losses = -sum(x for x in values if x<0)
        wins = sum(x for x in values if x>0)
        count = len(values)
        summaries.append({"strategy_id":sid,"strategy_revision":rev,"verified_closed_paper_pairs":count,
                          "sessions_with_verified_pairs":len(sessions),"unresolved_signal_keys":unresolved,
                          "invalid_pairs":invalid,"event_counts":dict(Counter(e["event_type"] for e in group)),
                          "observed_paper_net_pnl":round(sum(values),2) if values else None,
                          "net_expectancy_per_observed_pair":round(mean(values),2) if values else None,
                          "median_pnl":round(median(values),2) if values else None,
                          "net_win_rate":sum(x>0 for x in values)/count if count else None,
                          "profit_factor":wins/losses if losses else None,
                          "closed_pair_drawdown_fraction_only":drawdown if count else None,
                          "minimum_sample_met":count>=MIN_TRADES,
                          "promotion_status":"NOT_EVALUATED_FOR_PROMOTION"})
    return {"kind":"QUOTE_BACKED_PAPER_LEDGER_AUDIT", "status":"INSUFFICIENT_PROMOTION_EVIDENCE",
            "version":VERSION,"strategies":summaries,"paper_only":True,
            "limitations":["Audited arithmetic of supplied records only; not actual broker fills or candidate backtest.",
                           "Cannot authenticate source, guarantee complete ledger export, certify forward OOS or account equity/intratrade drawdown.",
                           "Missing/unresolved pairs are not zero-P&L. Metrics on valid pairs alone are not full-study performance.",
                           "Promotion requires independent preregistration, complete prospective evidence, regimes, clustered uncertainty and stress review."]}


def json_rows(raw):
    rows = json.loads(raw)
    if not isinstance(rows,list):
        raise ValueError("expected a JSON array of source rows")
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_subparsers(dest="mode",required=True)
    p=modes.add_parser("replay",help="directional-only candidate replay")
    sources=p.add_mutually_exclusive_group(required=True)
    sources.add_argument("--candles-csv",type=Path)
    sources.add_argument("--archive-json",type=Path)
    p.add_argument("--sessions",type=Path,required=True,help="verified regular NSE session dates, one YYYY-MM-DD per line")
    p.add_argument("--source",choices=["upstox","angelone"],help="required asserted provenance for CSV")
    p.add_argument("--oos-start",type=dt.date.fromisoformat,help="optional frozen evaluation start; earlier bars warmup")
    l=modes.add_parser("ledger",help="validate quote-backed existing paper event pairs")
    l.add_argument("--events-json",type=Path,required=True)
    args=parser.parse_args()
    try:
        files={}
        if args.mode=="replay":
            source=args.candles_csv or args.archive_json
            files["input"]=source.read_bytes()
            files["sessions"]=args.sessions.read_bytes()
            text=files["input"].decode("utf-8-sig")
            if args.candles_csv and not args.source:
                raise ValueError("CSV requires --source declaring verified NIFTY provider")
            bars=(parse_archive(json_rows(text)) if args.archive_json else
                  [make_bar(r) for r in csv.DictReader(io.StringIO(text))])
            report=directional_report(bars,parse_sessions(files["sessions"].decode("utf-8-sig")),
                                      archive=bool(args.archive_json),oos_start=args.oos_start)
            report["asserted_source"]=args.source if args.candles_csv else "existing prospective archive"
        else:
            files["input"]=args.events_json.read_bytes()
            report=ledger_report(json_rows(files["input"].decode("utf-8-sig")))
        report["input_sha256"]={name:hashlib.sha256(raw).hexdigest() for name,raw in files.items()}
        print(json.dumps(report,indent=2,allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError) as exc:
        parser.exit(2,f"Research input rejected: {exc}\n")


if __name__=="__main__":
    main()
