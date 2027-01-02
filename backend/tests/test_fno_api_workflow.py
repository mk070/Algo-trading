"""Private F&O API/scheduling regression tests: no broker/data/Telegram requests."""
import datetime as dt
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml
from fastapi.testclient import TestClient

from app.api import routes_fno
from app.fno import service as fno_service
from app.main import app
from app.settings import settings

OWNER_TOKEN = "fixture-fno-owner-token"
HEADERS = {"Authorization": f"Bearer {OWNER_TOKEN}"}
OPEN_NOW = dt.datetime(2026, 12, 28, 4, 2, tzinfo=dt.timezone.utc)


@pytest.fixture
def service(monkeypatch):
    from app.fno import service as fno_service
    status = MagicMock(return_value={"status": "NOT_STARTED", "initialized": False,
                                     "accounts": [{"strategy_id": "fixture", "initial_capital": 20000, "cash": None, "equity": None}]})
    run = MagicMock(return_value={"status": "READY", "market_open": True, "provider_market_open": True, "source": "upstox",
                                  "as_of": OPEN_NOW.isoformat(), "candidates": [], "accounts": []})
    monkeypatch.setattr(fno_service, "get_paper_status", status)
    monkeypatch.setattr(fno_service, "run_paper_signals", run)
    monkeypatch.setattr(settings, "app_token", OWNER_TOKEN)
    monkeypatch.setattr(settings, "fno_paper_enabled", True)
    monkeypatch.setattr(settings, "fno_telegram_enabled", False)
    monkeypatch.setattr(settings, "upstox_analytics_token", "fixture-analytics-token")
    monkeypatch.setattr(settings, "upstox_access_token", None)
    monkeypatch.setattr(routes_fno, "_now", lambda: OPEN_NOW)
    return status, run


@pytest.mark.parametrize("path,method", [("/status", "GET"), ("/readiness", "GET"), ("/run", "POST"), ("/history", "GET"), ("/history/sessions", "GET"), ("/backtest", "GET"), ("/backtest/research", "POST"), ("/strategies/test", "PUT"),
    ("/lab/strategies", "GET"), ("/lab/strategies", "POST"), ("/lab/strategies/test", "PATCH")])
def test_all_fno_routes_require_owner_token_even_in_development(service, path, method):
    client = TestClient(app)
    for headers in ({}, {"Authorization": "Bearer wrong-token"}):
        response = client.request(method, "/api/fno" + path, headers=headers)
        assert response.status_code == 401
    service[0].assert_not_called()
    service[1].assert_not_called()


def test_placeholder_owner_configuration_fails_closed(service, monkeypatch):
    monkeypatch.setattr(settings, "app_token", "demo-token-change-in-prod")
    response = TestClient(app).get("/api/fno/status", headers={"Authorization": "Bearer demo-token-change-in-prod"})
    assert response.status_code == 401
    service[0].assert_not_called()


