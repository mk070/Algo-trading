"""Deterministic historical execution regressions. No DB, broker, or network calls."""
import pandas as pd
import pytest

from app.lab import engine


def bars(price=100.0, atr=5.0, signals=(50,)):
    dates = pd.bdate_range("2026-01-01", periods=65).date
    df = pd.DataFrame({"date": dates, "open": price, "high": price + 1,
                       "low": price - 1, "close": price, "volume": 1000,
                       "atr14": atr, "fixture_signal": False})
    df.loc[list(signals), "fixture_signal"] = True
    return df


@pytest.fixture(autouse=True)
def signal_stub(monkeypatch):
    monkeypatch.setitem(engine.SIGNAL_FUNCTIONS, "S01", lambda df, _params: df["fixture_signal"])


def run(data, holding=4, **kw):
    return engine.run_single_strategy_backtest("S01", {}, holding, data, **kw)


def test_gap_through_stop_fills_at_actual_open_not_stop():
    df = bars()
    df.loc[52, ["open", "high", "low", "close"]] = [80, 85, 75, 82]
    trades, _ = run({"A": df}, capital=100_000)
    assert len(trades) == 1
    assert trades[0].exit_reason == "GAP_THROUGH_STOP"
    assert trades[0].exit_price == pytest.approx(80 * (1 - engine.SLIPPAGE_PCT))
    assert trades[0].entry_date == df.loc[51, "date"]
    assert trades[0].signal_date == df.loc[50, "date"]
    assert trades[0].planned_exit_date == df.loc[55, "date"]


def test_exact_holding_sessions_exit_at_open_before_intraday_low():
    df = bars()
    df.loc[55, ["open", "high", "low", "close"]] = [110, 112, 80, 95]
    trades, _ = run({"A": df}, holding=4, capital=100_000)
    trade = trades[0]
    assert trade.exit_reason == "TIME_EXIT"
    assert trade.exit_date == df.loc[55, "date"]
    assert trade.holding_days_actual == 4
    assert trade.exit_price == pytest.approx(110 * (1 - engine.SLIPPAGE_PCT))


def test_intraday_stop_applies_on_entry_session():
    df = bars()
    df.loc[51, "low"] = 80
    trades, summary = run({"A": df}, capital=100_000)
    trade = trades[0]
    assert trade.entry_date == trade.exit_date == df.loc[51, "date"]
    assert trade.exit_reason == "STOP_HIT"
    assert trade.holding_days_actual == 1
    assert trade.exit_price == pytest.approx(trade.stop_price * (1 - engine.SLIPPAGE_PCT), abs=0.0001)
    assert summary["max_drawdown_pct"] > 0  # first loss is not excluded


def test_risk_budget_cannot_force_one_share():
    df = bars(price=1000, atr=100)
    trades, _ = run({"A": df}, capital=10_000, risk_pct=0.1)
    assert not trades


def test_notional_cap_cannot_force_one_share():
    df = bars(price=1500, atr=100)
    trades, _ = run({"A": df}, capital=5000, risk_pct=5)
    assert not trades


def test_overlapping_entries_fit_cash_including_buy_fees():
    trades, summary = run({f"S{i}": bars(atr=10) for i in range(7)}, capital=10_000, risk_pct=5, max_positions=7)
    assert trades
    invested = sum(t.entry_price * t.qty + engine.compute_zerodha_cost(t.entry_price*t.qty, "BUY") for t in trades)
    assert invested <= 10_000
    assert all(t.qty * (t.entry_price - t.stop_price) <= 500 for t in trades)
    assert all(t.entry_price * t.qty <= 2000 for t in trades)
    assert sum(t.net_pnl for t in trades) == pytest.approx(summary["total_pnl"], abs=0.01)


def test_signal_day_slot_reservation_does_not_peek_at_next_open():
    a, b = bars(), bars()
    a.loc[51, ["open", "high", "low", "close"]] = [1_000_000, 1_000_001, 999_999, 1_000_000]
    trades, summary = run({"B": b, "A": a}, max_positions=1, capital=100_000)
    assert not trades  # A was queued first; B cannot be chosen using A's future unaffordability.
    assert summary["raw_signal_count"]==2 and summary["position_limit_rejections"]==1
    assert summary["queued_signals"]==1 and summary["zero_quantity_rejections"]==1


def test_datetime_index_preserved_and_ordered():
    df = bars().set_index(pd.DatetimeIndex(pd.to_datetime(bars()["date"]))).drop(columns="date")
    df = df.sample(frac=1, random_state=42)
    trades, summary = run({"A": df}, capital=100_000)
    assert trades[0].entry_date == bars().loc[51, "date"]
    assert summary["sample_scope"] == "FULL_HISTORY_SCREENING_NOT_OUT_OF_SAMPLE"


def test_missing_due_symbol_bar_holds_until_real_next_open():
    df, calendar = bars(), bars(signals=())
    df = df.drop(index=55).reset_index(drop=True)
    trades, _ = run({"A": df, "calendar": calendar}, capital=100_000)
    assert trades[0].planned_exit_date == calendar.loc[55, "date"]
    assert trades[0].exit_date == calendar.loc[56, "date"]
    assert trades[0].holding_days_actual == 5


