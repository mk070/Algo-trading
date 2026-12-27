"""Read-only completed-session comparison. No paper ledger or order mutation."""
from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from urllib.parse import quote

from app.engine.calendars import (NSE_TRADING_HOLIDAYS, get_expected_trading_days,
                                  get_last_completed_trading_session, get_session_hours)
from app.fno.engine import (IST, OPEN_TIME, MARKET_CLOSE, ENTRY_CUTOFF, _normalize_candles,
                            evaluate_rule, required_time, validate_contract, size_one_lot,
                            executable_price, option_fees, FEE_MODEL_DATE, FEE_SOURCE)
from app.fno.provider import UNDERLYING_KEY, _expected_slots, _normalized_candles, fno_provider, DataUnavailable
from app.fno.research import make_bar, replay_session
from app.fno.archive import ARCHIVE_PREFIX, SAMPLE_VERSION
from app.models import SettingKV
from app.virtual_capital import VIRTUAL_CAPITAL_INR

M15 = dt.timedelta(minutes=15)
RESEARCH_NAMES = {"ORB_RETEST_V1": "Opening-range retest", "EMA_RECLAIM_V1": "EMA reclaim",
                  "FAILED_ORB_V1": "Failed opening-range breakout"}


def _quote_sample(rows, day, slot):
    """Accept only archived contemporaneous observations in their declared slot."""
    sample = rows.get((day.isoformat(), slot))
    if not isinstance(sample, dict):
        return None
    try:
        start = dt.datetime.combine(day, OPEN_TIME, IST) + slot * M15
        observed = required_time(sample["observed_at"])
        if (sample.get("version") != SAMPLE_VERSION or sample.get("kind") != "prospective_sampled_top_of_book"
                or sample.get("source") != "upstox" or sample.get("underlying") != "NIFTY"
                or sample.get("session_date") != day.isoformat() or sample.get("slot_index") != slot
                or required_time(sample["slot_start"]) != start
                or required_time(sample["slot_end"]) != start + M15
                or not start + M15 <= observed < start + 2*M15
                or not isinstance(sample.get("contracts"), list)):
            return None
        if observed.astimezone(IST).date() != day or observed.astimezone(IST).time() >= MARKET_CLOSE:
            return None
        return sample, observed
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _option_trial(samples, day, slot, direction, signal_close, outcome_close):
    """Fixed 30-min sampled premium experiment, not the live exit/stop engine."""
    entry = _quote_sample(samples, day, slot)
    if not entry:
        return {"status": "NO_ENTRY_QUOTE"}
    sample, at = entry
    if at.astimezone(IST).time() >= ENTRY_CUTOFF:
        return {"status": "ENTRY_AFTER_CUTOFF"}
    # Reconcile historical and archived underlying candle identity/close.
    try:
        candle = make_bar(sample["completed_underlying_candle"])
        if candle.start != dt.datetime.combine(day, OPEN_TIME, IST) + slot*M15 or abs(candle.close-signal_close) > .01:
            return {"status": "UNDERLYING_MISMATCH"}
    except (KeyError, ValueError, TypeError):
        return {"status": "UNDERLYING_MISMATCH"}
    kind = "CE" if direction == "BULLISH" else "PE"
    candidates = [c for c in sample["contracts"] if isinstance(c, dict) and c.get("option_type") == kind]
    if len(candidates) != 1:
        return {"status": "INVALID_ENTRY_PAIR"}
    contract, reason = validate_contract(candidates[0], at)
    if not contract:
        return {"status": reason}
    if required_time(contract["quote_timestamp"]) < candle.end:
        return {"status": "ENTRY_QUOTE_PRECEDES_SIGNAL"}
    try:
        spot = float(sample["spot"])
        if not spot > 0 or abs(contract["strike"]-spot)/spot > .0025:
            return {"status": "NOT_NEAR_ATM"}
    except (KeyError, ValueError, TypeError, OverflowError):
        return {"status": "INVALID_SPOT"}
    size = size_one_lot(contract)
    if size["status"] != "SIGNAL":
        return {"status": size["reason"]}
    # Never substitute a different strike or expiry if the sampled pair rotates.
    out = _quote_sample(samples, day, slot+2)
    if not out:
        return {"status": "UNRESOLVED_EXIT_QUOTE"}
    exit_sample, exit_at = out
    if exit_at <= at:
        return {"status": "UNRESOLVED_EXIT_QUOTE"}
    try:
        exit_candle = make_bar(exit_sample["completed_underlying_candle"])
        if exit_candle.start != dt.datetime.combine(day, OPEN_TIME, IST) + (slot+2)*M15 or abs(exit_candle.close-outcome_close) > .01:
            return {"status": "UNRESOLVED_EXIT_UNDERLYING_MISMATCH"}
    except (KeyError, ValueError, TypeError):
        return {"status": "UNRESOLVED_EXIT_UNDERLYING_MISMATCH"}
    matches = [c for c in exit_sample["contracts"] if isinstance(c, dict) and c.get("instrument_key") == contract["instrument_key"]]
    if len(matches) != 1:
        return {"status": "UNRESOLVED_CONTRACT_ROTATED"}
    qty = size["quantity"]
    close, _ = validate_contract(matches[0], exit_at, for_entry=False, quantity=qty)
    if not close or required_time(close["quote_timestamp"]) < exit_candle.end or any(close[k] != contract[k] for k in ("lot_size", "tick_size", "expiry", "strike", "option_type")):
        return {"status": "UNRESOLVED_EXIT_CONTRACT"}
    enter = size["estimated_entry"]
    price = executable_price(close["bid"], close["tick_size"], "SELL")
    if price is None:
        return {"status": "UNRESOLVED_EXIT_PRICE"}
    fees = round(option_fees(enter, qty, "BUY") + option_fees(price, qty, "SELL"), 2)
    return {"status": "CLOSED_SAMPLE", "instrument_key": contract["instrument_key"], "expiry": contract["expiry"],
            "strike": contract["strike"], "lot_size": qty, "entry_at": at.isoformat(), "exit_at": exit_at.isoformat(),
            "observed_ask": contract["ask"], "observed_bid": close["bid"], "entry_price": enter, "exit_price": price,
            "fees": fees, "net_pnl": round((price-enter)*qty-fees, 2)}


