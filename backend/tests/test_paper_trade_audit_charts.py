"""Read-only paper audit route regression tests; no live orders/provider/Telegram."""
import datetime as dt
import json
from fastapi.testclient import TestClient
from app.main import app
from app.models import DailyBar, SettingKV
from app.lab.models_lab import LabStudy, LabPaperTrade, LabPaperHolding, LabEvaluation
from app.lab.evaluator import ClosedTrade, OpenPosition
from app.lab.persist import persist_evaluation_result
from app.fno import service
from app.api import routes_fno
from app.fno import trade_chart
from app.fno.provider import IST
from app.settings import settings

D = lambda n: dt.date(2026, 1, n)
TOKEN = "paper-chart-fixture-token"
AUTH = {"Authorization": "Bearer " + TOKEN}


def setup_swing(db):
    db.add(LabStudy(id="swing-audit", name="Study", start_date=D(5), status="ACTIVE",
                    strategies_json="[]", capital=20000))
    for day in (5, 6, 7, 8, 9, 12):
        db.add(DailyBar(symbol="SBIN", date=D(day), open=100, high=110, low=90, close=102,
                        adj_close=102, volume=1000, source="upstox"))
    db.flush()


def test_new_swing_audit_exact_entry_and_planned_exit(mem_db):
    setup_swing(mem_db)
    closed = ClosedTrade(symbol="SBIN", strategy_id="S01", config_hash="fixture", signal_date=D(5),
                         entry_date=D(6), entry_price=100.125, exit_date=D(8), exit_price=104.375,
                         stop_price=95, qty=2, gross_pnl=8.5, costs=1.0, net_pnl=7.5,
                         r_multiple=.75, exit_reason="TIME_EXIT", planned_exit_date=D(8),
                         reason_text="Recorded", signal_context={"close": 102}, trade_key="key-a",
                         holding_days_target=2)
    holding = OpenPosition(symbol="SBIN", entry_date=D(9), entry_price=101.2, stop_price=95, qty=2,
                           planned_exit_date=D(12), signal_date=D(8), reason_text="Holding",
                           signal_context={}, trade_key="key-b", strategy_id="S02")
    persist_evaluation_result("swing-audit", {
        "status": "OK", "closed_trades": [closed], "open_positions": [holding],
        "data_through_date": D(9),
    }, mem_db)
    trade = mem_db.query(LabPaperTrade).filter_by(trade_key="key-a").one()
    h = mem_db.query(LabPaperHolding).filter_by(strategy_id="S02").one()
    client = TestClient(app)
    response = client.get(f"/api/lab/trade/paper/{trade.id}/chart").json()
    info = response["trade_info"]
    assert info["entry_date"] == "2026-01-06" and info["entry_price"] == 100.125
    assert info["exit_date"] == "2026-01-08" and info["exit_price"] == 104.375
    assert info["stop_price"] == 95 and info["target_price"] is None
    assert info["planned_exit_date"] == "2026-01-08"
    assert response["bars"][-1]["time"] == "2026-01-09"  # no future data beyond evaluation date
    assert len(response["bars"]) == 5
    assert next(m for m in response["markers"] if m["type"] == "SELL")["price"] == 104.375
    history = client.get(f"/api/lab/trade/paper/{trade.id}/chart?before=1&history_before=2026-01-09").json()
    assert history["bars"][0]["time"] == "2026-01-08"
    assert history["history"]["has_more"] is True and history["history"]["next_before"] == "2026-01-08"
    h_response = client.get(f"/api/lab/trade/holding/{h.id}/chart").json()
    assert h_response["trade_info"]["planned_exit_date"] == "2026-01-12"
    assert h_response["trade_info"]["entry_price"] == 101.2
    assert h_response["trade_info"]["exit_price"] is None
    detail = client.get("/api/lab/study/swing-audit/paper").json()
    assert detail["holdings"][0]["id"] == h.id
    assert detail["holdings"][0]["planned_exit_date"] == "2026-01-12"


def test_legacy_closed_trade_does_not_guess_entry_or_make_zero_price_exit(mem_db):
    setup_swing(mem_db)
    old = LabPaperTrade(study_id="swing-audit", strategy_id="S01", symbol="SBIN", side="SELL",
                        qty=2, exec_date=D(8), fill_price=104.35, gross_turnover=208.7,
                        net_cash_delta=8.7, gross_pnl=8.7, net_pnl=8.7, stop_price=95,
                        trade_key="legacy", signal_date=D(5), planned_exit_date=D(9))
    mem_db.add(old)
    mem_db.flush()
    data = TestClient(app).get(f"/api/lab/trade/paper/{old.id}/chart").json()
    assert data["trade_info"]["entry_price"] is None
    assert data["trade_info"]["entry_date"] is None
    assert data["trade_info"]["exit_price"] == 104.35
    assert not any(m["type"] == "BUY" for m in data["markers"])
    assert next(m for m in data["markers"] if m["type"] == "SELL")["price"] == 104.35
    assert data["bars"][-1]["time"] == "2026-01-08"


