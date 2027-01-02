"""Synthetic fixtures are tests only; no provider or production state access."""
import datetime as dt
from app.fno.engine import IST, OPEN_TIME
from app.fno.backtest import compare_candles, _option_trial, M15
from app.fno.strategy_rules import default_definitions

DAYS = [dt.date(2026,12,14)+dt.timedelta(days=i) for i in (0,1,2,3,4,7)]
def rows():
    out={}
    for day in DAYS:
        for j in range(25):
            t=dt.datetime.combine(day,OPEN_TIME,IST)+j*M15
            c=100 if day!=DAYS[-1] or j<2 else 103+j*.25
            out[t]={"timestamp":t.isoformat(),"open":c,"high":c+.1,"low":c-.1,"close":c}
    return out

def test_same_sessions_all_current_and_research_no_quotes():
    result=compare_candles(rows(),DAYS,DAYS[-1],default_definitions(),{})
    assert result["evaluated_sessions"]==[DAYS[-1].isoformat()]
    assert len(result["strategies"])==7
    by_id={s["strategy_id"]:s for s in result["strategies"]}
    s=by_id["NIFTY_30M_OPEN_RANGE"]
    assert s["trigger_count"]==1
    assert s["directional_hits"]==1
    assert s["closed_sample_net_pnl"] is None
    assert s["events"][0]["sampled_option"]["status"]=="NO_ENTRY_QUOTE"
    assert not s["option_profit_validated"]

def test_incomplete_prior_session_invalidates_warmup():
    data=rows();data.pop(dt.datetime.combine(DAYS[-2],OPEN_TIME,IST))
    r=compare_candles(data,DAYS,DAYS[-1],default_definitions(),{})
    assert not r["evaluated_sessions"] and r["warmup_sessions"]==[DAYS[-1].isoformat()]

def test_partial_target_session_excluded():
    data=rows();data.pop(dt.datetime.combine(DAYS[-1],OPEN_TIME,IST))
    r=compare_candles(data,DAYS,DAYS[-1],default_definitions(),{})
    assert r["missing_sessions"]==[DAYS[-1].isoformat()] and not r["evaluated_sessions"]

def sample(day,j,close,bid=10,ask=10.1,key="NSE_FO|123"):
    t=dt.datetime.combine(day,OPEN_TIME,IST)+j*M15
    at=t+M15+dt.timedelta(seconds=5)
    return {"version":"upstox-nifty-atm-15m-slot-v1","kind":"prospective_sampled_top_of_book","source":"upstox",
        "underlying":"NIFTY","session_date":day.isoformat(),"slot_index":j,"slot_start":t.isoformat(),"slot_end":(t+M15).isoformat(),
        "observed_at":at.isoformat(),"completed_underlying_candle":{"timestamp":t.isoformat(),"open":close,"high":close,"low":close,"close":close},
        "spot":100,"contracts":[{"instrument_key":key,"option_type":"CE","lot_size":65,"tick_size":.05,"strike":100,
        "expiry":(day+dt.timedelta(days=14)).isoformat(),"bid":bid,"ask":ask,"bid_size":65,"ask_size":65,"volume":65,"oi":65,"quote_timestamp":at.isoformat()}]}

def test_option_pair_only_exact_bid_ask_and_fees():
    day=DAYS[-1]
    src={(day.isoformat(),2):sample(day,2,100),(day.isoformat(),4):sample(day,4,102,12,12.1)}
    out=_option_trial(src,day,2,"BULLISH",100,102)
    assert out["status"]=="CLOSED_SAMPLE"
    assert out["two_tick_stress_net"] < out["net_pnl"]
    assert out["lot_size"]==65 and out["fees"]>0
    assert out["entry_price"]>10.1 and out["exit_price"]<12
    assert out["net_pnl"]==round((out["exit_price"]-out["entry_price"])*65-out["fees"],2)
    src[(day.isoformat(),4)]=sample(day,4,102,12,12.1,key="NSE_FO|456")
    assert _option_trial(src,day,2,"BULLISH",100,102)["status"]=="UNRESOLVED_CONTRACT_ROTATED"

def test_missing_quote_and_mismatched_candle_fail_closed():
    day=DAYS[-1]
    src={(day.isoformat(),2):sample(day,2,101)}
    assert _option_trial(src,day,2,"BULLISH",100,102)["status"]=="UNDERLYING_MISMATCH"
    src[(day.isoformat(),2)]=sample(day,2,100)
    assert _option_trial(src,day,2,"BULLISH",100,102)["status"]=="UNRESOLVED_EXIT_QUOTE"


def test_cap_rejections_and_unpriced_stress_exit_are_visible():
    from app.fno.backtest import _execution_summary
    day = DAYS[-1]
    src = {(day.isoformat(), 2): sample(day, 2, 100, 199, 200)}
    rejected = _option_trial(src, day, 2, "BULLISH", 100, 102)
    diag = _execution_summary([rejected])
    assert diag["execution_diagnostic"] == "ALL_LOTS_OVER_CAP"
    assert diag["min_rejected_capital"] > diag["premium_risk_cap"]
    assert _execution_summary([rejected, {"status": "NO_ENTRY_QUOTE"}])["execution_diagnostic"] == "NO_CLOSED_SAMPLES"
    src[(day.isoformat(), 2)] = sample(day, 2, 100)
    src[(day.isoformat(), 4)] = sample(day, 4, 102, .1, .15)
    trade = _option_trial(src, day, 2, "BULLISH", 100, 102)
    assert trade["net_pnl"] < 0 and trade["two_tick_stress_net"] is None
    diag = _execution_summary([trade, {"status": "CLOSED_SAMPLE", "two_tick_stress_net": 20}])
    assert diag["closed_sample_two_tick_stress_net"] is None
    assert diag["execution_diagnostic"] == "UNPRICED_STRESS_EXIT"


def test_read_only_window_check_is_bounded_and_aggregate(monkeypatch):
    import pytest
    from scripts import fno_window_check as check
    now = dt.datetime(2026, 12, 22, 12, tzinfo=IST)
    monkeypatch.setattr(check, "load_index_window", lambda *args: (rows(), 1, None))
    report = check.check_window(DAYS[-1], 5, now)
    assert report["option_pnl"] is None and report["eligible_sessions"] == 2
    assert all("events" not in s for s in report["strategies"])
    assert report["strategies"][1]["mean_signed_points"] == .5
    assert report["strategies"][1]["directional_halves"][0]["mean_points"] is None
    with pytest.raises(ValueError):
        check.check_window(now.date(), 5, now)
    with pytest.raises(ValueError):
        check.check_window(DAYS[-1], 91, now)
