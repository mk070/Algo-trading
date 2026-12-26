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