def compare_candles(by_time, sessions, first, definitions, samples):
    """Compare the first signal per session on a shared, contiguous 100-bar warmup."""
    grouped = defaultdict(list)
    for t, row in sorted(by_time.items()):
        grouped[t.astimezone(IST).date()].append(row)
    strategies = {d["strategy_id"]: {"strategy_id": d["strategy_id"], "name": d["name"],
                  "kind": "CURRENT_RULE", "revision": d["revision"], "enabled": d["enabled"],
                  "parameters": d["parameters"], "events": []} for d in definitions}
    strategies.update({sid: {"strategy_id": sid, "name": name, "kind": "RESEARCH_ONLY", "events": []}
                       for sid, name in RESEARCH_NAMES.items()})
    evaluated, missing, warmup, history = [], [], [], []
    for day in sessions:
        rows = grouped[day]
        expected = [dt.datetime.combine(day, OPEN_TIME, IST) + i*M15 for i in range(25)]
        if ([required_time(r["timestamp"]) for r in rows] != expected
                or get_session_hours("IN", day)[:2] != (OPEN_TIME, MARKET_CLOSE)):
            if day >= first:
                missing.append(day.isoformat())
            history = []
            continue
        if len(history) < 100:
            if day >= first:
                warmup.append(day.isoformat())
        elif day >= first:
            evaluated.append(day.isoformat())
            triggers = {}
            for j, row in enumerate(rows):
                observed = expected[j] + M15
                if observed.time() >= ENTRY_CUTOFF:
                    break
                candles, _ = _normalize_candles({"completed_candles": history + rows[:j+1]}, observed)
                if not candles:
                    continue
                for d in definitions:
                    sid = d["strategy_id"]
                    if sid not in triggers:
                        direction, _ = evaluate_rule(d, candles, day)
                        if direction:
                            triggers[sid] = (j, direction)
            for sid, (j, direction) in replay_session([make_bar(r) for r in history], [make_bar(r) for r in rows]).items():
                if sid in RESEARCH_NAMES:
                    triggers[sid] = (j, "BULLISH" if direction == 1 else "BEARISH")
            for sid, (j, direction) in triggers.items():
                delta = (1 if direction == "BULLISH" else -1) * (rows[j+2]["close"]-rows[j]["close"])
                strategies[sid]["events"].append({"session": day.isoformat(), "trigger_at": (expected[j]+M15).isoformat(),
                  "direction": direction, "underlying_close": rows[j]["close"], "points_after_30m": round(delta, 4),
                  "sampled_option": _option_trial(samples, day, j, direction, rows[j]["close"], rows[j+2]["close"])})
        history = (history+rows)[-125:]
    for s in strategies.values():
        events = s["events"]
        closed = [e["sampled_option"] for e in events if e["sampled_option"]["status"] == "CLOSED_SAMPLE"]
        unresolved = sum(e["sampled_option"]["status"].startswith("UNRESOLVED") for e in events)
        hits = sum(e["points_after_30m"] > 0 for e in events)
        s.update(trigger_count=len(events), directional_hits=hits,
                 directional_hit_rate=round(100*hits/len(events), 2) if events else None,
                 closed_sample_count=len(closed), unresolved_sample_count=unresolved,
                 closed_sample_net_pnl=round(sum(e["net_pnl"] for e in closed),2) if closed else None,
                 closed_sample_fees=round(sum(e["fees"] for e in closed),2) if closed else None,
                 closed_sample_win_rate=round(100*sum(e["net_pnl"]>0 for e in closed)/len(closed),2) if closed else None,
                 option_profit_validated=False)
    return {"evaluated_sessions": evaluated, "missing_sessions": missing, "warmup_sessions": warmup,
            "strategies": list(strategies.values())}


