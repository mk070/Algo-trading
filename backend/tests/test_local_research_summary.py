"""Private local research summary tests: no providers or production DB."""
import datetime as dt
import json
import sqlite3

import pytest
from fastapi import HTTPException, Request, Response
from app.api.routes_universe import get_local_research_summary
from app.engine.local_research_summary import local_research_summary
from app.engine.nse_discovery import DiscoveryPolicy, parse_master, digest
from app.engine.nse_discovery_store import DiscoveryStore
from app.settings import settings

TARGET=dt.date(2026,12,24)
POLICY=DiscoveryPolicy()


def instruments():
    return parse_master([{"segment":"NSE_EQ","exchange":"NSE","instrument_type":"EQ","security_type":"NORMAL",
                          "instrument_key":f"NSE_EQ|INE{i:06d}010","isin":f"INE{i:06d}010","trading_symbol":f"STOCK{i}",
                          "name":f"STOCK{i} LTD","lot_size":1} for i in range(1,6)])[0]


def source(tmp_path):
    store=DiscoveryStore(tmp_path/"discovery.sqlite3",clock=lambda:1_800_000_000.)
    names=instruments()
    owner=store.acquire_lease()
    store.store_master(names,{"eligible_equities":5},owner)
    for stock,status in zip(names,("QUALIFIED","QUALIFIED","QUALIFIED","ILLIQUID","STALE_DATA")):
        verified=status=="QUALIFIED"
        store.record_result(stock,TARGET,POLICY,{"status":status,"qualified":verified,"fresh":verified,"has_data":verified,
                          "enough_history":verified,"liquid":verified},owner)
    store.release_lease(owner)
    return store


def test_dated_aggregate_and_distinct_derived_research_counts(tmp_path,monkeypatch):
    monkeypatch.setattr(DiscoveryPolicy,"configured",classmethod(lambda cls:POLICY))
    store=source(tmp_path)
    meta={"cohort_mode":"DERIVED_VERIFIED_SUBSET_TERMINAL_EXCLUSIONS","derivation_version":"private-terminal-exclusion-v1",
          "source_discovery_coverage_state":"PARTIAL","ancestor_coverage_state":"SUBSET_PARTIAL","target":str(TARGET),
          "source_audit":{"eligible":5,"attempted":5,"qualified":3,"excluded":1,"unavailable":1},
          "members_count":3,"derived_terminal_excluded_count":1}
    cohort=digest(meta)
    path=tmp_path/"deep_verified_terminal_exclusions.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE cohorts(id TEXT,metadata TEXT)")
        db.execute("CREATE TABLE members(cohort TEXT,status TEXT,retry_at REAL)")
        db.execute("INSERT INTO cohorts VALUES (?,?)",(cohort,json.dumps(meta)))
        db.executemany("INSERT INTO members VALUES (?,?,NULL)",[(cohort,s) for s in ("READY","INCOMPLETE_HISTORY","TERMINAL_DIAGNOSTIC_EXCLUDED")])
    before=store.path.read_bytes(); before_deep=path.read_bytes()
    r=local_research_summary(store)
    assert (r["eligible"],r["attempted"],r["qualified"],r["excluded"],r["unavailable"],r["unattempted"])==(5,5,3,1,1,0)
    assert r["as_of"]==str(TARGET) and r["coverage_state"]=="PARTIAL"
    assert r["deep"]["verified_long_histories"]==1 and r["deep"]["coverage_state"]=="DERIVED_RESEARCH_TERMINAL"
    assert r["deep"]["terminal_exclusions"]==1 and not r["trade_ready"] and not r["hosted_sync_ready"]
    assert "items" not in r and "identities" not in str(r)
    assert store.path.read_bytes()==before and path.read_bytes()==before_deep


def test_missing_and_unverified_cache_not_false_zero(tmp_path,monkeypatch):
    monkeypatch.setattr(DiscoveryPolicy,"configured",classmethod(lambda cls:POLICY))
    path=tmp_path/"missing.sqlite3"
    r=local_research_summary(DiscoveryStore(path))
    assert r["status"]=="UNAVAILABLE" and "eligible" not in r and not path.exists()
    r=local_research_summary(source(tmp_path))
    assert r["deep"]=={"status":"UNAVAILABLE"}


def request(host,token=None):
    headers=[] if token is None else [(b"authorization",f"Bearer {token}".encode())]
    return Request({"type":"http","client":(host,1234),"headers":headers,"method":"GET","path":"/api/universe/local-research-summary"})


def test_local_route_explicit_bearer_loopback_and_production_refusal(monkeypatch):
    monkeypatch.setattr(settings,"env","development")
    monkeypatch.setattr(settings,"app_token","private-test-token")
    for key in ("RENDER","RENDER_SERVICE_ID","RENDER_INSTANCE_ID","VERCEL"):monkeypatch.delenv(key,raising=False)
    calls=[]
    monkeypatch.setattr("app.engine.local_research_summary.local_research_summary",lambda:calls.append(1) or {"status":"AVAILABLE"})
    with pytest.raises(HTTPException) as e:get_local_research_summary(request("127.0.0.1"),Response())
    assert e.value.status_code==401 and calls==[]
    with pytest.raises(HTTPException) as e:get_local_research_summary(request("192.0.2.1","private-test-token"),Response())
    assert e.value.status_code==404 and calls==[]
    response=Response()
    assert get_local_research_summary(request("127.0.0.1","private-test-token"),response)=={"status":"AVAILABLE"}
    assert response.headers["cache-control"]=="private, no-store" and calls==[1]
    monkeypatch.setattr(settings,"env","production")
    with pytest.raises(HTTPException) as e:get_local_research_summary(request("127.0.0.1","private-test-token"),Response())
    assert e.value.status_code==404 and calls==[1]
