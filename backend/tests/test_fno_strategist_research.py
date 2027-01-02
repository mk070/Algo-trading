"""Test-only fixtures; no market data, trade claims, live access or writes."""
import datetime as dt
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "fno_strategist.py"
spec = importlib.util.spec_from_file_location("offline_fno_strategist",SCRIPT)
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)


def bar(day, slot, op=100, hi=100.5, lo=99.5, cl=100):
    return m.Bar(dt.datetime.combine(day,m.OPEN,m.IST)+slot*m.MIN15,op,hi,lo,cl)


def regular_dates(n):
    day = dt.date(2026,12,7)
    out=[]
    while len(out)<n:
        if day.weekday()<5:
            out.append(day)
        day += dt.timedelta(days=1)
    return out


def test_candidate_orb_retest_and_no_lookahead():
    dates=regular_dates(6)
    history=[bar(day,i) for day in dates[:5] for i in range(25)]
    day=[bar(dates[-1],i) for i in range(25)]
    day[2]=bar(dates[-1],2,100,101,99.9,100.9)
    day[3]=bar(dates[-1],3,100.9,101.1,100.5,100.9)
    day[4]=bar(dates[-1],4,100.9,102,100.8,101.5)
    day[6]=bar(dates[-1],6,101,102.5,100.7,102)
    signals=m.replay_session(history,day)
    assert signals["CONTROL_ORB"]==(2,1)
    assert signals["ORB_RETEST_V1"]==(4,1)
    truncated=m.replay_session(history,day[:5])
    assert truncated["ORB_RETEST_V1"]==signals["ORB_RETEST_V1"]
    assert "ORB_RETEST_V1" not in m.replay_session(history,day[:4])
    report=m.directional_report(history+day,dates)
    event=report["strategies"]["ORB_RETEST_V1"]["events"][0]
    assert event["underlying_points_after_two_bars"]==.5
    assert report["option_pnl"] is None and report["option_win_rate"] is None


def test_failed_orb_and_ambiguous_breach():
    dates=regular_dates(6)
    history=[bar(d,i) for d in dates[:5] for i in range(25)]
    day=[bar(dates[-1],i) for i in range(25)]
    day[2]=bar(dates[-1],2,100,100.8,99.9,100)
    day[3]=bar(dates[-1],3,100,100.2,99.7,99.8)
    assert m.replay_session(history,day)["FAILED_ORB_V1"]==(3,-1)
    day[2]=bar(dates[-1],2,100,100.8,99,100)
    assert "FAILED_ORB_V1" not in m.replay_session(history,day)


def test_ema_pullback_reclaim_bullish_and_bearish():
    dates=regular_dates(6)
    history=[]
    for n,(day,i) in enumerate((d,i) for d in dates[:5] for i in range(25)):
        x=90+.08*n
        history.append(bar(day,i,x-.1,x+.5,x-.5,x))
    base=history[-1].close
    day=[bar(dates[-1],i,base,base+.3,base-.3,base) for i in range(25)]
    # Touch near lagged EMA20 but close above EMA50. Confirmation outruns prior high.
    day[0]=bar(dates[-1],0,base,base+.2,base-.68,base-.1)
    day[1]=bar(dates[-1],1,base-.1,base+.2,base-.62,base-.05)
    day[2]=bar(dates[-1],2,base,base+.9,base-.1,base+.7)
    hit=m.replay_session(history,day)
    assert hit["EMA_RECLAIM_V1"]==(2,1)
    def invert(b):
        return m.Bar(b.start,200-b.open,200-b.low,200-b.high,200-b.close)
    assert m.replay_session([invert(b) for b in history],[invert(b) for b in day])["EMA_RECLAIM_V1"]==(2,-1)


def test_strict_calendar_missing_sessions_duplicates_and_warmup():
    dates=regular_dates(11)
    bars=[bar(d,i) for d in dates for i in range(25) if d!=dates[5]]
    r=m.directional_report(bars,dates)
    assert r["missing_or_partial_sessions"]==[dates[5].isoformat()]
    assert r["evaluated_sessions"]==[dates[4].isoformat(),dates[10].isoformat()]
    with pytest.raises(ValueError,match="duplicate"):
        m.directional_report(bars+bars[:1],dates)
    with pytest.raises(ValueError,match="outside"):
        m.directional_report(bars,dates[1:])
    with pytest.raises(ValueError,match="timezone"):
        m.make_bar(dict(timestamp="2026-12-07T09:15:00",open=1,high=2,low=1,close=1))