def test_status_and_readiness_are_private_read_only(service):
    client = TestClient(app)
    response = client.get("/api/fno/readiness", headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"].startswith("private, no-store")
    payload = response.json()
    assert payload["status"] == "READY" and payload["schema_status"] == "READY" and payload["calendar_open"] is True
    assert "fixture-analytics-token" not in response.text and OWNER_TOKEN not in response.text
    assert payload["provider_configured"] is True
    service[0].assert_not_called()
    service[1].assert_not_called()
    status = client.get("/api/fno/status", headers=HEADERS)
    assert status.json()["initialized"] is False
    assert status.json()["accounts"][0]["cash"] is None
    assert status.json()["accounts"][0]["equity"] is None
    assert status.json()["snapshot_is_historical"] is True
    assert status.headers["cache-control"].startswith("private, no-store")
    service[0].assert_called_once()
    service[1].assert_not_called()


def test_evaluation_uses_server_clock_and_not_supplied_snapshot(service):
    response = TestClient(app).post("/api/fno/run?now=1999-01-01", headers=HEADERS,
                                    json={"snapshot": {"status": "fake", "spot": 500}})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "READY"
    assert response.json()["snapshot_age_seconds"] == 0
    assert response.json()["provider_market_open"] is True
    assert response.json()["paper_only"] is True
    service[1].assert_called_once()
    assert "now" not in service[1].call_args.kwargs  # service captures post-fetch server time
    assert "snapshot" not in service[1].call_args.kwargs


@pytest.mark.parametrize("date", [dt.datetime(2026, 12, 25, 4, 2, tzinfo=dt.timezone.utc),  # NSE holiday
                                  dt.datetime(2026, 12, 26, 4, 2, tzinfo=dt.timezone.utc),  # Saturday
                                  dt.datetime(2026, 12, 28, 10, 1, tzinfo=dt.timezone.utc), # after close
                                  dt.datetime(2026, 12, 28, 3, 44, tzinfo=dt.timezone.utc)])
def test_no_provider_evaluation_outside_regular_nse_hours(service, monkeypatch, date):
    monkeypatch.setattr(routes_fno, "_now", lambda: date)
    response = TestClient(app).post("/api/fno/run", headers=HEADERS)
    assert response.json()["status"] == "MARKET_CLOSED"
    assert response.json()["run_allowed"] is False
    service[1].assert_not_called()


def test_unknown_calendar_year_fails_closed(service, monkeypatch):
    monkeypatch.setattr(routes_fno, "_now", lambda: dt.datetime(2099, 1, 5, 4, 2, tzinfo=dt.timezone.utc))
    assert TestClient(app).post("/api/fno/run", headers=HEADERS).json()["reason"] == "CALENDAR_UNVERIFIED"
    service[1].assert_not_called()


def test_missing_provider_and_disabled_flag_block_evaluation(service, monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(settings, "fno_paper_enabled", False)
    assert client.post("/api/fno/run", headers=HEADERS).json()["status"] == "DISABLED"
    assert client.get("/api/fno/readiness", headers=HEADERS).json()["reason"] == "FNO_DISABLED"
    monkeypatch.setattr(settings, "fno_paper_enabled", True)
    monkeypatch.setattr(settings, "upstox_analytics_token", "your_upstox_analytics_token")
    assert client.post("/api/fno/run", headers=HEADERS).json()["reason"] == "PROVIDER_NOT_CONFIGURED"
    service[1].assert_not_called()


def test_missing_schema_prevents_market_data_request(service, monkeypatch):
    monkeypatch.setattr(routes_fno, "_schema_ready", lambda db: False)
    client = TestClient(app)
    assert client.get("/api/fno/readiness", headers=HEADERS).json()["reason"] == "DATABASE_SCHEMA_NOT_READY"
    assert client.post("/api/fno/run", headers=HEADERS).json()["reason"] == "DATABASE_SCHEMA_NOT_READY"
    service[1].assert_not_called()


def test_closed_market_still_exposes_prior_record_as_historical(service, monkeypatch):
    closed = dt.datetime(2026, 12, 28, 10, 30, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(routes_fno, "_now", lambda: closed)
    service[0].return_value = {"status": "READY", "source": "upstox", "market_open": True, "provider_market_open": True,
                              "as_of": OPEN_NOW.isoformat(), "reason": "prior observed snapshot", "candidates": []}
    result = TestClient(app).get("/api/fno/status", headers=HEADERS).json()
    assert result["status"] == "MARKET_CLOSED" and result["last_run_status"] == "READY"
    assert result["last_run_reason"] == "prior observed snapshot"
    assert result["snapshot_is_historical"] is True and result["snapshot_age_seconds"] > 60
    assert result["calendar_open"] is False
    service[1].assert_not_called()


@pytest.mark.parametrize("now,expected", [(OPEN_NOW, True),
    (dt.datetime(2026, 12, 25, 4, 2, tzinfo=dt.timezone.utc), False),
    (dt.datetime(2026, 12, 26, 4, 2, tzinfo=dt.timezone.utc), False),
    (dt.datetime(2026, 12, 28, 10, 2, tzinfo=dt.timezone.utc), False),
    (dt.datetime(2099, 1, 5, 4, 2, tzinfo=dt.timezone.utc), False)])
def test_workflow_local_timestamp_gate_matches_schedule(tmp_path, monkeypatch, now, expected):
    repo = Path(__file__).resolve().parents[2]
    workflow = yaml.load((repo / ".github/workflows/fno_signals.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert workflow["on"]["schedule"][0]["cron"] == "2,17,32,47 4-9 * * 1-5"
    assert workflow["on"]["workflow_dispatch"]["inputs"]["preflight_only"]["default"] == "true"
    step = next(s for s in workflow["jobs"]["paper-signals"]["steps"] if s.get("id") == "session")
    script = step["run"].split("python3 - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(dt, "datetime", Clock)
    output = tmp_path / "gha-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("PREFLIGHT_ONLY", "false")
    exec(compile(script, "fno-workflow-session-gate", "exec"), {})
    expected_text = str(expected).lower()
    assert f"contact_backend={expected_text}" in output.read_text()
    assert f"run_paper={expected_text}" in output.read_text()


def test_lab_endpoints_read_create_edit_activate_and_reject_invalid(service, mem_db):
    from app.fno.service import STATE_KEY
    from app.models import SettingKV
    client = TestClient(app)
    data = client.get("/api/fno/lab/strategies", headers=HEADERS)
    assert data.status_code == 200 and data.headers["cache-control"].startswith("private, no-store")
    assert len(data.json()["strategies"]) == 2 and data.json()["max_strategies"] == 6
    assert {item["strategy_id"] for item in data.json()["research_candidates"]} == {"ORB_RETEST_V1", "EMA_RECLAIM_V1", "FAILED_ORB_V1", "TREND_ORB_V1", "REGIME_ORB_V1"}
    assert all(item["kind"] == "RESEARCH_ONLY" for item in data.json()["research_candidates"])
    assert mem_db.query(SettingKV).filter_by(key=STATE_KEY).count() == 0
    path = "/api/fno/lab/strategies"
    for parameters in ({"opening_bars": 10}, {"opening_bars": True}, {"opening_bars": 2.0},
                       {"opening_bars": 2, "unsupported": 1}, {}):
        assert client.post(path, headers=HEADERS, json={"name": "Bad variant", "template": "OPENING_RANGE",
                                                     "parameters": parameters}).status_code == 422
    assert client.post(path, headers=HEADERS, json={"name": "Bad variant", "template": "arbitrary",
                                                   "parameters": {}}).status_code == 422
    created = client.post(path, headers=HEADERS, json={"name": "A variant", "template": "OPENING_RANGE",
                                                      "parameters": {"opening_bars": 3}})
    assert created.status_code == 201, created.text
    record = created.json()
    assert record["initial_capital"] == 20000 and record["enabled"] is False
    sid = record["strategy_id"]
    response = client.patch(path + "/" + sid, headers=HEADERS, json={"parameters": {"opening_bars": 2}})
    assert response.status_code == 200 and response.json()["revision"] == 2
    assert client.put("/api/fno/strategies/" + sid, headers=HEADERS, json={"enabled": True}).status_code == 200
    assert client.get("/api/fno/history?strategy_id=missing", headers=HEADERS).status_code == 404
    for n in range(3):
        response = client.post(path, headers=HEADERS, json={"name": "Variant " + str(n), "template": "OPENING_RANGE",
                                                           "parameters": {"opening_bars": 2}})
        assert response.status_code == 201
    assert len(client.get(path, headers=HEADERS).json()["strategies"]) == 6
    response = client.post(path, headers=HEADERS, json={"name": "Too many", "template": "OPENING_RANGE",
                                                        "parameters": {"opening_bars": 2}})
    assert response.status_code == 409


def test_lab_active_edit_rejected(service):
    client = TestClient(app)
    sid = client.get("/api/fno/lab/strategies", headers=HEADERS).json()["strategies"][0]["strategy_id"]
    assert client.patch("/api/fno/lab/strategies/" + sid, headers=HEADERS,
                        json={"name": "Not allowed"}).status_code == 409


def test_lab_replay_route_resolves_saved_strategy_even_when_paused(service, monkeypatch):
    from app.fno import replay
    from app.fno.provider import _expected_slots, IST
    day = dt.date(2026, 12, 24)
    end = dt.datetime.combine(day, dt.time(15, 30), IST)
    slots = _expected_slots(day - dt.timedelta(days=10), day, end)
    monkeypatch.setattr(replay.fno_provider, "_get",
                        lambda _: {"candles": [[t.isoformat(), 25000, 25001, 24999, 25000, 0] for t in slots]})
    client = TestClient(app)
    created = client.post("/api/fno/lab/strategies", headers=HEADERS,
                          json={"name": "Selected replay", "template": "OPENING_RANGE", "parameters": {"opening_bars": 4}}).json()
    sid = created["strategy_id"]
    response = client.get("/api/fno/history", headers=HEADERS,
                          params={"strategy_id": sid, "day": day.isoformat()})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "READY" and not body["fills_available"]
    assert len(body["strategies"]) == 1 and len(body["candles"]) == 25
    chosen = body["strategies"][0]
    assert chosen["strategy_id"] == sid and chosen["name"] == "Selected replay"
    assert chosen["parameters"] == {"opening_bars": 4} and chosen["revision"] == 1 and not chosen["enabled"]


def test_backtest_is_private_read_only_and_bounded(service, monkeypatch):
    from app.fno import backtest, service as fno_service
    comparison = MagicMock(return_value={"status": "DATA_UNAVAILABLE", "strategies": []})
    definitions = MagicMock(return_value=[])
    monkeypatch.setattr(backtest, "historical_comparison", comparison)
    monkeypatch.setattr(fno_service, "strategy_definitions", definitions)
    client = TestClient(app)
    assert client.get("/api/fno/backtest?days=91", headers=HEADERS).status_code == 422
    comparison.assert_not_called()
    response = client.get("/api/fno/backtest?days=14", headers=HEADERS)
    assert response.status_code == 200
    assert response.headers["cache-control"].startswith("private, no-store")
    comparison.assert_called_once()
    service[1].assert_not_called()


def test_custom_paused_fno_strategy_is_in_backtest_comparison(service, monkeypatch):
    from app.fno import backtest
    from app.fno.provider import _expected_slots, IST
    from app.engine.calendars import get_last_completed_trading_session
    latest = get_last_completed_trading_session("IN", OPEN_NOW)
    first = latest - dt.timedelta(days=13)
    slots = _expected_slots(first-dt.timedelta(days=10), latest, dt.datetime.combine(latest,dt.time(15,30),IST))
    monkeypatch.setattr(backtest.fno_provider,"_get",lambda _: {"candles":[[t.isoformat(),25000,25001,24999,25000,0] for t in slots]})
    client=TestClient(app)
    created=client.post("/api/fno/lab/strategies",headers=HEADERS,json={"name":"Custom backtest fixture", "template":"OPENING_RANGE","parameters":{"opening_bars":3}}).json()
    sid=created["strategy_id"]
    edited=client.patch("/api/fno/lab/strategies/"+sid,headers=HEADERS,json={"parameters":{"opening_bars":4}})
    assert edited.status_code==200
    response=client.get("/api/fno/backtest?days=14",headers=HEADERS)
    assert response.status_code==200,response.text
    result=response.json()
    assert result["status"]=="READY"
    chosen=next(x for x in result["strategies"] if x["strategy_id"]==sid)
    assert chosen["revision"]==2 and not chosen["enabled"] and chosen["parameters"]=={"opening_bars":4}
    assert chosen["closed_sample_net_pnl"] is None and result["archive_samples"]==0


def test_research_draft_all_registered_rules_private_bounded_and_no_paper_writes(service, mem_db, monkeypatch):
    from app.fno import backtest
    from app.fno.provider import _expected_slots, IST
    from app.engine.calendars import get_last_completed_trading_session
    from app.models import SettingKV
    latest = get_last_completed_trading_session("IN", OPEN_NOW)
    first = latest - dt.timedelta(days=13)
    slots = _expected_slots(first-dt.timedelta(days=10), latest, dt.datetime.combine(latest,dt.time(15,30),IST))
    provider = MagicMock(return_value={"candles":[[t.isoformat(),25000,25001,24999,25000,0] for t in slots]})
    monkeypatch.setattr(backtest.fno_provider,"_get",provider)
    client=TestClient(app)
    original=client.get("/api/fno/lab/strategies",headers=HEADERS).json()
    templates={t["id"]:t for t in original["templates"]}
    cases=[(d,templates[d["template"]]["parameters"]) for d in original["strategies"]]+[(d,d["parameter_specs"]) for d in original["research_candidates"]]
    endpoint="/api/fno/backtest/research"
    for baseline,specs in cases:
        params=dict(baseline["parameters"]); spec=specs[0]; params[spec["key"]]=spec["max"]
        request={"strategy_id":baseline["strategy_id"],"baseline_revision":baseline["revision"],"parameters":params,"days":14}
        before=provider.call_count
        for wrong in ({**request,"baseline_revision":99},{**request,"days":91},{**request,"parameters":{**params,"unknown":0}},{**request,"parameters":{**params,spec["key"]:True}},{**request,"parameters":{**params,spec["key"]:10**1000}},{**request,"parameters":baseline["parameters"]},{**request,"activate":True}):
            assert client.post(endpoint,headers=HEADERS,json=wrong).status_code==422
        assert provider.call_count==before
        response=client.post(endpoint,headers=HEADERS,json=request)
        assert response.status_code==200,response.text
        result=response.json(); assert result["status"]=="READY" and len(result["strategies"])==len(cases)+1
        assert provider.call_count==before+1
        variant=next(s for s in result["strategies"] if s["kind"]=="RESEARCH_DRAFT")
        canonical=next(s for s in result["strategies"] if s["strategy_id"]==baseline["strategy_id"])
        assert variant["baseline_id"]==canonical["strategy_id"] and variant["baseline_parameters"]==canonical["parameters"]==baseline["parameters"]
        assert variant["parameters"]==params and variant["strategy_id"]!="" and len(variant["draft_fingerprint"])==64
        assert variant["closed_sample_net_pnl"] is None and not variant["option_profit_validated"]
        assert response.headers["cache-control"].startswith("private, no-store")
    assert client.get("/api/fno/lab/strategies",headers=HEADERS).json()==original
    assert mem_db.query(SettingKV).count()==0
    service[1].assert_not_called()


def test_90_day_fno_directional_window_uses_bounded_disjoint_chunks(service, mem_db, monkeypatch):
    from app.fno import backtest
    from app.fno.provider import _expected_slots, IST, DataUnavailable
    from app.engine.calendars import get_last_completed_trading_session
    latest=get_last_completed_trading_session("IN",OPEN_NOW)
    windows=[]
    def history(path):
        end,start=map(dt.date.fromisoformat,path.rsplit("/",2)[-2:])
        windows.append((start,end))
        assert (end-start).days<30
        slots=_expected_slots(start,end,dt.datetime.combine(end,dt.time(15,30),IST))
        return {"candles":[[t.isoformat(),25000,25001,24999,25000,0] for t in slots]}
    monkeypatch.setattr(backtest.fno_provider,"_get",history)
    client=TestClient(app)
    result=client.get("/api/fno/backtest?days=90",headers=HEADERS).json()
    assert result["status"]=="READY" and result["history_requests"]==len(windows)==4
    assert windows[0][0]==latest-dt.timedelta(days=99) and windows[-1][1]==latest
    assert all(left[1]+dt.timedelta(days=1)==right[0] for left,right in zip(windows,windows[1:]))
    # Special-session candles are correctly excluded; only regular hours qualify.
    from app.engine.calendars import get_expected_trading_days, get_session_hours
    special=[day.isoformat() for day in get_expected_trading_days("IN",latest-dt.timedelta(days=89),latest)
             if get_session_hours("IN",day)[:2]!=(dt.time(9,15),dt.time(15,30))]
    assert result["missing_sessions"]==special and result["archive_samples"]==0
    assert all(s["closed_sample_net_pnl"] is None for s in result["strategies"])
    windows.clear()
    def fail_second(path):
        if len(windows)==1:
            windows.append((None,None)); raise DataUnavailable("FIXTURE_RATE_LIMIT")
        return history(path)
    monkeypatch.setattr(backtest.fno_provider,"_get",fail_second)
    partial=client.get("/api/fno/backtest?days=90",headers=HEADERS).json()
    assert partial["history_requests"]==len(windows)==2 and partial["history_unavailable_from"]
    assert partial["missing_sessions"] and partial["evaluated_sessions"]


def test_owner_private_aggregate_report_persists_without_raw_events_or_paper_state(service, mem_db, monkeypatch):
    import json
    from app.api.routes_fno import REPORT_KEY
    from app.fno import backtest
    from app.fno.service import STATE_KEY
    from app.models import SettingKV
    calls=[]
    def compare(*args,**kwargs):
        calls.append(1)
        return {"status":"READY","reason":"Directional only","start_date":"2026-12-05","end_date":"2026-12-24","source":"fixture","archive_samples":0,"virtual_capital":20000,"fee_model_date":"2026-12-26","evaluated_sessions":["2026-12-24"],"missing_sessions":[],"warmup_sessions":[],"strategies":[{"strategy_id":"fixture","name":"Fixture","kind":"CURRENT_RULE","trigger_count":1,"directional_hits":1,"directional_hit_rate":100,"closed_sample_count":0,"closed_sample_net_pnl":None,"closed_sample_expectancy":None,"closed_sample_two_tick_stress_net":None,"execution_diagnostic":"ALL_LOTS_OVER_CAP","mean_signed_points":1.25,"directional_halves":[{"count":0,"mean_points":None},{"count":1,"mean_points":1.25}],"trial_counts":{"ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP":1},"premium_risk_cap":2000,"min_rejected_capital":13801.31,"events":[{"underlying_close":12345.6,"sampled_option":{"instrument_key":"RAW_PRIVATE_FIXTURE","entry_price":100}}]}]}
    monkeypatch.setattr(backtest,"historical_comparison",compare)
    client=TestClient(app);path="/api/fno/backtest/report"
    assert client.get(path).status_code==401
    assert client.get(path,headers=HEADERS).json()["status"]=="NO_REPORT" and calls==[]
    assert client.post(path,headers=HEADERS,json={"days":20,"strategy_id":"missing"}).status_code==422
    run=client.post(path,headers=HEADERS,json={"days":20})
    assert run.status_code==200 and run.json()["summary_persisted"] is True and run.json()["strategies"][0]["events"]
    record=mem_db.query(SettingKV).filter_by(key=REPORT_KEY).one(); stored=json.loads(record.value_json)
    assert stored["saved_summary_only"] and stored["strategies"][0]["events"]==[] and "RAW_PRIVATE_FIXTURE" not in record.value_json and "12345.6" not in record.value_json
    assert mem_db.query(SettingKV).filter_by(key=STATE_KEY).count()==0
    report=client.get(path,headers=HEADERS).json()
    assert report==stored and len(calls)==1 and report["strategies"][0]["closed_sample_net_pnl"] is None
    strategy=report["strategies"][0]
    assert strategy["closed_sample_expectancy"] is None and strategy["closed_sample_two_tick_stress_net"] is None
    assert strategy["execution_diagnostic"] == "ALL_LOTS_OVER_CAP"
    assert strategy["mean_signed_points"] == 1.25 and strategy["directional_halves"][1]["mean_points"] == 1.25
    assert strategy["trial_counts"]["ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP"] == 1
    assert strategy["premium_risk_cap"] == 2000 and strategy["min_rejected_capital"] == 13801.31
    monkeypatch.setattr(backtest,"historical_comparison",lambda *a,**k:{"status":"DATA_UNAVAILABLE","reason":"Fixture unavailable"})
    assert client.post(path,headers=HEADERS,json={"days":20}).json()["summary_persisted"] is False
    assert client.get(path,headers=HEADERS).json()==stored


def test_replay_calendar_is_private_and_provider_free(service, monkeypatch):
    from app.fno import replay
    provider = MagicMock(side_effect=AssertionError("unexpected historical call"))
    registry = MagicMock(side_effect=AssertionError("unexpected database call"))
    monkeypatch.setattr(replay.fno_provider, "_get", provider)
    monkeypatch.setattr(fno_service, "strategy_definitions", registry)
    response = TestClient(app).get("/api/fno/history/sessions", headers=HEADERS)
    assert response.status_code == 200 and response.headers["cache-control"].startswith("private, no-store")
    assert response.json()["latest_completed_session"] == "2026-12-24"
    provider.assert_not_called()
    registry.assert_not_called()


def test_replay_pool_timeout_is_specific_and_never_requests_provider(service, monkeypatch):
    from sqlalchemy.exc import TimeoutError
    from app.fno import replay
    provider = MagicMock(side_effect=AssertionError("unexpected historical call"))
    monkeypatch.setattr(replay, "historical_replay", provider)
    monkeypatch.setattr(fno_service, "strategy_definitions", MagicMock(side_effect=TimeoutError("private connection detail")))
    response = TestClient(app).get("/api/fno/history", headers=HEADERS)
    assert response.status_code == 503
    assert "database connection pool timeout" in response.json()["detail"]
    assert "no historical provider request" in response.json()["detail"]
    assert "private connection detail" not in response.text and response.headers["cache-control"].startswith("private, no-store")
    provider.assert_not_called()


def test_replay_returns_connection_to_pool_before_historical_io(monkeypatch):
    from fastapi import Response
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import QueuePool
    from app.fno import replay
    from app.fno.strategy_rules import default_definitions
    engine = create_engine("sqlite:///:memory:", poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=0.1)
    try:
        with Session(engine) as db:
            def read_registry(session):
                session.execute(text("SELECT 1"))
                assert engine.pool.checkedout() == 1
                return default_definitions()
            def historical_io(*_, **kwargs):
                assert engine.pool.checkedout() == 0 and not db.in_transaction()
                # Another read can borrow the only connection while replay runs.
                with engine.connect() as connection:
                    assert connection.execute(text("SELECT 1")).scalar() == 1
                assert len(kwargs["definitions"]) == 2
                return {"status": "READY"}
            monkeypatch.setattr(fno_service, "strategy_definitions", read_registry)
            monkeypatch.setattr(replay, "historical_replay", historical_io)
            assert routes_fno.historical_strategy_replay(Response(), db=db)["status"] == "READY"
    finally:
        engine.dispose()


@pytest.mark.parametrize("route", ["comparison", "research_draft", "aggregate_report"])
def test_historical_comparisons_release_pool_before_provider_and_compute(route, monkeypatch):
    import json
    from fastapi import Response
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import QueuePool
    from app.fno import backtest
    from app.fno.provider import _expected_slots, IST
    from app.fno.strategy_rules import default_definitions
    from app.models import SettingKV
    engine = create_engine("sqlite:///:memory:", poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=0.1)
    SettingKV.__table__.create(engine)
    compare = backtest.compare_candles
    provider_calls = []
    try:
        with Session(engine) as db:
            def read_registry(session):
                session.execute(text("SELECT 1"))
                assert engine.pool.checkedout() == 1
                return default_definitions()
            def history(path):
                assert engine.pool.checkedout() == 0 and not db.in_transaction()
                with engine.connect() as connection:
                    assert connection.execute(text("SELECT 1")).scalar() == 1
                provider_calls.append(path)
                end,start=map(dt.date.fromisoformat,path.rsplit("/",2)[-2:])
                slots=_expected_slots(start,end,dt.datetime.combine(end,dt.time(15,30),IST))
                return {"candles":[[t.isoformat(),25000,25001,24999,25000,0] for t in slots]}
            def compare_without_pool(*args, **kwargs):
                assert engine.pool.checkedout() == 0 and not db.in_transaction()
                with engine.connect() as connection:
                    assert connection.execute(text("SELECT 1")).scalar() == 1
                return compare(*args, **kwargs)
            monkeypatch.setattr(fno_service, "strategy_definitions", read_registry)
            monkeypatch.setattr(backtest.fno_provider, "_get", history)
            monkeypatch.setattr(backtest, "compare_candles", compare_without_pool)
            monkeypatch.setattr(routes_fno, "_now", lambda: OPEN_NOW)
            if route == "comparison":
                result=routes_fno.backtest_comparison(Response(), days=14, db=db)
            elif route == "research_draft":
                req=routes_fno.HistoricalDraftRequest(strategy_id="NIFTY_15M_20BAR_EMA50", baseline_revision=1, parameters={"lookback_bars":15,"ema_period":50}, days=14)
                result=routes_fno.backtest_research_draft(req, Response(), db=db)
                assert any(s["kind"] == "RESEARCH_DRAFT" for s in result["strategies"])
            else:
                result=routes_fno.run_historical_report(routes_fno.HistoricalReportRequest(days=14), Response(), db=db)
                assert result["summary_persisted"]
            assert result["status"] == "READY" and len(provider_calls) == 1 and engine.pool.checkedout() == 0
            rows=db.query(SettingKV).all()
            if route == "aggregate_report":
                assert len(rows)==1 and rows[0].key == routes_fno.REPORT_KEY
                report=json.loads(rows[0].value_json)
                assert report["saved_summary_only"] and all(not s["events"] for s in report["strategies"])
            else:
                assert rows == []
    finally:
        engine.dispose()
