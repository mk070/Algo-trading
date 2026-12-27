"""API/ranking regressions using isolated test DB only (no broker or scheduler)."""
import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from app.lab.models_lab import LabEvaluation, LabStrategy, LabStudy, LabStudyStrategy
from app.lab.ranking import rank_strategies
from app.main import app


def _result(sid, hd, median, **kw):
    return {"strategy_id": sid, "holding_days": hd, "median_net_expectancy": median,
            "sample_ok": True, "total_trades": 150, "half_consistency": 0.5, **kw}


def test_ranking_assigns_one_best_horizon_per_strategy_by_score_not_input_order():
    rows = [_result("S01", 4, 0.1), _result("S01", 7, 0.5), _result("S02", 4, 0.9)]
    result = {(r["strategy_id"], r["holding_days"]): r for r in rank_strategies(rows)}
    assert result[("S02", 4)]["rank"] == 1
    assert result[("S01", 7)]["rank"] == 2
    assert result[("S01", 4)]["rank"] is None
    assert not result[("S01", 4)]["auto_selected"]
    assert sum(r["auto_selected"] for r in result.values()) == 2


def test_ranking_uses_latest_result_and_keeps_zero_median_as_zero():
    rows = [_result("S01", 4, 1.0, created_at="2026-12-01", id=1),
            _result("S01", 4, 0.0, created_at="2026-12-02", id=2, expectancy_r=2.0),
            _result("S02", 4, 0.1)]
    result = {(r["strategy_id"], r["holding_days"]): r for r in rank_strategies(rows)}
    assert len(result) == 2
    assert result[("S01", 4)]["id"] == 2
    assert result[("S02", 4)]["rank"] == 1


def test_ranking_limits_auto_selection_and_preserves_sample_gate():
    rows = [_result(f"S{i:02}", hd, 1 / i)
            for i in range(1, 8) for hd in (4, 7)]
    rows.append(_result("S99", 4, 999.0, total_trades=99))
    ranked = rank_strategies(rows)
    chosen = [r for r in ranked if r["auto_selected"]]
    assert len(chosen) == 5
    assert len({r["strategy_id"] for r in chosen}) == 5
    assert next(r for r in ranked if r["strategy_id"] == "S99")["rank"] is None


@pytest.mark.parametrize("payload", [
    {"holding_days": []}, {"holding_days": [0, 501]}, {"holding_days": [7, 7]},
    {"capital": -1}, {"risk_pct": -1}, {"max_positions": 0}, {"strategy_ids": []},
])
def test_run_all_invalid_requests_are_422_without_launching_worker(payload, monkeypatch):
    from app.lab import runner
    def must_not_submit(**kwargs):
        pytest.fail("Invalid request launched a backtest")
    monkeypatch.setattr(runner, "submit_backtest_job", must_not_submit)
    response = TestClient(app).post("/api/lab/run-all", json=payload)
    assert response.status_code == 422


@pytest.mark.parametrize("overrides", [
    {"name": " "}, {"strategies": []}, {"capital": -1}, {"holding_days": 0, "strategies": [{"strategy_id": "S01", "holding_days": 0}]},
    {"strategies": [{"strategy_id": "S01", "holding_days": 4}, {"strategy_id": "S01", "holding_days": 7}]},
    {"risk_pct": 9}, {"max_positions": 25}, {"kill_switch_threshold_pct": 0},
])
def test_invalid_study_request_leaves_records_unmodified(mem_db, overrides):
    payload = {"name": "Test Study", "strategies": [{"strategy_id": "S01", "holding_days": 7}], **overrides}
    before = mem_db.query(LabStudy).count()
    response = TestClient(app).post("/api/lab/study", json=payload)
    assert response.status_code == 422
    assert mem_db.query(LabStudy).count() == before


