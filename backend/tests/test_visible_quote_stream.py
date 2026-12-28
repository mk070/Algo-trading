"""Mixed visible quote/full chart demand sharing through one upstream socket."""
import asyncio
import datetime as dt
import json
import queue
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.providers.chart_stream import (
    ChartStreamHub, FrameNormalizer, StreamUnavailable, Subscriber, status_event,
)
from app.providers.upstox_chart_proto import FeedResponse
from test_chart_stream import (
    NOW, MS, SENSEX, TCS, BSE_TCS, info, sample, wait_until,
)


def ltpc(key=TCS, clock_ms=MS, price=2457.0, previous=2470.0):
    response = FeedResponse(type=1, currentTs=clock_ms)
    trade = response.feeds[key].ltpc
    trade.ltt = clock_ms - 100
    trade.ltp = price
    trade.cp = previous
    return response


def test_ltpc_direct_wire_exact_identity_and_previous_close():
    n = FrameNormalizer()
    modes = {TCS:"ltpc"}
    n.decode(info("NSE_EQ"), modes, NOW)
    assert n.decode(ltpc().SerializeToString(), {TCS:"full"}, NOW) == []
    result = n.decode(ltpc().SerializeToString(), modes, NOW)[0]
    assert result["instrument_key"] == TCS
    assert result["feed_mode"] == "ltpc"
    assert result["price"] == 2457
    assert result["prev_close"] == 2470 and result["change"] == -13
    assert result["change_pct"] == pytest.approx(-13/2470*100)
    assert result["ohlc"] == []
    assert n.decode(ltpc(BSE_TCS).SerializeToString(), modes, NOW) == []
    assert n.decode(ltpc(clock_ms=MS-25000).SerializeToString(), modes, NOW) == []


class ModeSocket:
    def __init__(self):
        self.commands = []
        self.frames = queue.Queue()
        self.closed = threading.Event()
        self.i = 0

    def send(self, method, keys, mode="full"):
        self.commands.append((method, set(keys), mode))
        if method in ("sub","change_mode"):
            self.frames.put(info("NSE_EQ","BSE_INDEX"))
            for key in keys:
                self.i += 1
                stamp=MS + self.i*10
                response = ltpc(key, stamp) if mode == "ltpc" else sample(key, clock_ms=stamp,ltt=stamp-100,price=2457.0)
                self.frames.put(response.SerializeToString())

    def receive(self):
        try: return self.frames.get(timeout=.015)
        except queue.Empty: return None

    def close(self):
        self.closed.set()


def test_one_socket_upgrade_downgrade_and_last_reference_unsubscribe(monkeypatch):
    from app.providers import chart_stream
    monkeypatch.setattr(chart_stream, "LTPC_MIN_INTERVAL_SEC", 0.01)
    async def go():
        sockets=[]
        def factory(_):
            s=ModeSocket(); sockets.append(s); return s
        hub=ChartStreamHub(token=lambda:"fixture", factory=factory,now=lambda:NOW,
                           max_keys=1,max_ltpc_keys=2,max_subscribers=5)
        loop=asyncio.get_running_loop()
        a=hub.subscribe("TCS","IN",TCS,loop,mode="ltpc")
        b=hub.subscribe("NSE:TCS","IN",TCS,loop,mode="ltpc")
        try:
            await wait_until(lambda: sockets and a.queue.qsize() and b.queue.qsize())
            await wait_until(lambda: a.queue._queue[-1]["type"] == b.queue._queue[-1]["type"] == "quote")
            assert a.queue.get_nowait()["feed_mode"] == "ltpc"
            assert b.queue.get_nowait()["symbol"]=="NSE:TCS"
            sock=sockets[0]
            assert sock.commands.count(("sub",{TCS},"ltpc"))==1
            chart=hub.subscribe("TCS","IN",TCS,loop,mode="full")
            assert len(sockets)==1
            await wait_until(lambda: ("change_mode",{TCS},"full") in sock.commands)
            await wait_until(lambda: chart.queue.qsize() and chart.queue._queue[-1]["type"]=="quote")
            assert chart.queue.get_nowait()["feed_mode"] == "full"
            await wait_until(lambda: a.queue.qsize())
            assert "ohlc" not in a.queue.get_nowait()
            hub.unsubscribe(chart)
            await wait_until(lambda: ("change_mode",{TCS},"ltpc") in sock.commands)
            assert not sock.closed.is_set()
            hub.unsubscribe(a)
            await asyncio.sleep(.05)
            assert not any(method=="unsub" and TCS in keys for method,keys,_ in sock.commands)
            hub.unsubscribe(b)
            await wait_until(sock.closed.is_set)
            assert len(sockets)==1
        finally:
            hub.close()
    asyncio.run(go())


