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

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
MIN15 = dt.timedelta(minutes=15)
OPEN = dt.time(9, 15)
ENTRY_CUTOFF = dt.time(14, 30)
VERSION = "fno-strategist-research-v1"
NAMES = ("ORB_RETEST_V1", "EMA_RECLAIM_V1", "FAILED_ORB_V1", "CONTROL_ORB", "CONTROL_EMA50")
CAPITAL = 20000.0
MIN_TRADES = 150


def stamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp requires explicit timezone")
    out = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if out.tzinfo is None or out.utcoffset() is None:
        raise ValueError("timestamp requires explicit timezone")
    return out.astimezone(IST)


def num(value):
    if isinstance(value, bool):
        raise ValueError("boolean is not a number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite numeric input")
    return result


@dataclass(frozen=True)
class Bar:
    start: dt.datetime
    open: float
    high: float
    low: float
    close: float

    @property
    def end(self):
        return self.start + MIN15


def make_bar(row):
    t = stamp(row["timestamp"])
    op, hi, lo, cl = (num(row[k]) for k in ("open", "high", "low", "close"))
    if not (OPEN <= t.time() < dt.time(15, 30)) or t.minute % 15 or t.second or t.microsecond:
        raise ValueError("candle is not an aligned regular-session 15-minute start")
    if min(op, hi, lo, cl) <= 0 or lo > min(op, cl) or hi < max(op, cl):
        raise ValueError("invalid OHLC")
    return Bar(t, op, hi, lo, cl)


def unwrap(row):
    if not isinstance(row, dict):
        raise ValueError("expected JSON object")
    if "value_json" in row:
        row = row["value_json"]
        row = json.loads(row) if isinstance(row, str) else row
    if not isinstance(row, dict):
        raise ValueError("invalid row")
    return row


def parse_archive(rows):
    result = []
    for raw in rows:
        row = unwrap(raw)
        if (row.get("version") != "upstox-nifty-atm-15m-slot-v1"
                or row.get("kind") != "prospective_sampled_top_of_book"
                or row.get("source") != "upstox" or row.get("underlying") != "NIFTY"
                or row.get("underlying_candle_source") not in {"upstox", "angelone"}):
            raise ValueError("unsupported archive provenance")
        bar = make_bar(row["completed_underlying_candle"])
        slot = int((bar.start - dt.datetime.combine(bar.start.date(), OPEN, IST)) / MIN15)
        if (slot != row.get("slot_index") or not 0 <= slot < 24
                or row.get("session_date") != bar.start.date().isoformat()
                or stamp(row["slot_start"]) != bar.start or stamp(row["slot_end"]) != bar.end
                or stamp(row["observed_at"]) < bar.end):
            raise ValueError("archive slot mismatch or incomplete candle")
        result.append(bar)
    return result


def parse_sessions(raw):
    dates = [dt.date.fromisoformat(s.strip()) for s in raw.splitlines() if s.strip()]
    if not dates or dates != sorted(set(dates)):
        raise ValueError("verified session calendar must be sorted, unique and nonempty")
    return dates


def indicators(bars):
    e20, e50, atr = [], [], []
    tr = []
    for i, b in enumerate(bars):
        tr.append(max(b.high - b.low, abs(b.high - bars[i-1].close), abs(b.low - bars[i-1].close)) if i else b.high - b.low)
        for period, series in ((20, e20), (50, e50)):
            if i + 1 < period:
                series.append(None)
            elif i + 1 == period:
                series.append(mean(c.close for c in bars[:period]))
            else:
                series.append(series[-1] + 2 * (b.close - series[-1]) / (period + 1))
        atr.append(mean(tr[-14:]) if i >= 13 else None)
    return e20, e50, atr


