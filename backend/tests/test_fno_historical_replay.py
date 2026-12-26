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
