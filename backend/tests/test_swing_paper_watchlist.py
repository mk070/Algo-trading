"""Published setup lifecycle tests using isolated daily OHLC fixtures only."""
import datetime as dt
import json
import pandas as pd
from fastapi.testclient import TestClient
from unittest.mock import MagicMock

from app.main import app
from app.settings import settings
from app.lab import evaluator
from app.lab.persist import persist_evaluation_result
from app.lab.paper_watchlist import lifecycle,watchlist_summary
from app.lab.models_lab import LabStudy,LabStudyStrategy,LabTomorrowOrder,LabPaperTrade
from app.paper_monitor import IST

STUDY="watchlist-fixture"
CONFIG="frozen-fixture"


def _seed(db, dates, *, is_test=False):
    db.add(LabStudy(id=STUDY,name="Fixture",status="ACTIVE",start_date=dates[-3],
                    strategies_json="[]",capital=20000,is_test=is_test))
    db.add(LabStudyStrategy(study_id=STUDY,strategy_id="S01",holding_days=1,config_hash=CONFIG,parameters_json="{}"))
    db.commit()


def _bars(monkeypatch):
    dates=list(pd.bdate_range("2026-09-01",periods=60).date)
    df=pd.DataFrame({"date":dates,"open":100.0,"high":103.0,"low":99.0,"close":101.0,
                     "volume":100000,"atr14":5.0})
    monkeypatch.setitem(evaluator.SIGNAL_FUNCTIONS,"S01",lambda frame,params:
                        pd.Series([i==len(frame)-3 for i in range(len(frame))],index=frame.index))
    args=dict(strategy_id="S01",config_hash=CONFIG,holding_days=1,params={},
        bars_dict={"TCS":df},study_id=STUDY,study_start=dates[-3],capital=20000.0,
        risk_pct=0.5,max_positions=5,kill_threshold=0.10,
        reason_text_template="test",db=MagicMock())
    return dates,df,args


def _eval(args, through, tracked=None):
    audits={}
    result=evaluator._evaluate_strategy(**args,data_through_date=through,
        tracked_order_keys=tracked,entry_outcomes=audits)
    closed,opened,orders,daily=result
    return {"status":"OK","data_through_date":through,"closed_trades":closed,
            "open_positions":opened,"tomorrow_orders":{"S01":orders},"daily_equity":{"S01":daily},
            "entry_outcomes":audits}


def _publish(db,args,signal_day):
    result=_eval(args,signal_day)
    assert len(result["tomorrow_orders"]["S01"])==1
    persist_evaluation_result(STUDY,result,db)
    db.commit()
    return db.query(LabTomorrowOrder).filter_by(study_id=STUDY).one()


def test_watchlist_pending_fill_exit_lifecycle_without_new_setup_or_buy_ledger(mem_db,monkeypatch):
    dates,df,args=_bars(monkeypatch)
    _seed(mem_db,dates)
    published=_publish(mem_db,args,dates[-3]);old_id,key=published.id,published.order_key
    assert published.status=="PENDING"
    again=_publish(mem_db,args,dates[-3]);assert again.id==old_id
    assert lifecycle(again)["next_session"] == str(dates[-2])
    same_day = _eval(args,dates[-3])
    same_day["tomorrow_orders"] = {"S01":[]}
    persist_evaluation_result(STUDY,same_day,mem_db);mem_db.commit()
    assert mem_db.query(LabTomorrowOrder).one().status=="PENDING"
    result=_eval(args,dates[-2],{key})
    assert result["entry_outcomes"][key]["status"]=="FILLED"
    assert len(result["open_positions"])==1 and not result["closed_trades"]
    persist_evaluation_result(STUDY,result,mem_db);mem_db.commit()
    row=mem_db.query(LabTomorrowOrder).one()
    assert row.id==old_id and row.status=="FILLED"
    fill=lifecycle(row)["fill"]
    assert fill["entry_date"]==str(dates[-2]) and fill["qty"]>0 and fill["entry_price"]==100.1
    assert mem_db.query(LabPaperTrade).count()==0
    result=_eval(args,dates[-1])
    assert len(result["closed_trades"])==1
    persist_evaluation_result(STUDY,result,mem_db);mem_db.commit()
    row=mem_db.query(LabTomorrowOrder).one()
    assert row.status=="EXITED" and row.id==old_id and lifecycle(row)["fill"]==fill
    trade=mem_db.query(LabPaperTrade).one()
    assert trade.side=="SELL" and lifecycle(row)["exit"]["trade_id"]==trade.id
    assert lifecycle(row)["exit"]["net_pnl"]==trade.net_pnl
    persist_evaluation_result(STUDY,result,mem_db);mem_db.commit()
    assert mem_db.query(LabTomorrowOrder).count()==1 and mem_db.query(LabPaperTrade).count()==1
    now=dt.datetime.combine(dates[-1],dt.time(18),IST)
    view=watchlist_summary(mem_db,now)["setups"][0]
    assert view["status"]=="EXITED" and view["order_key"]==key and view["fill"]==fill
    from app.lab.paper_target_display import paper_target_display
    assert view["planned_target"]==paper_target_display(row.planned_entry,row.stop_price)
    assert view["fill_target"]==paper_target_display(fill["entry_price"],fill["stop_price"])
    assert view["fill_model_exit_rule"]=="Model exit: stop or time exit (1 session)"