def replay_session(history, day):
    """First qualifying directional event per strategy, prior closed bars only.

    Multi-stage patterns consider only the first provisional breach per session,
    even on failure. Returns trigger indices/directions, no execution assumption.
    """
    bars = history + day
    e20, e50, atr = indicators(bars)
    result, offset = {}, len(history)
    high, low = max(b.high for b in day[:2]), min(b.low for b in day[:2])
    retest, failed = None, None
    for j, b in enumerate(day):
        i = offset + j
        if j < 2 or i < 99 or b.end.time() >= ENTRY_CUTOFF:
            continue
        a = atr[i-1]
        if not a or a <= 0:
            continue
        prior = bars[i-1]

        def emit(name, direction):
            if name not in result:
                result[name] = (j, direction)

        # Comparator reproduces current plain ORB / EMA breakout mechanics,
        # constrained to the same >=100-bar research eligibility.
        if prior.close <= high < b.close:
            emit("CONTROL_ORB", 1)
        elif prior.close >= low > b.close:
            emit("CONTROL_ORB", -1)
        exact = indicators(bars[i-99:i+1])[1][-1]
        if b.close > max(c.high for c in bars[i-20:i]) and b.close > exact:
            emit("CONTROL_EMA50", 1)
        elif b.close < min(c.low for c in bars[i-20:i]) and b.close < exact:
            emit("CONTROL_EMA50", -1)

        if retest is None:
            if b.close > high + .10*a or b.close < low - .10*a:
                d = 1 if b.close > high + .10*a else -1
                retest = (d, j, a, None)
        elif retest is not False:
            d, first, frozen, r = retest
            level = high if d == 1 else low
            if r is not None:
                if j == r + 1 and (b.close > day[r].high if d == 1 else b.close < day[r].low):
                    emit("ORB_RETEST_V1", d)
                retest = False
            elif j > first + 2 or d * (b.close - level) < 0:
                retest = False
            elif abs((b.low if d == 1 else b.high) - level) <= .15*frozen and d*(b.close-level) > 0:
                retest = (d, first, frozen, j)

        # Each of the prior bars references its own completed EMA; the
        # tolerance uses ATR as of i-1, never confirmation-bar range.
        for d in (1, -1):
            separated = d * (e20[i-1] - e50[i-1]) > 0 and d * (e50[i-1] - e50[i-5]) > 0
            trend = all(d * (bars[k].close - e50[k]) > 0 for k in range(i-3, i))
            touched = any(abs((bars[k].low if d == 1 else bars[k].high) - e20[k]) <= .15*a for k in range(i-3, i))
            confirm = (d*(b.close - (prior.high if d == 1 else prior.low)) > 0
                       and d*(b.close-e20[i]) > 0 and d*(e20[i]-e50[i]) > 0)
            if separated and trend and touched and confirm:
                emit("EMA_RECLAIM_V1", d)

        if failed is None and abs(e20[i-1]-e50[i-1]) <= .5*a and high-low <= 1.5*a:
            upper, lower = b.high > high + .10*a, b.low < low - .10*a
            if upper and lower:
                failed = False
            elif upper or lower:
                failed = ((-1 if upper else 1), j) if low < b.close < high else False
        elif failed is not None and failed is not False:
            d, first = failed
            if j == first+1 and low < b.close < high and d*(b.close-day[first].close)>0:
                emit("FAILED_ORB_V1", d)
            failed = False
    return result


def directional_report(bars, sessions, *, archive=False, oos_start=None):
    """Calendar is an explicit external input; never infer holidays from gaps."""
    grouped = defaultdict(list)
    allowed = set(sessions)
    seen = set()
    for b in bars:
        if b.start.date() not in allowed:
            raise ValueError("candle outside supplied verified session calendar")
        if b.start in seen:
            raise ValueError("duplicate candle timestamp")
        seen.add(b.start)
        grouped[b.start.date()].append(b)
    expected_count = 24 if archive else 25
    missing, warmup, evaluated, history = [], [], [], []
    results = {name: [] for name in NAMES}
    for session in sessions:
        day = sorted(grouped[session], key=lambda b: b.start)
        expected = [dt.datetime.combine(session, OPEN, IST) + i*MIN15 for i in range(expected_count)]
        if [b.start for b in day] != expected:
            missing.append(session.isoformat())
            history = []
            continue
        # All candidates and comparisons share full 100-bar warmup BEFORE
        # this day. Prior incomplete session invalidates subsequent warmup.
        if len(history) < 100:
            warmup.append(session.isoformat())
            history += day
            continue
        if oos_start is None or session >= oos_start:
            evaluated.append(session.isoformat())
            for name, (j, direction) in replay_session(history, day).items():
                later = day[j+2] if j+2 < len(day) else None
                delta = None if later is None else direction * (later.close-day[j].close)
                results[name].append({"session": session.isoformat(), "trigger_bar_end": day[j].end.isoformat(),
                                      "direction": "BULLISH" if direction == 1 else "BEARISH",
                                      "underlying_points_after_two_bars": delta})
        # Fixed window of last 125 bars gives deterministic EMA seeding;
        # no recursive future leakage. Documented versioned convention.
        history = (history + day)[-125:]
    summaries = {}
    for name, events in results.items():
        observed = [e["underlying_points_after_two_bars"] for e in events if e["underlying_points_after_two_bars"] is not None]
        summaries[name] = {"candidate_count": len(events), "no_candidate_sessions": len(evaluated)-len(events),
                           "directional_hits": sum(x>0 for x in observed),
                           "directional_false_or_flat": sum(x<=0 for x in observed),
                           "missing_directional_outcome": len(events)-len(observed), "events": events}
    return {"kind": "UNDERLYING_DIRECTIONAL_REPLAY_ONLY", "version": VERSION,
            "qualified_for_option_profit_evidence": False, "option_pnl": None,
            "option_win_rate": None, "status": "INSUFFICIENT_OPTION_EVIDENCE",
            "calendar_sessions": len(sessions), "session_slots_required": expected_count,
            "missing_or_partial_sessions": missing, "warmup_sessions": warmup,
            "evaluated_sessions": evaluated, "strategies": summaries,
            "oos_start_declared": oos_start.isoformat() if oos_start else None,
            "limitations": ["The two-bar outcome is underlying movement, NOT an option fill or win.",
                            "Archive contains a 24-slot prefix, not the final bar or held-contract quotes.",
                            "A declared OOS date is not proof of preregistration."]}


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
