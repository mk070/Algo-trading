import datetime
import logging
import shutil
from typing import Callable, Optional
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger
from zoneinfo import ZoneInfo
from pathlib import Path
import pandas as pd

from app.db import SessionLocal
from app.engine.calendars import is_market_open, is_exchange_holiday
from app.engine.newsfilter import news_engine
from app.engine.planner import planner
from app.models import JobRun, NewsSourceState
from app.notify.dispatcher import dispatcher
from app.providers.manager import provider_manager
from app.scheduler.monitor import live_monitor
from app.settings import DATA_DIR, settings
from app.cache import shared_cache

logger = logging.getLogger(__name__)
scheduler = BackgroundScheduler()

_last_heartbeat: dict[str, datetime.datetime] = {}


def log_job_execution(job_name: str, func, is_high_frequency: bool = False, market_guard: Optional[str] = None,
                      feature_enabled: Optional[Callable[[], bool]] = None):
    def wrapper(*args, **kwargs):
        # Feature guard protects even a stale scheduled callback before opening DB.
        if feature_enabled is not None and not feature_enabled():
            logger.debug("Disabled feature: skipping %s before DB access.", job_name)
            return
        # 1. Market guard check before touching DB
        if market_guard and not is_market_open(market_guard):
            logger.debug(f"{market_guard} market closed. Skipping {job_name} before DB access.")
            return

        now = datetime.datetime.utcnow()
        should_log_db = not is_high_frequency
        if is_high_frequency:
            last = _last_heartbeat.get(job_name)
            if last is None or (now - last).total_seconds() >= 3600:
                should_log_db = True
                _last_heartbeat[job_name] = now

        db = SessionLocal()
        job_run = None
        if should_log_db:
            job_run = JobRun(job=job_name, started_at=now, status="RUNNING")
            db.add(job_run)
            db.commit()
        try:
            func(db, *args, **kwargs)
            if job_run:
                job_run.status = "SUCCESS"
                job_run.finished_at = datetime.datetime.utcnow()
                db.commit()
        except Exception as e:
            db.rollback()
            try:
                if not job_run:
                    job_run = JobRun(job=job_name, started_at=now)
                    db.add(job_run)
                job_run.status = "FAILED"
                job_run.finished_at = datetime.datetime.utcnow()
                job_run.detail = str(e)
                db.commit()
            except Exception as inner_e:
                logger.error(f"Failed to record failure for {job_name}: {inner_e}")
            logger.error(f"Job {job_name} failed: {e}")
        finally:
            db.close()

    return wrapper


def job_eod_scan_in(db):
    logger.info("Executing EOD scan for Indian Market (IN)...")
    plan = planner.run_scan(market="IN", db=db)
    # Invalidate plan/pulse/regime caches upon new EOD scan results
    shared_cache.invalidate_prefix("plan:IN")
    shared_cache.invalidate_prefix("pulse:IN")
    shared_cache.invalidate_prefix("regime:IN")

    # Notify EOD plan summary to Telegram
    summary = (
        f"📋 <b>EOD TRADE PLAN (IN) - {plan.session_date}</b>\n\n"
        f"• Market Regime: <b>{plan.regime.status}</b> ({plan.regime.detail})\n"
        f"• Universe Screened: {plan.universe_size} stocks ({plan.passed_filters} passed)\n"
        f"• Setups Shortlisted: <b>{len(plan.signals)}</b>\n\n"
    )
    if plan.signals:
        for s in plan.signals:
            summary += f"▶ <b>{s.symbol}</b> ({s.setup}) | Buy > {s.trigger:.2f} | SL {s.stop:.2f} | Qty {s.qty}\n"
    else:
        summary += "<i>No qualifying setups today: doing nothing is a valid trade.</i>"

    dispatcher.dispatch(
        alert_type="SYSTEM",
        title="Indian EOD Trade Plan Ready",
        body=summary,
        market="IN",
        db=db,
    )

    if plan.signals:
        try:
            from app.ai.orchestrator import run_shortlisted_research_batch
            run_shortlisted_research_batch([s.symbol for s in plan.signals], market="IN", db=db, limit=2)
        except Exception as ai_err:
            logger.warning(f"AI shortlisted research skipped for IN EOD scan: {ai_err}")


