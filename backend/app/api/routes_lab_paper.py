"""Strategy Lab — Paper Evaluation API Routes.

Endpoints:
  POST /api/lab/study/{study_id}/evaluate  — trigger evaluation (requires LAB_PAPER_ENABLED)
  GET  /api/lab/study/{study_id}/paper     — paper study details with staleness info
  GET  /api/lab/study/{study_id}/eval-status — evaluation audit log
  POST /api/lab/jobs/nightly               — nightly batch for all active studies
  GET  /api/lab/study/{study_id}/tomorrow  — tomorrow's planned orders
  GET  /api/lab/trade/paper/{trade_id}/chart — candle bars + trade markers for a paper trade
  GET  /api/lab/trade/backtest/{trade_id}/chart — candle bars + markers for a backtest trade
"""

import datetime
import json
import logging
from threading import Lock
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, Request, Query
from sqlalchemy.orm import Session

from app.db import check_db_health, get_db
from app.engine.calendars import is_daily_finalization_pending
from app.settings import settings
from app.paper_monitor import IST, require_monitor_owner

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/lab", tags=["Strategy Lab — Paper"])
_evaluation_lock = Lock()
_DAILY_FINALIZATION_REASON = "NSE closing auction has not finished. Daily data may finalize from 15:45 IST; no evaluation or data refresh started."


def _require_lab_paper():
    if not settings.lab_paper_enabled:
        raise HTTPException(
            status_code=503,
            detail=(
                "Lab paper evaluation is currently disabled. "
                "Set LAB_PAPER_ENABLED=true in the deployment environment to activate."
            ),
        )


# ─── Trigger evaluation ───────────────────────────────────────────────────────

def _with_swing_monitor_audit(operation, call, study_id=None):
    """Best-effort independent telemetry; never commit caller's evaluation session."""
    from app.db import SessionLocal
    from app.lab.monitor import record_swing_attempt
    started = datetime.datetime.now(datetime.timezone.utc)

    def audit(result):
        try:
            with SessionLocal() as audit_db:
                return record_swing_attempt(audit_db, operation, started,
                                             datetime.datetime.now(datetime.timezone.utc), result)
        except Exception:
            logger.warning("Swing paper monitor audit session unavailable")
            return {"status": "UNAVAILABLE", "reason": "Attempt audit failed; paper outcome unchanged"}

    try:
        result = call()
    except HTTPException as exc:
        audit({"status": "DISABLED" if exc.status_code == 503 else
                         "ALREADY_RUNNING" if exc.status_code == 409 else "ERROR",
               "reason": str(exc.detail), "study_id": study_id})
        raise
    except Exception as exc:
        audit({"status": "ERROR", "reason": type(exc).__name__, "study_id": study_id})
        raise
    outcome = audit({**result, "study_id": study_id or result.get("study_id")})
    return {**result, "monitor_audit_status": outcome["status"], "monitor_audit_reason": outcome["reason"]}


@router.post("/study/{study_id}/evaluate")
def trigger_evaluate(study_id: str, db: Session = Depends(get_db)):
    def evaluate():
        _require_lab_paper()
        if not _evaluation_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="Another paper evaluation is running")
        try:
            return _trigger_evaluate(study_id, db)
        finally:
            _evaluation_lock.release()
    return _with_swing_monitor_audit("manual", evaluate, study_id)