def archive_row(day, slot):
    b=bar(day,slot)
    return {"version":"upstox-nifty-atm-15m-slot-v1","kind":"prospective_sampled_top_of_book",
            "source":"upstox","underlying":"NIFTY","underlying_candle_source":"upstox",
            "slot_index":slot,"session_date":day.isoformat(),"slot_start":b.start.isoformat(),
            "slot_end":b.end.isoformat(),"observed_at":b.end.isoformat(),
            "completed_underlying_candle":{"timestamp":b.start.isoformat(),"open":b.open,"high":b.high,"low":b.low,"close":b.close}}


def test_archive_schema_and_missing_quote_evidence():
    dates=regular_dates(6)
    rows=[archive_row(d,i) for d in dates for i in range(24)]
    report=m.directional_report(m.parse_archive(rows),dates,archive=True)
    assert report["session_slots_required"]==24
    assert report["evaluated_sessions"]==[dates[-1].isoformat()]
    assert report["status"]=="INSUFFICIENT_OPTION_EVIDENCE"
    rows[0]["observed_at"]=rows[0]["slot_start"]
    with pytest.raises(ValueError,match="incomplete"):
        m.parse_archive(rows)


def ledger_fixture():
    times=[dt.datetime(2026,12,7,10,0,tzinfo=m.IST)+dt.timedelta(minutes=x) for x in (0,1,31)]
    rows=[]
    for i,(kind,t) in enumerate(zip(("SIGNAL","ENTRY","EXIT"),times)):
        quote=t-dt.timedelta(seconds=1)
        contract={"instrument_key":"NSE_FO|1234","expiry":"2026-12-21","strike":24000.0,
                  "option_type":"CE","lot_size":65,"tick_size":.05,
                  "bid":(20 if i<2 else 22),"ask":(20.1 if i<2 else 22.1),
                  "bid_size":65,"ask_size":65,"volume":1000,"oi":5000,"quote_timestamp":quote.isoformat()}
        event={"event_id":str(i),"event_type":kind,"strategy_id":"CONTROL","strategy_revision":1,
               "signal_key":"single","observed_at":t.isoformat(),"quote_timestamp":quote.isoformat(),
               "session_date":t.date().isoformat(),"contract":contract,"quantity":65}
        if i:
            price=m.adverse(contract["ask"] if i==1 else contract["bid"],.05,i==1)
            event.update(price=price,fees=m.fee(price,65,"BUY" if i==1 else "SELL"))
        rows.append(event)
    entry,exit_=rows[1:]
    risk=round(entry["price"]*65+entry["fees"]+m.fee(entry["price"],65,"SELL"),2)
    planned=(times[1]+dt.timedelta(minutes=30)).isoformat()
    stop=entry["price"]*.75
    entry.update(total_risk=risk,planned_exit_at=planned,stop_price=stop)
    exit_["observed_at"]=(times[2]+dt.timedelta(seconds=1)).isoformat()
    exit_["quote_timestamp"]=times[2].isoformat()
    exit_["contract"]["quote_timestamp"]=times[2].isoformat()
    exit_.update(total_risk=risk,planned_exit_at=planned,stop_price=stop,reason="TIME_EXIT",entry_price=entry["price"],entered_at=entry["observed_at"],entry_quote_at=entry["quote_timestamp"],
                 total_fees=round(entry["fees"]+exit_["fees"],2),
                 net_pnl=round((exit_["price"]-entry["price"])*65-entry["fees"]-exit_["fees"],2))
    return rows


def test_ledger_requires_quote_backed_matched_paper_pair():
    events=ledger_fixture()
    r=m.ledger_report(events)["strategies"][0]
    assert r["verified_closed_paper_pairs"]==1
    assert r["observed_paper_net_pnl"]==events[-1]["net_pnl"]
    assert not r["minimum_sample_met"]
    assert r["promotion_status"]=="NOT_EVALUATED_FOR_PROMOTION"
    r=m.ledger_report(events[:-1])["strategies"][0]
    assert r["unresolved_signal_keys"]==["single"] and r["observed_paper_net_pnl"] is None
    events[-1]["net_pnl"]+=100
    r=m.ledger_report(events)["strategies"][0]
    assert r["verified_closed_paper_pairs"]==0 and r["invalid_pairs"]
    assert r["observed_paper_net_pnl"] is None