def make_events(db, expiry):
    strategy = next(iter(service.STRATEGIES))
    contract = {"instrument_key": "NSE_FO|12345", "expiry": expiry, "strike": 25000.0,
                "option_type": "CE", "lot_size": 65, "tick_size": 0.05}
    signal_key = "chart-signal"
    entry_at = "2026-12-28T04:32:00+00:00"
    exit_at = "2026-12-28T05:05:00+00:00"
    base = {"strategy_id": strategy, "signal_key": signal_key, "session_date": "2026-12-28", "contract": contract}
    for kind, extra in (
        ("SIGNAL", {"observed_at": "2026-12-28T04:30:00+00:00", "price": 99.0}),
        ("ENTRY", {"observed_at": entry_at, "price": 20.0, "stop_price": 15.0,
                   "planned_exit_at": "2026-12-28T05:02:00+00:00"}),
        ("EXIT", {"observed_at": exit_at, "price": 23.0, "entry_price": 20.0, "entered_at": entry_at,
                  "stop_price": 15.0, "planned_exit_at": "2026-12-28T05:02:00+00:00"}),
    ):
        eid = service._event_id(strategy, kind, signal_key)
        data = {**base, **extra, "event_type": kind, "event_id": eid}
        db.add(SettingKV(key=service.EVENT_PREFIX + eid, value_json=json.dumps(data)))
    db.flush()
    return strategy, contract, signal_key, service._event_id(strategy, "EXIT", signal_key)


def test_fno_owner_exact_contract_no_synthetic_candles(mem_db, monkeypatch):
    monkeypatch.setattr(settings, "app_token", TOKEN)
    now = dt.datetime(2026, 12, 29, 11, 0, tzinfo=IST)
    monkeypatch.setattr(routes_fno, "_now", lambda: now)
    strategy, contract, key, eid = make_events(mem_db, "2027-01-05")
    calls = []
    monkeypatch.setattr(trade_chart.fno_provider, "_contract_metadata", lambda _: {"NSE_FO|12345": contract})
    def history(path):
        calls.append(path)
        return {"candles": [["2026-12-28T09:15:00+05:30", 20, 21, 19, 20.5, 100]]}
    monkeypatch.setattr(trade_chart.fno_provider, "_get", history)
    client = TestClient(app)
    assert client.get(f"/api/fno/events/{eid}/chart").status_code == 401
    data = client.get(f"/api/fno/events/{eid}/chart", headers=AUTH).json()
    assert len(calls) == 1 and "NSE_FO%7C12345" in calls[0] and "NSE_INDEX" not in calls[0]
    assert len(data["bars"]) == 1 and data["history"]["status"] == "PARTIAL"
    assert data["trade_info"]["entry_price"] == 20 and data["trade_info"]["exit_price"] == 23
    assert data["trade_info"]["stop_price"] == 15 and data["trade_info"]["target_price"] is None
    assert data["trade_info"]["planned_exit_date"] == "2026-12-28T05:02:00+00:00"
    assert mem_db.query(SettingKV).count() == 3


def test_fno_expired_chart_honestly_unavailable_keeps_audit(mem_db, monkeypatch):
    monkeypatch.setattr(settings, "app_token", TOKEN)
    monkeypatch.setattr(routes_fno, "_now", lambda: dt.datetime(2027, 1, 6, 11, tzinfo=IST))
    _, _, _, eid = make_events(mem_db, "2027-01-05")
    calls = []
    def unexpected(*args, **kwargs):
        calls.append(True)
        raise AssertionError("Do not call provider for expired option")
    monkeypatch.setattr(trade_chart.fno_provider, "_contract_metadata", unexpected)
    monkeypatch.setattr(trade_chart.fno_provider, "_get", unexpected)
    data = TestClient(app).get(f"/api/fno/events/{eid}/chart", headers=AUTH).json()
    assert data["history"]["status"] == "DATA_UNAVAILABLE" and "expired" in data["history"]["note"]
    assert data["bars"] == [] and data["trade_info"]["entry_price"] == 20
    assert data["trade_info"]["exit_price"] == 23
    assert data["trade_info"]["target_price"] is None

    assert not calls


def test_fno_position_race_and_exact_identity(mem_db, monkeypatch):
    monkeypatch.setattr(settings, "app_token", TOKEN)
    monkeypatch.setattr(routes_fno, "_now", lambda: dt.datetime(2026, 12, 29, 11, tzinfo=IST))
    strategy = next(iter(service.STRATEGIES))
    state = service._initial_state()
    contract = {"instrument_key": "NSE_FO|12345", "expiry": "2027-01-05", "strike": 25000.0,
                "option_type": "PE", "lot_size": 65, "tick_size": 0.05}
    position = {"contract": contract, "signal_key": "precise-position", "session_date": "2026-12-29",
                "entered_at": "2026-12-29T04:32:00+00:00", "entry_price": 20.0,
                "stop_price": 15.0, "planned_exit_at": "2026-12-29T05:02:00+00:00",
                "last_mark_at": "2026-12-29T04:35:00+00:00"}
    state["accounts"][strategy]["open_position"] = position
    mem_db.add(SettingKV(key=service.STATE_KEY, value_json=json.dumps(state)))
    mem_db.flush()
    monkeypatch.setattr(trade_chart.fno_provider, "_contract_metadata",
                        lambda _: {"NSE_FO|12345": {**contract, "strike": 25100.0}})
    calls = []
    def not_allowed(path):
        calls.append(path)
        raise AssertionError("Wrong contract history")
    monkeypatch.setattr(trade_chart.fno_provider, "_get", not_allowed)
    client = TestClient(app)
    endpoint = f"/api/fno/positions/{strategy}/chart"
    assert client.get(endpoint, headers=AUTH, params={"signal_key": "old"}).status_code == 409
    data = client.get(endpoint, headers=AUTH, params={"signal_key": "precise-position"}).json()
    assert not calls and data["bars"] == []
    assert data["trade_info"]["status"] == "OPEN" and data["trade_info"]["entry_price"] == 20
    assert data["trade_info"]["stop_price"] == 15 and data["trade_info"]["exit_price"] is None
    assert data["history"]["status"] == "DATA_UNAVAILABLE"
