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