@pytest.mark.parametrize("field,value",[("quote_timestamp","2026-12-07T09:15:00+05:30"),("quantity",64),("price",1),("fees",0)])
def test_ledger_rejects_bad_execution(field,value):
    events=ledger_fixture()
    events[1][field]=value
    r=m.ledger_report(events)["strategies"][0]
    assert not r["verified_closed_paper_pairs"] and r["invalid_pairs"]


def test_cli_empty_archive_and_events_fail_closed(tmp_path):
    data=tmp_path/"empty.json"
    data.write_text("[]")
    sessions=tmp_path/"sessions.txt"
    sessions.write_text("2026-12-07\n")
    output=subprocess.run([sys.executable,str(SCRIPT),"replay","--archive-json",str(data),"--sessions",str(sessions)],
                          capture_output=True,text=True,check=True)
    r=json.loads(output.stdout)
    assert r["evaluated_sessions"]==[] and r["option_pnl"] is None
    assert r["missing_or_partial_sessions"]==["2026-12-07"]
    assert len(r["input_sha256"]["input"])==64
    output=subprocess.run([sys.executable,str(SCRIPT),"ledger","--events-json",str(data)],
                          capture_output=True,text=True,check=True)
    assert json.loads(output.stdout)["status"]=="INSUFFICIENT_PROMOTION_EVIDENCE"


def test_candidate_draft_parameters_are_consumed_and_baselines_unchanged():
    from app.fno.research import replay_session, research_parameters, validate_research_parameters
    from app.fno.backtest import prepare_draft
    from app.fno.strategy_rules import default_definitions
    dates=regular_dates(6)
    history=[bar(d,i) for d in dates[:5] for i in range(25)]
    day=[bar(dates[-1],i) for i in range(25)]
    day[2]=bar(dates[-1],2,100,101,99.9,100.9)
    day[3]=bar(dates[-1],3,100.9,101.1,100.5,100.9)
    day[4]=bar(dates[-1],4,100.9,102,100.8,101.5)
    baseline=replay_session(history,day)
    assert baseline["ORB_RETEST_V1"]==(4,1)
    params=research_parameters("ORB_RETEST_V1")
    assert replay_session(history,day,("ORB_RETEST_V1",params))==baseline
    assert "ORB_RETEST_V1" not in replay_session(history,day,("ORB_RETEST_V1",{**params,"breakout_atr":.5}))
    assert replay_session(history,day)==baseline
    draft=prepare_draft(default_definitions(),"ORB_RETEST_V1",{**params,"breakout_atr":.5},1)
    assert draft==prepare_draft(default_definitions(),"ORB_RETEST_V1",{**params,"breakout_atr":.5},1)
    assert draft["draft_fingerprint"]!=prepare_draft(default_definitions(),"ORB_RETEST_V1",{**params,"breakout_atr":.4},1)["draft_fingerprint"]
    with pytest.raises(ValueError): validate_research_parameters("ORB_RETEST_V1",{**params,"breakout_atr":float("nan")})
    failed=[bar(dates[-1],i) for i in range(25)]
    failed[2]=bar(dates[-1],2,100,100.8,99.9,100)
    failed[3]=bar(dates[-1],3,100,100.2,99.7,99.8)
    params=research_parameters("FAILED_ORB_V1")
    assert replay_session(history,failed)["FAILED_ORB_V1"]==(3,-1)
    assert "FAILED_ORB_V1" not in replay_session(history,failed,("FAILED_ORB_V1",{**params,"breach_atr":.5}))
    trend=[]
    for n,(d,i) in enumerate((d,i) for d in dates[:5] for i in range(25)):
        x=90+.08*n; trend.append(bar(d,i,x-.1,x+.5,x-.5,x))
    base=trend[-1].close
    reclaim=[bar(dates[-1],i,base,base+.3,base-.3,base) for i in range(25)]
    reclaim[0]=bar(dates[-1],0,base,base+.2,base-.68,base-.1)
    reclaim[1]=bar(dates[-1],1,base-.1,base+.2,base-.62,base-.05)
    reclaim[2]=bar(dates[-1],2,base,base+.9,base-.1,base+.7)
    # Touch sits deliberately between .05 and .15 ATR thresholds; retain closes.
    from app.fno.research import indicators
    from dataclasses import replace
    e20, _, _ = indicators(trend+reclaim)
    for i in (0,1):
        reclaim[i]=replace(reclaim[i],low=e20[len(trend)+i]+.10)
    params=research_parameters("EMA_RECLAIM_V1")
    assert replay_session(trend,reclaim)["EMA_RECLAIM_V1"]==(2,1)
    assert replay_session(trend,reclaim,("EMA_RECLAIM_V1",params))==replay_session(trend,reclaim)
    assert "EMA_RECLAIM_V1" not in replay_session(trend,reclaim,("EMA_RECLAIM_V1",{**params,"touch_atr":.05}))


