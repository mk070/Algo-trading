"""Read-only completed-session comparison. No paper ledger or order mutation."""
from __future__ import annotations

import datetime as dt
import json
import hashlib
import math
from collections import Counter, defaultdict
from dateutil.relativedelta import relativedelta
from urllib.parse import quote

from app.engine.calendars import (NSE_TRADING_HOLIDAYS, get_expected_trading_days,
                                  get_last_completed_continuous_session as get_last_completed_trading_session, get_session_hours)
from app.fno.engine import (IST, OPEN_TIME, MARKET_CLOSE, ENTRY_CUTOFF, _normalize_candles,
                            evaluate_rule, required_time, validate_contract, size_one_lot,
                            executable_price, option_fees, FEE_MODEL_DATE, FEE_SOURCE, MAX_PREMIUM_RISK)
from app.fno.provider import UNDERLYING_KEY, _expected_slots, _normalized_candles, fno_provider, DataUnavailable
from app.fno.research import (make_bar, replay_session, research_parameters, RESEARCH_PARAMETER_SPECS,
                              validate_research_parameters)
from app.fno.strategy_rules import validate_parameters
from app.fno.archive import ARCHIVE_PREFIX, SAMPLE_VERSION
from app.models import SettingKV
from app.virtual_capital import VIRTUAL_CAPITAL_INR

M15 = dt.timedelta(minutes=15)
MAX_RESEARCH_DAYS = 90
HISTORY_CHUNK_DAYS = 30
RESEARCH_NAMES = {"ORB_RETEST_V1": "Opening-range retest", "EMA_RECLAIM_V1": "EMA reclaim",
                  "FAILED_ORB_V1": "Failed opening-range breakout",
                  "TREND_ORB_V1": "Morning breakout with trend and extension filters",
                  "REGIME_ORB_V1": "Opening range by regime (continuation or reversal)"}


DRAFT_VERSION = "fno-historical-draft-v1"


def research_catalog():
    return [{"strategy_id": sid, "name": name, "kind": "RESEARCH_ONLY",
             "parameters": research_parameters(sid), "parameter_specs": RESEARCH_PARAMETER_SPECS[sid],
             "revision": 1} for sid, name in RESEARCH_NAMES.items()]


def prepare_draft(definitions, strategy_id, parameters, baseline_revision):
    """Resolve from trusted definitions; never use a client-supplied template or name."""
    if strategy_id in RESEARCH_NAMES:
        baseline = {"strategy_id": strategy_id, "name": RESEARCH_NAMES[strategy_id], "revision": 1,
                    "parameters": research_parameters(strategy_id)}
        values = validate_research_parameters(strategy_id, parameters)
    else:
        baseline = next((d for d in definitions if d["strategy_id"] == strategy_id), None)
        if baseline is None:
            raise ValueError("Unknown strategy.")
        values = validate_parameters(baseline["template"], parameters)
    if type(baseline_revision) is not int or baseline_revision != baseline["revision"]:
        raise ValueError("Baseline changed. Reopen the strategy and edit its current parameters.")
    if values == baseline["parameters"]:
        raise ValueError("Change at least one parameter to compare a draft.")
    payload = {"version": DRAFT_VERSION, "baseline_id": strategy_id, "baseline_revision": baseline_revision,
               "baseline_parameters": baseline["parameters"], "parameters": values}
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    draft = {**payload, "strategy_id": "DRAFT_" + fingerprint, "name": baseline["name"] + " - research draft",
             "draft_fingerprint": fingerprint, "kind": "RESEARCH_DRAFT", "events": []}
    if "template" in baseline:
        draft["template"] = baseline["template"]
    return draft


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
        if not math.isfinite(spot) or not spot > 0 or abs(contract["strike"]-spot)/spot > .0025:
            return {"status": "NOT_NEAR_ATM"}
    except (KeyError, ValueError, TypeError, OverflowError):
        return {"status": "INVALID_SPOT"}
    size = size_one_lot(contract)
    if size["status"] != "SIGNAL":
        return {"status": size["reason"], "required_capital": size.get("total_risk")}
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
    # Charge two extra ticks per side on every pair, retaining all losses.
    penalty = 2 * contract["tick_size"]
    buy, sell = round(enter + penalty, 8), max(0, round(price - penalty, 8))
    stressed = None
    if sell > 0:
        stressed = round((sell-buy)*qty - option_fees(buy, qty, "BUY") - option_fees(sell, qty, "SELL"), 2)
    return {"status": "CLOSED_SAMPLE", "two_tick_stress_net": stressed, "instrument_key": contract["instrument_key"], "expiry": contract["expiry"],
            "strike": contract["strike"], "lot_size": qty, "entry_at": at.isoformat(), "exit_at": exit_at.isoformat(),
            "observed_ask": contract["ask"], "observed_bid": close["bid"], "entry_price": enter, "exit_price": price,
            "fees": fees, "net_pnl": round((price-enter)*qty-fees, 2)}