def job_eod_scan_us(db):
    if not settings.us_market_enabled:
        logger.info("US EOD scan skipped: US_MARKET_ENABLED=False.")
        return
    logger.info("Executing EOD scan for US Market (US)...")
    plan = planner.run_scan(market="US", db=db)
    shared_cache.invalidate_prefix("plan:US")
    shared_cache.invalidate_prefix("pulse:US")
    shared_cache.invalidate_prefix("regime:US")
    if plan and getattr(plan, "signals", None):
        try:
            from app.ai.orchestrator import run_shortlisted_research_batch
            run_shortlisted_research_batch([s.symbol for s in plan.signals], market="US", db=db, limit=2)
        except Exception as ai_err:
            logger.warning(f"AI shortlisted research skipped for US EOD scan: {ai_err}")


def job_live_monitor_in(db):
    live_monitor.tick_market(market="IN", db=db)


def job_live_monitor_us(db):
    if not settings.us_market_enabled:
        return
    live_monitor.tick_market(market="US", db=db)


def _kite_sync_ready() -> bool:
    """Avoid opening a JobRun transaction for an already-known no-op.

    A configured reader may restore its persisted session through the existing
    negative-cache mechanism; never assume that an absent in-memory token means
    no valid persisted session. Missing API key cannot authorize a read.
    """
    return bool(is_market_open("IN") and provider_manager.kite.api_key
                and provider_manager.kite.is_authenticated())


def job_kite_sync(db):
    if _kite_sync_ready():
        logger.info("Syncing Kite Personal holdings and positions...")
        provider_manager.kite.holdings()
        provider_manager.kite.positions()


def job_poll_news_p0(db):
    """Priority 0 news polling (every 15 min): NSE Corporate Announcements & Results."""
    logger.info("Executing P0 news poll (NSE Announcements & Financial Results)...")
    for feed_key in ("Corporate_announcements", "Financial_Results"):
        res = news_engine.nse_collector.fetch_feed(feed_key)
        news_engine.update_source_health(
            source="nse_rss",
            success=res.success,
            latency_sec=res.latency_sec,
            error=res.error,
            items_count=len(res.items),
            etag=res.etag,
            last_modified=res.last_modified,
            db=db,
        )
        if res.success:
            for item in res.items:
                news_engine.ingest_raw_item(item, db=db)

    try:
        from app.ai.orchestrator import run_material_news_batch
        # NewsEvent has no market column; only the known India-specific sources
        # are unambiguous when the scheduled US market is disabled.
        run_material_news_batch(db=db, limit=3, source_filter=None if settings.us_market_enabled else ["nse_rss", "rbi_rss"])
    except Exception as ai_err:
        logger.warning(f"AI material news batch skipped: {ai_err}")


def job_poll_news_p1(db):
    """Priority 1 news polling (every 30 min): Board Meetings & Corporate Actions."""
    logger.info("Executing P1 news poll (NSE Board Meetings & Actions)...")
    for feed_key in ("Board_Meetings", "Corp_action"):
        res = news_engine.nse_collector.fetch_feed(feed_key)
        if res.success:
            for item in res.items:
                news_engine.ingest_raw_item(item, db=db)

    try:
        from app.ai.orchestrator import run_material_news_batch
        # NewsEvent has no market column; only the known India-specific sources
        # are unambiguous when the scheduled US market is disabled.
        run_material_news_batch(db=db, limit=3, source_filter=None if settings.us_market_enabled else ["nse_rss", "rbi_rss"])
    except Exception as ai_err:
        logger.warning(f"AI material news batch skipped: {ai_err}")


def job_poll_macro_calendar(db):
    """Macro event poll (every 6 hours): Central Bank policy releases."""
    logger.info("Executing macro news poll (%s releases)...", "RBI and Fed" if settings.us_market_enabled else "RBI")
    rbi_res = news_engine.central_bank_collector.fetch_rbi_news()
    news_engine.update_source_health(
        source="rbi_rss",
        success=rbi_res.success,
        latency_sec=rbi_res.latency_sec,
        error=rbi_res.error,
        items_count=len(rbi_res.items),
        etag=rbi_res.etag,
        last_modified=rbi_res.last_modified,
        db=db,
    )
    if rbi_res.success:
        for item in rbi_res.items:
            news_engine.ingest_raw_item(item, db=db)

    if not settings.us_market_enabled:
        return

    fed_res = news_engine.central_bank_collector.fetch_fed_news()
    news_engine.update_source_health(
        source="fed_rss",
        success=fed_res.success,
        latency_sec=fed_res.latency_sec,
        error=fed_res.error,
        items_count=len(fed_res.items),
        etag=fed_res.etag,
        last_modified=fed_res.last_modified,
        db=db,
    )
    if fed_res.success:
        for item in fed_res.items:
            news_engine.ingest_raw_item(item, db=db)


