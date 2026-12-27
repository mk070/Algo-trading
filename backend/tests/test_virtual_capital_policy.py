"""Fixed virtual-capital regressions; no live jobs, external APIs or production records."""
import datetime as dt
import json
import queue
from unittest.mock import MagicMock

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.api.routes_lab import RunAllRequest, RunRequest, StudyCreateRequest
from app.api import routes_paper_trading
from app.engine.paper_broker import PaperAccount
from app.engine.replay_runner import HistoricalReplayRunner
from app.lab import evaluator, runner
from app.lab.models_lab import LabResult, LabRun, LabStrategy, LabStudy, LabStudyStrategy, LabTomorrowOrder
from app.main import app
from app.virtual_capital import VIRTUAL_CAPITAL_INR


def _strategies(db):
    db.add_all([LabStrategy(id=sid, name=sid, parameters_json="{}", config_hash="fixture", enabled=True)
                for sid in ("S01", "S02")])
    db.flush()


@pytest.mark.parametrize("capital", [17500, 19999, 20001, 500000])
def test_nonstandard_capital_rejected_at_new_api_boundaries(capital, monkeypatch):
    launch = MagicMock()
    monkeypatch.setattr(runner, "submit_backtest_job", launch)
    client = TestClient(app)
    requests = [("/api/lab/run", {"strategy_id": "S01", "holding_days": 7}),
                ("/api/lab/run-all", {"holding_days": [4, 7]}),
                ("/api/lab/study", {"name": "fixture", "strategies": [{"strategy_id": "S01"}]})]
    for path, payload in requests:
        assert client.post(path, json={**payload, "capital": capital}).status_code == 422
    launch.assert_not_called()


def test_default_and_single_or_batch_jobs_each_use_exact_fixed_capital(mem_db, monkeypatch):
    _strategies(mem_db)
    jobs = queue.Queue()
    monkeypatch.setattr(runner, "_ensure_worker_started", lambda: None)
    monkeypatch.setattr(runner, "_job_queue", jobs)
    assert RunRequest(strategy_id="S01", holding_days=7).capital == VIRTUAL_CAPITAL_INR == 20000
    assert RunAllRequest().capital == VIRTUAL_CAPITAL_INR
    assert StudyCreateRequest(name="study", strategies=[{"strategy_id": "S01"}]).capital == VIRTUAL_CAPITAL_INR
    client = TestClient(app)
    single = client.post("/api/lab/run", json={"strategy_id": "S01", "holding_days": 7})
    assert single.status_code == 200 and single.json()["capital"] == 20000
    batch = client.post("/api/lab/run-all", json={"strategy_ids": ["S01", "S02"], "holding_days": [4, 7]})
    assert batch.status_code == 200 and batch.json()["count"] == 4
    assert all(r.capital == 20000 for r in mem_db.query(LabRun).all())
    # Single S01/7 is also in the batch. Identical pending jobs are reused,
    # but every unique requested strategy/horizon still has exactly 20k.
    assert jobs.qsize() == 4
    assert next(item["run_id"] for item in batch.json()["submitted"] if item["strategy_id"] == "S01" and item["holding_days"] == 7) == single.json()["run_id"]
    assert all(jobs.get_nowait()["capital"] == 20000 for _ in range(4))
    with pytest.raises(ValueError, match="20,000"):
        runner.submit_backtest_job(mem_db, "S01", 7, {}, capital=17500)


def test_new_study_allocates_20k_independently_to_every_strategy(mem_db, monkeypatch):
    _strategies(mem_db)
    client = TestClient(app)
    created = client.post("/api/lab/study", json={"name": "two strategy test", "strategies": [{"strategy_id": "S01"}, {"strategy_id": "S02"}]})
    assert created.status_code == 200 and created.json()["capital_per_strategy"] == 20000
    study_id = created.json()["study_id"]
    study = mem_db.query(LabStudy).filter_by(id=study_id).one()
    assert study.capital == 20000
    dates = [study.start_date - dt.timedelta(days=55) + dt.timedelta(days=i) for i in range(58)]
    df = pd.DataFrame({"date": dates, "open": 100.0, "high": 102.0, "low": 99.0,
                       "close": 101.0, "volume": 100000, "atr14": 3.0})
    signal = lambda frame, params: pd.Series([i == len(frame) - 1 for i in range(len(frame))], index=frame.index)
    monkeypatch.setitem(evaluator.SIGNAL_FUNCTIONS, "S01", signal)
    monkeypatch.setitem(evaluator.SIGNAL_FUNCTIONS, "S02", signal)
    result = evaluator.evaluate_study(study_id=study_id, db=mem_db, preloaded_bars={"TCS": df},
                                      preloaded_data_through_date=dates[-1], allow_stale_for_test=True)
    assert result["status"] == "OK"
    assert set(result["daily_equity"]) == {"S01", "S02"}
    for sid in ("S01", "S02"):
        assert result["daily_equity"][sid][0]["cash"] == result["daily_equity"][sid][0]["total_equity"] == 20000
        order = result["tomorrow_orders"][sid][0]
        assert order["research_qty"] == order["practical_qty"] > 0
    listed = client.get("/api/lab/study").json()[0]
    assert listed["capital_per_strategy"] == 20000 and listed["legacy_capital"] is False


