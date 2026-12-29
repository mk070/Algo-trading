"""Private monitor of actual F&O observations, paper outcomes and attempts.

GETs never fetch quotes or initialize accounts. Audits are best-effort immutable
endpoint outcomes, separate from the paper ledger and never backfilled.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from sqlalchemy import DateTime, case, cast, func, literal, or_
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models import SettingKV
from app.fno import service
from app.fno.archive import ARCHIVE_PREFIX, MAX_SAMPLES_PER_SESSION
from app.fno.coverage import slot_coverage
from app.paper_monitor import IST, UTC, utc_time, iso, day_bounds, on_day, brief, next_intended, sort_activity

logger = logging.getLogger(__name__)
ATTEMPT_PREFIX = "fno_paper:v1:attempt:"
MAX_ATTEMPTS_PER_DAY = 96
MAX_EVENTS_PER_DAY = 200
MAX_ACTIVITY = 180
COUNT_FIELDS = ("recorded_attempts", "completed_evaluations", "verified_observations", "signals",
                "rejected", "pending", "cancelled", "expired", "expired_or_cutoff", "entries",
                "exits", "unresolved", "no_signal_latest")


def _candidate(candidate):
    return {key: brief(candidate.get(key)) for key in (
        "strategy_id", "strategy_name", "status", "direction", "reason", "account_status", "account_reason"
    )} | {"strategy_revision": candidate.get("strategy_revision")}


def _fresh_result(result, started_at):
    at = utc_time(result.get("last_run_at"))
    return at if at and at >= started_at and result.get("storage_available") is True else None


def record_attempt(db, started_at, finished_at, result):
    """Record the real endpoint attempt once; never affect paper result on failure."""
    try:
        started, finished = utc_time(started_at), utc_time(finished_at)
        if started is None or finished is None or finished < started:
            return {"status": "UNAVAILABLE", "reason": "Invalid audit clock"}
        day = started.astimezone(IST).date().isoformat()
        prefix = ATTEMPT_PREFIX + day + ":"
        # Stable exact request-start identity, independent of mutable paper state.
        key = prefix + started.strftime("%H%M%S.%fZ")
        dialect = db.get_bind().dialect.name
        insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        if insert is None:
            raise RuntimeError("Unsupported audit storage")
        if dialect == "postgresql":
            # No blocking or unbounded writes if another worker owns today's audit.
            if not db.query(func.pg_try_advisory_xact_lock(func.hashtext(prefix))).scalar():
                db.rollback()
                return {"status": "UNAVAILABLE", "reason": "Concurrent attempt audit; history incomplete"}
        if db.query(SettingKV.key).filter(SettingKV.key == key).first() is not None:
            db.commit()
            return {"status": "DUPLICATE", "reason": None}
        if db.query(SettingKV.key).filter(SettingKV.key.startswith(prefix, autoescape=True)).count() >= MAX_ATTEMPTS_PER_DAY:
            db.commit()
            return {"status": "LIMIT_REACHED", "reason": "Daily attempt audit cap reached; history incomplete"}
        observed = _fresh_result(result, started)
        status = brief(result.get("status"), 80)
        complete = bool(observed and status == "READY" and result.get("provider_market_open") is True)
        candidates = [_candidate(c) for c in (result.get("candidates") or [])[:6] if isinstance(c, dict)] if observed else []
        payload = {"session_date": day, "started_at": started.isoformat(), "finished_at": finished.isoformat(),
                   "status": status, "reason": brief(result.get("reason")),
                   "observation_at": observed.isoformat() if observed else None,
                   "provider_as_of": iso(result.get("as_of")) if observed else None,
                   "completed_evaluation": complete, "candidates": candidates}
        encoded = json.dumps(payload, allow_nan=False, separators=(",", ":"), sort_keys=True)
        stmt = insert(SettingKV).values(key=key, value_json=encoded, updated_at=finished)
        db.execute(stmt.on_conflict_do_nothing(index_elements=["key"]))
        db.commit()
        return {"status": "STORED", "reason": None}
    except Exception as exc:
        db.rollback()
        logger.warning("F&O monitor attempt audit unavailable (%s)", type(exc).__name__)
        return {"status": "UNAVAILABLE", "reason": "Attempt audit failed; paper outcome unchanged"}


def _rows(db, prefix, cap):
    query = db.query(SettingKV).filter(SettingKV.key.startswith(prefix, autoescape=True))
    rows = query.order_by(SettingKV.updated_at.desc()).limit(cap+1).all()
    return [service._decode(row) for row in rows[:cap]], len(rows) > cap


# Paper events are written with offset-bearing ISO timestamps. A naive,
# missing or malformed clock must not silently enter a different date bucket.
_EVENT_ISO = (r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T"
              r"([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]([.][0-9]{1,6})?"
              r"(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$")


def _event_time_expression(dialect):
    """Select immutable observed_at clock, not mutable Telegram updated_at."""
    if dialect == "postgresql":
        raw = cast(SettingKV.value_json, JSONB)["observed_at"].astext
        parsed = cast(raw, DateTime(timezone=True))
        valid = raw.regexp_match(_EVENT_ISO) & parsed.is_not(None)
        return raw, parsed, valid
    if dialect == "sqlite":
        raw = func.json_extract(SettingKV.value_json, "$.observed_at")
        # Strip only the fraction before UTC conversion. Day bounds are whole
        # seconds; SQLite's fractional datetime rounding could otherwise move
        # 23:59:59.999999 to the adjacent day before the exact day check.
        suffix = case((func.substr(raw, -1) == "Z", literal("Z")), else_=func.substr(raw, -6))
        parsed = func.datetime(func.substr(raw, 1, 19).concat(suffix))
        # SQLite normalizes impossible dates (e.g. Feb 30); reject that too.
        calendar_date = func.substr(raw, 1, 10)
        valid = (raw.regexp_match(_EVENT_ISO) & parsed.is_not(None)
                 & (func.date(calendar_date, "+0 days") == calendar_date))
        return raw, parsed, valid
    raise RuntimeError("Unsupported paper event storage dialect")


def _event_rows(db, day, start, end):
    """Retrieve at most cap+1 real event payloads for the chosen IST day.

    Provider/Telegram state may update the row's updated_at long after its
    original event. Filter at the database by immutable observed_at instead;
    one bounded validity probe refuses incomplete or corrupt event history.
    """
    dialect = db.get_bind().dialect.name
    raw, parsed, valid = _event_time_expression(dialect)
    query = db.query(SettingKV).filter(SettingKV.key.startswith(service.EVENT_PREFIX, autoescape=True))
    bad = query.with_entities(SettingKV.key).filter(or_(raw.is_(None), ~valid, valid.is_(None))).limit(1).first()
    if bad is not None:
        raise ValueError("Paper event history has invalid observed_at")
    if dialect == "sqlite":
        lower, upper = start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")
    else:
        lower, upper = start, end
    rows = (query.filter(parsed >= lower, parsed < upper)
            .order_by(parsed.desc(), raw.desc(), SettingKV.key).limit(MAX_EVENTS_PER_DAY + 1).all())
    events = [service._decode(row) for row in rows[:MAX_EVENTS_PER_DAY]]
    # Exact timezone-aware payload validation; a mismatching row indicates an
    # invalid historic clock/query, not legitimate zero events for that day.
    for row, event in zip(rows, events):
        event_id = event.get("event_id")
        if not isinstance(event_id, str) or row.key != service.EVENT_PREFIX + event_id:
            raise ValueError("Paper event identity mismatch")
        stamp = event.get("observed_at")
        if not isinstance(stamp, str):
            raise ValueError("Missing paper event observation clock")
        instant = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if instant.tzinfo is None or instant.astimezone(IST).date() != day:
            raise ValueError("Paper event observation clock outside selected day")
    return events, len(rows) > MAX_EVENTS_PER_DAY


def _event_row(event):
    result = {key: event.get(key) for key in (
        "event_id", "event_type", "strategy_id", "strategy_name", "strategy_revision", "contract",
        "quantity", "price", "fees", "net_pnl", "telegram_status", "session_date", "quote_timestamp",
        "signal_key", "entered_at", "planned_exit_at", "total_risk"
    )}
    return result | {"at": iso(event.get("observed_at")), "kind": "EVENT",
                     "status": event.get("event_type"), "reason": brief(event.get("reason"))}


def _counts(events, *, events_complete, attempts=None, verified=None, accounts=None, candidates=None):
    result = {key: None for key in COUNT_FIELDS}
    result["recorded_attempts"] = len(attempts) if attempts else None
    result["completed_evaluations"] = sum(a.get("completed_evaluation") is True for a in attempts) if attempts else None
    result["verified_observations"] = verified
    if events_complete:
        for key, kind in (("signals", "SIGNAL"), ("rejected", "REJECTED"), ("cancelled", "CANCEL"),
                          ("entries", "ENTRY"), ("exits", "EXIT")):
            result[key] = sum(e.get("event_type") == kind for e in events)
        # The existing event reason groups expiry with cutoff, not individually proven expiry.
        result["expired_or_cutoff"] = sum(e.get("event_type") == "CANCEL" and
                                         e.get("reason") == "Signal expired / entry cutoff; no invented or overnight fill" for e in events)
    if accounts is not None:
        result["pending"] = sum(bool(a.get("pending_signal")) for a in accounts)
        result["unresolved"] = sum(a.get("last_status") == "REVIEW_REQUIRED" or
                                   (a.get("open_position") or {}).get("status") in ("UNRESOLVED_EXIT", "EXIT_PENDING")
                                   for a in accounts)
    if candidates is not None:
        result["no_signal_latest"] = sum(c.get("status") == "NO_SIGNAL" for c in candidates)
    return result


def monitor_summary(db, day, now, readiness):
    """Compact selected-day summary. Config/readiness and next schedule are CURRENT."""
    today = now.astimezone(IST).date()
    config = {name: readiness.get(source) for name, source in (
        ("paper_enabled", "enabled"), ("provider_configured", "provider_configured"),
        ("telegram_enabled", "telegram_enabled"), ("telegram_configured", "telegram_configured"),
        ("alerts_enabled", "alerts_enabled")
    )}
    ready = {key: readiness.get(key) for key in ("status", "reason", "schema_status", "calendar_open", "calendar_verified")}
    ready["run_allowed"] = ready["status"] == "READY" and ready["calendar_open"] is True
    timing = {"last_observation_at": None, "last_attempt_at": None, "last_evaluation_at": None, "next_intended_run_at": next_intended(now, intraday=True),
              "market_open": readiness.get("calendar_open"), "next_intended_not_guaranteed": True}
    base = {"session_date": day.isoformat(), "server_time": now.isoformat(), "current_session_date": today.isoformat(),
            "paper_only": True, "config": config, "readiness": ready, "timing": timing, "counts": _counts([], events_complete=False),
            "coverage": {"attempt_audit_complete": False, "reason": "No attempt history can be reconstructed from snapshots.",
                         "latest_state_without_attempt_audit": None, "activity_truncated": False},
            "strategies": [], "activity": [], "storage_available": False,
            "slot_coverage": slot_coverage(day, now, [], archive_available=False)}
    start, end = day_bounds(day)
    try:
        state = service._read_state(db)
        definitions = service._definitions(state)
        sample_rows, sample_over = _rows(db, ARCHIVE_PREFIX + day.isoformat() + ":", MAX_SAMPLES_PER_SESSION)
        attempts, attempt_over = _rows(db, ATTEMPT_PREFIX + day.isoformat() + ":", MAX_ATTEMPTS_PER_DAY)
        events, event_over = _event_rows(db, day, start, end)
        samples = [r for r in sample_rows if on_day(r.get("observed_at"), day)]
        attempts = [a for a in attempts if on_day(a.get("started_at"), day)]
        observation = (state or {}).get("last_observation") or {}
        observation_today = observation if on_day(observation.get("observed_at"), day) else None
        latest_candidates = (state or {}).get("candidates", []) if observation_today else None
        current_accounts = service._response(state, [], now)["accounts"] if day == today and state else None
        attempts_with_state = {iso(a.get("observation_at")) for a in attempts if a.get("observation_at")}
        state_unmatched = bool(observation_today and iso(observation_today.get("observed_at")) not in attempts_with_state)
        sample_times = [iso(r.get("observed_at")) for r in samples]
        # A persisted failed/stale attempt is a state result, not a verified quote observation.
        ready_state_at = (iso(observation_today.get("observed_at")) if observation_today
                          and observation_today.get("status") == "READY"
                          and observation_today.get("source") == "upstox"
                          and observation_today.get("market_open") is True else None)
        timing["last_observation_at"] = max([t for t in sample_times + [ready_state_at] if t], default=None)
        timing["last_evaluation_at"] = iso((observation_today or {}).get("observed_at"))
        timing["last_attempt_at"] = max([iso(a.get("started_at")) for a in attempts if a.get("started_at")], default=None)
        if sample_over:
            verified = None
        else:
            verified = len(samples)
        counts = _counts(events, events_complete=not event_over, attempts=None if attempt_over else attempts,
                         verified=verified, accounts=current_accounts, candidates=latest_candidates)
        activity = []
        for a in attempts:
            at = iso(a.get("finished_at"))
            activity.append({"at": at, "kind": "ATTEMPT", "status": a.get("status"), "reason": a.get("reason"),
                             "started_at": a.get("started_at"), "observation_at": a.get("observation_at"),
                             "completed_evaluation": a.get("completed_evaluation"), "candidates": a.get("candidates", [])})
            for c in a.get("candidates", []):
                activity.append({"at": iso(a.get("observation_at")) or at, "kind": "STRATEGY_RESULT", **c})
        for s in samples:
            activity.append({"at": iso(s.get("observed_at")), "kind": "OBSERVATION", "status": "VERIFIED",
                             "reason": "Genuine prospective sampled top-of-book", "slot_index": s.get("slot_index"),
                             "slot_start": iso(s.get("slot_start")), "slot_end": iso(s.get("slot_end")),
                             "provider_as_of": iso(s.get("provider_as_of")), "source": s.get("source")})
        if state_unmatched:
            activity.append({"at": iso(observation_today.get("observed_at")), "kind": "LATEST_STATE",
                             "status": observation_today.get("status"), "reason": observation_today.get("reason")})
            for c in latest_candidates or []:
                activity.append({"at": iso(observation_today.get("observed_at")), "kind": "LATEST_STATE", **_candidate(c)})
        activity.extend(_event_row(e) for e in events)
        account_by_id = {a["strategy_id"]: a for a in current_accounts or []}
        candidate_by_id = {c["strategy_id"]: c for c in latest_candidates or []}
        strategies = []
        for d in definitions:
            sid = d["strategy_id"]
            acc = account_by_id.get(sid)
            c = candidate_by_id.get(sid)
            relevant = [e for e in events if e.get("strategy_id") == sid]
            # Pre-existing state and history are not a record of all past attempts.
            strategy_attempts = [a for a in attempts if any(x.get("strategy_id") == sid for x in a.get("candidates", []))]
            sc = _counts(relevant, events_complete=not event_over, attempts=None if attempt_over else strategy_attempts,
                         accounts=[acc] if acc else None, candidates=[c] if c else None)
            active_account = acc is not None and (c is not None or acc.get("open_position") or acc.get("pending_signal"))
            status = (acc.get("last_status") if active_account else c.get("status") if c else
                      "PAUSED" if not d["enabled"] and day == today else "NOT_OBSERVED")
            reason = (acc.get("last_reason") if active_account else c.get("reason") if c else
                      "No persisted evaluation for this selected date.")
            strategies.append({"strategy_id": sid, "name": d["name"], "enabled": d["enabled"], "revision": d["revision"],
                               "status": status, "reason": reason, "initial_capital": d["initial_capital"],
                               "cash": acc.get("cash") if acc else None, "equity": acc.get("equity") if acc else None,
                               "realized_pnl": acc.get("realized_pnl") if acc else None,
                               "balance_as_of_at": iso(observation.get("observed_at")) if acc else None,
                               "pnl_scope": "PAPER_ACCOUNT_LIFETIME" if acc else None,
                               "open_position": acc.get("open_position") if acc else None,
                               "pending_signal": acc.get("pending_signal") if acc else None,
                               "counts": sc, "latest_candidate": c})
        return {**base, "storage_available": True, "counts": counts, "strategies": strategies,
                "slot_coverage": slot_coverage(day, now, sample_rows, archive_available=not sample_over),
                "activity": sort_activity(activity)[:MAX_ACTIVITY],
                "coverage": {"attempt_audit_complete": False,
                             "reason": "Recorded attempts cover only durable endpoint audits; prior or failed-to-write attempts are unavailable. Observations count sampled slots, not workflow runs.",
                             "latest_state_without_attempt_audit": state_unmatched,
                             "activity_truncated": bool(sample_over or attempt_over or event_over or len(activity)>MAX_ACTIVITY)}}
    except Exception as exc:
        db.rollback()
        logger.warning("F&O paper monitor storage unavailable (%s)", type(exc).__name__)
        base["coverage"]["reason"] = "Paper monitoring storage unavailable; counts and P&L unknown."
        return base
