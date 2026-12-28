"""Offline, owner-private diagnostics for the frozen F&O paper study.

No provider requests, DB connections, strategy changes, orders or file writes.
Inputs are complete owner-authorized JSON exports; output is aggregate counts.
Archive economics are observed feasibility, never hypothetical fills or P&L.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from scripts.fno_readiness import _valid_archive, _matched_signal
from scripts.fno_strategist import ledger_report, near
from app.fno.engine import (IST, OPEN_TIME, ENTRY_CUTOFF, MARKET_CLOSE,
                            MAX_PREMIUM_RISK, ATM_TOLERANCE_FRACTION, PENDING_MINUTES,
                            executable_price, option_fees, validate_contract, size_one_lot)
from app.fno.research import stamp, num, unwrap, CAPITAL
from app.engine.calendars import NSE_TRADING_HOLIDAYS, get_expected_trading_days, get_session_hours, get_last_completed_continuous_session
from app.fno.strategy_rules import default_definitions

SLOTS = 24
EVENTS = {"SIGNAL", "REJECTED", "ENTRY", "EXIT", "CANCEL", "REVIEW_REQUIRED"}
DEFINITIONS = {d["strategy_id"]: d for d in default_definitions()}


def _calendar(start, through, as_of):
    if not isinstance(start, dt.date) or not isinstance(through, dt.date) or through < start:
        raise ValueError("invalid inclusive date range")
    years = {d.year for d in NSE_TRADING_HOLIDAYS}
    if not set(range(start.year, through.year + 1)) <= years:
        raise ValueError("unknown calendar years")
    if through > get_last_completed_continuous_session("IN", as_of):
        raise ValueError("cutoff is not a completed session")
    return [d for d in get_expected_trading_days("IN", start, through)
            if d.weekday() < 5 and get_session_hours("IN", d)[:2] == (OPEN_TIME, MARKET_CLOSE)]


def _money_summary(values):
    return {"min": min(values), "median": round(median(values), 2), "max": max(values)} if values else None


def _slot_archive(archive, sessions):
    by_day = defaultdict(dict)
    duplicate_slots = set()
    invalid = 0
    allowed = set(sessions)
    for raw in archive:
        try:
            day, slot, bar, row = _valid_archive(raw)
            if day not in allowed or ("key" in raw and raw["key"] != f"fno_paper:v1:sample:{day}:{slot:02d}"):
                raise ValueError("out-of-period or mismatched immutable archive key")
            identity = (day, slot)
            if identity in duplicate_slots or slot in by_day[day]:
                duplicate_slots.add(identity)
                by_day[day].pop(slot, None)  # ambiguous evidence is excluded, never cherry-picked
            else:
                by_day[day][slot] = (bar, row)
        except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
            invalid += 1
    return by_day, invalid, len(duplicate_slots)


def _economics(by_day, sessions):
    counts = Counter()
    invalid_eligibility = Counter()
    costs = []
    daily = []
    for day in sessions:
        dc = Counter()
        for _, row in by_day[day].values():
            at = stamp(row["observed_at"])
            if at.time() >= ENTRY_CUTOFF:
                dc["exit_observation_slots"] += 1
                continue
            dc["pre_entry_cutoff_slots"] += 1
            for c in row["contracts"]:
                dc["contracts_observed_before_entry_cutoff"] += 1
                # Preserve explicit affordability independently of trading gates.
                qty, tick = int(num(c["lot_size"])), num(c["tick_size"])
                px = executable_price(c["ask"], tick, "BUY")
                if px is None:
                    invalid_eligibility["NO_EXECUTABLE_ASK"] += 1
                    continue
                risk = round(px * qty + option_fees(px, qty, "BUY") + option_fees(px, qty, "SELL"), 2)
                costs.append(risk)
                if risk <= MAX_PREMIUM_RISK:
                    dc["within_cap_price_only"] += 1
                else:
                    dc["above_cap_price_only"] += 1
                if abs(num(c["strike"]) - num(row["spot"])) / num(row["spot"]) > ATM_TOLERANCE_FRACTION:
                    invalid_eligibility["OUTSIDE_ATM_TOLERANCE"] += 1
                    continue
                verified, reason = validate_contract(c, at)
                if verified is None:
                    invalid_eligibility[reason] += 1
                    continue
                dc["passes_observed_liquidity_and_metadata"] += 1
                if size_one_lot(verified, CAPITAL)["status"] == "SIGNAL":
                    dc["passes_all_observed_entry_quote_gates_at_initial_cash"] += 1
                else:
                    invalid_eligibility["ONE_LOT_RISK_CAP"] += 1
        counts.update(dc)
        daily.append({"session_date": day.isoformat(), "verified_slots": len(by_day[day]), "eligible_slots": SLOTS,
                      "pre_entry_cutoff_slots": dc["pre_entry_cutoff_slots"],
                      "observed_contracts_passing_all_entry_quote_gates": dc["passes_all_observed_entry_quote_gates_at_initial_cash"]})
    return {"counts": {key: counts[key] for key in ("pre_entry_cutoff_slots", "exit_observation_slots",
              "contracts_observed_before_entry_cutoff", "within_cap_price_only", "above_cap_price_only",
              "passes_observed_liquidity_and_metadata", "passes_all_observed_entry_quote_gates_at_initial_cash")},
            "modeled_full_premium_plus_both_fees_inr": _money_summary(costs),
            "observed_gate_reasons": dict(invalid_eligibility), "by_session": daily,
            "scope": "Two actual near-ATM archive candidates per sampled slot; no decision/direction, later-quote fill, expected return or strategy profitability inferred."}


def _event_inventory(events, sessions, as_of):
    allowed = set(sessions)
    by_key = defaultdict(list)
    duplicate = set()
    invalid = 0
    seen = set()
    for raw in events:
        try:
            e = unwrap(raw)
            sid, kind, key = e["strategy_id"], e["event_type"], e["signal_key"]
            d = DEFINITIONS[sid]
            day = dt.date.fromisoformat(e["session_date"])
            observed = stamp(e["observed_at"])
            expected = hashlib.sha256(f"fno-paper-v1|{sid}|{kind}|{key}".encode()).hexdigest()
            if (kind not in EVENTS or not isinstance(key, str) or not key or day not in allowed or observed > as_of
                    or type(e["strategy_revision"]) is not int or e["strategy_revision"] != d["revision"]
                    or e["strategy_template"] != d["template"] or e["strategy_parameters"] != d["parameters"]
                    or e["event_id"] != expected or ("key" in raw and raw["key"] != "fno_paper:v1:event:" + expected)
                    or observed.date() < day or (kind not in {"CANCEL", "REVIEW_REQUIRED"} and observed.date() != day)
                    or (kind in {"SIGNAL", "REJECTED"} and not dt.time(9,30) <= observed.time() < ENTRY_CUTOFF)):
                raise ValueError("out-of-period, mixed revision, or identity mismatch")
            if expected in seen:
                duplicate.add((sid, key))
            seen.add(expected)
            by_key[(sid, key)].append(e)
        except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
            invalid += 1
    return by_key, duplicate, invalid


def _attempt_inventory(attempts, sessions, as_of):
    if attempts is None:
        return None, {}, 0
    allowed = set(sessions)
    valid = {}
    duplicate = set()
    bad = 0
    for raw in attempts:
        try:
            row = unwrap(raw)
            started, finished = stamp(row["started_at"]), stamp(row["finished_at"])
            day = dt.date.fromisoformat(row["session_date"])
            key = f"fno_paper:v1:attempt:{day}:{started.astimezone(dt.timezone.utc).strftime('%H%M%S.%fZ')}"
            if (day not in allowed or started.date() != day or not started <= finished <= as_of
                    or ("key" in raw and raw["key"] != key)):
                raise ValueError("invalid attempt")
            if key in valid or key in duplicate:
                duplicate.add(key)
                valid.pop(key, None)
                raise ValueError("ambiguous duplicate attempt")
            observed = stamp(row["observation_at"]) if row.get("observation_at") else None
            if observed is not None and not started <= observed <= finished:
                raise ValueError("attempt observation outside request interval")
            valid[key] = (started, finished, observed, row)
        except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
            bad += 1
    clocks = {v[2] for v in valid.values() if v[2] is not None}
    return {"recorded_attempts": len(valid), "completed_evaluations": sum(v[3].get("completed_evaluation") is True for v in valid.values()),
            "invalid_or_duplicate_attempts": bad, "distinct_attempt_observations": len(clocks),
            "scope": "Audits alone do not prove every invocation, held-contract quote, or actual fill."}, valid, bad


def _outcomes(by_key, duplicate, invalid, by_day, attempts, as_of):
    counts = Counter()
    reject_amounts = []
    lag = []
    valid_intervals = []
    unclosed = 0
    ambiguous = 0
    candidate_days = Counter()
    for (sid, key), rows in by_key.items():
        kinds = Counter(e["event_type"] for e in rows)
        if kinds["SIGNAL"] or kinds["REJECTED"]:
            for e in rows:
                if e["event_type"] in {"SIGNAL", "REJECTED"}:
                    candidate_days[(sid, e["session_date"])] += 1
        counts.update(kinds)
        if (sid, key) in duplicate or any(v > 1 for v in kinds.values()) or (kinds["REJECTED"] and len(rows) != 1):
            ambiguous += 1
            continue
        if kinds["REJECTED"]:
            r = rows[0]
            if r.get("contract") and _matched_signal(r, by_day):
                counts["REJECTED_EXACT_ARCHIVE_MATCH"] += 1
                if r.get("reason") == "ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP":
                    try:
                        quote, why = validate_contract(r["contract"], stamp(r["observed_at"]))
                        if not quote:
                            raise ValueError(why)
                        s = size_one_lot(quote, CAPITAL)
                        if (s["status"] == "REJECTED" and r["quantity"] == s["quantity"]
                                and near(r["price"], s["estimated_entry"]) and near(r["fees"], s["estimated_cost"])
                                and near(r["total_risk"], s["total_risk"])):
                            counts["REJECTED_CAP_ARITHMETIC_VERIFIED"] += 1
                            reject_amounts.append(s["total_risk"])
                        else:
                            counts["REJECTED_CAP_NOT_VERIFIED_AT_INITIAL_CASH"] += 1
                    except (KeyError, TypeError, ValueError, ArithmeticError):
                        counts["REJECTED_CAP_NOT_VERIFIED_AT_INITIAL_CASH"] += 1
            else:
                counts["REJECTED_EXACT_ARCHIVE_UNAVAILABLE"] += 1
            continue
        if kinds["CANCEL"] and (kinds["ENTRY"] or kinds["EXIT"] or not kinds["SIGNAL"]):
            ambiguous += 1
            continue
        if not kinds["SIGNAL"]:
            ambiguous += 1
            continue
        signal = next(e for e in rows if e["event_type"] == "SIGNAL")
        if _matched_signal(signal, by_day):
            counts["SIGNAL_EXACT_ARCHIVE_MATCH"] += 1
        else:
            counts["SIGNAL_EXACT_ARCHIVE_UNAVAILABLE"] += 1
        signal_at = stamp(signal["observed_at"])
        expires = min(signal_at + dt.timedelta(minutes=PENDING_MINUTES), dt.datetime.combine(signal_at.date(), ENTRY_CUTOFF, IST))
        if attempts is not None:
            observed = any(v[2] is not None and signal_at < v[2] < expires for v in attempts.values())
            counts["SIGNAL_LATER_ATTEMPT_OBSERVATION_IN_WINDOW" if observed else "SIGNAL_NO_RECORDED_LATER_ATTEMPT_OBSERVATION"] += 1
        if kinds["ENTRY"] and kinds["EXIT"]:
            try:
                audit = ledger_report(rows)["strategies"][0]
                if audit["verified_closed_paper_pairs"] != 1:
                    raise ValueError("invalid pair")
                a = next(e for e in rows if e["event_type"] == "ENTRY")
                b = next(e for e in rows if e["event_type"] == "EXIT")
                enter, exit_at = stamp(a["observed_at"]), stamp(b["observed_at"])
                planned = stamp(a["planned_exit_at"])
                if stamp(a["observed_at"]) >= expires:
                    raise ValueError("entry expired")
                counts["VERIFIED_CLOSED_PAIRS"] += 1
                lag.append(max(0.0, (exit_at - planned).total_seconds()))
                valid_intervals.append((enter, exit_at, num(a["total_risk"])))
            except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
                ambiguous += 1
        elif kinds["ENTRY"] or kinds["EXIT"] or not kinds["CANCEL"]:
            unclosed += 1
    # Only closed verified intervals are used. Unknown/open intervals never treated as zero aggregate risk.
    timeline = []
    for start,end,risk in valid_intervals:
        timeline.extend(((start, 1, risk),(end, -1, risk)))
    current = peak = 0.0
    concurrent = peak_concurrent = 0
    for _, sign, risk in sorted(timeline):
        current += sign*risk
        concurrent += sign
        peak = max(peak,current)
        peak_concurrent = max(peak_concurrent,concurrent)
    conflicts = sum(v>1 for v in candidate_days.values())
    return {"event_counts": {k:counts[k] for k in sorted(EVENTS)},
            "provenance_and_lifecycle_counts": {k:counts[k] for k in (
                "REJECTED_EXACT_ARCHIVE_MATCH", "REJECTED_EXACT_ARCHIVE_UNAVAILABLE", "REJECTED_CAP_ARITHMETIC_VERIFIED",
                "REJECTED_CAP_NOT_VERIFIED_AT_INITIAL_CASH", "SIGNAL_EXACT_ARCHIVE_MATCH", "SIGNAL_EXACT_ARCHIVE_UNAVAILABLE",
                "VERIFIED_CLOSED_PAIRS")},
            "followup_coverage": None if attempts is None else {"signals_with_later_recorded_attempt_observation":counts["SIGNAL_LATER_ATTEMPT_OBSERVATION_IN_WINDOW"],
              "signals_without_later_recorded_attempt_observation":counts["SIGNAL_NO_RECORDED_LATER_ATTEMPT_OBSERVATION"]},
            "invalid_event_rows": invalid, "ambiguous_lifecycles": ambiguous, "duplicate_candidate_days": conflicts,
            "unclosed_or_unresolved_signal_lifecycles": unclosed,
            "verified_cap_rejection_full_risk_inr": _money_summary(reject_amounts),
            "observed_exit_lag_after_planned_seconds": _money_summary(lag),
            "late_exits": sum(x>0 for x in lag),
            "closed_interval_only_peak_concurrent_positions": peak_concurrent if valid_intervals else None,
            "closed_interval_only_peak_combined_full_risk_inr": round(peak,2) if valid_intervals else None,
            "warning": "Closed intervals omit unresolved risk and open mark-to-market path. A 25% observed stop is not continuous protection; the whole premium can be lost."}


def _state_summary(state, as_of, through):
    if state is None:
        return None
    try:
        s = unwrap(state)
        if (isinstance(state, dict) and "key" in state and state["key"] != "fno_paper:v1:state") or s["version"] != "fno-paper-v1":
            raise ValueError("wrong state identity")
        obs = stamp(s["last_observation"]["observed_at"])
        if obs > as_of:
            raise ValueError("state beyond export cutoff")
        accounts = s["accounts"]
        if any(a.get("enabled") is not False or a.get("open_position") or a.get("pending_signal")
               for sid,a in accounts.items() if sid not in DEFINITIONS):
            raise ValueError("nonbaseline active or unresolved risk")
        rows = []
        total = 0.0
        for sid,d in DEFINITIONS.items():
            a = accounts[sid]
            if (a["initial_capital"] != CAPITAL or a["revision"] != d["revision"] or a["template"] != d["template"]
                    or a["parameters"] != d["parameters"] or a["enabled"] is not True or num(a["cash"]) < 0):
                raise ValueError("mixed baseline state")
            pos,pending = a.get("open_position"),a.get("pending_signal")
            if pos and pending:
                raise ValueError("ambiguous account risk")
            risk = num((pos or pending)["total_risk"]) if pos or pending else 0.0
            if not 0 <= risk <= MAX_PREMIUM_RISK:
                raise ValueError("risk exceeds frozen cap")
            total += risk
            rows.append({"strategy_id":sid,"cash_inr":num(a["cash"]),"realized_pnl_inr":num(a["realized_pnl"]),
                         "open_position":bool(pos),"pending_signal":bool(pending),"estimated_open_or_pending_full_risk_inr":risk})
        return {"status":"RECORDED_STATE", "snapshot_at": obs.isoformat(), "snapshot_session_matches_through": obs.date()==through, "baseline_accounts":rows,
                "combined_open_or_pending_full_risk_inr":round(total,2), "scope":"Recorded latest state; not a complete equity timeline or broker position."}
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        return {"status":"UNAVAILABLE", "scope":"Invalid or incompatible state; no zero-risk assumption."}


def audit_forward(archive, events, *, start, through, export_as_of, attempts=None, state=None):
    """Audit only the baseline study, never generate a strategy signal or fill."""
    as_of = stamp(export_as_of)
    sessions = _calendar(start, through, as_of)
    by_day, invalid, duplicates = _slot_archive(archive, sessions)
    expected = SLOTS * len(sessions)
    observed = sum(len(by_day[d]) for d in sessions)
    by_key, duplicate, invalid_events = _event_inventory(events, sessions, as_of)
    attempt_report, attempt_map, _ = _attempt_inventory(attempts, sessions, as_of)
    return {"kind":"FNO_FORWARD_OBSERVED_FEASIBILITY_V1", "paper_only":True, "real_money_ready":False,
            "from":start.isoformat(), "through":through.isoformat(), "expected_regular_sessions":len(sessions),
            "archive":{"expected_slots":expected,"verified_unique_slots":observed,"unobserved_slots":expected-observed,
                       "coverage":observed/expected if expected else None,"invalid_rows":invalid,"ambiguous_duplicate_slots":duplicates},
            "observed_quote_economics":_economics(by_day,sessions), "attempt_audit":attempt_report,
            "outcomes":_outcomes(by_key,duplicate,invalid_events,by_day,attempt_map if attempts is not None else None,as_of),
            "account_state":_state_summary(state,as_of,through),
            "constraints":["Fixed Rs20,000 separate accounts; Rs2,000 one-lot entire-premium-and-fee cap. No aggregate portfolio cap beyond independent accounts is enforced by the current experiment.",
              "A 15-minute scheduled interval cannot alone guarantee the strictly later entry quote inside the 10-minute pending window. A durable, timely conditional follow-up must itself be evidenced; missing audit is unknown.",
              "Sparse prospective archive and event quote records cannot authenticate export completeness, no-signal completeness, continuous stops, open-equity drawdown, or actual broker execution.",
              "Do not lower the cap, reselect cheap out-of-the-money instruments, change the frozen study, infer P&L from index direction, or backfill a missed observation."]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("archive","events","attempts","state"):
        parser.add_argument("--"+key+"-json",required=key in ("archive","events"),type=Path)
    parser.add_argument("--start",required=True,type=dt.date.fromisoformat)
    parser.add_argument("--through",required=True,type=dt.date.fromisoformat)
    parser.add_argument("--export-as-of",required=True)
    args=parser.parse_args()
    try:
        files={key:getattr(args,key+"_json").read_bytes() for key in ("archive","events","attempts","state") if getattr(args,key+"_json")}
        inputs={k:json.loads(v.decode("utf-8-sig")) for k,v in files.items()}
        if not all(isinstance(inputs[k],list) for k in ("archive","events") + (("attempts",) if "attempts" in inputs else ())):
            raise ValueError("JSON arrays required")
        report=audit_forward(**inputs,start=args.start,through=args.through,export_as_of=args.export_as_of)
        report["input_sha256"]={k:hashlib.sha256(v).hexdigest() for k,v in files.items()}
        print(json.dumps(report,indent=2,allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError):
        parser.exit(2,"Forward audit input rejected; verify owner-private export and completed-session scope.\n")


if __name__=="__main__": main()