def test_visible_ltpc_cap_cannot_be_bypassed_by_chart_overlap():
    async def go():
        hub=ChartStreamHub(token=lambda:"", now=lambda:NOW,max_keys=1,max_ltpc_keys=1,max_subscribers=5)
        loop=asyncio.get_running_loop()
        shown=hub.subscribe("TCS","IN",TCS,loop,mode="ltpc")
        chart=hub.subscribe("TCS","IN",TCS,loop,mode="full")
        try:
            with pytest.raises(StreamUnavailable,match="CAP"):
                hub.subscribe("BSE:TCS","IN",BSE_TCS,loop,mode="ltpc")
            with pytest.raises(StreamUnavailable,match="CAP"):
                hub.subscribe("SENSEX","IN",SENSEX,loop,mode="full")
            hub.unsubscribe(chart)
            assert hub._desired() == {TCS:"ltpc"}
        finally: hub.close()
    asyncio.run(go())


def test_visible_coalescing_delivers_latest_even_if_market_quiets(monkeypatch):
    from app.providers import chart_stream
    monkeypatch.setattr(chart_stream,"LTPC_MIN_INTERVAL_SEC",.025)
    async def go():
        sub=Subscriber("TCS","IN",TCS,asyncio.get_running_loop(),mode="ltpc")
        sub.publish({"type":"quote","price":1,"ohlc":[{}]})
        await asyncio.sleep(0)
        assert sub.queue.get_nowait()["price"]==1
        for n in range(2,200):
            sub.publish({"type":"quote","price":n})
        await asyncio.sleep(.04)
        assert sub.queue.qsize()==1
        assert sub.queue.get_nowait()["price"]==199
        assert sub.pending is None
    asyncio.run(go())


def test_batch_authenticated_and_bounded_no_universe_queries(monkeypatch):
    from app.api import routes_chart_stream as routes
    monkeypatch.setattr(routes.settings,"app_token","owner-quote-fixture")
    monkeypatch.setattr(routes,"continuous_open",lambda now:True)
    seen=[]
    def resolve(symbol,market,*,lookup=True):
        seen.append((symbol,lookup))
        if symbol=="TCS": return TCS
        if symbol=="SENSEX": return SENSEX
        raise StreamUnavailable("INSTRUMENT_NOT_CACHED" if not lookup else "EXACT_INSTRUMENT_UNAVAILABLE")
    monkeypatch.setattr(routes.resolver,"resolve",resolve)
    class BatchHub:
        records=[]
        removed=[]
        def subscribe(self,symbol,market,key,loop,*,mode):
            self.records.append((symbol,mode))
            sub=Subscriber(symbol,market,key,loop,mode=mode)
            sub.queue.put_nowait(status_event(symbol,market,"MARKET_CLOSED","FIXTURE_STOP"))
            return sub
        def unsubscribe(self,sub):
            sub.abort(); self.removed.append(sub.symbol)
    fake=BatchHub()
    monkeypatch.setattr(routes,"hub",fake)
    app=FastAPI();app.include_router(routes.router)
    client=TestClient(app); headers={"Authorization":"Bearer owner-quote-fixture"}
    path="/api/market/quote-stream"
    assert client.get(path,params={"symbols":"TCS","token":"owner-quote-fixture"}).status_code==401
    assert client.get(path,params={"symbols":",".join("S"+str(i) for i in range(41))},headers=headers).status_code==200
    assert seen==[]
    response=client.get(path,params={"symbols":"TCS,TCS,SENSEX,UNKNOWN,FAR"},headers=headers)
    assert response.status_code==200
    data=[json.loads(x[6:]) for x in response.text.splitlines() if x.startswith("data: ")]
    assert fake.records==[("TCS","ltpc"),("SENSEX","ltpc")]
    assert sorted(fake.removed)==["SENSEX","TCS"]
    assert sum(lookup for _,lookup in seen)==1
    assert {(x["symbol"],x["status"]) for x in data}=={
        ("TCS","MARKET_CLOSED"),("SENSEX","MARKET_CLOSED"),
        ("UNKNOWN","UNAVAILABLE"),("FAR","UNAVAILABLE"),
    }


def test_rate_limit_backoff_maintains_single_attempt():
    async def go():
        attempts=[]
        def rate_limited(_):
            attempts.append(1)
            raise StreamUnavailable("UPSTOX_RATE_LIMIT",60)
        hub=ChartStreamHub(token=lambda:"fixture",factory=rate_limited,now=lambda:NOW)
        a=hub.subscribe("TCS","IN",TCS,asyncio.get_running_loop(),mode="ltpc")
        try:
            await wait_until(lambda: len(attempts)==1 and a.queue.qsize())
            await wait_until(lambda: a.queue._queue[-1].get("reason")=="UPSTOX_RATE_LIMIT")
            await asyncio.sleep(.1)
            assert len(attempts)==1
        finally: hub.close()
    asyncio.run(go())
