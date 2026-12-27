import datetime as dt
from app.fno import replay
from app.fno.provider import _expected_slots, IST


def test_replay_uses_chronological_completed_bars_only(monkeypatch):
    day = dt.date(2026,12,24)
    end = dt.datetime.combine(day, dt.time(15,30), IST)
    slots = _expected_slots(day-dt.timedelta(days=10), day, end)
    rows = [[t.isoformat(), 25000, 25001, 24999, 25000, 0] for t in slots]
    monkeypatch.setattr(replay.fno_provider, "_get", lambda _: {"candles": rows})
    result = replay.historical_replay(end+dt.timedelta(days=2))
    assert result["session_date"] == day.isoformat()
    assert result["status"] == "READY" and len(result["candles"]) == 25
    assert len(result["strategies"]) == 2 and not result["fills_available"]
    assert len(result["strategies"][0]["evaluations"]) == 20
    assert not any(v["direction"] for v in result["strategies"][0]["evaluations"])
    holiday = replay.historical_replay(end+dt.timedelta(days=2), dt.date(2026,12,25))
    assert holiday["status"] == "MARKET_CLOSED" and not holiday["candles"]


def test_replay_saved_paused_variant_uses_exact_parameters(mem_db, monkeypatch):
    from app.fno import service
    day = dt.date(2026, 12, 24)
    end = dt.datetime.combine(day, dt.time(15, 30), IST)
    slots = _expected_slots(day - dt.timedelta(days=10), day, end)
    rows = []
    for t in slots:
        local = t.astimezone(IST)
        close = 25080 if local.date() == day and local.time() >= dt.time(9, 45) else 25000
        rows.append([t.isoformat(), close, close + 1, close - 1, close, 0])
    monkeypatch.setattr(replay.fno_provider, "_get", lambda _: {"candles": rows})
    variant = service.create_lab_strategy(mem_db, "Replay variant", "OPENING_RANGE", {"opening_bars": 4})
    sid = variant["strategy_id"]
    def selected():
        return [v for v in service.strategy_definitions(mem_db) if v["strategy_id"] == sid]
    before = replay.historical_replay(end + dt.timedelta(days=2), day, selected())
    assert before["status"] == "READY"
    assert not any(e["direction"] for e in before["strategies"][0]["evaluations"])
    service.update_lab_strategy(mem_db, sid, parameters={"opening_bars": 2})
    after = replay.historical_replay(end + dt.timedelta(days=2), day, selected())
    result = after["strategies"][0]
    assert result["revision"] == 2 and result["parameters"] == {"opening_bars": 2}
    assert not result["enabled"] and any(e["direction"] == "BULLISH" for e in result["evaluations"])
    assert not after["fills_available"] and not service.get_paper_status(mem_db)["events"]


def test_replay_calendar_lists_latest_completed_regular_session_without_provider(monkeypatch):
    from unittest.mock import Mock
    provider = Mock(side_effect=AssertionError("calendar should not call provider"))
    monkeypatch.setattr(replay.fno_provider, "_get", provider)
    now = dt.datetime(2026, 12, 28, 10, 0, tzinfo=IST)
    catalog = replay.replay_session_catalog(now)
    assert catalog["latest_completed_session"] == "2026-12-24"
    assert catalog["sessions"][0] == "2026-12-24"
    assert "2026-12-25" not in catalog["sessions"] and "2026-12-28" not in catalog["sessions"]
    holiday = replay.historical_replay(now, dt.date(2026, 12, 25))
    assert holiday["reason_code"] == "MARKET_CLOSED" and not holiday["provider_requested"]
    incomplete = replay.historical_replay(now, dt.date(2026, 12, 28))
    assert incomplete["reason_code"] == "SESSION_NOT_ELIGIBLE" and not incomplete["provider_requested"]
    provider.assert_not_called()


def test_replay_specific_safe_provider_failure_and_missing_slots(monkeypatch):
    from app.fno.provider import DataUnavailable
    day = dt.date(2026, 12, 24)
    end = dt.datetime.combine(day, dt.time(15,30), IST)
    def fail(_):
        raise DataUnavailable("UPSTOX_RATE_LIMIT_OR_COOLDOWN")
    monkeypatch.setattr(replay.fno_provider, "_get", fail)
    unavailable = replay.historical_replay(end + dt.timedelta(days=2), day)
    assert unavailable["status"] == "DATA_UNAVAILABLE" and unavailable["reason_code"] == "UPSTOX_RATE_LIMIT_OR_COOLDOWN"
    assert unavailable["provider_requested"] and "rate-limited" in unavailable["reason"]
    slots = _expected_slots(day-dt.timedelta(days=10), day, end)
    missing = dt.datetime.combine(day, dt.time(11,0), IST)
    rows = [[t.isoformat(), 25000, 25001, 24999, 25000, 0] for t in slots if t != missing]
    monkeypatch.setattr(replay.fno_provider, "_get", lambda _: {"candles": rows})
    result = replay.historical_replay(end+dt.timedelta(days=2), day)
    assert result["status"] == "DATA_UNAVAILABLE" and result["verified_session_bars"] == 24
    assert result["missing_session_slots_ist"] == ["11:00"] and not result["strategies"]


def test_replay_gap_in_warmup_is_not_reported_as_no_signal(monkeypatch):
    from app.fno.strategy_rules import default_definitions, TREND, OPENING
    day = dt.date(2026,12,24)
    end = dt.datetime.combine(day, dt.time(15,30), IST)
    slots = _expected_slots(day-dt.timedelta(days=10), day, end)
    missing = dt.datetime(2026,12,23,15,15,tzinfo=IST)
    rows = [[t.isoformat(),25000,25001,24999,25000,0] for t in slots if t != missing]
    monkeypatch.setattr(replay.fno_provider, "_get", lambda _: {"candles": rows})
    result = replay.historical_replay(end+dt.timedelta(days=2), day)
    assert result["status"] == "PARTIAL" and result["reason_code"] == "INSUFFICIENT_WARMUP"
    trend = next(s for s in result["strategies"] if s["template"] == TREND)
    opening = next(s for s in result["strategies"] if s["template"] == OPENING)
    assert trend["evaluation_status"] == "DATA_UNAVAILABLE" and not trend["evaluations"]
    assert opening["evaluation_status"] == "READY" and len(opening["evaluations"]) == 20
    trend_only = replay.historical_replay(end+dt.timedelta(days=2), day, [s for s in default_definitions() if s["template"] == TREND])
    assert trend_only["status"] == "DATA_UNAVAILABLE" and trend_only["verified_warmup_bars"] == 0
    opening_only = replay.historical_replay(end+dt.timedelta(days=2), day, [s for s in default_definitions() if s["template"] == OPENING])
    assert opening_only["status"] == "READY" and opening_only["required_warmup_bars"] == 0
