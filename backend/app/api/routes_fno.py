"""Private NSE F&O research and paper-signal API.

Read-only status/readiness endpoints never request market quotes or create paper
accounts. The run endpoint uses the server clock and the configured read-only
market-data provider through the paper service; there are no broker mutations.
"""
import datetime as dt
import json
import logging
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.db import get_db
from app.engine.calendars import NSE_TRADING_HOLIDAYS, get_session_hours, is_market_open
from app.settings import settings
from app.owner_session import valid_owner_bearer

logger = logging.getLogger(__name__)
security = HTTPBearer(auto_error=False)


def require_fno_owner(request: Request, credentials: Optional[HTTPAuthorizationCredentials] = Security(security)) -> None:
    """F&O market data is private even when the rest of the app runs locally."""
    if not valid_owner_bearer(request, credentials):
        raise HTTPException(status_code=401, detail="Private F&O workspace requires a valid owner API Bearer token.",
                            headers={"Cache-Control": "private, no-store"})


router = APIRouter(prefix="/api/fno", tags=["F&O Paper Signals"], dependencies=[Depends(require_fno_owner)])


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _no_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"


def _provider_configured() -> bool:
    # Never make a provider request or expose a credential in readiness output.
    for value in (settings.upstox_analytics_token, settings.upstox_access_token):
        token = str(value or "").strip()
        if token and not token.lower().startswith("your_") and token.lower() != "placeholder":
            return True
    return False


def _calendar(now: dt.datetime) -> Dict[str, Any]:
    local = now.astimezone(ZoneInfo("Asia/Kolkata"))
    day = local.date()
    start, end, _ = get_session_hours("IN", day)
    verified = any(holiday.year == day.year for holiday in NSE_TRADING_HOLIDAYS)
    # The scheduler/strategies deliberately cover regular weekday NSE hours;
    # special evening/weekend sessions need a separate reviewed research setup.
    regular = local.weekday() < 5 and start == dt.time(9, 15) and end == dt.time(15, 30)
    open_now = bool(verified and regular and start <= local.time() < end and is_market_open("IN", now))
    return {"calendar_open": open_now, "calendar_verified": verified,
            "market_state": "OPEN" if open_now else ("MARKET_CLOSED" if verified else "CALENDAR_UNVERIFIED"),
            "session_date": day.isoformat(), "server_time": now.isoformat(),
            "market": "NSE", "market_timezone": "Asia/Kolkata"}


def _schema_ready(db: Session) -> bool:
    """Inspect only existing storage tables needed by the paper service."""
    inspector = inspect(db.get_bind())
    required = {"settings_kv": {"key", "value_json", "updated_at"}}
    if settings.fno_telegram_enabled:
        required["alerts"] = {"id", "type", "title", "body", "payload_json", "delivered_telegram"}
    for table, fields in required.items():
        if not inspector.has_table(table) or not fields.issubset({column["name"] for column in inspector.get_columns(table)}):
            return False
    return True


def _metadata(now: dt.datetime) -> Dict[str, Any]:
    calendar = _calendar(now)
    enabled = bool(settings.fno_paper_enabled)
    configured = _provider_configured()
    from app.notify.telegram import telegram_notifier
    return {**calendar, "paper_only": True, "enabled": enabled,
            "provider_configured": configured, "telegram_enabled": bool(settings.fno_telegram_enabled),
            "telegram_configured": telegram_notifier.is_configured(), "alerts_enabled": bool(settings.alerts_enabled),
            "run_allowed": enabled and configured and calendar["calendar_open"] and settings.fno_scheduler_mode == "existing",
            "mode": "INTRADAY_LONG_OPTIONS_PAPER", "experimental": True}


