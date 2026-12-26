"""Offline regressions for broad discovery; zero broker/Neon network calls."""
import datetime as dt
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.engine.nse_discovery import (
    Candle, DiscoveryPolicy, ProviderFailure, UpstoxDiscoveryClient, completed_session,
    expected_sessions, parse_candles, parse_master, qualify,
)
from app.engine.nse_discovery_store import DiscoveryStore, RequestBudget, merge_incremental, run_batch
from app.main import app
from app.settings import settings

TARGET = dt.date(2026, 12, 24)
POLICY = DiscoveryPolicy()


def raw(symbol, number=1, *, series="EQ", security="NORMAL", isin=None, name=None, exchange="NSE"):
    isin = isin or f"INE{number:06d}010"
    return {"segment": "NSE_EQ", "exchange": exchange, "instrument_type": series,
            "instrument_key": f"NSE_EQ|{isin}", "isin": isin, "trading_symbol": symbol,
            "name": name or f"{symbol} COMPANY LTD", "security_type": security, "lot_size": 1}


def instrument(symbol="ALPHA", number=1):
    return parse_master([raw(symbol, number)])[0][0]


def candles(target=TARGET, price=100.0, volume=2_000_000.0, policy=POLICY):
    return [Candle(day, price, price * 1.01, price * 0.99, price, volume)
            for day in expected_sessions(target, policy.history_days)]


def test_master_all_regular_equities_and_exclusions_no_universe_cap():
    master = [raw(f"COMP{i}", i) for i in range(1, 3102)]
    master += [raw("NSE:COMP1", 1), raw("COMP1.NS", 1)]
    master += [
        raw("NIFTYBEES", 9001, isin="INF204KB14I2"),
        raw("REITNAME", 9002, name="EXAMPLE REAL ESTATE INVESTMENT TRUST"),
        raw("RESTRICTED", 9003, security="PCA"), raw("NEWISSUE", 9004, security="IPO"),
        raw("SMESTOCK", 9005, series="SM"),
        raw("COLLISION", 9006), raw("NSE:COLLISION", 9007),
        {**raw("BSEONLY", 9008), "segment": "BSE_EQ", "exchange": "BSE"},
    ]
    result, meta = parse_master(master)
    assert meta["eligible_equities"] == 3101
    assert meta["duplicates_collapsed"] == 2
    assert not any(x.symbol == "BSEONLY" for x in result)
    assert sum(x.master_status == "IDENTITY_CONFLICT" for x in result) == 2
    alpha = next(x for x in result if x.symbol == "COMP1")
    assert set(alpha.aliases) == {"COMP1", "NSE:COMP1", "COMP1.NS"}
    excluded = {x.symbol: x.master_status for x in result if not x.eligible}
    assert excluded["SMESTOCK"] == "SERIES_EXCLUDED"
    assert excluded["RESTRICTED"] == "SECURITY_EXCLUDED"
    assert excluded["NEWISSUE"] == "SECURITY_EXCLUDED"
    assert excluded["NIFTYBEES"] == "NON_EQUITY_EXCLUDED"
    assert excluded["REITNAME"] == "NON_EQUITY_EXCLUDED"


def test_master_conflicting_same_isin_never_scanned():
    rows, meta = parse_master([raw("AAA",1), raw("BBB",1), raw("VALID",2)])
    assert meta["eligible_equities"] == 1
    assert next(x for x in rows if x.identity == "NSE_EQ|INE000001010").master_status == "IDENTITY_CONFLICT"


def test_quality_filters_data_history_turnover_affordability_volatility():
    row = instrument()
    valid = candles()
    assert qualify(row, valid, TARGET, POLICY)["status"] == "QUALIFIED"
    assert qualify(row, [], TARGET, POLICY)["status"] == "NO_DATA"
    assert qualify(row, valid[:-1], TARGET, POLICY)["status"] == "STALE_DATA"
    assert qualify(row, valid[-20:], TARGET, POLICY)["status"].startswith("INSUFFICIENT")
    assert qualify(row, valid[:-5] + valid[-4:], TARGET, POLICY)["status"] == "HISTORY_GAPS"
    assert qualify(row, candles(volume=1000), TARGET, POLICY)["status"] == "ILLIQUID"
    assert qualify(row, candles(price=20, volume=10_000_000), TARGET, POLICY)["status"] == "PRICE_FLOOR"
    pricey = qualify(row, candles(price=6000), TARGET, POLICY)
    assert pricey["status"] == "UNAFFORDABLE" and not pricey["is_affordable"]
    volatile = [replace(c, high=110, low=90) for c in valid]
    assert qualify(row, volatile, TARGET, POLICY)["status"] == "VOLATILITY_CAP"
    invalid = [*valid[:-1], replace(valid[-1], high=1)]
    assert qualify(row, invalid, TARGET, POLICY)["status"] == "DATA_ERROR"
    assert POLICY.capital == 20000 and POLICY.max_lot_cost == 5000