@pytest.mark.parametrize("d", [1, -1])
def test_trend_orb_first_close_and_extension(d):
    dates = regular_dates(5)
    def candle(date, i, price):
        return bar(date, i, price, price+.5, price-.5, price)
    history = [candle(date, i, 100+d*(25*k+i-100)*.05)
               for k, date in enumerate(dates[:-1]) for i in range(25)]
    date = dates[-1]
    day = [candle(date, i, 100) for i in range(2)]
    def breakout(i, move):
        end = 100+d*move
        return bar(date, i, 100, max(100, end)+.05, min(100, end)-.05, end)
    sid = "TREND_ORB_V1"
    valid = day+[breakout(2, .9)]
    assert m.replay_session(history, valid)[sid] == (2, d)
    assert sid not in m.replay_session(history, day+[breakout(2, 1.6), breakout(3, .9)])
    assert sid not in m.replay_session(history, day+[breakout(2, 1.1)], (sid, {"min_extension": .1, "max_extension": .5}))
    assert sid not in m.replay_session(history, day+[breakout(2, .6), breakout(3, .9)])
    assert sid not in m.replay_session(history, [candle(date, i, 100) for i in range(9)]+[breakout(9, .9)])


@pytest.mark.parametrize("direction", [1, -1])
@pytest.mark.parametrize("trending", [True, False])
def test_regime_orb_confirmation_and_mirrors(direction, trending):
    dates = regular_dates(5)
    date = dates[-1]
    history = []
    for k in range(100):
        c = 100 + ((k-100)*.05 if trending else (k%2)*.1)
        history.append(bar(dates[k//25], k%25, c, c+.5, c-.5, c))
    day = [bar(date, 0), bar(date, 1)]
    if trending:
        day += [bar(date, 2, 100, 101, 99.8, 100.9), bar(date, 3, 100.9, 101.4, 100.7, 101.3)]
    else:
        day += [bar(date, 2, 100, 100.8, 99.9, 100), bar(date, 3, 100, 100.2, 99.7, 99.8)]
    if direction < 0:
        def mirror(b):
            return m.Bar(b.start, 200-b.open, 200-b.low, 200-b.high, 200-b.close)
        history, day = list(map(mirror, history)), list(map(mirror, day))
    sid = "REGIME_ORB_V1"
    assert sid not in m.replay_session(history, day[:3])
    expected = (3, direction if trending else -direction)
    assert m.replay_session(history, day)[sid] == expected
    assert m.replay_session(history, day+[bar(date, 4, 100, 120, 80, 90)])[sid] == expected
    ambiguous = day[:2]+[bar(date, 2, 100, 102, 98, 100)]+day[2:]
    assert sid not in m.replay_session(history, ambiguous)


def test_offline_ema_allows_opening_signal_only_with_full_warmup():
    dates = regular_dates(5)
    history = [bar(day, i) for day in dates[:-1] for i in range(25)]
    day = [bar(dates[-1], 0, 100, 102, 100, 101)]
    assert m.replay_session(history, day) == {"CONTROL_EMA50": (0, 1)}
    assert not m.replay_session(history[1:], day)