def _snapshot_age(value: Any, now: dt.datetime) -> Optional[int]:
    if not value:
        return None
    try:
        observed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if observed.tzinfo is None:
            return None
        return int((now - observed).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None


def _augment(result: Dict[str, Any], now: dt.datetime, *, observed_only: bool = False) -> Dict[str, Any]:
    metadata = _metadata(now)
    out = {**result, **metadata}
    if result.get("paper_alerts_preference") is False:
        out["telegram_enabled"] = False
    out["provider_market_open"] = result.get("provider_market_open")
    out["snapshot_age_seconds"] = _snapshot_age(result.get("as_of"), now)
    out["snapshot_is_historical"] = observed_only
    out["last_run_status"] = result.get("status")
    out["last_run_reason"] = result.get("reason")
    if result.get("storage_available") is False:
        out["run_allowed"] = False
    if not metadata["calendar_verified"]:
        out["status"] = "DATA_UNAVAILABLE"
        out["reason"] = "NSE holiday calendar has not been populated for this year."
    elif not metadata["calendar_open"] and result.get("status") not in ("REVIEW_REQUIRED", "ERROR", "DATA_UNAVAILABLE"):
        out["status"] = "MARKET_CLOSED"
        out["reason"] = "Regular NSE market session is closed; last recorded research remains visible."
    return out


@router.get("/readiness")
def readiness(response: Response, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Manual or scheduled preflight. No quotes or paper balance initialization."""
    _no_cache(response)
    data = _metadata(_now())
    out = {**data, "status": "NOT_READY", "schema_status": "NOT_CHECKED"}
    if not data["enabled"]:
        return {**out, "reason": "FNO_DISABLED"}
    if not data["provider_configured"]:
        return {**out, "reason": "PROVIDER_NOT_CONFIGURED"}
    if not data["calendar_verified"]:
        return {**out, "reason": "CALENDAR_UNVERIFIED"}
    try:
        ready = _schema_ready(db)
    except Exception as exc:
        db.rollback()
        logger.warning("F&O readiness check failed (%s)", type(exc).__name__)
        return {**out, "schema_status": "UNAVAILABLE", "reason": "DATABASE_NOT_READY"}
    if not ready:
        return {**out, "schema_status": "NOT_READY", "reason": "DATABASE_SCHEMA_NOT_READY"}
    from app.notify.signal_delivery import paper_alerts_enabled
    out["telegram_enabled"] = bool(out["telegram_enabled"] and paper_alerts_enabled(db))
    return {**out, "status": "READY", "schema_status": "READY", "reason": None}


@router.get("/status")
def paper_status(response: Response, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Read the most recently persisted experimental state and history."""
    _no_cache(response)
    now = _now()
    try:
        from app.fno.service import get_paper_status
        result = get_paper_status(db, now=now)
        from app.notify.signal_delivery import paper_alerts_enabled
        result["paper_alerts_preference"] = paper_alerts_enabled(db)
    except Exception as exc:
        db.rollback()
        logger.warning("F&O paper status unavailable (%s)", type(exc).__name__)
        result = {"status": "DATA_UNAVAILABLE", "reason": "Paper state cannot be read.", "initialized": False, "storage_available": False,
                  "accounts": [], "recent_events": [], "candidates": []}
    return _augment(result, now, observed_only=True)


@router.get("/monitor")
def paper_monitor(response: Response, day: Optional[dt.date] = None, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Owner-only read-only monitoring of actual paper activity."""
    from app.fno.monitor import monitor_summary
    _no_cache(response)
    now = _now()
    today = now.astimezone(ZoneInfo("Asia/Kolkata")).date()
    day = day or today
    if day > today or day < today - dt.timedelta(days=90):
        raise HTTPException(status_code=422, detail="Select a date within the last 90 days.")
    result = monitor_summary(db, day, now, readiness(response, db))
    from app.fno.risk_monitor import status as risk_status
    from app.fno.continuous_observation import status as observation_status
    return {**result, "risk_monitor": risk_status(), "continuous_observation": observation_status(now)}


@router.get("/continuous-observation-status")
def continuous_observation_status(response: Response) -> Dict[str, Any]:
    """Current process-only fixed underlying display evidence; no upstream I/O."""
    from app.fno.continuous_observation import status
    _no_cache(response)
    return status(_now())


@router.get("/risk-monitor-status")
def risk_monitor_status(response: Response) -> Dict[str, Any]:
    """Process-local risk polling diagnostics, not durable scan coverage."""
    from app.fno.risk_monitor import status
    _no_cache(response)
    return status()


@router.get("/scheduler-status")
def scheduler_status(response: Response, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Owner-private preflight; no quotes, claim creation or mode changes."""
    from app.fno.scheduler_claim import AUTHORITY_KEY, ACTIVE_KEY, SLOT_PREFIX, strategy_hash, _value, _read
    from app.fno.service import strategy_definitions
    from app.models import SettingKV
    _no_cache(response)
    now = _now()
    try:
        authority = _value(_read(db, AUTHORITY_KEY))
        active = _value(_read(db, ACTIVE_KEY))
        fingerprint = strategy_hash(strategy_definitions(db))
        day = now.astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
        claims = db.query(SettingKV).filter(SettingKV.key.startswith(SLOT_PREFIX + day + ":", autoescape=True)).limit(45).all()
        return {"paper_only": True, "guard_enabled": bool(settings.fno_scheduler_guard_enabled),
                "runtime_mode": settings.fno_scheduler_mode, "authority": authority,
                "active": active, "config_hash": fingerprint,
                "today_claims": [_value(row.value_json) for row in claims],
                "risk_monitor_enabled": bool(settings.fno_risk_monitor_enabled),
                "full_cutover_ready": False, "cutover_blocker": "ISOLATED_POSTGRESQL_AND_MARKET_SESSION_PROOF_REQUIRED"}
    except Exception:
        db.rollback()
        return {"paper_only": True, "status": "SCHEDULER_STORAGE_UNAVAILABLE",
                "guard_enabled": bool(settings.fno_scheduler_guard_enabled), "runtime_mode": settings.fno_scheduler_mode,
                "full_cutover_ready": False, "cutover_blocker": "SCHEDULER_STORAGE_UNAVAILABLE"}


@router.post("/run")
def run_paper(response: Response, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Evaluate the current completed candle using server time, not client inputs."""
    _no_cache(response)
    started = _now()
    # Default rollout is inert: exact pre-guard path, no scheduler control-row
    # read/write or extra response field. Mode alone cannot activate QStash.
    if not settings.fno_scheduler_guard_enabled:
        if settings.fno_scheduler_mode == "existing":
            return run_paper_job(started, db)
        return {**_metadata(started), "status": "SCHEDULER_BLOCKED", "reason": "GUARD_DISABLED", "run_allowed": False}
    from app.fno.scheduler_claim import admit, finish
    claim = admit(db, runtime_mode=settings.fno_scheduler_mode, writer="existing", now=started,
                  guard_enabled=True)
    if not claim.granted:
        return {**_metadata(started), "status": "SCHEDULER_BLOCKED", "reason": claim.status, "run_allowed": False}
    result = run_paper_job(started, db)
    outcome = finish(db, claim, _now(), result)
    return {**result, "scheduler_claim": outcome}


def run_paper_job(started: dt.datetime, db: Session, *, scheduled_slot=None, followup_lineage=()):
    """Single reviewed implementation and best-effort audit for both dispatchers."""
    from app.fno.monitor import record_attempt
    result = (_run_paper_impl(started, db) if scheduled_slot is None
              else _run_paper_impl(started, db, scheduled_slot=scheduled_slot, followup_lineage=followup_lineage))
    try:
        # The paper service commits independently. Best-effort telemetry cannot change its outcome.
        from app.db import SessionLocal
        with SessionLocal() as audit_db:
            audit = record_attempt(audit_db, started, _now(), result)
    except Exception:
        audit = {"status": "UNAVAILABLE", "reason": "Attempt audit failed; paper outcome unchanged"}
    return {**result, "monitor_audit_status": audit["status"], "monitor_audit_reason": audit["reason"]}


def _run_paper_impl(now: dt.datetime, db: Session, *, scheduled_slot=None, followup_lineage=()) -> Dict[str, Any]:
    data = _metadata(now)
    if not data["calendar_verified"]:
        return {**data, "status": "DATA_UNAVAILABLE", "reason": "CALENDAR_UNVERIFIED"}
    if not data["calendar_open"]:
        return {**data, "status": "MARKET_CLOSED", "reason": "No F&O market-data request outside regular NSE trading hours."}
    if not data["enabled"]:
        return {**data, "status": "DISABLED", "reason": "FNO_PAPER_ENABLED is false"}
    if not data["provider_configured"]:
        return {**data, "status": "DATA_UNAVAILABLE", "reason": "PROVIDER_NOT_CONFIGURED"}
    try:
        if not _schema_ready(db):
            return {**data, "status": "DATA_UNAVAILABLE", "reason": "DATABASE_SCHEMA_NOT_READY", "run_allowed": False}
        from app.fno.service import run_paper_signals
        # The service timestamps actual post-fetch observations using its own
        # server clock; do not freeze quote validation at HTTP request start.
        result = (run_paper_signals(db=db) if scheduled_slot is None
                  else run_paper_signals(db=db, scheduled_slot=scheduled_slot, followup_lineage=followup_lineage))
    except Exception as exc:
        db.rollback()
        logger.warning("F&O paper evaluation failed closed (%s)", type(exc).__name__)
        result = {**data, "status": "DATA_UNAVAILABLE", "reason": "Paper evaluation could not complete."}
        if settings.fno_scheduler_guard_enabled or scheduled_slot is not None:
            result["storage_available"] = False
        return result
    return _augment(result, _now())


class StrategySelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class StrategyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr
    template: StrictStr
    parameters: dict[str, StrictInt]


class StrategyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[StrictStr] = None
    parameters: Optional[dict[str, StrictInt]] = None


@router.put("/strategies/{strategy_id}")
def select_strategy(strategy_id: str, selection: StrategySelection, response: Response, db: Session = Depends(get_db)):
    _no_cache(response)
    from app.fno.service import configure_strategy
    try:
        return configure_strategy(db, strategy_id, selection.enabled)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown reviewed strategy template.")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/lab/strategies")
def lab_strategies(response: Response, db: Session = Depends(get_db)):
    _no_cache(response)
    from app.fno.service import list_lab_strategies
    from app.fno.backtest import research_catalog
    try:
        registry = list_lab_strategies(db)
        registry["research_candidates"] = research_catalog()
        return registry
    except Exception:
        db.rollback()
        logger.warning("F&O Lab registry unavailable")
        raise HTTPException(status_code=503, detail="F&O Lab strategy storage unavailable.")


@router.post("/lab/strategies", status_code=201)
def create_strategy(config: StrategyCreate, response: Response, db: Session = Depends(get_db)):
    _no_cache(response)
    from app.fno.service import create_lab_strategy, LabConflict
    try:
        return create_lab_strategy(db, config.name, config.template, config.parameters)
    except LabConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.patch("/lab/strategies/{strategy_id}")
def update_strategy(strategy_id: str, config: StrategyPatch, response: Response, db: Session = Depends(get_db)):
    _no_cache(response)
    from app.fno.service import update_lab_strategy, LabConflict
    try:
        return update_lab_strategy(db, strategy_id, name=config.name, parameters=config.parameters)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown F&O strategy.")
    except LabConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/history/sessions")
def historical_replay_sessions(response: Response):
    """Read-only exchange-calendar selection; no DB or provider request."""
    _no_cache(response)
    from app.fno.replay import replay_session_catalog
    return replay_session_catalog(_now())


@router.get("/history")
def historical_strategy_replay(response: Response, day: Optional[dt.date] = None,
                               strategy_id: Optional[str] = None, db: Session = Depends(get_db)):
    _no_cache(response)
    from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeoutError
    from app.fno.replay import historical_replay
    from app.fno.service import strategy_definitions
    try:
        definitions = strategy_definitions(db)
        # Definitions are independent dictionaries, not ORM objects. End the
        # read-only transaction before provider I/O so a slow historical request
        # cannot retain one of the limited Neon pool connections.
        db.close()
    except Exception as exc:
        try:
            db.close()
        except Exception as close_error:
            logger.warning("F&O replay read close failed (%s)", type(close_error).__name__)
        logger.warning("F&O Lab strategy storage unavailable for replay (%s)", type(exc).__name__)
        if isinstance(exc, PoolTimeoutError):
            detail = "Strategy storage is busy (database connection pool timeout). Retry replay shortly; no historical provider request was made."
        elif isinstance(exc, DBAPIError):
            detail = "Strategy storage is temporarily unreachable. Retry replay; no historical provider request was made."
        elif isinstance(exc, (ValueError, TypeError, KeyError)):
            detail = "Saved strategy configuration could not be verified. Reopen Strategy Lab or check System Health; no historical provider request was made."
        else:
            detail = "F&O Lab strategy storage unavailable. Retry replay; no historical provider request was made."
        raise HTTPException(status_code=503, detail=detail, headers={"Cache-Control": "private, no-store"}) from None
    if strategy_id is not None:
        definitions = [d for d in definitions if d["strategy_id"] == strategy_id]
        if not definitions:
            raise HTTPException(status_code=404, detail="Unknown F&O strategy.")
    return historical_replay(_now(), day, definitions=definitions)


@router.get("/backtest")
def backtest_comparison(response: Response, days: int = 14, db: Session = Depends(get_db)):
    """Read-only research across current and candidate strategies; no order or ledger writes."""
    _no_cache(response)
    if not 5 <= days <= 90:
        raise HTTPException(status_code=422, detail="Choose 5–90 calendar days.")
    from app.fno.backtest import historical_comparison
    from app.fno.service import strategy_definitions
    try:
        definitions = strategy_definitions(db)
        db.close()  # Release registry read connection before bounded provider history I/O.
        return historical_comparison(db, _now(), definitions, days)
    except Exception:
        db.rollback()
        logger.warning("F&O backtest evidence unavailable")
        raise HTTPException(status_code=503, detail="F&O backtest evidence unavailable.")


class HistoricalDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy_id: StrictStr
    baseline_revision: StrictInt
    parameters: Dict[str, Any]
    days: StrictInt = 14


@router.post("/backtest/research")
def backtest_research_draft(request: HistoricalDraftRequest, response: Response, db: Session = Depends(get_db)):
    """Read-only draft comparison on the same candles; no paper accounts or writes."""
    _no_cache(response)
    if not 5 <= request.days <= 90:
        raise HTTPException(status_code=422, detail="Choose 5-90 calendar days.")
    from app.fno.backtest import historical_comparison, prepare_draft
    from app.fno.service import strategy_definitions
    try:
        definitions = strategy_definitions(db)
        db.close()  # Comparison will reacquire only when it reads archived evidence.
        draft = prepare_draft(definitions, request.strategy_id, request.parameters, request.baseline_revision)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception:
        db.rollback()
        logger.warning("F&O research draft registry unavailable")
        raise HTTPException(status_code=503, detail="F&O research draft registry unavailable.")
    try:
        return historical_comparison(db, _now(), definitions, request.days, draft=draft)
    except Exception:
        db.rollback()
        logger.warning("F&O research draft evidence unavailable")
        raise HTTPException(status_code=503, detail="F&O research draft evidence unavailable.")


# Separate owner-only aggregate report key. Never stores OHLC, option quotes,
# contract identities, individual events, or paper ledger state.
REPORT_KEY = "fno_research:v1:last_aggregate_report"


class HistoricalReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: StrictInt = 14
    strategy_id: Optional[StrictStr] = None
    baseline_revision: Optional[StrictInt] = None
    parameters: Optional[Dict[str, Any]] = None


def _aggregate_comparison(result, days):
    fields = ("status", "reason", "start_date", "end_date", "source", "archive_samples", "virtual_capital", "fee_model_date", "fee_source", "evaluated_sessions", "missing_sessions", "warmup_sessions", "history_requests", "history_unavailable_from", "option_profit_validated", "mode")
    strategy_fields = ("strategy_id", "name", "kind", "revision", "enabled", "parameters", "baseline_id", "baseline_revision", "baseline_parameters", "draft_fingerprint", "trigger_count", "directional_hits", "directional_hit_rate", "closed_sample_count", "unresolved_sample_count", "closed_sample_net_pnl",
                       "closed_sample_expectancy", "closed_sample_two_tick_stress_net", "execution_diagnostic",
                       "mean_signed_points", "directional_halves", "trial_counts", "premium_risk_cap", "min_rejected_capital", "closed_sample_fees", "closed_sample_win_rate", "option_profit_validated")
    return {**{k: result[k] for k in fields if k in result},
            "strategies": [{**{k: st[k] for k in strategy_fields if k in st}, "events": []} for st in result["strategies"]],
            "saved_summary_only": True, "report_days": days, "completed_at": _now().isoformat()}


@router.get("/backtest/report")
def latest_historical_report(response: Response, db: Session = Depends(get_db)):
    """Read last owner-private aggregate comparison; no provider requests."""
    _no_cache(response)
    from app.models import SettingKV
    try:
        row = db.query(SettingKV).filter_by(key=REPORT_KEY).first()
        if row is None:
            return {"status": "NO_REPORT", "reason": "No saved historical comparison yet."}
        value = json.loads(row.value_json)
        if not isinstance(value, dict) or value.get("status") != "READY" or not value.get("saved_summary_only"):
            raise ValueError("Invalid saved report")
        return value
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="Saved research report unavailable.")


@router.post("/backtest/report")
def run_historical_report(request: HistoricalReportRequest, response: Response, db: Session = Depends(get_db)):
    """Compute one verified comparison and save aggregate results only; never paper state."""
    _no_cache(response)
    if not 5 <= request.days <= 90:
        raise HTTPException(status_code=422, detail="Choose 5–90 calendar days.")
    fields = (request.strategy_id, request.baseline_revision, request.parameters)
    if any(v is not None for v in fields) and not all(v is not None for v in fields):
        raise HTTPException(status_code=422, detail="Complete draft strategy, baseline revision and parameters are required.")
    from app.fno.backtest import historical_comparison, prepare_draft
    from app.fno.service import strategy_definitions
    from app.models import SettingKV
    try:
        definitions = strategy_definitions(db)
        db.close()  # Comparison will reacquire only when it reads archived evidence.
        draft = prepare_draft(definitions, request.strategy_id, request.parameters, request.baseline_revision) if request.strategy_id is not None else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="F&O research registry unavailable.")
    try:
        result = historical_comparison(db, _now(), definitions, request.days, **({"draft": draft} if draft else {}))
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="F&O historical evidence unavailable.")
    if result.get("status") != "READY" or not result.get("evaluated_sessions"):
        return {**result, "summary_persisted": False}
    summary = _aggregate_comparison(result, request.days)
    try:
        db.merge(SettingKV(key=REPORT_KEY, value_json=json.dumps(summary, allow_nan=False), updated_at=_now()))
        db.commit()
        return {**result, "summary_persisted": True, "completed_at": summary["completed_at"], "report_days": request.days}
    except Exception:
        db.rollback()
        logger.warning("F&O aggregate report storage unavailable")
        return {**result, "summary_persisted": False, "completed_at": summary["completed_at"], "report_days": request.days}


@router.get("/events/{event_id}/chart")
def get_event_chart(event_id: str, response: Response, db: Session = Depends(get_db)):
    """Exact stored paper event audit; read-only option candle history."""
    _no_cache(response)
    from app.fno.trade_chart import event_chart
    return event_chart(db, event_id, _now())


@router.get("/positions/{strategy_id}/chart")
def get_position_chart(strategy_id: str, response: Response, signal_key: Optional[str] = None,
                       db: Session = Depends(get_db)):
    """Exact current virtual holding; no market evaluation or state change."""
    _no_cache(response)
    from app.fno.trade_chart import position_chart
    return position_chart(db, strategy_id, _now(), signal_key=signal_key)