def test_runner_bounds_snapshot_to_indian_manifest(monkeypatch, tmp_path):
    import json
    from app.lab import runner
    from app.engine import research_loader
    from app import settings as settings_module
    research = tmp_path / "research"
    research.mkdir()
    manifest = {"date_min": "2026-01-01", "date_max": "2026-02-01", "parquet_file": "data/research/fixture.parquet", "symbols": ["A", "US-SPY"]}
    (research / "research_snapshot_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (research / "fixture.parquet").touch()
    monkeypatch.setattr(settings_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings_module.settings, "research_data_source", "parquet")
    monkeypatch.setattr(research_loader, "get_indian_paper_universe_symbols", lambda: ["A", "NOT-IN-MANIFEST"])
    def fake_loader(symbols, start, end, db=None):
        assert symbols == ["A"]
        assert str(start) == manifest["date_min"] and str(end) == manifest["date_max"]
        assert db is None
        return {"A": bars()}
    monkeypatch.setattr(research_loader, "load_research_bars", fake_loader)
    data, source = runner._load_lab_research_bars()
    assert source == "parquet" and set(data) == {"A"}
    (research / "fixture.parquet").unlink()
    with pytest.raises(RuntimeError, match="Frozen research snapshot"):
        runner._load_lab_research_bars()
    monkeypatch.setattr(settings_module.settings, "research_data_source", "typo")
    with pytest.raises(RuntimeError, match="Unknown RESEARCH_DATA_SOURCE"):
        runner._load_lab_research_bars()


def test_runner_persists_real_signal_and_planned_exit_dates(mem_db, monkeypatch):
    import json
    from app.lab import runner
    from app.lab.models_lab import LabRun, LabTrade, LabResult
    df = bars()
    df.loc[52, ["open", "high", "low", "close"]] = [80, 85, 75, 82]
    run = LabRun(id="execution-fixture", strategy_id="S01", holding_days=4,
                 status="PENDING", config_hash="fixture-hash", capital=100_000)
    mem_db.add(run)
    mem_db.flush()
    monkeypatch.setattr(runner, "_load_lab_research_bars", lambda: ({"A": df}, "parquet"))
    runner._execute_job(run.id, "S01", 4, {}, 100_000, 0.5, 5, "fixture-hash")
    mem_db.expire_all()
    assert mem_db.query(LabRun).filter_by(id=run.id).one().status == "DONE"
    trade = mem_db.query(LabTrade).filter_by(run_id=run.id).one()
    assert trade.signal_date == df.loc[50, "date"]
    assert trade.entry_date == df.loc[51, "date"]
    assert trade.exit_date == df.loc[52, "date"]
    assert trade.planned_exit_date == df.loc[55, "date"]
    summary = json.loads(mem_db.query(LabResult).filter_by(run_id=run.id).one().metrics_json)
    assert summary["sample_scope"] == "FULL_HISTORY_SCREENING_NOT_OUT_OF_SAMPLE"


def test_research_variant_preserves_effective_parameters_and_diagnostics(mem_db, monkeypatch):
    import json
    from app.lab import runner
    from app.lab.models_lab import LabRun, LabResult
    df = bars()
    config_hash = "variant:" + "a"*56
    run=LabRun(id="variant-fixture",strategy_id="S01",holding_days=4,status="PENDING",config_hash=config_hash,capital=20000)
    mem_db.add(run);mem_db.flush()
    monkeypatch.setattr(runner,"_load_latest_lab_bars",lambda:({"A":df},"fixture"))
    runner._execute_job(run.id,"S01",4,{"ema_len":25,"stop_atr_mult":1.5},20000,0.5,5,config_hash,"variant")
    mem_db.expire_all()
    result=mem_db.query(LabResult).filter_by(run_id=run.id).one()
    metrics=json.loads(result.metrics_json)
    assert metrics["research_window"]=="variant" and json.loads(metrics["parameters_snapshot"])["ema_len"]==25
    assert metrics["raw_signal_count"]==1 and metrics["data_fingerprint"]==runner._research_data_fingerprint({"A":df})
    from app.api.routes_lab import _result_to_dict
    shown=_result_to_dict(result,20000,mem_db.query(LabRun).filter_by(id=run.id).one())
    assert shown["data_window"]=="variant" and shown["parameter_snapshot"]["ema_len"]==25 and shown["sample_diagnostics"]["raw_signal_count"]==1


def test_explicit_warmup_boundary_prevents_pre_evaluation_signals_and_fills():
    df=bars(signals=(45,50,55))
    boundary=df.loc[52,"date"]
    trades,summary=run({"A":df},capital=100000,evaluation_start=boundary)
    assert len(trades)==1 and trades[0].signal_date==df.loc[55,"date"] and trades[0].entry_date==df.loc[56,"date"]
    assert summary["raw_signal_count"]==1 and summary["evaluation_start"]==str(boundary)
    with pytest.raises(ValueError, match="observed market session"):
        run({"A":df},capital=100000,evaluation_start="2030-01-01")