def job_poll_media_news(db):
    """Periodic poll of live financial press (Yahoo Finance, Moneycontrol, Reuters)
    for top universe and watchlist symbols.
    """
    logger.info("Polling real-time financial media news (Yahoo Finance, Reuters, Moneycontrol)...")
    from app.engine.universe import universe_manager
    in_stocks = [s.symbol for s in universe_manager.load_universe("IN")][:5]
    news_engine.poll_financial_news(in_stocks, market="IN", db=db)
    if settings.us_market_enabled:
        us_stocks = [s.symbol for s in universe_manager.load_universe("US")][:5]
        news_engine.poll_financial_news(us_stocks, market="US", db=db)


def job_db_backup(db):
    """Opt-in nightly logical JSON export of operational tables, not Neon PITR."""
    if not settings.scheduled_db_backup_enabled:
        logger.info("Nightly logical export disabled (SCHEDULED_DB_BACKUP_ENABLED=False).")
        return
    from app.db_backup import create_database_backup
    res = create_database_backup(db=db)
    logger.info(f"Nightly database backup completed: {res.get('file')} ({res.get('total_rows')} rows)")


def job_universe_master_sync(db):
    """Weekly sync of Angel One instrument master and universe coverage."""
    from app.engine.universe import universe_manager
    logger.info("Executing scheduled weekly Angel One instrument master sync...")
    res = universe_manager.refresh_instrument_master(market="IN", db=db)
    logger.info(f"Instrument master sync completed: {res}")


def job_refresh_fundamentals_weekly(db):
    """No automatic source is implemented; owner CSV imports are unaffected."""
    raise RuntimeError("Automatic fundamentals source not implemented; manual verified import only")


def get_last_successful_paper_run(db) -> Optional[datetime.date]:
    """Retrieves the most recent session date successfully recorded for forward paper trading."""
    from app.models import PaperDailyHistory
    try:
        row = (
            db.query(PaperDailyHistory.session_date)
            .filter(
                PaperDailyHistory.strategy_id == "candidate_reg_alpha_buf30",
                PaperDailyHistory.run_type == "FORWARD",
            )
            .order_by(PaperDailyHistory.session_date.desc())
            .first()
        )
        return row[0] if row else None
    except Exception as e:
        logger.warning(f"Failed to query last successful paper run: {e}")
        return None


def detect_missed_paper_runs(db, max_lookback_days: int = 7) -> list[datetime.date]:
    """Detects any official exchange trading sessions that were missed without an evaluation.
    Logs warnings and audits them in JobRun without fabricating synthetic fills.
    """
    from app.engine.calendars import is_exchange_holiday
    from app.models import PaperDailyHistory, JobRun

    today = datetime.date.today()
    last_date = get_last_successful_paper_run(db)
    if not last_date:
        return []

    missed_dates = []
    check_date = last_date + datetime.timedelta(days=1)
    cutoff_date = today - datetime.timedelta(days=max_lookback_days)
    if check_date < cutoff_date:
        check_date = cutoff_date

    while check_date < today:
        if check_date.weekday() < 5 and not is_exchange_holiday("IN", check_date):
            exists = (
                db.query(PaperDailyHistory)
                .filter(
                    PaperDailyHistory.strategy_id == "candidate_reg_alpha_buf30",
                    PaperDailyHistory.session_date == check_date,
                    PaperDailyHistory.run_type == "FORWARD",
                )
                .first()
            )
            if not exists:
                missed_dates.append(check_date)
                logger.warning(
                    f"MISSED RUN DETECTED: Trading session {check_date} was not evaluated. "
                    "Safety rule: fills are NEVER fabricated for past uninspected market events."
                )
                try:
                    jr = JobRun(
                        job="daily_paper_trading",
                        started_at=datetime.datetime.utcnow(),
                        finished_at=datetime.datetime.utcnow(),
                        status="MISSED_RUN",
                        detail=f"Session {check_date} was missed. No synthetic fill fabricated.",
                    )
                    db.add(jr)
                    db.commit()
                except Exception as ex:
                    logger.warning(f"Could not log MISSED_RUN audit: {ex}")
                    db.rollback()
        check_date += datetime.timedelta(days=1)

    return missed_dates


