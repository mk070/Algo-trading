"""Read-only Swing forward study monitor; exact persisted cohort and daily records."""
from __future__ import annotations
import datetime as dt
import json
import logging

from sqlalchemy import func
from app.models import JobRun
from app.lab.models_lab import (LabStudy, LabStudyStrategy, LabStrategy, LabEvaluation,
                                LabPaperDaily, LabPaperHolding, LabPaperTrade, LabTomorrowOrder)
from app.paper_monitor import IST, UTC, day_bounds, iso, brief, next_intended, sort_activity
from app.engine.calendars import NSE_TRADING_HOLIDAYS, is_market_open, is_daily_session_completed

logger = logging.getLogger(__name__)
JOBS = {"nightly": "lab_paper_nightly", "manual": "lab_paper_manual"}
MAX_JOBS_PER_DAY = 48
MAX_EVENTS = 256
COUNT_FIELDS = ("recorded_attempts", "recorded_evaluations", "completed_evaluations", "verified_observations",
                "signals", "rejected", "pending", "cancelled", "expired", "entries", "exits",
                "unresolved", "no_signal_latest", "open_entries_on_selected_day")


def _json_dict(value):
    try:
        result = json.loads(value or "{}")
        return result if isinstance(result, dict) else {}
    except (ValueError, TypeError):
        return {}


def _date(value):
    return value.isoformat() if isinstance(value, (dt.date, dt.datetime)) else brief(value, 20)


def record_swing_attempt(db, operation, started, finished, result):
    """Audit only actual invocation outcomes; never reinterpret or retry evaluation."""
    try:
        day = started.astimezone(IST).date()
        start, end = day_bounds(day)
        job = JOBS[operation]
        if db.get_bind().dialect.name == "postgresql":
            if not db.query(func.pg_try_advisory_xact_lock(func.hashtext("lab-paper-audit:" + day.isoformat()))).scalar():
                db.rollback()
                return {"status": "UNAVAILABLE", "reason": "Concurrent attempt audit; history may be incomplete"}
        if db.query(JobRun.id).filter(JobRun.job == job, JobRun.started_at == started).first() is not None:
            db.commit()
            return {"status": "DUPLICATE", "reason": None}
        if db.query(JobRun.id).filter(JobRun.job.in_(list(JOBS.values())), JobRun.started_at >= start,
                                      JobRun.started_at < end).count() >= MAX_JOBS_PER_DAY:
            db.commit()
            return {"status": "LIMIT_REACHED", "reason": "Daily attempt audit cap reached"}
        status = brief(result.get("status"), 80)
        detail = {"status": status, "reason": brief(result.get("reason")), "study_id": result.get("study_id"),
                  "evaluation_id": result.get("evaluation_id"), "data_through_date": _date(result.get("data_through_date")),
                  "evaluated": result.get("evaluated"), "successful": result.get("successful"),
                  "results": [{key: brief(row.get(key)) if isinstance(row.get(key), str) else row.get(key)
                               for key in ("study_id", "status", "reason", "evaluation_id", "data_through_date", "already_current")}
                              for row in (result.get("results") or [])[:32] if isinstance(row, dict)]}
        # No job metadata is treated as a persisted evaluation or a signal.
        job_status = "SUCCESS" if status == "OK" else "SKIPPED" if status in (
            "SKIPPED", "WAITING_DAILY_FINALIZATION", "NO_ACTIVE_STUDIES", "ALREADY_RUNNING", "DISABLED") else "FAILED"
        db.add(JobRun(job=job, started_at=started, finished_at=finished, status=job_status,
                      detail=json.dumps(detail, allow_nan=False, separators=(",", ":"), default=str)))
        db.commit()
        return {"status": "STORED", "reason": None}
    except Exception as exc:
        db.rollback()
        logger.warning("Swing monitor attempt audit unavailable (%s)", type(exc).__name__)
        return {"status": "UNAVAILABLE", "reason": "Attempt audit failed; paper outcome unchanged"}