def _trigger_evaluate(study_id: str, db: Session):
    """Trigger a synchronous paper evaluation for a specific study.

    Requires LAB_PAPER_ENABLED=true. Runs evaluate_study() + persist_evaluation_result().
    Returns evaluation_id on success.
    """
    _require_lab_paper()
    if is_daily_finalization_pending("IN"):
        return {"status": "WAITING_DAILY_FINALIZATION", "reason": _DAILY_FINALIZATION_REASON}
    from app.lab.models_lab import LabStudy
    study = db.query(LabStudy).filter(LabStudy.id == study_id).first()
    if not study:
        raise HTTPException(status_code=404, detail=f"Study {study_id} not found")
    if study.status not in ("ACTIVE", "PAUSED"):
        raise HTTPException(status_code=400, detail=f"Study status is {study.status}; cannot evaluate")

    try:
        from app.lab.evaluator import evaluate_study
        from app.lab.persist import persist_evaluation_result
        result = evaluate_study(study_id=study_id, db=db)
        if result.get("status") == "STALE_DATA" or (result.get("status") == "ERROR" and result.get("reason") == "No bars available for evaluation"):
            from app.lab.ingest_paper import refresh_indian_paper_bars
            from app.engine.research_loader import load_research_bars_for_paper
            refresh_indian_paper_bars(db)
            bars_dict, through = load_research_bars_for_paper(db=db, force_refresh=True)
            result = evaluate_study(study_id=study_id, db=db, preloaded_bars=bars_dict,
                                    preloaded_data_through_date=through)
        if result.get("status") == "ERROR":
            raise HTTPException(status_code=500, detail=result.get("reason", "Evaluation error"))
        if result.get("status") == "SKIPPED":
            return {
                "status": result.get("status"),
                "reason": result.get("reason"),
                "data_through_date": result.get("data_through_date"),
                "expected_session_date": result.get("expected_session_date"),
            }
        evaluation_id = persist_evaluation_result(study_id=study_id, result=result, db=db)
        db.commit()
        from app.notify.lab_signals import deliver_persisted_lab_signals
        delivery = (deliver_persisted_lab_signals(db, study_id, evaluation_id)
                    if result.get("status") == "OK" else {"status": "SUPPRESSED", "reason": "EVALUATION_NOT_COMPLETE"})
        return {
            "telegram_signals": delivery,
            "status": result.get("status"),
            "evaluation_id": evaluation_id,
            "study_id": study_id,
            "stale_symbols": result.get("stale_symbols", []),
            "data_through_date": result.get("data_through_date"),
            "expected_session_date": result.get("expected_session_date"),
            "reason": result.get("reason"),
            "closed_trades": len(result.get("closed_trades", [])),
            "open_positions": len(result.get("open_positions", [])),
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error("[lab_paper] Evaluation failed for study %s: %s", study_id, type(e).__name__)
        raise HTTPException(status_code=500, detail="Paper evaluation failed")


# ─── Study paper detail ───────────────────────────────────────────────────────

@router.get("/study/{study_id}/paper")
def get_study_paper(study_id: str, db: Session = Depends(get_db)):
    """Return paper study details including daily equity, open holdings, closed trades, staleness."""
    from app.lab.models_lab import (
        LabStudy, LabStudyStrategy, LabPaperHolding, LabPaperTrade,
        LabPaperDaily, LabTomorrowOrder, LabEvaluation,
    )

    study = db.query(LabStudy).filter(LabStudy.id == study_id).first()
    if not study:
        raise HTTPException(status_code=404, detail=f"Study {study_id} not found")

    strategies = db.query(LabStudyStrategy).filter(LabStudyStrategy.study_id == study_id).all()
    holdings = db.query(LabPaperHolding).filter(LabPaperHolding.study_id == study_id).all()
    daily = (
        db.query(LabPaperDaily)
        .filter(LabPaperDaily.study_id == study_id)
        .order_by(LabPaperDaily.session_date.asc())
        .all()
    )
    recent_trades = (
        db.query(LabPaperTrade)
        .filter(LabPaperTrade.study_id == study_id, LabPaperTrade.trade_key.isnot(None))
        .order_by(LabPaperTrade.exec_date.desc())
        .limit(50)
        .all()
    )
    tomorrow_orders = (
        db.query(LabTomorrowOrder)
        .filter(LabTomorrowOrder.study_id == study_id, LabTomorrowOrder.status == "PENDING")
        .all()
    )
    last_eval = (
        db.query(LabEvaluation)
        .filter(LabEvaluation.study_id == study_id, LabEvaluation.status == "DONE")
        .order_by(LabEvaluation.completed_at.desc())
        .first()
    )

    last_attempt = (
        db.query(LabEvaluation).filter(LabEvaluation.study_id == study_id)
        .order_by(LabEvaluation.completed_at.desc()).first()
    )
    stale_symbols = []
    if last_attempt and last_attempt.error_detail:
        try:
            detail_obj = json.loads(last_attempt.error_detail)
            stale_symbols = detail_obj.get("stale_symbols", [])
        except Exception:
            pass

    # Compute staleness
    from app.engine.research_loader import get_paper_data_staleness
    last_data_date = last_eval.data_through_date if last_eval else None
    stale_sessions = get_paper_data_staleness(last_data_date)

    return {
        "study": {
            "id": study.id,
            "name": study.name,
            "status": study.status,
            "start_date": str(study.start_date),
            "capital": study.capital,
            "risk_pct": study.risk_pct,
            "max_positions": study.max_positions,
            "kill_switch_triggered": study.kill_switch_triggered,
            "kill_switch_threshold_pct": study.kill_switch_threshold_pct,
            "is_test": getattr(study, "is_test", False),
        },
        "strategies": [
            {
                "strategy_id": ss.strategy_id,
                "holding_days": ss.holding_days,
                "config_hash": ss.config_hash,
            }
            for ss in strategies
        ],
        "holdings": [
            {
                "id": h.id,
                "symbol": h.symbol,
                "strategy_id": h.strategy_id,
                "qty": h.qty,
                "entry_date": str(h.entry_date),
                "entry_price": h.entry_price,
                "stop_price": h.stop_price,
                "planned_exit_date": _holding_audit(h, last_eval).get("planned_exit_date"),
                "target_price": None,
                "avg_cost": h.avg_cost,
                "unrealized_pnl": h.unrealized_pnl,
                "is_stale_data": h.symbol in stale_symbols,
            }
            for h in holdings
        ],
        "daily": [
            {
                "strategy_id": r.strategy_id,
                "date": str(r.session_date),
                "total_equity": r.total_equity,
                "drawdown_pct": r.drawdown_pct,
                "cumulative_return_pct": r.cumulative_return_pct,
                "open_positions": r.open_positions,
                "trades_today": r.trades_today,
                "realized_pnl": r.realized_pnl,
                "unrealized_pnl": r.unrealized_pnl,
            }
            for r in daily
        ],
        "recent_trades": [
            {
                "id": t.id,
                "symbol": t.symbol,
                "strategy_id": t.strategy_id,
                "side": t.side,
                "qty": t.qty,
                "exec_date": str(t.exec_date),
                "fill_price": t.fill_price,
                "entry_date": _paper_audit(t).get("entry_date"),
                "entry_price": _paper_audit(t).get("entry_price"),
                "exit_price": t.fill_price if t.side == "SELL" else None,
                "net_pnl": t.net_pnl,
                "gross_pnl": t.gross_pnl,
                "r_multiple": t.r_multiple,
                "exit_reason": t.exit_reason,
                "reason_text": t.reason_text,
                "signal_date": str(t.signal_date) if t.signal_date else None,
                "stop_price": t.stop_price,
                "trade_key": t.trade_key,
                "holding_days_target": t.holding_days_target,
                "planned_exit_date": str(t.planned_exit_date) if t.planned_exit_date else None,
                "target_price": None,
            }
            for t in recent_trades
        ],
        "tomorrow_orders": [
            {
                "symbol": o.symbol,
                "strategy_id": o.strategy_id,
                "planned_entry": o.planned_entry,
                "stop_price": o.stop_price,
                "research_qty": o.research_qty,
                "practical_qty": o.practical_qty,
                "signal_date": str(o.signal_date),
                "planned_exit_date": str(o.planned_exit_date) if o.planned_exit_date else None,
                "signal_reason": o.signal_reason,
                "holding_days_target": o.holding_days_target,
            }
            for o in tomorrow_orders
        ],
        "staleness": {
            "last_data_date": str(last_data_date) if last_data_date else None,
            "missed_sessions": stale_sessions,
            "is_stale": stale_sessions != 0 or bool(last_attempt and last_attempt.status in ("STALE_DATA", "PARTIAL_STALE")),
            "status": last_attempt.status if last_attempt else "UNKNOWN",
            "stale_symbols": stale_symbols,
        },
        "last_evaluation_id": last_eval.id if last_eval else None,
        "last_evaluated_at": last_eval.completed_at.isoformat() if (last_eval and last_eval.completed_at) else None,
        "data_through_date": str(last_data_date) if last_data_date else None,
        "disclaimer": (
            "⚠ Survivorship bias warning: results use the current universe, not the universe "
            "as it existed on the signal date. Past strategy performance does not guarantee future results."
        ),
    }


# ─── Evaluation audit log ─────────────────────────────────────────────────────

@router.get("/study/{study_id}/eval-status")
def get_eval_status(study_id: str, limit: int = 10, db: Session = Depends(get_db)):
    """Return the most recent evaluation audit records for a study."""
    from app.lab.models_lab import LabEvaluation
    evals = (
        db.query(LabEvaluation)
        .filter(LabEvaluation.study_id == study_id)
        .order_by(LabEvaluation.started_at.desc())
        .limit(min(limit, 50))
        .all()
    )
    return [
        {
            "id": e.id,
            "status": e.status,
            "started_at": e.started_at.isoformat() if e.started_at else None,
            "completed_at": e.completed_at.isoformat() if e.completed_at else None,
            "data_through_date": str(e.data_through_date) if e.data_through_date else None,
            "engine_version": e.engine_version,
            "trade_count": e.trade_count,
            "open_count": e.open_count,
            "equity_row_count": e.equity_row_count,
            "error_detail": e.error_detail,
        }
        for e in evals
    ]


# ─── Tomorrow orders ──────────────────────────────────────────────────────────

@router.get("/study/{study_id}/tomorrow")
def get_tomorrow_orders(study_id: str, db: Session = Depends(get_db)):
    """Return pending tomorrow orders for a study (the actionable watchlist)."""
    from app.lab.models_lab import LabStudy, LabTomorrowOrder
    study = db.query(LabStudy).filter(LabStudy.id == study_id).first()
    if not study:
        raise HTTPException(status_code=404, detail=f"Study {study_id} not found")

    orders = (
        db.query(LabTomorrowOrder)
        .filter(LabTomorrowOrder.study_id == study_id, LabTomorrowOrder.status == "PENDING")
        .order_by(LabTomorrowOrder.signal_date.desc())
        .all()
    )
    return {
        "study_id": study_id,
        "study_name": study.name,
        "orders": [
            {
                "symbol": o.symbol,
                "strategy_id": o.strategy_id,
                "signal_date": str(o.signal_date),
                "planned_entry": o.planned_entry,
                "stop_price": o.stop_price,
                "research_qty": o.research_qty,
                "practical_qty": o.practical_qty,
                "planned_exit_date": str(o.planned_exit_date) if o.planned_exit_date else None,
                "holding_days_target": o.holding_days_target,
                "signal_reason": o.signal_reason,
            }
            for o in orders
        ],
        "disclaimer": (
            "These are simulated paper orders based on algorithmic signals. "
            "No broker orders are placed. Manual execution only. Not investment advice."
        ),
    }


# ─── Nightly batch evaluation ─────────────────────────────────────────────────

@router.get("/jobs/readiness")
def get_job_readiness(study_id: Optional[str] = None, db: Session = Depends(get_db)):
    """Read-only authenticated deployment preflight; never ingest or evaluate."""
    from app.lab.models_lab import LabStudy

    health = check_db_health()
    schema = health.get("schema") or {}
    result = {
        "status": "NOT_READY",
        "db_status": health.get("status", "UNKNOWN"),
        "schema_status": schema.get("status", "UNKNOWN"),
        "lab_paper_enabled": bool(settings.lab_paper_enabled),
        "legacy_paper_enabled": bool(settings.forward_paper_trading_enabled),
        "alerts_enabled": bool(settings.alerts_enabled),
        "lab_telegram_signals_enabled": bool(settings.lab_telegram_signals_enabled),
        "telegram_only": bool(settings.lab_telegram_only),
        "telegram_configured": bool(settings.telegram_bot_token and settings.telegram_chat_id),
        "active_studies": None,
        "requested_study_id": study_id,
    }
    if health.get("status") != "HEALTHY" or schema.get("status") != "READY":
        return {**result, "reason": "DATABASE_NOT_READY"}
    from app.notify.signal_delivery import paper_alerts_enabled
    result["lab_telegram_signals_enabled"] = bool(result["lab_telegram_signals_enabled"] and paper_alerts_enabled(db))
    if not settings.lab_paper_enabled:
        return {**result, "reason": "LAB_PAPER_DISABLED"}
    if settings.forward_paper_trading_enabled:
        return {**result, "reason": "LEGACY_PAPER_ENABLED"}
    query = db.query(LabStudy).filter(LabStudy.status == "ACTIVE", LabStudy.is_test == False)
    if study_id:
        query = query.filter(LabStudy.id == study_id)
    result["active_studies"] = query.count()
    if not result["active_studies"]:
        return {**result, "reason": "NO_ACTIVE_STUDIES"}
    return {**result, "status": "READY", "reason": None}


@router.get("/paper-watchlist", dependencies=[Depends(require_monitor_owner)])
def swing_paper_watchlist(response: Response, study_id: Optional[str] = None, db: Session = Depends(get_db)):
    """Read-only strategy-managed published setup lifecycle; not manual watchlist."""
    from app.lab.paper_watchlist import watchlist_summary
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return watchlist_summary(db, datetime.datetime.now(datetime.timezone.utc), study_id)


@router.get("/monitor", dependencies=[Depends(require_monitor_owner)])
def swing_paper_monitor(response: Response, day: Optional[datetime.date] = None, db: Session = Depends(get_db)):
    from app.lab.monitor import monitor_summary
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    now = datetime.datetime.now(datetime.timezone.utc)
    today = now.astimezone(IST).date()
    day = day or today
    if day > today or day < today - datetime.timedelta(days=90):
        raise HTTPException(status_code=422, detail="Select a date within the last 90 days.")
    return monitor_summary(db, day, now, get_job_readiness(db=db))


def _shadow_available(request: Request) -> bool:
    # Owner authentication does not grant activation on a hosted deployment.
    return (settings.swing_shadow_observer_enabled and not settings.is_production
            and settings.env.strip().lower() in ("development", "test")
            and request.client is not None and request.client.host in ("127.0.0.1", "::1"))


def _shadow_envelope(result, *, enabled):
    return {**result, "enabled":enabled, "observation_only":True, "durable":False,
            "automated":False, "candidate_validation":"NOT_EVALUATED", "risk_validation":"NOT_EVALUATED"}


@router.get("/swing-shadow/scope", dependencies=[Depends(require_monitor_owner)])
def swing_shadow_scope(request: Request, response: Response, study_id: str = Query(..., min_length=1,max_length=64)):
    """Explicit preview of current persisted scope; no provider resolution or demand."""
    response.headers["Cache-Control"]="private, no-store"
    from app.lab.swing_shadow import MAX_ROWS, MAX_SYMBOLS, now_utc, read_plan
    base={"study_id":study_id,"symbol_cap":MAX_SYMBOLS,"target_cap":MAX_ROWS,"records":[],"symbols":[]}
    if not _shadow_available(request):
        return _shadow_envelope({**base,"status":"DISABLED"}, enabled=False)
    try:
        plan=read_plan(study_id,now_utc())
        result={**base,"status":plan.status,"reason":plan.reason,"session_date":plan.session_date,
                "data_through_date":plan.data_through_date,"excluded_count":plan.excluded_count,
                "target_count":len(plan.targets),"symbols":sorted({target.symbol for target in plan.targets})}
    except Exception:
        result={**base,"status":"UNAVAILABLE","reason":"SCOPE_READ_UNAVAILABLE"}
    return _shadow_envelope(result, enabled=True)


@router.get("/swing-shadow/status", dependencies=[Depends(require_monitor_owner)])
def swing_shadow_status(request: Request, response: Response, study_id: str = Query(..., min_length=1,max_length=64)):
    """Read memory-only evidence, never demand a provider connection."""
    response.headers["Cache-Control"]="private, no-store"
    if not _shadow_available(request):
        return _shadow_envelope({"status":"DISABLED","study_id":study_id,"records":[]}, enabled=False)
    from app.lab.swing_shadow import observer
    return _shadow_envelope(observer.status(study_id), enabled=True)


@router.post("/swing-shadow/sample", dependencies=[Depends(require_monitor_owner)])
async def swing_shadow_sample(request: Request, response: Response, study_id: str = Query(..., min_length=1,max_length=64)):
    """Explicit development-only bounded observation; never evaluates or executes."""
    response.headers["Cache-Control"]="private, no-store"
    if not _shadow_available(request):
        raise HTTPException(status_code=403, detail="Local shadow observer is disabled.")
    from app.lab.swing_shadow import observer
    return _shadow_envelope(await observer.sample(study_id), enabled=True)


@router.get("/swing-shadow/session/status", dependencies=[Depends(require_monitor_owner)])
def swing_shadow_session_status(request: Request, response: Response, study_id: str = Query(..., min_length=1,max_length=64)):
    response.headers["Cache-Control"]="private, no-store"
    if not _shadow_available(request):
        return _shadow_envelope({"status":"DISABLED","study_id":study_id,"records":[]}, enabled=False)
    from app.lab.swing_shadow_session import session
    return _shadow_envelope(session.status(study_id), enabled=True)


@router.post("/swing-shadow/session/start", dependencies=[Depends(require_monitor_owner)])
async def swing_shadow_session_start(request: Request, response: Response, study_id: str = Query(..., min_length=1,max_length=64)):
    response.headers["Cache-Control"]="private, no-store"
    if not _shadow_available(request):
        raise HTTPException(status_code=403, detail="Local shadow observer is disabled.")
    from app.lab.swing_shadow_session import session
    return _shadow_envelope(session.start(study_id, enabled=lambda: _shadow_available(request)), enabled=True)


@router.post("/swing-shadow/session/stop", dependencies=[Depends(require_monitor_owner)])
async def swing_shadow_session_stop(request: Request, response: Response, study_id: str = Query(..., min_length=1,max_length=64)):
    response.headers["Cache-Control"]="private, no-store"
    if not _shadow_available(request):
        raise HTTPException(status_code=403, detail="Local shadow observer is disabled.")
    from app.lab.swing_shadow_session import session
    return _shadow_envelope(await session.stop(study_id), enabled=True)


@router.get("/swing-observation/scope", dependencies=[Depends(require_monitor_owner)])
def hosted_swing_scope(response: Response, study_id: str = Query(..., min_length=1,max_length=64)):
    """Read the saved-study scope only; no stream demand."""
    from app.lab.swing_hosted_observation import scope
    response.headers["Cache-Control"]="private, no-store"
    return scope(study_id)


@router.get("/swing-observation/status", dependencies=[Depends(require_monitor_owner)])
def hosted_swing_status(response: Response, study_id: str = Query(..., min_length=1,max_length=64)):
    """Read the previous process-local bounded sample; no new observation."""
    from app.lab.swing_hosted_observation import status
    response.headers["Cache-Control"]="private, no-store"
    return status(study_id)


@router.post("/swing-observation/sample", dependencies=[Depends(require_monitor_owner)])
async def hosted_swing_sample(response: Response, study_id: str = Query(..., min_length=1,max_length=64)):
    """Explicit opt-in hosted LTPC observation; never an evaluation or execution."""
    from app.lab.swing_hosted_observation import enabled, sample
    response.headers["Cache-Control"]="private, no-store"
    if not enabled():
        raise HTTPException(status_code=403, detail="Hosted Swing observation pilot is disabled.")
    return await sample(study_id)


@router.post("/jobs/nightly")
def run_nightly_evaluation(db: Session = Depends(get_db), study_id: Optional[str] = None):
    def evaluate():
        _require_lab_paper()
        if not _evaluation_lock.acquire(blocking=False):
            return {"status": "ALREADY_RUNNING", "evaluated": 0, "successful": 0,
                    "reason": "Another paper evaluation is running", "results": []}
        try:
            return _run_nightly_evaluation(db, study_id)
        finally:
            _evaluation_lock.release()
    return _with_swing_monitor_audit("nightly", evaluate, study_id)


def _run_nightly_evaluation(db: Session, study_id: Optional[str] = None):
    """Refresh completed daily bars and audit every active, non-test paper study.

    A successful HTTP request is not a successful evaluation. Return explicit
    status/counts so the workflow cannot silently pass when no study or fresh data exists.
    """
    _require_lab_paper()
    if is_daily_finalization_pending("IN"):
        return {"status": "WAITING_DAILY_FINALIZATION", "evaluated": 0, "successful": 0,
                "reason": _DAILY_FINALIZATION_REASON, "data_through_date": None,
                "ingest_summary": {"status": "SKIPPED"}, "results": []}
    from app.lab.models_lab import LabStudy
    from app.lab.evaluator import evaluate_study
    from app.lab.persist import persist_evaluation_result
    from app.lab.ingest_paper import refresh_indian_paper_bars
    from app.engine.research_loader import load_research_bars_for_paper
    from app.notify.lab_signals import deliver_persisted_lab_signals

    query = db.query(LabStudy).filter(LabStudy.status == "ACTIVE")
    if study_id:
        query = query.filter(LabStudy.id == study_id)
    else:
        query = query.filter(LabStudy.is_test == False)
    studies = [(study.id, study.name, bool(study.is_test)) for study in query.all()]
    if not studies:
        if study_id:
            raise HTTPException(status_code=404, detail="Requested active study not found")
        return {"status": "NO_ACTIVE_STUDIES", "evaluated": 0, "successful": 0,
                "reason": "No active non-test paper studies", "data_through_date": None,
                "ingest_summary": {"status": "SKIPPED"}, "results": []}

    # A retry or startup catch-up after a successful completed session should not
    # download the whole universe or write duplicate paper evaluation rows again.
    from app.lab.models_lab import LabEvaluation
    from app.engine.calendars import get_last_completed_trading_session
    latest_session = get_last_completed_trading_session("IN")
    real_ids = [sid for sid, _, is_test in studies if not is_test]
    current = {}
    if real_ids:
        recent = (db.query(LabEvaluation)
                  .filter(LabEvaluation.study_id.in_(real_ids), LabEvaluation.status == "DONE",
                          LabEvaluation.data_through_date == latest_session, LabEvaluation.equity_row_count > 0)
                  .order_by(LabEvaluation.completed_at.desc()).all())
        for record in recent:
            current.setdefault(record.study_id, record.id)
    results = [{"study_id": sid, "study_name": name, "is_test": False, "status": "OK",
                "already_current": True, "evaluation_id": current[sid], "data_through_date": str(latest_session)}
               for sid, name, is_test in studies if sid in current and not is_test]
    # A previously successful evaluation may predate signal-mode activation.
    # Durable claims deduplicate retries without re-running ingestion.
    for entry in results:
        entry["telegram_signals"] = deliver_persisted_lab_signals(db, entry["study_id"], entry["evaluation_id"])
    pending = [study for study in studies if study[0] not in current]
    if not pending:
        return {"status": "OK", "evaluated": len(studies), "successful": len(studies),
                "data_through_date": str(latest_session), "ingest_summary": {"status": "ALREADY_CURRENT"},
                "results": results}

    ingest_summary = refresh_indian_paper_bars(db)
    bars_dict, data_through_date = load_research_bars_for_paper(db=db, force_refresh=True)
    for sid, name, is_test in pending:
        try:
            result = evaluate_study(study_id=sid, db=db, preloaded_bars=bars_dict,
                                    preloaded_data_through_date=data_through_date)
            status = result.get("status", "ERROR")
            entry = {"study_id": sid, "study_name": name, "is_test": is_test,
                     "status": status, "reason": result.get("reason"),
                     "stale_symbols": result.get("stale_symbols", []),
                     "data_through_date": result.get("data_through_date"),
                     "expected_session_date": result.get("expected_session_date")}
            if status in ("OK", "PARTIAL_STALE", "STALE_DATA"):
                entry["evaluation_id"] = persist_evaluation_result(study_id=sid, result=result, db=db)
                db.commit()
                if status == "OK" and not is_test:
                    entry["telegram_signals"] = deliver_persisted_lab_signals(db, sid, entry["evaluation_id"])
                else:
                    entry["telegram_signals"] = {"status": "SUPPRESSED", "reason": "TEST_OR_INCOMPLETE_EVALUATION"}
            results.append(entry)
        except Exception as e:
            db.rollback()
            logger.error("[nightly] Study %s failed: %s", sid, type(e).__name__)
            results.append({"study_id": sid, "study_name": name, "is_test": is_test,
                            "status": "ERROR", "reason": type(e).__name__})
    successful = sum(r["status"] == "OK" for r in results)
    return {
        "status": "OK" if successful == len(studies) else "INCOMPLETE",
        "evaluated": len(studies), "successful": successful,
        "data_through_date": str(data_through_date) if data_through_date else None,
        "ingest_summary": ingest_summary, "results": results,
    }


# ─── Chart data for trade cards ───────────────────────────────────────────────


def _json_object(value):
    try:
        data = json.loads(value) if value else {}
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _paper_audit(trade):
    audit = _json_object(trade.signal_context_json).get("paper_execution_audit", {})
    return audit if isinstance(audit, dict) else {}


def _recorded_date(value):
    try:
        return datetime.date.fromisoformat(str(value)) if value else None
    except (ValueError, TypeError):
        return None


def _positive(value):
    import math
    try:
        value = float(value)
        return value if math.isfinite(value) and value > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _holding_audit(holding, evaluation):
    """Only use exact matching metadata saved by a successful evaluation."""
    if not evaluation:
        return {}
    audit = _json_object(evaluation.notes).get("paper_open_execution_audit", [])
    if not isinstance(audit, list):
        return {}
    matches = [a for a in audit if isinstance(a, dict)
               and a.get("strategy_id") == holding.strategy_id
               and a.get("symbol") == holding.symbol
               and a.get("entry_date") == str(holding.entry_date)
               and _positive(a.get("entry_price")) == _positive(holding.entry_price)]
    return matches[0] if len(matches) == 1 else {}


def _build_chart_response(
    symbol: str,
    bars_before: int,
    bars_after: int,
    entry_date: Optional[datetime.date],
    exit_date: Optional[datetime.date],
    signal_date: Optional[datetime.date],
    stop_price: Optional[float],
    entry_price: Optional[float],
    planned_exit_date: Optional[datetime.date],
    exit_reason: Optional[str],
    reason_text: Optional[str],
    signal_context: Optional[Dict],
    db: Session,
    *,
    exit_price: Optional[float] = None,
    target_price: Optional[float] = None,
    data_through_date: Optional[datetime.date] = None,
    history_before: Optional[datetime.date] = None,
    status: str = "UNKNOWN",
    source: str = "paper",
    holding_days_target: Optional[int] = None,
) -> Dict[str, Any]:
    """Read bounded, screened persisted research OHLC, not live quote substitutes."""
    from app.models import DailyBar, Instrument
    from app.engine.calendars import get_last_completed_trading_session
    from app.engine.indicators import add_all_indicators
    from app.engine.research_loader import get_indian_paper_universe_symbols, _screen_indian_bars
    import math

    # Refuse future information or guessed data provenance. Current research is IN only.
    cap = min(data_through_date or get_last_completed_trading_session("IN"),
              get_last_completed_trading_session("IN"))
    if status == "CLOSED" and not data_through_date and exit_date:
        cap = min(cap, exit_date)
    anchor = min((d for d in (entry_date, signal_date, exit_date) if d), default=None)
    if history_before == datetime.date.min:
        cap = datetime.date.min
    elif history_before:
        cap = min(cap, history_before - datetime.timedelta(days=1))
    fields = ("date", "open", "high", "low", "close", "volume", "source",
              "split_adj_open", "split_adj_high", "split_adj_low", "split_adj_close")
    bars = []
    first_time = last_time = next_before = None
    has_more = False
    note = "Persisted NSE research OHLC; immutable execution values, no inferred fills. Current stored bars may differ from an earlier backtest snapshot."
    chart_status = "DATA_UNAVAILABLE"
    valid_identity = symbol in set(get_indian_paper_universe_symbols())
    if valid_identity:
        conflicting = db.query(Instrument.symbol).filter(
            Instrument.symbol == symbol, Instrument.market != "IN").first() is not None
        valid_identity = not conflicting
    if valid_identity and anchor:
        primary = ("upstox", "angelone")
        indian = db.query(Instrument.symbol).filter(
            Instrument.symbol == symbol, Instrument.market == "IN").first() is not None
        primary_evidence = db.query(DailyBar.symbol).filter(
            DailyBar.symbol == symbol, DailyBar.date <= cap, DailyBar.source.in_(primary)).first() is not None
        sources = (*primary, "yfinance") if indian or primary_evidence else primary
        q = db.query(*(getattr(DailyBar, f) for f in fields)).filter(
            DailyBar.symbol == symbol, DailyBar.date <= cap, DailyBar.source.in_(sources))
        limit = max(1, min(int(bars_before), 600))
        # Fetch one extra neighbor to validate seam continuity and derive pagination.
        if history_before:
            rows = q.order_by(DailyBar.date.desc()).limit(limit + 1).all()[::-1]
        else:
            left = q.filter(DailyBar.date < anchor).order_by(DailyBar.date.desc()).limit(limit + 1).all()[::-1]
            # Include actual exit and bounded post-exit context within saved evaluation date.
            right_anchor = max(d for d in (anchor, entry_date, exit_date) if d)
            right = q.filter(DailyBar.date >= anchor, DailyBar.date <= right_anchor).order_by(
                DailyBar.date.asc()).limit(600).all()
            after = q.filter(DailyBar.date > right_anchor).order_by(
                DailyBar.date.asc()).limit(max(0, min(int(bars_after), 120))).all()
            rows = [*left, *right, *after]
        raw = [{f: getattr(row, f) for f in fields} for row in rows]
        screened = _screen_indian_bars({symbol: raw}) if raw else {}
        frame = screened.get(symbol)
        if frame is not None and not frame.empty:
            oldest = raw[0]["date"]
            if (history_before and len(raw) > limit) or (not history_before and len(left) > limit):
                frame = frame[frame["date"] > oldest].copy()
                has_more = True
            try:
                frame = add_all_indicators(frame)
            except Exception:
                pass
            for _, row in frame.iterrows():
                bar = {f: float(row[f]) for f in ("open", "high", "low", "close", "volume")}
                bar["time"] = row["date"].isoformat()
                for col in ("ema20", "ema50", "sma50", "sma150", "sma200", "rsi14", "atr14"):
                    try:
                        value = float(row.get(col))
                        if math.isfinite(value):
                            bar[col] = round(value, 4)
                    except (TypeError, ValueError):
                        pass
                bars.append(bar)
            if bars:
                oldest_read = bars[0]["time"]
                first_time, last_time = oldest_read, bars[-1]["time"]
                # Invalid/holiday rows may reduce the result. Advance strictly using the
                # scanned boundary, not a fabricated continuous time series.
                next_before = oldest_read if has_more else None
                chart_status = "READY"
        elif raw:
            note = "Research bars failed price-basis/session validation. Execution audit remains available; no inconsistent chart shown."
    elif not valid_identity:
        note = "No verified Indian research identity for this stored symbol; execution audit retained."

    marks = []
    def marker(date, price, kind, label, color):
        if date:
            marks.append(dict(date=date.isoformat(), price=price, type=kind, label=label, color=color))
    ctx = signal_context or {}
    marker(signal_date, _positive(ctx.get("close")), "SIGNAL", "Recorded signal", "#a78bfa")
    marker(entry_date, entry_price, "BUY", "Recorded paper entry", "#34d399") if entry_price else None
    marker(planned_exit_date, None, "PLANNED_EXIT", "Time exit target", "#fbbf24")
    marker(exit_date, exit_price, "SELL", exit_reason or "Recorded exit", "#ef4444" if exit_reason and "STOP" in exit_reason else "#60a5fa") if exit_price else None
    segments = []
    # Analysis lines are bounded by actual recorded exposure; planned dates remain
    # separate markers and never imply the position was held until a future time.
    seg_end = exit_date or _recorded_date(last_time)
    for price, kind, color in ((entry_price, "ENTRY", "#34d399"),
                               (stop_price, "STOP", "#ef4444"), (target_price, "TARGET", "#22c55e")):
        if price and entry_date and seg_end and seg_end >= entry_date:
            segments.append(dict(startDate=entry_date.isoformat(), endDate=seg_end.isoformat(),
                                 price=price, type=kind, color=color, style="solid" if kind == "ENTRY" else "dashed"))
    return {
        "symbol": symbol, "timeframe": "1d", "bars": bars, "markers": marks, "segments": segments,
        "source": "persisted_research",
        "history": {"source": "persisted_research", "price_basis": "raw_research",
                    "first_time": first_time, "last_time": last_time, "oldest": first_time, "latest": last_time,
                    "has_more": has_more, "next_before": next_before, "status": chart_status, "note": note,
                    "as_of": cap.isoformat()},
        "trade_info": {"symbol": symbol, "signal_date": signal_date.isoformat() if signal_date else None,
                       "entry_date": entry_date.isoformat() if entry_date else None, "entry_price": entry_price,
                       "exit_date": exit_date.isoformat() if exit_date else None, "exit_price": exit_price,
                       "stop_price": stop_price, "target_price": target_price, "exit_reason": exit_reason,
                       "planned_exit_date": planned_exit_date.isoformat() if planned_exit_date else None,
                       "reason_text": reason_text, "signal_context": signal_context,
                       "status": status, "source": source, "holding_days_target": holding_days_target,
                       "execution_note": "Entry was not stored for this legacy record; unavailable rather than reconstructed."
                       if status == "CLOSED" and not entry_date else None},
    }


@router.get("/trade/paper/{trade_id}/chart")
def get_paper_trade_chart(trade_id: int, before: int = 600, after: int = 10,
                          history_before: Optional[datetime.date] = None, db: Session = Depends(get_db)):
    from app.lab.models_lab import LabPaperTrade
    trade = db.query(LabPaperTrade).filter(LabPaperTrade.id == trade_id).first()
    if not trade:
        raise HTTPException(status_code=404, detail="Paper trade not found")
    ctx = _json_object(trade.signal_context_json)
    audit = _paper_audit(trade)
    entry_date = trade.exec_date if trade.side == "BUY" else _recorded_date(audit.get("entry_date"))
    entry_price = _positive(trade.fill_price) if trade.side == "BUY" else _positive(audit.get("entry_price"))
    # Do not display unverifiable partial legacy metadata as an actual entry.
    if not entry_date or not entry_price or (trade.side == "SELL" and entry_date > trade.exec_date):
        entry_date = entry_price = None
    return _build_chart_response(
        symbol=trade.symbol, bars_before=before, bars_after=after,
        entry_date=entry_date, exit_date=trade.exec_date if trade.side == "SELL" else None,
        signal_date=trade.signal_date, stop_price=_positive(trade.stop_price), entry_price=entry_price,
        planned_exit_date=trade.planned_exit_date, exit_reason=trade.exit_reason, reason_text=trade.reason_text,
        signal_context=ctx, db=db, exit_price=_positive(trade.fill_price) if trade.side == "SELL" else None,
        target_price=_positive(audit.get("target_price")), data_through_date=trade.data_through_date,
        history_before=history_before, status="CLOSED" if trade.side == "SELL" else "OPEN",
        holding_days_target=trade.holding_days_target,
    )


@router.get("/trade/holding/{holding_id}/chart")
def get_holding_chart(holding_id: int, before: int = 600, after: int = 10,
                      history_before: Optional[datetime.date] = None, db: Session = Depends(get_db)):
    from app.lab.models_lab import LabPaperHolding, LabEvaluation
    holding = db.query(LabPaperHolding).filter(LabPaperHolding.id == holding_id).first()
    if not holding:
        raise HTTPException(status_code=404, detail="Paper holding not found")
    latest = db.query(LabEvaluation).filter(
        LabEvaluation.study_id == holding.study_id, LabEvaluation.status == "DONE"
    ).order_by(LabEvaluation.completed_at.desc()).first()
    audit = _holding_audit(holding, latest)
    return _build_chart_response(
        symbol=holding.symbol, bars_before=before, bars_after=after,
        entry_date=holding.entry_date, exit_date=None,
        signal_date=_recorded_date(audit.get("signal_date")), stop_price=_positive(holding.stop_price),
        entry_price=_positive(holding.entry_price), planned_exit_date=_recorded_date(audit.get("planned_exit_date")),
        exit_reason=None, reason_text=audit.get("reason_text"), signal_context=None, db=db,
        target_price=_positive(audit.get("target_price")),
        data_through_date=latest.data_through_date if latest else holding.entry_date,
        history_before=history_before, status="OPEN",
    )


@router.get("/trade/backtest/{trade_id}/chart")
def get_backtest_trade_chart(trade_id: int, before: int = 600, after: int = 10,
                             history_before: Optional[datetime.date] = None, db: Session = Depends(get_db)):
    from app.lab.models_lab import LabTrade
    trade = db.query(LabTrade).filter(LabTrade.id == trade_id).first()
    if not trade:
        raise HTTPException(status_code=404, detail="Backtest trade not found")
    ctx = _json_object(trade.signal_context_json)
    return _build_chart_response(
        symbol=trade.symbol, bars_before=before, bars_after=after,
        entry_date=trade.entry_date, exit_date=trade.exit_date,
        signal_date=trade.signal_date, stop_price=_positive(trade.stop_price), entry_price=_positive(trade.entry_price),
        planned_exit_date=trade.planned_exit_date, exit_reason=trade.exit_reason, reason_text=trade.reason_text,
        signal_context=ctx, db=db, exit_price=_positive(trade.exit_price), data_through_date=trade.data_through_date,
        history_before=history_before, status="CLOSED" if trade.exit_date else "OPEN", source="backtest",
        holding_days_target=trade.holding_days,
    )


# ─── All paper trades (paginated) ─────────────────────────────────────────────

@router.get("/trades/paper")
def list_paper_trades(
    study_id: Optional[str] = None,
    strategy_id: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_db),
):
    """List paper trades with optional filters. Used by TradeCardList."""
    from app.lab.models_lab import LabPaperTrade

    q = db.query(LabPaperTrade).filter(LabPaperTrade.trade_key.isnot(None))
    if study_id:
        q = q.filter(LabPaperTrade.study_id == study_id)
    if strategy_id:
        q = q.filter(LabPaperTrade.strategy_id == strategy_id)

    total = q.count()
    trades = (
        q.order_by(LabPaperTrade.exec_date.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    # Determine open vs closed by checking if there's a matching closing SELL
    # For now, we categorize by side
    items = []
    for t in trades:
        items.append({
            "id": t.id,
            "source": "paper",
            "study_id": t.study_id,
            "strategy_id": t.strategy_id,
            "symbol": t.symbol,
            "side": t.side,
            "qty": t.qty,
            "exec_date": str(t.exec_date),
            "fill_price": t.fill_price,
            "entry_date": _paper_audit(t).get("entry_date"),
            "entry_price": _paper_audit(t).get("entry_price"),
            "exit_price": t.fill_price if t.side == "SELL" else None,
            "target_price": None,
            "net_pnl": t.net_pnl,
            "gross_pnl": t.gross_pnl,
            "r_multiple": t.r_multiple,
            "exit_reason": t.exit_reason,
            "reason_text": t.reason_text,
            "signal_date": str(t.signal_date) if t.signal_date else None,
            "stop_price": t.stop_price,
            "planned_exit_date": str(t.planned_exit_date) if t.planned_exit_date else None,
            "holding_days_target": t.holding_days_target,
            "trade_key": t.trade_key,
        })

    return {"total": total, "page": page, "page_size": page_size, "items": items}


# ─── All backtest trades (paginated) ──────────────────────────────────────────

@router.get("/trades/backtest")
def list_backtest_trades(
    strategy_id: Optional[str] = None,
    run_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_db),
):
    """List backtest trades with optional filters. Used by TradeCardList."""
    from app.lab.models_lab import LabTrade

    q = db.query(LabTrade)
    if strategy_id:
        q = q.filter(LabTrade.strategy_id == strategy_id)
    if run_id:
        q = q.filter(LabTrade.run_id == run_id)

    total = q.count()
    trades = (
        q.order_by(LabTrade.entry_date.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    items = []
    for t in trades:
        items.append({
            "id": t.id,
            "source": "backtest",
            "strategy_id": t.strategy_id,
            "symbol": t.symbol,
            "side": "BUY",
            "qty": t.qty,
            "entry_date": str(t.entry_date) if t.entry_date else None,
            "exit_date": str(t.exit_date) if t.exit_date else None,
            "entry_price": t.entry_price,
            "exit_price": t.exit_price,
            "stop_price": t.stop_price,
            "net_pnl": t.net_pnl,
            "gross_pnl": t.gross_pnl,
            "r_multiple": t.r_multiple,
            "exit_reason": t.exit_reason,
            "reason_text": getattr(t, "reason_text", None),
            "signal_date": str(getattr(t, "signal_date", None)) if getattr(t, "signal_date", None) else None,
            "planned_exit_date": str(getattr(t, "planned_exit_date", None)) if getattr(t, "planned_exit_date", None) else None,
            "holding_days_target": t.holding_days,
        })

    return {"total": total, "page": page, "page_size": page_size, "items": items}