def run_paper_evaluation_once(target_date: Optional[datetime.date] = None) -> dict:
    """Executes a single forward paper-trading daily evaluation step with DB-backed idempotency.
    Can be invoked via Render Cron Job, external trigger, or CLI runner.
    """
    if not settings.forward_paper_trading_enabled:
        msg = "Daily paper trading skipped: forward_paper_trading_enabled is False (Phase 5 gate)."
        logger.info(msg)
        return {"status": "SKIPPED", "reason": msg}

    from app.engine.cycle4_paper import Cycle4PaperEngine, run_cycle4_daily_step
    from app.engine.calendars import is_exchange_holiday
    from app.models import PaperDailyHistory
    import sys
    proj_root = Path(__file__).resolve().parent.parent.parent.parent
    if str(proj_root) not in sys.path:
        sys.path.insert(0, str(proj_root))
    from research.cycle4.daily_paper_runner import load_market_data

    today = target_date or datetime.date.today()
    if is_exchange_holiday("IN", today):
        msg = f"Daily paper trading skipped: {today} is an official exchange holiday or weekend."
        logger.info(msg)
        return {"status": "SKIPPED", "reason": msg}

    db = SessionLocal()
    try:
        detect_missed_paper_runs(db)

        # DB-level idempotency check
        already_evaluated = (
            db.query(PaperDailyHistory)
            .filter(
                PaperDailyHistory.strategy_id == "candidate_reg_alpha_buf30",
                PaperDailyHistory.session_date == today,
                PaperDailyHistory.run_type == "FORWARD",
            )
            .first()
        )
        if already_evaluated:
            msg = f"Session {today} already marked to market in Neon DB. Skipping duplicate execution."
            logger.info(msg)
            return {"status": "ALREADY_COMPLETED", "reason": msg, "date": str(today)}

        try:
            snap_df, bench_df = load_market_data(today)
        except Exception as e:
            logger.error(f"Paper trading market data loading failed: {e}")
            return {"status": "FAILED", "error": str(e), "date": str(today)}

        engine = Cycle4PaperEngine(
            universe_path="data/universe/research_universe_v1.csv",
            state_dir="research/cycle4/state",
            initial_capital=17500.0,
            run_type="FORWARD",
        )

        res = run_cycle4_daily_step(
            engine=engine,
            session_date=today,
            historical_bars=snap_df,
            benchmark_df=bench_df,
            force_rebalance=False,
        )
        logger.info(f"Daily paper trading completed: {res.get('status')}")
        return {"status": "SUCCESS", "date": str(today), "result": res}
    except Exception as e:
        logger.error(f"Paper trading evaluation error: {e}")
        return {"status": "FAILED", "error": str(e), "date": str(today)}
    finally:
        db.close()


def job_daily_paper_trading(db):
    """Executes daily paper-trading step at 16:00 IST post-market close."""
    res = run_paper_evaluation_once()
    if res.get("status") == "FAILED":
        raise RuntimeError(res.get("error", "Unknown error in paper evaluation"))


def job_weekly_paper_reporting(db):
    """Executes Friday weekly paper-trading audit and report generation at 17:00 IST."""
    if not settings.forward_paper_trading_enabled:
        logger.info("Weekly paper reporting skipped: forward_paper_trading_enabled is False (Phase 5 gate).")
        return

    import sys
    proj_root = Path(__file__).resolve().parent.parent.parent.parent
    if str(proj_root) not in sys.path:
        sys.path.insert(0, str(proj_root))
    from research.cycle4.weekly_reporter import generate_weekly_report
    state_dir = Path("research/cycle4/state")
    output_dir = Path("research/cycle4/weekly_reviews")
    report_file = generate_weekly_report(state_dir=state_dir, output_dir=output_dir)
    logger.info(f"Weekly paper-trading review generated: {report_file}")


