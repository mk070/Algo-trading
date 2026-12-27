"""CAS v2 (NSE CMTR77754 / FAOP77753): EOD data boundary, not research rule."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from app.engine.calendars import (
    get_daily_bar_finalization_time,
    get_expected_trading_days,
    get_last_completed_continuous_session,
    get_last_completed_trading_session,
    get_session_hours,
    is_daily_finalization_pending,
    is_daily_session_completed,
    is_market_open,
    is_session_completed,
)

IST = ZoneInfo("Asia/Kolkata")
ET = ZoneInfo("America/New_York")


def at(day, hour, minute, zone=IST):
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=zone)


@pytest.mark.parametrize("day", [dt.date(2026, 12, 7), dt.date(2026, 12, 28), dt.date(2027, 1, 4)])
def test_post_cas_daily_completion_and_continuous_research_distinct(day):
    prior = get_expected_trading_days("IN", day - dt.timedelta(days=7), day - dt.timedelta(days=1))[-1]
    assert get_session_hours("IN", day) == (dt.time(9, 15), dt.time(15, 30), 375.0)
    assert get_daily_bar_finalization_time("IN", day) == dt.time(15, 45)
    assert is_market_open("IN", at(day, 15, 29))
    assert not is_daily_session_completed("IN", at(day, 15, 29))
    assert not is_daily_finalization_pending("IN", at(day, 15, 29))
    assert get_last_completed_trading_session("IN", at(day, 15, 29)) == prior
    assert is_session_completed("IN", at(day, 15, 35))
    assert is_daily_finalization_pending("IN", at(day, 15, 35))
    assert get_last_completed_continuous_session("IN", at(day, 15, 35)) == day
    assert get_last_completed_trading_session("IN", at(day, 15, 35)) == prior
    assert not is_daily_session_completed("IN", at(day, 15, 44))
    assert is_daily_session_completed("IN", at(day, 15, 45))
    assert not is_daily_finalization_pending("IN", at(day, 15, 45))
    assert get_last_completed_trading_session("IN", at(day, 15, 45)) == day
    assert get_last_completed_trading_session("NSE", at(day, 17, 15)) == day


def test_prior_rules_holidays_and_us_unchanged():
    before = dt.date(2026, 12, 4)
    assert get_daily_bar_finalization_time("IN", before) == dt.time(15, 30)
    assert is_daily_session_completed("IN", at(before, 15, 30))
    assert get_last_completed_trading_session("IN", at(before, 15, 35)) == before
    for closed in (dt.date(2026, 12, 25), dt.date(2026, 12, 26), dt.date(2026, 12, 27)):
        assert not is_daily_session_completed("IN", at(closed, 16, 0))
        assert not is_daily_finalization_pending("IN", at(closed, 15, 35))
        assert get_last_completed_trading_session("IN", at(closed, 17, 15)) == dt.date(2026, 12, 24)
    # US post-Thanksgiving half day retains the 13:00 ET completion rule.
    early = dt.date(2026, 11, 27)
    assert not is_daily_session_completed("US", at(early, 12, 59, ET))
    assert is_daily_session_completed("US", at(early, 13, 0, ET))
    assert get_last_completed_trading_session("US", at(early, 13, 0, ET)) == early
    normal = dt.date(2026, 12, 28)
    assert not is_daily_session_completed("US", at(normal, 15, 59, ET))
    assert is_daily_session_completed("US", at(normal, 16, 0, ET))


def test_fno_continuous_history_reference_retains_25_slots():
    from app.fno import backtest, provider, replay
    from app.fno.engine import regular_market_open

    day = dt.date(2026, 12, 28)
    after_window = at(day, 15, 35)
    assert not regular_market_open(after_window)
    for module in (backtest, provider, replay):
        assert module.get_last_completed_trading_session("IN", after_window) == day
    assert len(provider._expected_slots(day, day, after_window)) == 25


def test_manual_evaluation_during_cas_does_not_read_study_or_ingest(monkeypatch):
    from app.api import routes_lab_paper as routes

    clock = at(dt.date(2026, 12, 28), 15, 35)
    monkeypatch.setattr(routes.settings, "lab_paper_enabled", True)
    monkeypatch.setattr(routes, "is_daily_finalization_pending", lambda market: is_daily_finalization_pending(market, clock))

    class NoDBAccess:
        def query(self, *args, **kwargs):
            pytest.fail("CAS guard must execute before database reads")

    daily = routes._run_nightly_evaluation(NoDBAccess())
    single = routes._trigger_evaluate("paper-study", NoDBAccess())
    assert single["status"] == daily["status"] == "WAITING_DAILY_FINALIZATION"
    assert daily["evaluated"] == daily["successful"] == 0
    assert daily["ingest_summary"]["status"] == "SKIPPED"
    assert daily["results"] == []
    assert daily["data_through_date"] is None