def test_valid_study_stores_typed_selection_and_partial_stale_metadata(mem_db, monkeypatch):
    strategy = LabStrategy(id="fixture-S", name="Fixture strategy", enabled=True,
                           parameters_json="{}", config_hash="test", min_history_bars=70)
    mem_db.add(strategy)
    mem_db.flush()
    client = TestClient(app)
    response = client.post("/api/lab/study", json={"name":"Fixture Study", "strategies":[{"strategy_id":"fixture-S", "holding_days":7}]})
    assert response.status_code == 200, response.text
    study_id = response.json()["study_id"]
    assert mem_db.query(LabStudyStrategy).filter_by(study_id=study_id).one().holding_days == 7
    now = dt.datetime.now(dt.timezone.utc)
    for i, status, date, error in [(1, "DONE", dt.date(2026,12,22), None),
                                    (2, "PARTIAL_STALE", dt.date(2026,12,23), json.dumps({"stale_symbols":["FIXTURE"]}))]:
        finished = now + dt.timedelta(seconds=i)
        mem_db.add(LabEvaluation(id=f"fixture-eval-{i}", study_id=study_id, status=status,
                                 completed_at=finished, started_at=finished, data_through_date=date, error_detail=error))
    mem_db.flush()
    monkeypatch.setattr("app.engine.research_loader.get_paper_data_staleness", lambda date: 1)
    detail = client.get(f"/api/lab/study/{study_id}").json()
    assert detail["data_through_date"] == "2026-12-23"
    assert detail["staleness"]["status"] == "PARTIAL_STALE"
    assert detail["staleness"]["stale_symbols"] == ["FIXTURE"]
    assert detail["strategies"] == [{"strategy_id": "fixture-S", "holding_days": 7}]


def test_latest_swing_backtest_requests_separate_research_window(mem_db, monkeypatch):
    from app.lab import runner
    captured = []
    monkeypatch.setattr(runner, "submit_backtest_job", lambda **kw: captured.append(kw) or "test-run")
    mem_db.add(LabStrategy(id="S01", name="Fixture", enabled=True, parameters_json="{}", config_hash="test", min_history_bars=70))
    mem_db.flush()
    client = TestClient(app)
    for path, payload in [("/api/lab/run", {"strategy_id": "S01", "holding_days": 7}), ("/api/lab/run-all", {"strategy_ids": ["S01"], "holding_days": [7]})]:
        assert client.post(path, json={**payload, "data_window": "untrusted"}).status_code == 422
        response = client.post(path, json={**payload, "data_window": "latest"})
        assert response.status_code == 200, response.text
        assert response.json()["data_window"] == "latest"
    assert len(captured) == 2 and all(row["data_window"] == "latest" for row in captured)


def test_latest_loader_rejects_stale_and_filters_stale_symbols(monkeypatch):
    import pandas as pd
    from app.lab import runner
    from app.engine import research_loader, calendars
    last = dt.date(2026,12,24)
    prev = dt.date(2026,12,23)
    monkeypatch.setattr(calendars, "get_last_completed_trading_session", lambda market: last)
    monkeypatch.setattr(research_loader, "load_research_bars_for_paper", lambda: ({"old":pd.DataFrame({"date":[prev]})}, prev))
    with pytest.raises(RuntimeError, match="Latest completed"):
        runner._load_latest_lab_bars()
    monkeypatch.setattr(research_loader, "load_research_bars_for_paper", lambda: ({"old":pd.DataFrame({"date":[prev]}),"fresh":pd.DataFrame({"date":[last]})}, last))
    bars, source = runner._load_latest_lab_bars()
    assert list(bars) == ["fresh"] and source == "database_latest_verified_400_sessions"
    assert runner.research_window("latest:"+"a"*57) == "latest"
    assert runner.research_window("a"*64) == "frozen"


