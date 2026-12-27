"""Synthetic fixtures used only to test offline F&O evidence gates, never market data."""
import copy
import datetime as dt
import hashlib

from scripts.fno_readiness import scorecard, _trade_metrics, POLICY
from scripts.fno_strategist import adverse, fee
from app.fno.research import IST

SID="NIFTY_30M_OPEN_RANGE"
DAY=dt.date(2026,12,7)


def plan(start=DAY, through=DAY):
    return {"strategy_id":SID,"revision":1,"template":"OPENING_RANGE","parameters":{"opening_bars":2},
            "initial_capital":20000,"oos_start":start.isoformat(),"through":through.isoformat(),
            "registered_at":"2026-12-06T09:00:00+05:30","export_as_of":"2026-12-27T13:00:00+05:30","code_commit":"a"*40}


def trade():
    times=[dt.datetime.combine(DAY,dt.time(10,0),IST)+dt.timedelta(minutes=n) for n in (0,1,31)]
    rows=[]
    for i,(kind,t) in enumerate(zip(("SIGNAL","ENTRY","EXIT"),times)):
        quote=t-dt.timedelta(seconds=1)
        c={"instrument_key":"NSE_FO|1234","expiry":"2026-12-21","strike":24000.0,"option_type":"CE","lot_size":65,"tick_size":.05,
           "bid":20 if i<2 else 22,"ask":20.1 if i<2 else 22.1,"bid_size":65,"ask_size":65,"volume":1000,"oi":5000,"quote_timestamp":quote.isoformat()}
        e={"event_id":hashlib.sha256(f"fno-paper-v1|{SID}|{kind}|single".encode()).hexdigest(),"event_type":kind,"strategy_id":SID,"strategy_revision":1,
           "strategy_template":"OPENING_RANGE","strategy_parameters":{"opening_bars":2},"signal_key":"single","observed_at":t.isoformat(),"quote_timestamp":quote.isoformat(),
           "session_date":DAY.isoformat(),"contract":c,"quantity":65}
        if i:
            value=adverse(c["ask"] if i==1 else c["bid"],.05,i==1)
            e.update(price=value,fees=fee(value,65,"BUY" if i==1 else "SELL"))
        rows.append(e)
    entry,exit_=rows[1:]
    risk=round(entry["price"]*65+entry["fees"]+fee(entry["price"],65,"SELL"),2)
    planned=times[1]+dt.timedelta(minutes=30); stop=entry["price"]*.75
    entry.update(total_risk=risk,planned_exit_at=planned.isoformat(),stop_price=stop)
    exit_["observed_at"]=(times[2]+dt.timedelta(seconds=1)).isoformat()
    exit_["quote_timestamp"]=times[2].isoformat(); exit_["contract"]["quote_timestamp"]=times[2].isoformat()
    exit_.update(total_risk=risk,planned_exit_at=planned.isoformat(),stop_price=stop,reason="TIME_EXIT",entry_price=entry["price"],entered_at=entry["observed_at"],entry_quote_at=entry["quote_timestamp"],
                 total_fees=round(entry["fees"]+exit_["fees"],2),net_pnl=round((exit_["price"]-entry["price"])*65-entry["fees"]-exit_["fees"],2))
    return rows


def archive_slot(slot, signal=None):
    start=dt.datetime.combine(DAY,dt.time(9,15),IST)+slot*dt.timedelta(minutes=15); end=start+dt.timedelta(minutes=15)
    observed=end+dt.timedelta(seconds=3); quote=observed-dt.timedelta(seconds=1)
    c={"instrument_key":"NSE_FO|1234","expiry":"2026-12-21","strike":24000.0,"option_type":"CE","lot_size":65,"tick_size":.05,
       "bid":20,"ask":20.1,"bid_size":65,"ask_size":65,"volume":1000,"oi":5000,"quote_timestamp":quote.isoformat()}
    if signal:
        observed=dt.datetime.fromisoformat(signal["observed_at"]); quote=dt.datetime.fromisoformat(signal["contract"]["quote_timestamp"]); c=copy.deepcopy(signal["contract"])
    return {"version":"upstox-nifty-atm-15m-slot-v1","source":"upstox","kind":"prospective_sampled_top_of_book","underlying":"NIFTY",
            "underlying_candle_source":"upstox","spot_and_option_quote_source":"upstox","session_date":DAY.isoformat(),"slot_index":slot,
            "slot_start":start.isoformat(),"slot_end":end.isoformat(),"observed_at":observed.isoformat(),"spot_timestamp":quote.isoformat(),"provider_as_of":observed.isoformat(),"spot":24000,
            "completed_underlying_candle":{"timestamp":start.isoformat(),"open":24000,"high":24001,"low":23999,"close":24000},
            "contracts":[c,{**c,"instrument_key":"NSE_FO|1235","option_type":"PE"}]}