def test_corporate_action_uncertain_gap_fails_closed():
    bars = candles()
    half = len(bars)//2
    changed = bars[:half] + [replace(c, open=50, high=51, low=49, close=50) for c in bars[half:]]
    result = qualify(instrument(), changed, TARGET, POLICY)
    assert result["status"] == "CORPORATE_ACTION_REVIEW"
    assert result["corporate_action_status"] == "REVIEW_REQUIRED"
    assert not result["qualified"]


def test_verified_split_normalized_without_claiming_exhaustive_audit():
    target = dt.date(2025, 6, 2)
    raw_bars = candles(target=target)
    bars = [replace(c, open=200, high=202, low=198, close=200)
            if c.date < "2024-10-28" else c for c in raw_bars]
    result = qualify(instrument("RELIANCE"), bars, target, POLICY)
    assert result["status"] == "QUALIFIED"
    assert result["corporate_action_status"] == "KNOWN_SPLIT_NORMALIZED"
    assert "not exhaustive" in result["reason"]


def test_strict_candle_parsing_and_exact_key_read():
    valid = [["2026-12-24T00:00:00+05:30", 100, 101, 99, 100, 2000000, 0]]
    parsed = parse_candles(valid+valid, TARGET, TARGET)
    assert len(parsed)==1 and parsed[0].date==TARGET.isoformat()
    for bad in (
        [["2026-12-24T00:00:00",100,101,99,100,10]], # ambiguous timestamp
        [["2026-12-25T00:00:00+05:30",100,101,99,100,10]], # future session
        [["2026-12-24",100,99,98,100,10]], # impossible OHLC
        valid + [["2026-12-24",100,102,99,101,10]], # conflicting duplicate
    ):
        with pytest.raises(ProviderFailure):
            parse_candles(bad, TARGET, TARGET)
    response = MagicMock(status_code=200)
    response.json.return_value = {"status":"success","data":{"candles":valid}}
    get = MagicMock(return_value=response)
    client = UpstoxDiscoveryClient("offline-placeholder-token", request_get=get)
    row = instrument()
    assert client.fetch_history(row, TARGET, TARGET) == parsed
    assert f"NSE_EQ%7C{row.isin}/days/1/{TARGET}/{TARGET}" in get.call_args.args[0]
    assert get.call_count==1


def test_rate_limited_provider_no_retry():
    response=MagicMock(status_code=429);response.headers={"Retry-After":"120"}
    get=MagicMock(return_value=response)
    with pytest.raises(ProviderFailure) as e:
        UpstoxDiscoveryClient("test-token", request_get=get).fetch_history(instrument(),TARGET,TARGET)
    assert e.value.status=="RATE_LIMITED" and e.value.halt and e.value.retry_seconds==120
    assert get.call_count==1


class Clock:
    def __init__(self):
        self.now=1_800_000_000.0
    def __call__(self):
        return self.now
    def sleep(self, sec):
        self.now+=sec


class Client:
    def __init__(self, count=5, fail=None):
        self.count=count;self.fail=fail;self.calls=[]
    def configured(self): return True
    def download_master(self): return [raw(f"STOCK{i}",i) for i in range(1,self.count+1)]
    def fetch_history(self, item, start, end):
        self.calls.append((item.identity,start,end))
        if self.fail:
            raise self.fail
        return [c for c in candles(end) if start.isoformat() <= c.date <= end.isoformat()]


def setup_store(tmp_path, count=5):
    clock=Clock()
    store=DiscoveryStore(tmp_path/"private.sqlite3",clock,clock.sleep)
    client=Client(count)
    result=store.refresh_master(client)
    assert result["status"]=="OK"
    return store,client,clock


def test_report_cache_not_ready_does_not_create_file(tmp_path):
    path=tmp_path/"missing.sqlite3"
    report=DiscoveryStore(path).report(target=TARGET,policy=POLICY)
    assert report["coverage_state"]=="MASTER_NOT_READY" and not path.exists()


