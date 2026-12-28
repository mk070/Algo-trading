"""Regression tests for India-only, zero-cost background defaults."""
import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest

from app.ai import orchestrator
from app.models import NewsEvent
from app.scheduler import jobs
from app.settings import settings


INDIA_CORE_JOBS = {
    "eod_scan_IN", "live_monitor_IN", "news_poll_P0", "news_poll_P1",
    "macro_poll", "news_media_poll", "kite_sync", "universe_master_sync",
}
OPTIONAL_JOBS = {"eod_scan_US", "live_monitor_US", "db_backup"}


def _registered_jobs(scheduler):
    return {registration.kwargs["id"]: registration.args[0] for registration in scheduler.add_job.call_args_list}


def test_default_flags_disable_optional_background_work():
    assert settings.us_market_enabled is False
    assert settings.scheduled_db_backup_enabled is False


def test_india_only_registration_does_not_disable_indian_jobs(monkeypatch):
    scheduler = MagicMock(running=False)
    monkeypatch.setattr(jobs, "scheduler", scheduler)
    monkeypatch.setattr(settings, "us_market_enabled", False)
    monkeypatch.setattr(settings, "scheduled_db_backup_enabled", False)
    monkeypatch.setattr(settings, "forward_paper_trading_enabled", False)
    monkeypatch.setattr(settings, "lab_paper_enabled", True)

    jobs.start_scheduler()
    registered = set(_registered_jobs(scheduler))
    assert INDIA_CORE_JOBS <= registered
    assert not (OPTIONAL_JOBS & registered)
    assert "fundamentals_weekly" not in registered
    scheduler.start.assert_called_once()
    assert settings.lab_paper_enabled  # scheduler policy does not change the Lab gate


def test_optional_jobs_can_be_enabled_and_stale_callbacks_skip_before_database(monkeypatch):
    scheduler = MagicMock(running=False)
    monkeypatch.setattr(jobs, "scheduler", scheduler)
    monkeypatch.setattr(settings, "us_market_enabled", True)
    monkeypatch.setattr(settings, "scheduled_db_backup_enabled", True)
    monkeypatch.setattr(settings, "forward_paper_trading_enabled", False)

    jobs.start_scheduler()
    registered = _registered_jobs(scheduler)
    assert INDIA_CORE_JOBS | OPTIONAL_JOBS <= set(registered)

    monkeypatch.setattr(settings, "us_market_enabled", False)
    monkeypatch.setattr(settings, "scheduled_db_backup_enabled", False)
    with patch.object(jobs, "SessionLocal") as session_factory:
        for name in OPTIONAL_JOBS:
            registered[name]()
        session_factory.assert_not_called()


@pytest.mark.parametrize("us_enabled", [False, True])
def test_media_poll_only_loads_enabled_markets(monkeypatch, us_enabled):
    monkeypatch.setattr(settings, "us_market_enabled", us_enabled)
    db = object()
    with patch("app.engine.universe.universe_manager.load_universe", side_effect=lambda m: [SimpleNamespace(symbol=f"{m}TEST")]) as load, \
            patch.object(jobs.news_engine, "poll_financial_news") as poll:
        jobs.job_poll_media_news(db)
    expected_load = [call("IN")] + ([call("US")] if us_enabled else [])
    expected_poll = [call(["INTEST"], market="IN", db=db)] + ([call(["USTEST"], market="US", db=db)] if us_enabled else [])
    assert load.call_args_list == expected_load
    assert poll.call_args_list == expected_poll