def test_empty_actual_evidence_is_unavailable_not_zero_profit_or_ready():
    score=scorecard([],[],[],plan(start=dt.date(2026,12,28),through=dt.date(2026,12,24)))
    assert score["assessment"]=="NOT_READY" and score["real_money_ready"] is False
    assert score["metrics"]["verified_closed_pairs"]==0 and score["metrics"]["net_pnl"] is None
    assert score["metrics"]["profit_factor"] is None and score["gates"]["sample_size"]["status"]=="FAIL"
    assert POLICY["minimum_verified_closed_pairs"]==150
    assert score["gates"]["unresolved_risk"]["status"]=="UNAVAILABLE"


def test_quote_backed_trade_requires_exact_archive_signal_and_account_evidence():
    events=trade(); rows=[archive_slot(s,events[0] if s==2 else None) for s in range(24)]
    pnl=events[-1]["net_pnl"]
    state={"accounts":{SID:{"initial_capital":20000,"revision":1,"parameters":{"opening_bars":2},"cash":20000+pnl,"realized_pnl":pnl,"open_position":None,"pending_signal":None}}}
    score=scorecard(events,rows,[DAY],plan(),state)
    assert score["metrics"]["verified_closed_pairs"]==1 and score["metrics"]["net_pnl"]==pnl
    assert score["archive_coverage"]["valid_slots"]==24 and score["archive_coverage"]["full_session_coverage"]==1
    assert score["gates"]["calendar_completeness"]["status"]=="PASS"
    assert score["gates"]["signal_quote_provenance"]["status"]=="PASS"
    assert score["gates"]["account_reconciliation"]["status"]=="PASS"
    assert score["gates"]["sample_size"]["status"]=="FAIL"
    assert score["metrics"]["stress_net_total"]<pnl and score["real_money_ready"] is False
    rows[2]["spot"]=25000
    altered=scorecard(events,rows,[DAY],plan(),state)
    assert altered["gates"]["signal_quote_provenance"]["status"]=="FAIL"


def test_no_promotion_on_unresolved_or_tampered_ledger_and_missing_archive():
    rows=trade(); replay=scorecard(rows[:-1],[],[DAY],plan())
    assert replay["metrics"]["verified_closed_pairs"]==0 and replay["gates"]["unresolved_risk"]["status"]=="FAIL"
    rows[-1]["net_pnl"]+=10
    replay=scorecard(rows,[],[DAY],plan())
    assert replay["gates"]["ledger_integrity"]["status"]=="FAIL" and replay["metrics"]["net_pnl"] is None
    rows=trade(); rows[-1]["strategy_revision"]=2
    assert scorecard(rows,[],[DAY],plan())["gates"]["ledger_integrity"]["status"]=="FAIL"
    archives=[archive_slot(0),archive_slot(0)]; archives[0]["spot_timestamp"]="2026-12-07T09:00:00+05:30"
    assert scorecard([],archives,[DAY],plan())["gates"]["archive_integrity"]["status"]=="FAIL"


def test_calendar_selection_cannot_hide_missing_sessions_and_week_bootstrap_is_deterministic():
    p=plan(through=dt.date(2026,12,8)); score=scorecard([],[],[DAY],p)
    assert score["gates"]["calendar_completeness"]["status"]=="FAIL"
    days=[DAY+dt.timedelta(weeks=i//5,days=i%5) for i in range(150)]
    series=[(d,100.0 if i%3 else -20.0,20.0,True) for i,d in enumerate(days)]
    a=_trade_metrics(series); b=_trade_metrics(series)
    assert a==b and a["distinct_trade_sessions"]==150 and a["trade_weeks"]==30
    assert a["week_block_bootstrap_95pct_mean_net"][0]>0
    assert a["profit_factor"]==10 and a["closed_drawdown_pct_starting_capital"]>0