def _execution_summary(trials):
    """Separate missing observations, unaffordable lots and conditional returns."""
    counts = Counter(t["status"] for t in trials)
    rejected = [t["required_capital"] for t in trials if t.get("required_capital") is not None]
    closed = [t for t in trials if t["status"] == "CLOSED_SAMPLE"]
    stress = [t["two_tick_stress_net"] for t in closed]
    stressed_total = round(sum(stress), 2) if stress and None not in stress else None
    if not trials:
        reason = "NO_TRIGGERS"
    elif any(k.startswith("UNRESOLVED") for k in counts):
        reason = "UNRESOLVED_EXITS"
    elif len(rejected) == len(trials):
        reason = "ALL_LOTS_OVER_CAP"
    elif not closed:
        reason = "NO_CLOSED_SAMPLES"
    elif stressed_total is None:
        reason = "UNPRICED_STRESS_EXIT"
    elif stressed_total <= 0:
        reason = "NONPOSITIVE_STRESSED_NET"
    else:
        reason = "FORWARD_EVIDENCE_REQUIRED"
    return dict(execution_diagnostic=reason, trial_counts=dict(counts),
                premium_risk_cap=MAX_PREMIUM_RISK, min_rejected_capital=min(rejected, default=None),
                closed_sample_two_tick_stress_net=stressed_total)