def test_actual_open_gap_rejection_records_exact_evaluator_branch(mem_db,monkeypatch):
    dates,df,args=_bars(monkeypatch)
    _seed(mem_db,dates)
    published=_publish(mem_db,args,dates[-3]);key=published.order_key
    # Genuine next bar fixture; preview could fit at prior close, actual
    # opening price cannot buy one share within the 20% paper position limit.
    df.loc[len(df)-2,["open","high","low","close"]]=[10000.,10001.,9999.,10000.]
    result=_eval(args,dates[-2],{key})
    outcomes=result["entry_outcomes"]
    assert outcomes[key]["status"]=="SKIPPED" and "POSITION" in outcomes[key]["reason"]
    assert not result["open_positions"] and not result["closed_trades"]
    persist_evaluation_result(STUDY,result,mem_db);mem_db.commit()
    row=mem_db.query(LabTomorrowOrder).one()
    assert row.status=="SKIPPED" and lifecycle(row)["outcome"]["reason"]==outcomes[key]["reason"]
    assert not lifecycle(row).get("fill")


def test_partial_data_preserves_pending_and_missing_proof_is_unresolved(mem_db,monkeypatch):
    dates,df,args=_bars(monkeypatch);_seed(mem_db,dates)
    row=_publish(mem_db,args,dates[-3]);key=row.order_key
    persist_evaluation_result(STUDY,{"status":"PARTIAL_STALE","data_through_date":dates[-2]},mem_db);mem_db.commit()
    assert mem_db.query(LabTomorrowOrder).one().status=="PENDING"
    # No reproduced setup or actual branch evidence: not a made-up skip.
    monkeypatch.setitem(evaluator.SIGNAL_FUNCTIONS,"S01",lambda frame,params:
                        pd.Series([False]*len(frame),index=frame.index))
    result=_eval(args,dates[-2],{key})
    assert not result["entry_outcomes"]
    persist_evaluation_result(STUDY,result,mem_db);mem_db.commit()
    saved=mem_db.query(LabTomorrowOrder).one()
    assert saved.status=="UNRESOLVED" and lifecycle(saved)["outcome"]["status"]=="UNRESOLVED"


def test_watchlist_owner_protected_read_only_and_risk_from_actual_setup(mem_db,monkeypatch):
    dates,df,args=_bars(monkeypatch);_seed(mem_db,dates)
    row=_publish(mem_db,args,dates[-3]);key=row.order_key
    monkeypatch.setattr(settings,"app_token","fixture-paper-watchlist-owner")
    c=TestClient(app)
    assert c.get("/api/lab/paper-watchlist").status_code==401
    r=c.get("/api/lab/paper-watchlist",headers={"Authorization":"Bearer fixture-paper-watchlist-owner"})
    assert r.status_code==200 and r.headers["cache-control"].startswith("private, no-store")
    body=r.json();assert body["storage_available"] is True and not body["coverage"]["history_complete"]
    setup=body["setups"][0];assert setup["order_key"]==key and setup["status"]=="PENDING"
    assert setup["next_session"] and setup["fill"] is None and setup["exit"] is None and setup["outcome"] is None
    assert setup["estimated_stop_risk"]==round((row.planned_entry-row.stop_price)*row.research_qty,2)
    assert setup["planned_target"]["kind"]=="REFERENCE_2R" and setup["planned_target"]["fixed_model_target"] is False
    assert setup["fill_target"] is None and setup["holding_days_target"]==1
    assert mem_db.query(LabTomorrowOrder).count()==1


def test_uncertified_prior_fill_remains_visible_but_not_fake_open_or_exit(mem_db,monkeypatch):
    dates,df,args=_bars(monkeypatch);_seed(mem_db,dates)
    published=_publish(mem_db,args,dates[-3]);key=published.order_key
    result=_eval(args,dates[-2],{key})
    persist_evaluation_result(STUDY,result,mem_db);mem_db.commit()
    original=lifecycle(mem_db.query(LabTomorrowOrder).one())["fill"]
    # A revised authoritative replay can no longer reproduce the position;
    # absence of a SELL record cannot be called an exit.
    result=_eval(args,dates[-1]);result["open_positions"]=[];result["closed_trades"]=[]
    persist_evaluation_result(STUDY,result,mem_db);mem_db.commit()
    row=mem_db.query(LabTomorrowOrder).one()
    assert row.status=="UNRESOLVED" and lifecycle(row)["fill"]==original
    assert not lifecycle(row).get("exit") and mem_db.query(LabPaperTrade).count()==0