def test_batch_resume_pagination_and_no_fixed_symbol_cap(tmp_path):
    store,client,clock=setup_store(tmp_path)
    budget=RequestBudget(per_batch=2,rolling_24h=4,rolling_30min=4)
    assert store.report(TARGET,POLICY)["status_counts"]=={"UNSCANNED":5}
    first=run_batch(store,client,TARGET,POLICY,budget)
    assert first["requests"]==2
    page=store.report(TARGET,POLICY,limit=1,status_filter="QUALIFIED")
    assert page["coverage_state"]=="PARTIAL"
    assert page["status_counts"]=={"QUALIFIED":2,"UNSCANNED":3}
    assert page["pagination"]["total_items"]==2 and len(page["items"])==1
    resumed=DiscoveryStore(store.path,clock,clock.sleep)
    second=run_batch(resumed,client,TARGET,POLICY,budget)
    assert second["requests"]==2 and len({x[0] for x in client.calls})==4
    third=run_batch(resumed,client,TARGET,POLICY,budget)
    assert third["status"]=="ROLLING_REQUEST_BUDGET" and third["requests"]==0
    clock.now+=86401
    fourth=run_batch(resumed,client,TARGET,POLICY,budget)
    assert fourth["requests"]==1
    assert resumed.report(TARGET,POLICY)["coverage_state"]=="COMPLETE"
    assert len({x[0] for x in client.calls})==5


def test_persistent_rate_limit_cooldown_and_master_staleness(tmp_path):
    store,client,clock=setup_store(tmp_path)
    client.fail=ProviderFailure("RATE_LIMITED","test rate limit",retry_seconds=120,halt=True)
    budget=RequestBudget(per_batch=3)
    assert run_batch(store,client,TARGET,POLICY,budget)["requests"]==1
    resumed=DiscoveryStore(store.path,clock,clock.sleep)
    client.fail=None
    blocked=run_batch(resumed,client,TARGET,POLICY,budget)
    assert blocked["status"]=="RATE_LIMIT_COOLDOWN" and len(client.calls)==1
    clock.now+=121
    assert run_batch(resumed,client,TARGET,POLICY,budget)["requests"]==3
    clock.now+=49*3600
    assert resumed.report(TARGET,POLICY)["coverage_state"]=="MASTER_STALE"
    assert run_batch(resumed,client,TARGET,POLICY,budget)["status"]=="MASTER_STALE"


def test_worker_budget_lease_and_stale_previous_session(tmp_path):
    store,client,clock=setup_store(tmp_path,2)
    owner=store.acquire_lease()
    assert owner is not None
    assert run_batch(store,client,TARGET,POLICY,RequestBudget(per_batch=1))["status"]=="BUSY"
    store.release_lease(owner)
    target=dt.date(2026,12,23)
    run_batch(store,client,target,POLICY,RequestBudget(per_batch=1))
    report=store.report(TARGET,POLICY)
    assert report["status_counts"]=={"STALE_DATA":1,"UNSCANNED":1}
    assert all(not x["qualified"] for x in report["items"])


def test_incremental_overlap_detects_provider_restatement():
    old=candles()[-20:]
    assert merge_incremental(old, old[-5:])==old
    revised=[replace(c,open=c.open/2,high=c.high/2,low=c.low/2,close=c.close/2) for c in old[-5:]]
    assert merge_incremental(old,revised) is None


def test_read_only_api_pagination_and_full_csv_without_provider_or_neon(tmp_path,monkeypatch):
    store,client,clock=setup_store(tmp_path,3)
    # API constructs the real clock-backed store; refresh metadata to current epoch for this fixture.
    with store.connect(write=True) as db:
        meta=store._meta(db,"master");meta["fetched_at"]=__import__("time").time()
        store._set_meta(db,"master",meta)
    monkeypatch.setattr(settings,"nse_discovery_db_path",str(store.path))
    test=TestClient(app)
    with patch("app.engine.nse_discovery.UpstoxDiscoveryClient.fetch_history") as provider, patch("app.db.SessionLocal") as db:
        response=test.get("/api/universe/coverage?market=IN&limit=1&offset=1&status=UNSCANNED")
        assert response.status_code==200
        report=response.json()
        assert report["total_listed"]==3 and report["pagination"]["total_items"]==3
        assert len(report["items"])==1
        assert response.headers["cache-control"]=="private, no-store"
        csv=test.get("/api/universe/coverage/export-csv?market=IN")
        assert csv.status_code==200 and len(csv.text.splitlines())==4
        assert "isin" in csv.text.splitlines()[0] and "UNSCANNED" in csv.text
        provider.assert_not_called();db.assert_not_called()


def test_conflicting_security_types_fail_closed():
    rows, meta = parse_master([raw("AAA",1), raw("AAA",1,security="PCA"), raw("VALID",2)])
    assert meta["eligible_equities"] == 1
    assert next(x for x in rows if x.symbol == "AAA").master_status == "IDENTITY_CONFLICT"


def test_corrupt_cache_is_distinct_from_never_initialized(tmp_path):
    path = tmp_path / "bad.sqlite3"
    path.write_text("not a database", encoding="utf-8")
    assert DiscoveryStore(path).report(TARGET,POLICY)["coverage_state"] == "CACHE_UNAVAILABLE"
