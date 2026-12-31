"""Offline shared feed/watch fixtures; no real provider, broker, or production DB."""
import asyncio
import datetime as dt
import queue

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.fno import continuous_observation as co
from app.fno import engine
from app.fno.strategy_rules import default_definitions
from app.providers.chart_stream import ChartStreamHub, OBSERVATION_KEY
from app.providers.upstox_chart_proto import FeedResponse
from app.settings import settings

NOW = dt.datetime(2027, 1, 1, 10, 3, 5, tzinfo=engine.IST)
TCS = "NSE_EQ|INE467B01029"


def quote(at=NOW, price=25100, *, trade=None, frame=None, key=OBSERVATION_KEY):
    return {"type": "quote", "provider": "upstox", "instrument_key": key,
            "freshness": "FRESH", "market_session_open": True, "price": price,
            "exchange_ts": (trade or at).isoformat(), "provider_ts": (frame or at).isoformat(),
            "received_ts": at.isoformat()}


def test_observer_tracks_original_times_and_gaps_without_replay():
    clock = [NOW]
    observer = co.ContinuousObservation(now=lambda: clock[0])
    observer.publish(quote(key=TCS))
    assert observer.view(NOW)["quote"] is None
    observer.publish(quote())
    assert observer.view(NOW)["distinct_trade_timestamps"] == 1
    clock[0] += dt.timedelta(seconds=1)
    observer.publish(quote(clock[0], trade=NOW))
    assert observer.view(clock[0])["distinct_trade_timestamps"] == 1
    observer.publish({"type": "status", "status": "DISCONNECTED", "reason": "fixture"})
    state = observer.view(clock[0])
    assert state["quote"] is None and state["observed_gap_transitions"] == 1
    observer.publish(quote(NOW)) # out-of-order old frame after reconnect
    assert observer.view(clock[0])["quote"] is None
    clock[0] += dt.timedelta(seconds=1)
    observer.publish(quote(clock[0]))
    assert observer.view(clock[0])["distinct_trade_timestamps"] == 2
    assert observer.view(clock[0]+dt.timedelta(seconds=21))["status"] == "STALE"
    assert observer.view(clock[0].replace(hour=15, minute=30))["quote"] is None
    assert observer.view(clock[0]+dt.timedelta(days=1))["distinct_trade_timestamps"] == 0


@pytest.mark.parametrize("change", [{"price": float("nan")}, {"market_session_open": False},
                                     {"provider": "other"}, {"exchange_ts": None}])
def test_bad_quote_never_fresh(change):
    observer = co.ContinuousObservation(now=lambda: NOW)
    observer.publish({**quote(), **change})
    assert observer.view(NOW)["quote"] is None


def snapshot():
    # Exact current-session 3 completed bars and enough prior complete sessions.
    bars = []
    for day in (dt.date(2026,12,29),dt.date(2026,12,30),dt.date(2026,12,31), NOW.date()):
        start = dt.datetime.combine(day, dt.time(9,15), engine.IST)
        for i in range(25):
            stamp = start+dt.timedelta(minutes=i*15)
            if stamp+dt.timedelta(minutes=15)>NOW:
                break
            bars.append({"timestamp": stamp.isoformat(), "open": 25000, "high": 25020,
                         "low": 24980, "close": 25000})
    return {"status":"READY","source":"upstox","underlying":"NIFTY","market_open":True,
            "as_of":NOW.isoformat(),"candles_source":"upstox","completed_candles":bars}


def test_provisional_range_only_current_completed_reference_and_no_ledger():
    observer = co.ContinuousObservation(now=lambda: NOW)
    observer.capture_reference(snapshot(), {"status":"READY"}, default_definitions(), NOW)
    observer.publish(quote())
    result = observer.view(NOW)
    assert result["provisional_reference"]["candle_source"] == "upstox"
    assert len(result["provisional_reference"]["levels"]) == 2
    assert all(x["relation"] == "ABOVE" for x in result["provisional_reference"]["levels"])
    assert not any("signal" in x or "entry" in x for x in result["provisional_reference"]["levels"])
    later = NOW.replace(hour=10,minute=15)
    observer.now = lambda: later
    observer.publish(quote(later))
    assert observer.view(later)["provisional_reference"] is None
    observer.capture_reference(snapshot(), {"status":"READY"}, default_definitions(), later)
    assert observer.view(later)["provisional_reference"] is None