def test_rank_excludes_legacy_capital_without_rewriting_evidence(mem_db):
    for run_id, capital, score in (("new", 20000, 0.3), ("old", 500000, 9.9)):
        mem_db.add(LabRun(id=run_id, strategy_id="S01", holding_days=7, capital=capital, config_hash="hash", status="DONE"))
        mem_db.flush()
        mem_db.add(LabResult(run_id=run_id, strategy_id="S01", holding_days=7, config_hash="hash", total_trades=150,
                             sample_ok=True, median_net_expectancy=score))
    mem_db.add(LabStudy(id="legacy", name="legacy", start_date=dt.date(2026, 1, 1), capital=17500, strategies_json="[]"))
    mem_db.flush()
    client = TestClient(app)
    ranking = client.get("/api/lab/rank").json()
    assert ranking["legacy_results_count"] == 1 and ranking["capital_per_strategy"] == 20000
    assert len(ranking["ranked"]) == 1 and ranking["ranked"][0]["run_id"] == "new"
    items = {r["run_id"]: r for r in client.get("/api/lab/results").json()}
    assert items["old"]["capital"] == 500000 and items["old"]["legacy_capital"] is True
    assert items["new"]["legacy_capital"] is False
    assert {r["id"]: r["capital"] for r in client.get("/api/lab/runs").json()} == {"new": 20000, "old": 500000}
    assert client.get("/api/lab/study").json()[0]["capital"] == 17500
    assert mem_db.query(LabRun).filter_by(id="old").one().capital == 500000


def test_new_replay_capital_fixed_and_archived_result_preserved(tmp_path):
    assert PaperAccount("fixture", "fixture strategy").initial_capital == 20000
    target = tmp_path / "never-created"
    with pytest.raises(ValueError, match="20,000"):
        HistoricalReplayRunner(output_dir=str(target), initial_capital=17500)
    assert not target.exists()
    old_result = tmp_path / "replay_normal_results.json"
    old_data = {"simulated_capital_per_strategy": 17500, "candidate1": {"final_equity": 17200}}
    old_result.write_text(json.dumps(old_data))
    replay = HistoricalReplayRunner.__new__(HistoricalReplayRunner)
    replay.output_dir = tmp_path
    with pytest.raises(RuntimeError, match="new output directory"):
        replay.run_replay()
    assert json.loads(old_result.read_text()) == old_data


def test_paper_api_displays_recorded_legacy_amount_not_new_policy(monkeypatch, tmp_path):
    (tmp_path / "replay_normal_results.json").write_text(json.dumps({"simulated_capital_per_strategy": 17500, "candidate1": {"final_equity": 17200}}))
    monkeypatch.setattr(routes_paper_trading, "REPLAY_STATE_DIR", tmp_path)
    result = routes_paper_trading.get_paper_trading_overview()
    assert result["recorded_replay_capital_per_strategy"] == result["strategies"][0]["simulated_capital"] == 17500
    assert result["new_paper_capital_per_strategy"] == 20000