def historical_comparison(db, now, definitions, days=14):
    latest = get_last_completed_trading_session("IN", now)
    first = latest - dt.timedelta(days=days-1)
    warm = first - dt.timedelta(days=10)
    base = {"status": "DATA_UNAVAILABLE", "source": "Upstox NIFTY 15m historical candles",
            "start_date": first.isoformat(), "end_date": latest.isoformat(), "archive_samples": None,
            "virtual_capital": VIRTUAL_CAPITAL_INR, "fee_model_date": FEE_MODEL_DATE, "fee_source": FEE_SOURCE,
            "evaluated_sessions": [], "missing_sessions": [], "warmup_sessions": [], "strategies": [],
            "option_profit_validated": False, "mode": "DIRECTIONAL_AND_SAMPLED_30M_OPTION_TRIAL"}
    if not all(any(d.year == year for d in NSE_TRADING_HOLIDAYS) for year in range(warm.year,latest.year+1)):
        return {**base, "reason": "Exchange calendar not verified for the requested years."}
    if not 5 <= days <= 20:
        raise ValueError("Choose 5–20 calendar days.")
    sessions = get_expected_trading_days("IN", warm, latest)
    slots = set(_expected_slots(warm, latest, dt.datetime.combine(latest, MARKET_CLOSE, IST)))
    try:
        data = fno_provider._get(f"/v3/historical-candle/{quote(UNDERLYING_KEY,safe='')}/minutes/15/{latest}/{warm}")
        if not isinstance(data, dict):
            raise DataUnavailable("INVALID_HISTORY")
        by_time = _normalized_candles(data.get("candles"), slots)
    except DataUnavailable:
        return {**base, "reason": "Verified Upstox historical candles unavailable. No results inferred."}
    samples = {}
    records = db.query(SettingKV.key, SettingKV.value_json).filter(
        SettingKV.key >= ARCHIVE_PREFIX + first.isoformat() + ":",
        SettingKV.key < ARCHIVE_PREFIX + (latest+dt.timedelta(days=1)).isoformat() + ":").limit(20*24).all()
    for key, raw in records:
        try:
            date, slot = key[len(ARCHIVE_PREFIX):].split(":")
            sample = json.loads(raw)
            slot = int(slot)
            if 0 <= slot < 24 and _quote_sample({(date,slot): sample}, dt.date.fromisoformat(date), slot):
                samples[(date,slot)] = sample
        except (ValueError, TypeError):
            continue
    comparison = compare_candles(by_time, sessions, first, definitions, samples)
    return {**base, **comparison, "archive_samples": len(samples),
            "status": "READY" if comparison["evaluated_sessions"] else "DATA_UNAVAILABLE",
            "reason": "Directional hit rate is NOT option win rate. Only exact archived bid/ask pairs produce sampled estimates; not a full strategy P&L or drawdown."}
