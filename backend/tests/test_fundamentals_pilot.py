import datetime as dt
import json
from dataclasses import asdict

import pytest

from app.engine.fundamentals_pilot import (
    ENDPOINTS, PilotFailure, UpstoxPilotClient, qualified_instruments,
    ratio_flags, run_pilot, statement_flags,
)
from app.engine.nse_discovery import MasterInstrument
from app.engine.nse_discovery_store import DiscoveryStore

TARGET = dt.date(2026,12,24)
STAMP = dt.datetime(2026,12,28,12,tzinfo=dt.timezone.utc)


class Clock:
    now = STAMP.timestamp()
    def __call__(self): return self.now
    def sleep(self, seconds): self.now += seconds


@pytest.fixture
def source(tmp_path):
    clock=Clock()
    store=DiscoveryStore(tmp_path/"discovery.sqlite3",clock=clock,sleeper=clock.sleep)
    store.initialize()
    instruments=[]
    for i in range(5):
        isin=f"INE000A0{i:04d}"
        key="NSE_EQ|"+isin
        instruments.append(MasterInstrument(key,f"SYM{i}","Example",isin,key,"EQ","NORMAL","Large",1,True,"OK",""))
    with store.connect(write=True) as db:
        for m in instruments:
            db.execute("INSERT INTO instruments VALUES (?,?,?,?,?,?,?,?,?)",(m.identity,m.symbol,m.tier,1,"OK","",m.signature,json.dumps(asdict(m)),1))
            db.execute("INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(m.identity,TARGET.isoformat(),m.signature,"POLICY","QUALIFIED","{}",TARGET.isoformat(),1,1,1,1,1,clock(),None,1))
    return store,[m.symbol for m in instruments]


def test_ratios_do_not_export_values_or_substitute_pe_pb():
    result=ratio_flags([{"name":"P/E","company_value":"123.45","sector_value":"45"},{"name":"ROE","company_value":"20.0%","sector_value":"NaN"}])
    assert result["ratios"]["P/E"]=={"company_available":True,"sector_benchmark_available":True}
    assert not result["ratios"]["P/B"]["company_available"]
    assert not result["ratios"]["ROE"]["sector_benchmark_available"]
    assert not result["sector_median_verified"] and not result["valuation_as_of_verified"]
    assert "123.45" not in json.dumps(result)
    with pytest.raises(ValueError):
        ratio_flags([{"name":"ROE"},{"name":"ROE"}])


def statement(periods):
    return {"type":"consolidated","time_period":"quarterly","units_in":"crore","income_statement":[
        {"category":category,"history":[{"period":p,"value":v,"change":"+99%"} for p,v in periods]}
        for category in ("revenue","net_profit")
    ]}


def test_exact_same_quarter_not_qoq_and_zero_denominator():
    missing=statement_flags(statement([("Sep 2026",500),("Jun 2026",400),("Mar 2026",300),("Dec 2025",200)]),"quarterly",STAMP.date())
    assert not missing["both_exact_year_ago_pairs"] and not missing["supplied_change_used"]
    yes=statement_flags(statement([("Sep 2026",500),("Sep 2025",400)]),"quarterly",STAMP.date())
    assert yes["both_exact_year_ago_pairs"] and yes["both_growth_inputs_usable"]
    zero=statement_flags(statement([("Sep 2026",500),("Sep 2025",0)]),"quarterly",STAMP.date())
    assert zero["both_exact_year_ago_pairs"] and not zero["both_growth_inputs_usable"]
    assert "500" not in json.dumps(yes)
    assert not yes["filing_dates_verified"]


@pytest.mark.parametrize("periods",[[("Sep 2026",1),("Sep 2026",2)],[("Mar 2027",1)],[("Q2 FY26",1)]])
def test_reject_ambiguous_periods(periods):
    with pytest.raises(ValueError):
        statement_flags(statement(periods),"quarterly",STAMP.date())


class MockClient:
    def __init__(self,store,fail=None): self.store=store; self.calls=[]; self.fail=fail
    def fetch(self,instrument,endpoint,observed_date):
        with self.store.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM request_ledger WHERE outcome IS NULL").fetchone()[0]==1
        self.calls.append((instrument.identity,endpoint[0]))
        if self.fail: raise self.fail
        return {"verified":False}


def test_shared_ledger_and_discovery_unchanged(source):
    store,symbols=source
    client=MockClient(store)
    report=run_pilot(store,TARGET,symbols,client,store.path.parent/"fundamentals_pilot_test.json",now=lambda:STAMP)
    assert report["status"]=="PILOT_COMPLETE" and report["requests_reserved"]==15
    assert len(client.calls)==15 and not report["snapshot_imported"] and not report["trade_ready"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM results WHERE status='QUALIFIED'").fetchone()[0]==5
        assert db.execute("SELECT count(*) FROM request_ledger WHERE outcome LIKE 'FUNDAMENTALS_%_OK'").fetchone()[0]==15
        times=[x[0] for x in db.execute("SELECT started_at FROM request_ledger ORDER BY id")]
        assert all(b-a>=2 for a,b in zip(times,times[1:]))
        assert not store._meta(db,"lease",{})
    with pytest.raises(FileExistsError):
        run_pilot(store,TARGET,symbols,client,store.path.parent/"fundamentals_pilot_test.json",now=lambda:STAMP)
    assert len(client.calls)==15


def test_rate_limit_cooldown_and_stop(source):
    store,symbols=source
    client=MockClient(store,PilotFailure("RATE_LIMITED",429,600))
    report=run_pilot(store,TARGET,symbols,client,store.path.parent/"fundamentals_pilot_rate.json",now=lambda:STAMP)
    assert report["status"]=="RATE_LIMITED" and report["requests_reserved"]==1 and len(client.calls)==1
    with store.connect() as db:
        assert store._meta(db,"cooldown_until")>=store.clock()+600
    other=MockClient(store)
    report=run_pilot(store,TARGET,symbols,other,store.path.parent/"fundamentals_pilot_after.json",now=lambda:STAMP)
    assert report["status"]=="RATE_LIMIT_COOLDOWN" and not other.calls


def test_busy_and_invalid_identity_are_no_requests(source):
    store,symbols=source
    c=MockClient(store)
    owner=store.acquire_lease()
    report=run_pilot(store,TARGET,symbols,c,store.path.parent/"fundamentals_pilot_busy.json",now=lambda:STAMP)
    assert report["status"]=="DISCOVERY_BUSY" and not c.calls
    store.release_lease(owner)
    with pytest.raises(ValueError):
        qualified_instruments(store,TARGET,["INVALID",*symbols[1:]])
    with pytest.raises(ValueError):
        run_pilot(store,TARGET,symbols,c,store.path.parent/"fundamentals_pilot_morning.json",now=lambda:STAMP.replace(hour=3))
    assert not c.calls


class Response:
    status_code=403
    headers={}
    def json(self): raise AssertionError("Never inspect forbidden payload")


class Session:
    def get(self,url,**kwargs):
        assert url.startswith("https://api.upstox.com/v2/fundamentals/")
        assert kwargs["allow_redirects"] is False
        return Response()


def test_client_stops_auth_without_payload(source):
    store,symbols=source
    instrument=qualified_instruments(store,TARGET,symbols)[0]
    client=UpstoxPilotClient("fake-token",Session())
    with pytest.raises(PilotFailure) as exc:
        client.fetch(instrument,ENDPOINTS[0],STAMP.date())
    assert exc.value.reason=="AUTH_REQUIRED" and exc.value.http_status==403