@pytest.mark.parametrize("us_enabled", [False, True])
def test_rbi_macro_poll_continues_and_fed_is_opt_in(monkeypatch, us_enabled):
    monkeypatch.setattr(settings, "us_market_enabled", us_enabled)
    news = MagicMock()
    response = SimpleNamespace(success=True, latency_sec=0.1, error=None, items=[], etag=None, last_modified=None)
    news.central_bank_collector.fetch_rbi_news.return_value = response
    news.central_bank_collector.fetch_fed_news.return_value = response
    monkeypatch.setattr(jobs, "news_engine", news)
    jobs.job_poll_macro_calendar(object())
    news.central_bank_collector.fetch_rbi_news.assert_called_once()
    assert news.central_bank_collector.fetch_fed_news.call_count == int(us_enabled)
    assert [x.kwargs["source"] for x in news.update_source_health.call_args_list] == (["rbi_rss", "fed_rss"] if us_enabled else ["rbi_rss"])


def test_us_jobs_skip_data_access_until_explicitly_enabled(monkeypatch):
    db = object()
    monkeypatch.setattr(settings, "us_market_enabled", False)
    with patch.object(jobs.planner, "run_scan", return_value=None) as scan, patch.object(jobs.live_monitor, "tick_market") as tick, \
            patch.object(jobs.shared_cache, "invalidate_prefix"):
        jobs.job_eod_scan_us(db)
        jobs.job_live_monitor_us(db)
        scan.assert_not_called()
        tick.assert_not_called()
        monkeypatch.setattr(settings, "us_market_enabled", True)
        jobs.job_eod_scan_us(db)
        jobs.job_live_monitor_us(db)
        scan.assert_called_once_with(market="US", db=db)
        tick.assert_called_once_with(market="US", db=db)


def test_scheduled_backup_has_explicit_opt_in_without_running_real_export(monkeypatch):
    db = object()
    monkeypatch.setattr(settings, "scheduled_db_backup_enabled", False)
    with patch("app.db_backup.create_database_backup", return_value={"file": "mock", "total_rows": 0}) as export:
        jobs.job_db_backup(db)
        export.assert_not_called()
        monkeypatch.setattr(settings, "scheduled_db_backup_enabled", True)
        jobs.job_db_backup(db)
        export.assert_called_once_with(db=db)


@pytest.mark.parametrize("job_name", ["job_poll_news_p0", "job_poll_news_p1"])
def test_scheduled_ai_material_news_batch_is_india_specific_by_default(monkeypatch, job_name):
    db = object()
    news = MagicMock()
    news.nse_collector.fetch_feed.return_value = SimpleNamespace(success=True, latency_sec=0.1, error=None, items=[], etag=None, last_modified=None)
    monkeypatch.setattr(jobs, "news_engine", news)
    monkeypatch.setattr(settings, "us_market_enabled", False)
    with patch.object(orchestrator, "run_material_news_batch") as ai:
        getattr(jobs, job_name)(db)
        ai.assert_called_once_with(db=db, limit=3, source_filter=["nse_rss", "rbi_rss"])
        ai.reset_mock()
        monkeypatch.setattr(settings, "us_market_enabled", True)
        getattr(jobs, job_name)(db)
        ai.assert_called_once_with(db=db, limit=3, source_filter=None)


def test_material_news_source_filter_excludes_historical_us_events(isolated_db_session):
    db = isolated_db_session
    now = datetime.datetime.now(datetime.timezone.utc)
    india = NewsEvent(symbol="INTEST", title="Indian filing", source="nse_rss", dedupe_key="in1", published_at=now, severity="RED")
    us = NewsEvent(symbol="USTEST", title="US filing", source="sec_edgar", dedupe_key="us1", published_at=now, severity="RED")
    db.add_all([india, us]); db.commit()
    with patch.object(orchestrator.quota_guard, "is_agent_enabled", return_value=True), \
            patch.object(orchestrator, "_load_cached_execution", return_value=None), \
            patch.object(orchestrator, "run_news_intelligence", return_value=SimpleNamespace(error_code=None)) as analyze:
        assert orchestrator.run_material_news_batch(db, source_filter=["nse_rss", "rbi_rss"]) == 1
        analyze.assert_called_once_with(india.id, db)
        analyze.reset_mock()
        assert orchestrator.run_material_news_batch(db) == 2
        assert {item.args[0] for item in analyze.call_args_list} == {india.id, us.id}
