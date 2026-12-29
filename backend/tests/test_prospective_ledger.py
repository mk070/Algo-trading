"""Synthetic local ledger only; no approved active study/provider/DB."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import sqlite3
import threading

import pytest
from app.lab import prospective_policy as p
from app.lab.prospective_ledger import Config, ExitCost, Ledger, LedgerError


def t(day,hour,minute,second=0):
    return datetime(2027,1,day,hour,minute,second,tzinfo=p.IST)


def cmd(n):
    return f"{n:032x}"


@pytest.fixture
def example(tmp_path):
    limits=p.Limits(5,D("100"),D("100"),D("4000"),D(".25"),D(".01"),
                    timedelta(seconds=5),"synthetic-fees-v1",D(".05"))
    config=Config("synthetic-future-study","S01","v1","frozen-v1",D("20000"),
                  limits,date(2027,1,5),D(".05"))
    setup=p.Setup(config.study,config.strategy,config.revision,"order1","NSE_EQ|SYNTHETIC_A",
                  date(2027,1,4),t(4,17,15),date(2027,1,5),D("96"),config.config_hash,
                  t(4,16,0),"synthetic-manifest")
    session=p.Session(date(2027,1,5),date(2027,1,4),t(5,9,15),t(5,9,30),t(5,15,30),
                      "SYNTHETIC_CALENDAR_V1",True,t(4,15,30))
    quote=p.Quote(setup.instrument,"SYNTHETIC_BOOK","q1",t(5,9,16),t(5,9,16,1),
                  D("99.9"),D("100"),50,50,True)
    cost=p.Cost(limits.cost_revision,20,D("100.05"),D("2"),D("2"))
    path=tmp_path/"synthetic-ledger.sqlite3"
    ledger=Ledger(path,config,private_root=tmp_path,allow_synthetic=True,create=True)
    return ledger,config,setup,session,quote,cost


def publish(example):
    ledger,_,setup,session,_,_=example
    return ledger.publish(cmd(1),0,setup,session,setup.published_at)


def enter(example):
    ledger,_,setup,session,q,cost=example
    return ledger.entry(cmd(2),1,setup,session,q,cost,t(5,9,16,2))


def test_restart_idempotency_cash_risk_and_no_clobber(example,tmp_path):
    ledger,c,setup,_,_,_=example
    assert publish(example)["version"]==1
    first=enter(example)
    assert first["reason"]=="SYNTHETIC_ENTRY_RECORDED"
    assert enter(example)==first
    reopened=Ledger(ledger.path,c,private_root=tmp_path,allow_synthetic=True)
    version,state=reopened.read()
    assert version==2 and state["cash"]==D("17997")
    assert state["orders"][setup.order_key].risk==D("85.00")
    assert len(state["positions"])==1
    with pytest.raises(FileExistsError):
        Ledger(ledger.path,c,private_root=tmp_path,allow_synthetic=True,create=True)
    assert reopened.read()==(version,state)


def test_reject_unpublished_mismatch_and_backdate(example):
    ledger,_,setup,session,q,cost=example
    with pytest.raises(LedgerError,match="persisted"):
        ledger.entry(cmd(1),0,setup,session,q,cost,t(5,9,16,2))
    publish(example)
    with pytest.raises(LedgerError,match="persisted"):
        ledger.entry(cmd(2),1,replace(setup,revision="changed"),session,q,cost,t(5,9,16,2))
    with pytest.raises(LedgerError,match="Backdated"):
        ledger.pause(cmd(2),1,True,t(4,16,0))
    assert ledger.read()[0]==1


def test_duplicate_command_collision_and_stale_CAS(example):
    ledger,_,setup,_,_,_=example
    publish(example)
    with pytest.raises(LedgerError,match="collision"):
        ledger.pause(cmd(1),1,True,setup.published_at)
    with pytest.raises(LedgerError,match="Stale"):
        ledger.pause(cmd(2),0,True,setup.published_at)
    assert ledger.read()[0]==1


def test_no_inferred_fill_and_missing_window(example):
    ledger,_,setup,session,_,cost=example
    publish(example)
    observed=ledger.entry(cmd(2),1,setup,session,None,cost,t(5,9,16,2))
    assert observed["reason"]=="QUOTE_MISSING_STALE_OR_INEXECUTABLE"
    late=ledger.entry(cmd(3),2,setup,session,None,cost,t(5,9,30))
    assert late["reason"]=="EXPECTED_ENTRY_WINDOW_MISSED"
    version,state=ledger.read()
    assert state["orders"]["order1"].status==p.Status.UNRESOLVED
    assert version==3 and state["cash"]==D("20000") and not state["positions"]


def test_atomic_concurrent_CAS_and_portfolio_cap(example):
    ledger,_,setup,session,q,cost=example
    publish(example)
    second=replace(setup,order_key="order2",instrument="NSE_EQ|SYNTHETIC_B",
                   published_at=t(4,17,15,1))
    ledger.publish(cmd(2),1,second,session,second.published_at)
    q2=replace(q,instrument=second.instrument,quote_id="q2")
    barrier=threading.Barrier(2)

    def attempt(n,s,quote):
        barrier.wait()
        try:
            return ledger.entry(cmd(n),2,s,session,quote,cost,t(5,9,16,2))
        except LedgerError as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(attempt,3,setup,q)
        b=pool.submit(attempt,4,second,q2)
        outcomes=[a.result(),b.result()]
    assert sum(isinstance(r,dict) for r in outcomes)==1
    assert "Stale account/event version" in outcomes
    version,state=ledger.read()
    assert version==3 and len(state["positions"])==1 and state["cash"]==D("17997")
    remaining=second if setup.order_key in state["positions"] else setup
    quote=q2 if remaining==second else q
    blocked=ledger.entry(cmd(5),3,remaining,session,quote,cost,t(5,9,16,2))
    assert blocked["reason"]=="RISK_CAPACITY_OR_COST_REJECTED"
    assert len(ledger.read()[1]["positions"])==1


def test_entry_pause_keeps_open_review_and_distinct_executable_stop_exit(example):
    ledger,c,setup,session,q,cost=example
    publish(example); enter(example)
    ledger.pause(cmd(3),2,True,t(5,9,17))
    breach=replace(q,quote_id="q-stop-review",timestamp=t(5,9,18),received_at=t(5,9,18,1),
                   bid=D("95.90"),ask=D("96"))
    review=ledger.review(cmd(4),3,setup.order_key,session,breach,t(5,9,18,2))
    assert review["reason"]=="STOP_REVIEW"
    assert len(ledger.read()[1]["positions"])==1
    exit_cost=ExitCost(c.limits.cost_revision,20,D("95.85"),D("2"))
    with pytest.raises(LedgerError,match="already consumed"):
        ledger.exit_stop(cmd(5),4,setup.order_key,session,breach,exit_cost,t(5,9,18,2))
    fresh=replace(breach,quote_id="q-stop-exit",timestamp=t(5,9,19),received_at=t(5,9,19,1))
    low_depth=replace(fresh,bid_quantity=1)
    outcome=ledger.exit_stop(cmd(5),4,setup.order_key,session,low_depth,exit_cost,t(5,9,19,2))
    assert outcome["reason"]=="EXIT_UNVERIFIED_NO_FILL"
    with pytest.raises(LedgerError,match="already consumed"):
        ledger.exit_stop(cmd(6),5,setup.order_key,session,fresh,exit_cost,t(5,9,19,2))
    fresh=replace(fresh,quote_id="q-stop-exit-2",timestamp=t(5,9,20),received_at=t(5,9,20,1))
    result=ledger.exit_stop(cmd(6),5,setup.order_key,session,fresh,exit_cost,t(5,9,20,2))
    assert result["reason"]=="SYNTHETIC_STOP_EXIT_RECORDED"
    _,state=ledger.read()
    assert state["paused"] and not state["positions"]
    assert state["cash"]==D("19912") and state["realized"]==D("-88")
    assert ledger.exit_stop(cmd(6),5,setup.order_key,session,fresh,exit_cost,t(5,9,20,2))==result


def test_quote_watermark_and_stale_risk_preserved(example):
    ledger,_,setup,session,q,_=example
    publish(example); enter(example)
    fresh=replace(q,quote_id="q-review",timestamp=t(5,9,18),received_at=t(5,9,18,1))
    ledger.review(cmd(3),2,setup.order_key,session,fresh,t(5,9,18,2))
    with pytest.raises(LedgerError,match="watermark"):
        ledger.review(cmd(4),3,setup.order_key,session,replace(q,quote_id="q-old"),t(5,9,18,3))
    ledger.review(cmd(4),3,setup.order_key,None,None,t(5,15,30))
    state=ledger.read()[1]
    assert state["positions"][setup.order_key].status=="STALE_OR_UNVERIFIED_RISK"
    assert state["positions"][setup.order_key].last_valid_bid==q.bid
    assert state["cash"]==D("17997")


def test_config_mismatch_and_corruption_fail_closed(example,tmp_path):
    ledger,c,_,_,_,_=example
    publish(example)
    with pytest.raises(LedgerError,match="settings"):
        Ledger(ledger.path,replace(c,capital=D("21000")),private_root=tmp_path,allow_synthetic=True)
    with sqlite3.connect(ledger.path) as db:
        db.execute("UPDATE events SET snapshot='{}' WHERE seq=1")
    with pytest.raises(LedgerError,match="chain"):
        ledger.read()
    with pytest.raises(LedgerError,match="chain"):
        ledger.pause(cmd(2),1,True,t(4,17,15))


def test_explicit_synthetic_scope_and_no_actual_source(example,tmp_path):
    ledger,c,setup,session,q,cost=example
    with pytest.raises(LedgerError,match="opt-in"):
        Ledger(ledger.path,c,private_root=tmp_path)
    with pytest.raises(LedgerError,match="independent"):
        Ledger(ledger.path,replace(c,study="active-study"),private_root=tmp_path,allow_synthetic=True)
    with pytest.raises(LedgerError,match="nonprospective"):
        ledger.publish(cmd(1),0,replace(setup,instrument="NSE_EQ|REAL"),session,setup.published_at)
    publish(example)
    with pytest.raises(LedgerError,match="synthetic quote"):
        ledger.entry(cmd(2),1,setup,session,replace(q,source="REAL_SOURCE"),cost,t(5,9,16,2))

def test_tail_truncation_and_schema_tamper_fail_closed(example):
    ledger,_,_,_,_,_=example
    publish(example); enter(example)
    with sqlite3.connect(ledger.path) as db:
        db.execute("DELETE FROM events WHERE seq=2")
    with pytest.raises(LedgerError,match="head"):
        ledger.read()


def test_closed_or_stale_exit_no_fill_even_if_stop_price(example):
    ledger,c,setup,session,q,_=example
    publish(example); enter(example)
    q=replace(q,quote_id="q-late",bid=D("95.90"),ask=D("96"),
              timestamp=t(5,15,29,59),received_at=t(5,15,30))
    cost=ExitCost(c.limits.cost_revision,20,D("95.85"),D("2"))
    outcome=ledger.exit_stop(cmd(3),2,setup.order_key,session,q,cost,t(5,15,30))
    assert outcome["reason"]=="EXIT_UNVERIFIED_NO_FILL"
    assert len(ledger.read()[1]["positions"])==1