def _counts(*, attempts=None, evaluations=None, trades=None, holdings=None, day=None, pending=None):
    counts = {key: None for key in COUNT_FIELDS}
    counts["recorded_attempts"] = len(attempts) if attempts else None
    if evaluations is not None:
        counts["recorded_evaluations"] = len(evaluations)
        counts["completed_evaluations"] = sum(e.status == "DONE" for e in evaluations)
    if trades is not None:
        counts["exits"] = sum(t.side == "SELL" for t in trades)
    if holdings is not None:
        counts["open_entries_on_selected_day"] = sum(h.entry_date == day for h in holdings)
    if pending is not None:
        counts["pending"] = len(pending)
    return counts


def _evaluation(e):
    details = _json_dict(e.error_detail)
    # Evaluation details are whitelist-only, not exception stack traces.
    reason = brief(details.get("reason")) or ("Some source symbols were stale" if details.get("stale_symbols") else None)
    return {"at": iso(e.completed_at or e.started_at), "started_at": iso(e.started_at),
            "kind": "EVALUATION", "status": e.status, "reason": reason, "study_id": e.study_id,
            "evaluation_id": e.id, "data_through_date": _date(e.data_through_date),
            "trade_count": e.trade_count, "open_count": e.open_count, "equity_row_count": e.equity_row_count,
            "expected_session_date": _date(details.get("expected_session_date")), "time_basis": "persisted_evaluation"}


def _trade(t):
    # created_at is the recorded/persisted time, not an invented exchange fill time.
    return {"at": iso(t.created_at), "persisted_at": iso(t.created_at), "time_basis": "persisted_at", "session_date": _date(t.exec_date),
            "kind": "EVENT", "event_type": "EXIT" if t.side == "SELL" else "ENTRY", "status": t.side,
            "event_id": str(t.id), "trade_id": t.id, "study_id": t.study_id, "strategy_id": t.strategy_id,
            "symbol": t.symbol, "side": t.side, "quantity": t.qty, "price": t.fill_price,
            "net_pnl": t.net_pnl, "reason": brief(t.reason_text) or brief(t.exit_reason)}


def _holding(h):
    return {"id": h.id, "symbol": h.symbol, "qty": h.qty, "entry_date": _date(h.entry_date),
            "entry_price": h.entry_price, "stop_price": h.stop_price, "unrealized_pnl": h.unrealized_pnl}


def _pending(o):
    return {"id": o.id, "symbol": o.symbol, "signal_date": _date(o.signal_date), "signal_reason": brief(o.signal_reason),
            "planned_entry": o.planned_entry, "stop_price": o.stop_price, "research_qty": o.research_qty,
            "practical_qty": o.practical_qty, "status": o.status}