class FixtureSocket:
    def __init__(self):
        self.commands = []
        self.messages = queue.Queue()
        self.closed = False
    def send(self, method, keys, mode="full"):
        self.commands.append((method, set(keys), mode))
        if method in ("sub", "change_mode"):
            ms = int(NOW.timestamp()*1000)
            info = FeedResponse(type=2,currentTs=ms)
            info.marketInfo.segmentStatus.update({"NSE_INDEX":2, "NSE_EQ":2})
            self.messages.put(info.SerializeToString())
            for key in keys:
                data = FeedResponse(type=1,currentTs=ms)
                f = data.feeds[key]
                if mode=="ltpc":
                    f.ltpc.ltp, f.ltpc.ltt = 25100, ms-250
                else:
                    source = f.fullFeed.indexFF if key==OBSERVATION_KEY else f.fullFeed.marketFF
                    source.ltpc.ltp, source.ltpc.ltt = 25100, ms-250
                self.messages.put(data.SerializeToString())
    def receive(self):
        try:
            return self.messages.get(timeout=.015)
        except queue.Empty:
            return None
    def close(self):
        self.closed = True


async def until(fn):
    for _ in range(200):
        if fn(): return
        await asyncio.sleep(.01)
    pytest.fail("fixture event not received")


def test_real_hub_server_only_shared_socket_and_browser_priority():
    async def check():
        sockets=[]
        def factory(token):
            sock=FixtureSocket()
            sockets.append(sock)
            return sock
        observer=co.ContinuousObservation(now=lambda:NOW)
        hub=ChartStreamHub(token=lambda:"fixture",factory=factory,now=lambda:NOW,max_ltpc_keys=1)
        hub.set_observer(observer)
        try:
            await until(lambda:observer.view(NOW)["status"]=="FRESH")
            assert len(sockets)==1
            assert sockets[0].commands[0]==("sub",{OBSERVATION_KEY},"ltpc")
            sub=hub.subscribe("TCS","IN",TCS,asyncio.get_running_loop(),mode="ltpc")
            await until(lambda:observer.view(NOW)["status"]=="CAPACITY" and not sub.queue.empty()
                        and sub.queue._queue[-1]["type"]=="quote")
            assert len(sockets)==1
            assert observer.view(NOW)["quote"] is None
            assert ("unsub",{OBSERVATION_KEY},"full") in sockets[0].commands
            assert ("sub",{TCS},"ltpc") in sockets[0].commands
            hub.unsubscribe(sub)
            await until(lambda:len(sockets[0].commands)>=5)
            assert len(sockets)==1
        finally:
            hub.close()
    asyncio.run(check())


def test_off_and_owner_endpoint(monkeypatch):
    from app.api.routes_fno import router
    app=FastAPI()
    app.include_router(router)
    monkeypatch.setattr(settings,"app_token","fixture-owner")
    monkeypatch.setattr(settings,"fno_paper_enabled",True)
    monkeypatch.setattr(settings,"fno_continuous_observation_enabled",False)
    client=TestClient(app)
    path="/api/fno/continuous-observation-status"
    assert client.get(path).status_code==401
    result=client.get(path,headers={"Authorization":"Bearer fixture-owner"})
    assert result.status_code==200 and "no-store" in result.headers["cache-control"]
    data=result.json()
    assert data["status"]=="DISABLED" and data["quote"] is None
    assert not data["entry_scans"] and not data["executable_depth"]

def test_provider_scan_capture_is_separate_from_paper_engine(mem_db, monkeypatch):
    from app.fno import service, provider
    from app.models import SettingKV, Alert
    from unittest.mock import Mock
    monkeypatch.setattr(settings, "fno_paper_enabled", True)
    monkeypatch.setattr(settings, "fno_telegram_enabled", False)
    monkeypatch.setattr(settings, "alerts_enabled", False)
    monkeypatch.setattr(settings, "fno_continuous_observation_enabled", True)
    data = {**snapshot(), "spot":25000, "spot_timestamp":(NOW-dt.timedelta(seconds=1)).isoformat(),
            "contracts":[]}
    get = Mock(return_value=data)
    monkeypatch.setattr(provider, "get_snapshot", get)
    watch=co.ContinuousObservation(now=lambda:NOW)
    monkeypatch.setattr(co, "observer", watch)
    # Injected snapshots (including historical fixtures) never feed reference.
    service.run_paper_signals(mem_db,snapshot=data,now=NOW)
    assert watch.reference is None
    service.run_paper_signals(mem_db,now=NOW)
    assert get.call_count==1 and watch.reference is not None
    before={row.key:row.value_json for row in mem_db.query(SettingKV).all()}
    events=mem_db.query(Alert).count()
    for price in (24970,25010,25030):
        watch.now=lambda:NOW+dt.timedelta(seconds=1)
        watch.publish(quote(NOW+dt.timedelta(seconds=1),price))
    assert {row.key:row.value_json for row in mem_db.query(SettingKV).all()}==before
    assert mem_db.query(Alert).count()==events
    assert get.call_count==1