def start_scheduler():
    if not scheduler.running:
        kolkata_tz = ZoneInfo("Asia/Kolkata")
        if settings.forward_paper_trading_enabled:
            scheduler.add_job(
                log_job_execution("daily_paper_trading", job_daily_paper_trading),
                CronTrigger(day_of_week="mon-fri", hour=16, minute=0, timezone=kolkata_tz),
                id="daily_paper_trading",
                replace_existing=True,
            )
            scheduler.add_job(
                log_job_execution("weekly_paper_reporting", job_weekly_paper_reporting),
                CronTrigger(day_of_week="fri", hour=17, minute=0, timezone=kolkata_tz),
                id="weekly_paper_reporting",
                replace_existing=True,
            )
        else:
            logger.info("Forward paper-trading scheduler jobs (daily_paper_trading, weekly_paper_reporting) are DISABLED (FORWARD_PAPER_TRADING_ENABLED=False).")
        scheduler.add_job(
            log_job_execution("eod_scan_IN", job_eod_scan_in),
            CronTrigger(hour=16, minute=30, timezone=ZoneInfo("Asia/Kolkata")),
            id="eod_scan_IN",
            replace_existing=True,
        )
        if settings.us_market_enabled:
            scheduler.add_job(
                log_job_execution("eod_scan_US", job_eod_scan_us, feature_enabled=lambda: settings.us_market_enabled),
                CronTrigger(hour=21, minute=45, timezone=kolkata_tz),
                id="eod_scan_US",
                replace_existing=True,
            )
        else:
            logger.info("US equity scans, live monitoring and US news polls disabled (US_MARKET_ENABLED=False).")
        scheduler.add_job(
            log_job_execution("live_monitor_IN", job_live_monitor_in, is_high_frequency=True, market_guard="IN"),
            IntervalTrigger(seconds=60),
            id="live_monitor_IN",
            replace_existing=True,
        )
        if settings.us_market_enabled:
            scheduler.add_job(
                log_job_execution("live_monitor_US", job_live_monitor_us, is_high_frequency=True, market_guard="US",
                                  feature_enabled=lambda: settings.us_market_enabled),
                IntervalTrigger(seconds=60),
                id="live_monitor_US",
                replace_existing=True,
            )
        scheduler.add_job(
            log_job_execution("news_poll_P0", job_poll_news_p0),
            IntervalTrigger(minutes=15),
            id="news_poll_P0",
            replace_existing=True,
        )
        scheduler.add_job(
            log_job_execution("news_poll_P1", job_poll_news_p1),
            IntervalTrigger(minutes=30),
            id="news_poll_P1",
            replace_existing=True,
        )
        scheduler.add_job(
            log_job_execution("macro_poll", job_poll_macro_calendar),
            IntervalTrigger(hours=6),
            id="macro_poll",
            replace_existing=True,
        )
        scheduler.add_job(
            log_job_execution("news_media_poll", job_poll_media_news),
            IntervalTrigger(minutes=15),
            id="news_media_poll",
            replace_existing=True,
        )
        scheduler.add_job(
            log_job_execution("kite_sync", job_kite_sync, feature_enabled=_kite_sync_ready),
            IntervalTrigger(minutes=5),
            id="kite_sync",
            replace_existing=True,
        )
        if settings.scheduled_db_backup_enabled:
            scheduler.add_job(
                log_job_execution("db_backup", job_db_backup, feature_enabled=lambda: settings.scheduled_db_backup_enabled),
                CronTrigger(hour=23, minute=59, timezone=kolkata_tz),
                id="db_backup",
                replace_existing=True,
            )
        else:
            logger.info("Automatic logical JSON exports disabled; manual exports and Neon recovery are unchanged.")
        scheduler.add_job(
            log_job_execution("universe_master_sync", job_universe_master_sync),
            CronTrigger(day_of_week="sun", hour=2, minute=0, timezone=ZoneInfo("Asia/Kolkata")),
            id="universe_master_sync",
            replace_existing=True,
        )
        # No automatic source adapter exists. Do not wake Neon or falsely
        # record successful refreshes for a nonexistent ingestion method.
        logger.info("Automatic fundamental refresh unavailable; verified manual import only.")
        from app.notify.web_push import ready as push_ready, scheduled_drain
        # If a verified hosted QStash dispatcher is configured, do not create a
        # competing local job. Otherwise wake only while this backend is awake.
        if push_ready() and not settings.web_push_qstash_enabled:
            scheduler.add_job(
                scheduled_drain,
                IntervalTrigger(seconds=60),
                id="web_push_outbox",
                max_instances=1,
                coalesce=True,
                replace_existing=True,
            )
        if settings.fno_paper_enabled and settings.fno_risk_monitor_enabled:
            from app.fno.risk_monitor import POLL_SECONDS, scheduled_risk_check
            scheduler.add_job(scheduled_risk_check, IntervalTrigger(seconds=POLL_SECONDS),
                              id="fno_open_risk_poll", max_instances=1, coalesce=True,
                              replace_existing=True, misfire_grace_time=2)
        scheduler.start()
        logger.info("Background job scheduler started.")


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Background job scheduler stopped.")