def test_research_variant_accepts_only_effective_bounded_parameters(mem_db, monkeypatch):
    from app.lab import runner
    from app.lab.models_lab import LabStrategy
    captured = []
    monkeypatch.setattr(runner, "submit_backtest_job", lambda **kw: captured.append(kw) or "variant-run")
    base = {"ema_fast":9,"ema_slow":21,"vol_multiplier":1.2,"stop_atr_mult":1.5,"trend_sma":200}
    mem_db.add(LabStrategy(id="S10",name="EMA",enabled=True,parameters_json=json.dumps(base),config_hash="baseline",min_history_bars=230))
    mem_db.flush()
    client = TestClient(app)
    registry = client.get("/api/lab/strategies").json()
    specs = next(r for r in registry if r["id"]=="S10")["parameter_specs"]
    assert {p["key"] for p in specs} == {"ema_fast","ema_slow","vol_multiplier","stop_atr_mult"}
    payload={"strategy_id":"S10","holding_days":7,"data_window":"latest"}
    for overrides in ({"trend_sma":100},{"ema_fast":True},{"ema_fast":9.5},{"ema_fast":99},{"ema_fast":10**1000},{"ema_fast":30},{"ema_fast":9},{}):
        assert client.post("/api/lab/run",json={**payload,"parameter_overrides":overrides}).status_code==422
    assert client.post("/api/lab/run",json={**payload,"data_window":"frozen","parameter_overrides":{"ema_fast":10}}).status_code==422
    response=client.post("/api/lab/run",json={**payload,"parameter_overrides":{"ema_fast":10}})
    assert response.status_code==200 and response.json()["data_window"]=="variant"
    assert len(captured)==1 and captured[0]["data_window"]=="variant" and captured[0]["params"]=={**base,"ema_fast":10}
    assert json.loads(mem_db.query(LabStrategy).filter_by(id="S10").one().parameters_json)==base
    assert runner.research_window("variant:"+"a"*56)=="variant"


def test_research_data_fingerprint_identifies_exact_input_not_only_symbol_count():
    import pandas as pd
    from app.lab.runner import _research_data_fingerprint
    bars = pd.DataFrame({"date":["2026-12-24"],"open":[100.],"high":[101.],"low":[99.],"close":[100.5],"volume":[1000]})
    original=_research_data_fingerprint({"AAA":bars})
    assert original==_research_data_fingerprint({"AAA":bars.copy()})
    assert original!=_research_data_fingerprint({"BBB":bars})
    assert original!=_research_data_fingerprint({"AAA":bars.assign(close=100.6)})


def test_duplicate_backtest_requests_reuse_active_job_but_terminal_runs_are_retryable(mem_db, monkeypatch):
    from app.lab import runner
    from app.lab.models_lab import LabRun
    queued = []
    monkeypatch.setattr(runner, "_ensure_worker_started", lambda: None)
    monkeypatch.setattr(runner._job_queue, "put", queued.append)
    common = dict(db=mem_db, strategy_id="S01", holding_days=7, params={"ema_len":20}, data_window="latest")
    first = runner.submit_backtest_job(**common)
    assert runner.submit_backtest_job(**common) == first
    assert len(queued) == 1
    run = mem_db.query(LabRun).filter_by(id=first).one()
    run.status = "RUNNING"
    mem_db.commit()
    assert runner.submit_backtest_job(**common) == first
    assert len(queued) == 1
    changed = runner.submit_backtest_job(**{**common, "risk_pct":0.6})
    assert changed != first
    assert runner.submit_backtest_job(**{**common, "params":{"ema_len":25}, "data_window":"variant"}) != first
    run.status = "DONE"
    mem_db.commit()
    assert runner.submit_backtest_job(**common) != first
    assert len(queued) == 4


def test_exact_old_variant_status_and_bounded_result_lookup(mem_db):
    from app.lab.models_lab import LabRun, LabResult
    variants = ["old-variant", "new-variant"]
    for i, run_id in enumerate(variants):
        hash_ = "variant:" + str(i) * 56
        mem_db.add(LabRun(id=run_id, strategy_id="S01", holding_days=7, config_hash=hash_, status="DONE", capital=20000))
        mem_db.flush()
        mem_db.add(LabResult(run_id=run_id, strategy_id="S01", holding_days=7, config_hash=hash_, total_trades=i+20))
    mem_db.commit()
    client = TestClient(app)
    exact = client.get("/api/lab/runs/old-variant").json()
    assert exact["id"] == "old-variant" and exact["data_window"] == "variant"
    result = client.get("/api/lab/results?run_id=old-variant").json()
    assert len(result) == 1 and result[0]["run_id"] == "old-variant" and result[0]["total_trades"] == 20
    assert client.get("/api/lab/results?run_id=does-not-exist").json() == []