def compare_candles(by_time, sessions, first, definitions, samples, draft=None):
    """Compare the first signal per session on a shared, contiguous 100-bar warmup."""
    grouped = defaultdict(list)
    for t, row in sorted(by_time.items()):
        grouped[t.astimezone(IST).date()].append(row)
    strategies = {d["strategy_id"]: {"strategy_id": d["strategy_id"], "name": d["name"],
                  "kind": "CURRENT_RULE", "revision": d["revision"], "enabled": d["enabled"],
                  "parameters": d["parameters"], "events": []} for d in definitions}
    strategies.update({sid: {"strategy_id": sid, "name": name, "kind": "RESEARCH_ONLY", "revision": 1, "parameters": research_parameters(sid), "events": []}
                       for sid, name in RESEARCH_NAMES.items()})
    if draft:
        strategies[draft["strategy_id"]] = {**draft, "events": []}
    configured = list(definitions) + ([draft] if draft and "template" in draft else [])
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
                for d in configured:
                    sid = d["strategy_id"]
                    if sid not in triggers:
                        direction, _ = evaluate_rule(d, candles, day)
                        if direction:
                            triggers[sid] = (j, direction)
            research_history, research_day = [make_bar(r) for r in history], [make_bar(r) for r in rows]
            for sid, (j, direction) in replay_session(research_history, research_day).items():
                if sid in RESEARCH_NAMES:
                    triggers[sid] = (j, "BULLISH" if direction == 1 else "BEARISH")
            if draft and draft["baseline_id"] in RESEARCH_NAMES:
                variant = replay_session(research_history, research_day, (draft["baseline_id"], draft["parameters"]))
                if draft["baseline_id"] in variant:
                    j, direction = variant[draft["baseline_id"]]
                    triggers[draft["strategy_id"]] = (j, "BULLISH" if direction == 1 else "BEARISH")
            for sid, (j, direction) in triggers.items():
                delta = (1 if direction == "BULLISH" else -1) * (rows[j+2]["close"]-rows[j]["close"])
                strategies[sid]["events"].append({"session": day.isoformat(), "trigger_at": (expected[j]+M15).isoformat(),
                  "direction": direction, "underlying_close": rows[j]["close"], "points_after_30m": round(delta, 4),
                  "sampled_option": _option_trial(samples, day, j, direction, rows[j]["close"], rows[j+2]["close"])})
        history = (history+rows)[-125:]
    # Split by eligible sessions, not trigger counts. Keep the same dates for every strategy.
    early = set(evaluated[:len(evaluated)//2])
    for s in strategies.values():
        events = s["events"]
        closed = [e["sampled_option"] for e in events if e["sampled_option"]["status"] == "CLOSED_SAMPLE"]
        unresolved = sum(e["sampled_option"]["status"].startswith("UNRESOLVED") for e in events)
        hits = sum(e["points_after_30m"] > 0 for e in events)
        halves = []
        for first_half in (True, False):
            moves = [e["points_after_30m"] for e in events if (e["session"] in early) == first_half]
            halves.append({"count": len(moves), "mean_points": round(sum(moves)/len(moves), 2) if moves else None})
        s.update(directional_halves=halves,
                 mean_signed_points=round(sum(e["points_after_30m"] for e in events)/len(events), 2) if events else None,
                 trigger_count=len(events), directional_hits=hits,
                 directional_hit_rate=round(100*hits/len(events), 2) if events else None,
                 closed_sample_count=len(closed), unresolved_sample_count=unresolved,
                 closed_sample_net_pnl=round(sum(e["net_pnl"] for e in closed),2) if closed else None,
                 closed_sample_expectancy=round(sum(e["net_pnl"] for e in closed)/len(closed), 2) if closed else None,
                 **_execution_summary([e["sampled_option"] for e in events]),
                 closed_sample_fees=round(sum(e["fees"] for e in closed),2) if closed else None,
                 closed_sample_win_rate=round(100*sum(e["net_pnl"]>0 for e in closed)/len(closed),2) if closed else None,
                 option_profit_validated=False)
    return {"evaluated_sessions": evaluated, "missing_sessions": missing, "warmup_sessions": warmup,
            "strategies": list(strategies.values())}


def load_index_window(warm, latest):
    """Read only NIFTY index candles, including the warm-up period."""
    if not 0 <= (latest - warm).days < MAX_RESEARCH_DAYS + 10:
        raise ValueError("History request outside the study window")
    # Upstox V3 allows at most a month of 15-minute history per request.
    # Bound the request to 90 evaluation + 10 warm-up calendar days (max four).
    by_time = {}
    cursor = warm
    attempted = 0
    failed_from = None
    while cursor <= latest:
        end = min(latest, cursor+dt.timedelta(days=HISTORY_CHUNK_DAYS-1), cursor+relativedelta(months=1)-dt.timedelta(days=1))
        slots = set(_expected_slots(cursor, end, dt.datetime.combine(end, MARKET_CLOSE, IST)))
        attempted += 1
        try:
            data = fno_provider._get(f"/v3/historical-candle/{quote(UNDERLYING_KEY,safe='')}/minutes/15/{end}/{cursor}")
            if not isinstance(data, dict):
                raise DataUnavailable("INVALID_HISTORY")
            by_time.update(_normalized_candles(data.get("candles"), slots))
        except DataUnavailable:
            # Fail closed from this point: do not keep requesting after a provider error.
            failed_from = cursor.isoformat()
            break
        cursor = end+dt.timedelta(days=1)
    return by_time, attempted, failed_from


def historical_comparison(db, now, definitions, days=14, draft=None):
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
    if not 5 <= days <= MAX_RESEARCH_DAYS:
        raise ValueError("Choose 5–90 calendar days.")
    sessions = get_expected_trading_days("IN", warm, latest)
    by_time, attempted, failed_from = load_index_window(warm, latest)
    base.update(history_requests=attempted, history_unavailable_from=failed_from)
    if not by_time:
        return {**base, "reason": "Verified Upstox historical candles unavailable. No results inferred."}
    samples = {}
    records = db.query(SettingKV.key, SettingKV.value_json).filter(
        SettingKV.key >= ARCHIVE_PREFIX + first.isoformat() + ":",
        SettingKV.key < ARCHIVE_PREFIX + (latest+dt.timedelta(days=1)).isoformat() + ":").limit(days*24).all()
    # Rows are detached key/JSON values. Return the pool slot before CPU-heavy
    # comparison. A report route can reopen its session for the aggregate write.
    db.close()
    for key, raw in records:
        try:
            date, slot = key[len(ARCHIVE_PREFIX):].split(":")
            sample = json.loads(raw)
            slot = int(slot)
            if 0 <= slot < 24 and _quote_sample({(date,slot): sample}, dt.date.fromisoformat(date), slot):
                samples[(date,slot)] = sample
        except (ValueError, TypeError):
            continue
    comparison = compare_candles(by_time, sessions, first, definitions, samples, draft=draft)
    return {**base, **comparison, "archive_samples": len(samples),
            "status": "READY" if comparison["evaluated_sessions"] else "DATA_UNAVAILABLE",
            "reason": ("Historical coverage incomplete after a provider error. " if failed_from else "") + "Directional hit rate is NOT option win rate. Only exact archived bid/ask pairs produce sampled estimates; not a full strategy P&L or drawdown."}