@pytest.mark.parametrize("stale_signal_inside_study, has_pending, expected_status", [
    (False, False, "OK"), (True, False, "PARTIAL_STALE"), (False, True, "PARTIAL_STALE"),
])
def test_pre_study_stale_symbol_is_not_actionable_but_pending_or_current_signal_is(
        mem_db, monkeypatch, stale_signal_inside_study, has_pending, expected_status):
    from app.lab import ingest_paper
    from app.engine import research_loader
    start = dt.date(2026, 12, 22)
    latest = dt.date(2026, 12, 24)
    stale_end = dt.date(2026, 12, 23) if stale_signal_inside_study else dt.date(2026, 11, 5)
    mem_db.add(LabStudy(id="staleness-policy", name="fixed virtual study", start_date=start, capital=20000, strategies_json="[]"))
    mem_db.flush()
    mem_db.add(LabStudyStrategy(study_id="staleness-policy", strategy_id="S01", holding_days=7, config_hash="hash", parameters_json="{}"))
    if has_pending:
        mem_db.add(LabTomorrowOrder(order_key="pending-old-symbol", study_id="staleness-policy", strategy_id="S01",
                    config_hash="hash", symbol="OLD", signal_date=start, planned_entry=100, status="PENDING"))
    mem_db.flush()
    def bars(end, price):
        dates = [end - dt.timedelta(days=60-i) for i in range(61)]
        return pd.DataFrame({"date": dates, "open": price, "high": price+2, "low": price-1,
                             "close": price+1, "volume": 100000, "atr14": 3.0})
    def signal(frame, params):
        return pd.Series([i == len(frame)-1 and float(frame.iloc[i]["open"]) == 100.0 for i in range(len(frame))])
    monkeypatch.setitem(evaluator.SIGNAL_FUNCTIONS, "S01", signal)
    monkeypatch.setattr("app.engine.calendars.get_last_completed_trading_session", lambda market: latest)
    refresh = MagicMock()
    monkeypatch.setattr(ingest_paper, "refresh_indian_paper_bars", refresh)
    monkeypatch.setattr(research_loader, "load_research_bars_for_paper", lambda **kwargs: ({}, None))
    result = evaluator.evaluate_study("staleness-policy", mem_db, {"OLD": bars(stale_end, 100.0), "FRESH": bars(latest, 200.0)}, latest)
    assert result["status"] == expected_status
    if expected_status == "OK":
        refresh.assert_not_called()
        assert not result["stale_symbols"] and result["daily_equity"]["S01"][0]["cash"] == 20000
        assert not result["tomorrow_orders"]["S01"]
    else:
        assert result["stale_symbols"] == ["OLD"] and result["daily_equity"] == {}
        assert refresh.call_args.kwargs["symbols"] == ["OLD"]


def test_cost_gate_includes_dp_fee_and_matches_actual_and_preview(monkeypatch):
    # S04 no-stop proxy: max notional 4k, 2% risk proxy gives at most
    # INR 80 R; DP+GST floor 15.93 plus both STT legs exceeds 25% R.
    assert evaluator._round_trip_cost(100.0, 100.0, 40) > 0.25 * 2.0 * 40
    assert evaluator._size_paper_entry(100.0, None, 20000, 0.5, 20000) == 0
    assert evaluator._size_paper_entry(100.0, 95.0, 20000, 0.001, 20000) == 0
    assert evaluator._size_paper_entry(100.0, 95.0, 20000, 0.5, 99.0) == 0
    assert evaluator._size_paper_entry(100.0, 95.0, 20000, 0.5, 20000) > 0
    dates = list(pd.bdate_range("2026-01-01", periods=61).date)
    bars = pd.DataFrame({"date": dates, "open": 100.0, "high": 101.0, "low": 99.0,
                         "close": 100.0, "volume": 100000, "atr14": 3.0})
    # Signal occurs on bar 59; the first run only has that bar (preview),
    # the second has the actual next open and must reject the same order.
    signal = lambda frame, params: pd.Series([i == 59 for i in range(len(frame))], index=frame.index)
    monkeypatch.setitem(evaluator.SIGNAL_FUNCTIONS, "S04", signal)
    def run(frame):
        return evaluator._evaluate_strategy("S04", "hash", 7, {}, {"TCS": frame}, "cost-gate", dates[58],
                   20000, 0.5, 5, 0.10, frame["date"].iloc[-1], "fixture", MagicMock())
    preview = run(bars.iloc[:-1])
    actual = run(bars)
    assert preview[2] == [] and actual[0] == [] and actual[1] == []
    assert all(row["cash"] == 20000 for row in actual[3])


def test_new_replay_rejects_existing_partial_legacy_account(tmp_path):
    old_dir = tmp_path / "broker_normal_run"
    old_dir.mkdir()
    state = old_dir / "normal_old_state.json"
    state.write_text(json.dumps({"initial_capital": 17500, "cash": 17000}))
    replay = HistoricalReplayRunner.__new__(HistoricalReplayRunner)
    replay.output_dir = tmp_path
    with pytest.raises(RuntimeError, match="legacy capital"):
        replay.run_replay()
    assert json.loads(state.read_text())["cash"] == 17000