def monitor_summary(db, day, now, readiness):
    today = now.astimezone(IST).date()
    market = is_market_open("IN", now)
    verified = any(d.year == today.year for d in NSE_TRADING_HOLIDAYS)
    config = {name: readiness.get(source) for name, source in (
        ("paper_enabled", "lab_paper_enabled"), ("legacy_paper_enabled", "legacy_paper_enabled"),
        ("telegram_enabled", "lab_telegram_signals_enabled"), ("telegram_configured", "telegram_configured"),
        ("alerts_enabled", "alerts_enabled"))}
    # Swing is daily; eligible after daily finalization, not during live session.
    ready = {key: readiness.get(key) for key in ("status", "reason", "schema_status")}
    finalized = is_daily_session_completed("IN", now) if verified else False
    ready.update(calendar_open=market, calendar_verified=verified, daily_session_finalized=finalized,
                 run_allowed=ready["status"] == "READY" and verified and finalized)
    if ready["status"] == "READY" and not finalized:
        ready["reason"] = "TODAY_DAILY_SESSION_NOT_FINALIZED"
    timing = {"last_observation_at": None, "last_attempt_at": None, "last_evaluation_at": None, "next_intended_run_at": next_intended(now, intraday=False),
              "market_open": market, "next_intended_not_guaranteed": True}
    base = {"session_date": day.isoformat(), "server_time": now.isoformat(), "current_session_date": today.isoformat(),
            "paper_only": True, "config": config, "readiness": ready, "timing": timing, "counts": _counts(),
            "coverage": {"attempt_audit_complete": False, "reason": "Stored evaluation rows are not all workflow attempts; prior job attempts may be unavailable.",
                         "activity_truncated": False}, "strategies": [], "activity": [], "studies": [], "storage_available": False,
            "source_data_through_date": None, "job_telemetry": {"available": False, "reason": "No dedicated job attempts recorded.",
                                                          "recorded_jobs": None, "latest_job_at": None}}
    start, end = day_bounds(day)
    try:
        studies = db.query(LabStudy).filter(LabStudy.status == "ACTIVE", LabStudy.is_test == False).order_by(LabStudy.start_date.desc()).limit(33).all()
        study_over = len(studies) > 32
        studies = studies[:32]
        ids = [s.id for s in studies]
        # Scope all cohort results to non-test active studies. No legacy or backtest records.
        assoc = db.query(LabStudyStrategy).filter(LabStudyStrategy.study_id.in_(ids)).limit(MAX_EVENTS+1).all()
        assoc_over = len(assoc) > MAX_EVENTS
        assoc = assoc[:MAX_EVENTS]
        names = {s.id:s.name for s in db.query(LabStrategy).filter(LabStrategy.id.in_([a.strategy_id for a in assoc])).all()}
        evaluations = (db.query(LabEvaluation).filter(LabEvaluation.study_id.in_(ids),
                       LabEvaluation.started_at >= start, LabEvaluation.started_at < end)
                       .order_by(LabEvaluation.started_at.desc()).limit(MAX_EVENTS+1).all())
        eval_over = len(evaluations) > MAX_EVENTS
        evaluations = evaluations[:MAX_EVENTS]
        # Latest stored data date, even when selected day has no evaluation yet.
        latest = (db.query(LabEvaluation).filter(LabEvaluation.study_id.in_(ids),
                  LabEvaluation.data_through_date.isnot(None), LabEvaluation.started_at < end)
                  .order_by(LabEvaluation.started_at.desc()).first())
        source_data = _date(latest.data_through_date) if latest else None
        ledger = db.query(LabPaperDaily).filter(LabPaperDaily.study_id.in_(ids), LabPaperDaily.session_date == day).limit(MAX_EVENTS+1).all()
        ledger_over = len(ledger) > MAX_EVENTS
        ledger = ledger[:MAX_EVENTS]
        trades = (db.query(LabPaperTrade).filter(LabPaperTrade.study_id.in_(ids), LabPaperTrade.trade_key.isnot(None),
                  LabPaperTrade.exec_date == day).order_by(LabPaperTrade.created_at.desc()).limit(MAX_EVENTS+1).all())
        trade_over = len(trades)>MAX_EVENTS
        trades = trades[:MAX_EVENTS]
        holdings = db.query(LabPaperHolding).filter(LabPaperHolding.study_id.in_(ids)).limit(MAX_EVENTS+1).all() if day == today else None
        holding_over = holdings is not None and len(holdings)>MAX_EVENTS
        holdings = holdings[:MAX_EVENTS] if holdings is not None else None
        pending = db.query(LabTomorrowOrder).filter(LabTomorrowOrder.study_id.in_(ids), LabTomorrowOrder.status == "PENDING").limit(MAX_EVENTS+1).all() if day == today else None
        pending_over = pending is not None and len(pending)>MAX_EVENTS
        pending = pending[:MAX_EVENTS] if pending is not None else None
        jobs = (db.query(JobRun).filter(JobRun.job.in_(list(JOBS.values())), JobRun.started_at >= start,
                JobRun.started_at < end).order_by(JobRun.started_at.desc()).limit(MAX_JOBS_PER_DAY+1).all())
        job_over = len(jobs) > MAX_JOBS_PER_DAY
        jobs = jobs[:MAX_JOBS_PER_DAY]
        latest_job = iso(jobs[0].started_at) if jobs else None
        timing["last_attempt_at"] = latest_job
        timing["last_evaluation_at"] = max([iso(e.completed_at or e.started_at) for e in evaluations if e.completed_at or e.started_at], default=None)
        timing["last_observation_at"] = max([iso(e.completed_at) for e in evaluations if e.status == "DONE" and e.completed_at], default=None)
        counts = _counts(attempts=None if job_over else jobs, evaluations=None if eval_over else evaluations,
                         trades=None if trade_over else trades, holdings=None if holding_over else holdings,
                         day=day, pending=None if pending_over else pending)
        activity = [_evaluation(e) for e in evaluations] + [_trade(t) for t in trades]
        for job in jobs:
            detail = _json_dict(job.detail)
            activity.append({"at": iso(job.finished_at or job.started_at), "started_at": iso(job.started_at),
                             "kind": "ATTEMPT", "status": detail.get("status") or job.status, "reason": brief(detail.get("reason")),
                             "job": job.job, "job_id": job.id, "study_id": detail.get("study_id"), "results": detail.get("results", [])})
        for h in holdings or []:
            activity.append({"at": None, "time_basis": "date_only", "session_date": _date(h.entry_date),
                             "kind": "EVENT", "event_type": "OPEN_HOLDING", "status": "OPEN",
                             "study_id": h.study_id, "strategy_id": h.strategy_id, "holding_id": h.id,
                             "symbol": h.symbol, "quantity": h.qty, "price": h.entry_price,
                             "reason": "Current persisted paper holding; entry day only."})
        summaries = []
        seen = set()
        for a in assoc:
            key = (a.study_id, a.strategy_id)
            if key in seen:
                continue
            seen.add(key)
            study = next(s for s in studies if s.id == a.study_id)
            daily = [r for r in ledger if (r.study_id,r.strategy_id)==key]
            row = daily[0] if len(daily)==1 else None
            hs = None if holdings is None else [h for h in holdings if (h.study_id,h.strategy_id)==key]
            ps = None if pending is None else [o for o in pending if (o.study_id,o.strategy_id)==key]
            ts = [t for t in trades if (t.study_id,t.strategy_id)==key]
            # Study evaluation status is not a per-strategy signal outcome.
            latest_eval = next((e for e in evaluations if e.study_id == a.study_id), None)
            status = "DAILY_LEDGER_RECORDED" if row else "NOT_OBSERVED"
            reason = "Persisted daily ledger; individual strategy rejection/no-signal outcomes not historically audited." if row else (
                "Study evaluation " + latest_eval.status + "; individual strategy outcome unavailable." if latest_eval else
                "No persisted daily evaluation or strategy ledger on selected day.")
            if day < study.start_date:
                status,reason = "NOT_STARTED", "Selected session predates active study."
            sc = _counts(trades=None if trade_over else ts, holdings=None if holding_over else hs,
                         pending=None if pending_over else ps, day=day)
            summaries.append({"study_id": a.study_id, "strategy_id": a.strategy_id, "name": names.get(a.strategy_id,a.strategy_id),
                              "enabled": True, "revision": None, "config_hash": a.config_hash,
                              "initial_capital": study.capital, "holding_days": a.holding_days, "status": status, "reason": reason,
                              "cash": row.cash if row else None, "equity": row.total_equity if row else None,
                              "realized_pnl": row.realized_pnl if row else None,
                              "balance_as_of_date": _date(row.session_date) if row else None,
                              "open_position": _holding(hs[0]) if hs else None, "holdings": [_holding(h) for h in hs] if hs is not None else None,
                              "pending_signal": _pending(ps[0]) if ps else None, "pending_orders": [_pending(o) for o in ps] if ps is not None else None,
                              "counts": sc, "latest_candidate": None})
        truncated = any((study_over,assoc_over,eval_over,ledger_over,trade_over,holding_over,pending_over,job_over,len(activity)>MAX_EVENTS))
        if study_over or assoc_over:
            counts = _counts()
        return {**base, "storage_available": True, "counts": counts, "strategies": summaries, "activity": sort_activity(activity)[:MAX_EVENTS],
                "source_data_through_date": source_data,
                "studies": [{"study_id": s.id,"name":s.name,"status":s.status,"start_date":_date(s.start_date),"capital":s.capital,
                             "strategy_count":sum(a.study_id==s.id for a in assoc)} for s in studies],
                "job_telemetry":{"available":bool(jobs),"reason":"Dedicated actual Swing endpoint attempt records only; earlier jobs unavailable.","recorded_jobs":None if job_over or not jobs else len(jobs),"latest_job_at":latest_job},
                "coverage":{"attempt_audit_complete":False,"reason":"Actual study evaluation rows and recorded job attempts are distinct. No complete historical individual strategy signal/rejection or BUY ledger; unknown counts and balances are blank.","activity_truncated":truncated}}
    except Exception as exc:
        db.rollback()
        logger.warning("Swing paper monitor unavailable (%s)", type(exc).__name__)
        base["coverage"]["reason"] = "Paper monitoring storage unavailable; run and balance counts unknown."
        return base
