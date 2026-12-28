"""Regressions for slow resolution and forward-time regular-market closure."""
import asyncio
import datetime as dt
import json
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import routes_chart_stream as routes
from app.providers.chart_stream import ChartStreamHub, InstrumentResolver, StreamUnavailable, Subscriber
from test_chart_stream import NOW, MS, SENSEX, TCS, BSE_TCS, SearchResponse, wait_until
from test_visible_quote_stream import ModeSocket, ltpc


def test_slow_exact_search_never_holds_hub_or_cached_resolution_lock(monkeypatch):
    from app.providers import chart_stream
    monkeypatch.setattr(chart_stream, "LTPC_MIN_INTERVAL_SEC", 0.001)
    entered, released = threading.Event(), threading.Event()
    calls = []

    def blocked_get(url, **kwargs):
        calls.append(kwargs["params"])
        entered.set()
        if not released.wait(5.):
            pytest.fail("test failed to release mock provider lookup")
        return SearchResponse()

    async def go():
        resolver = InstrumentResolver(token=lambda:"fixture", request_get=blocked_get,
                                      known=lambda x: TCS if x == "TCS" else None)
        sockets = []
        def factory(_):
            socket = ModeSocket()
            sockets.append(socket)
            return socket
        hub = ChartStreamHub(token=lambda:"fixture", factory=factory, now=lambda:NOW)
        loop = asyncio.get_running_loop()
        viewer = hub.subscribe("TCS","IN",resolver.resolve("TCS","IN"),loop,mode="ltpc")
        search_task = None
        try:
            await wait_until(lambda: viewer.queue.qsize() and viewer.queue._queue[-1]["type"]=="quote")
            viewer.queue.get_nowait()
            search_task = asyncio.create_task(asyncio.to_thread(resolver.resolve,"BSE:TCS","IN"))
            await wait_until(entered.is_set)
            assert not released.is_set()
            # A second exact miss must fail quickly and never duplicate search.
            with pytest.raises(StreamUnavailable, match="INSTRUMENT_RESOLUTION_BUSY"):
                resolver.resolve("BSE:TCS","IN")
            assert len(calls)==1
            # Independent cached resolution remains usable while upstream is blocked.
            start=time.monotonic()
            assert resolver.resolve("NSE:TCS","IN",lookup=False)==TCS
            assert time.monotonic()-start < 0.25
            # Existing publisher receives real-looking new frame in same socket,
            # before the unrelated instrument search returns.
            sockets[0].frames.put(ltpc(TCS,clock_ms=MS+100,price=2458.0).SerializeToString())
            await wait_until(lambda: viewer.queue.qsize() and viewer.queue._queue[-1].get("price")==2458.0)
            assert viewer.queue.get_nowait()["price"]==2458.0
            assert not released.is_set() and len(sockets)==len(calls)==1
            with hub.cv:
                assert len(hub.subscribers)==1
            # Losing the viewer while lookup is blocked must immediately close
            # the idle hub, not wait for another client's network I/O.
            hub.unsubscribe(viewer)
            await wait_until(sockets[0].closed.is_set)
            assert not released.is_set()
            released.set()
            assert await search_task==BSE_TCS
            assert resolver.resolve("BSE:TCS","IN")==BSE_TCS and len(calls)==1
            with hub.cv:
                assert not hub.subscribers
        finally:
            released.set()
            if search_task is not None:
                await asyncio.gather(search_task, return_exceptions=True)
            hub.close()
    asyncio.run(go())


def quote(symbol="SENSEX", when=NOW):
    return {"type":"quote","symbol":symbol,"market":"IN","provider":"upstox",
            "price":100.0,"exchange_ts":when.isoformat(),"provider_ts":when.isoformat(),
            "received_ts":when.isoformat(),"freshness":"FRESH","market_session_open":True}


def test_forward_fresh_queued_quote_fails_closed_at_regular_session_end():
    # This quote is only 1s old, yet trading continuous session has closed.
    closed=NOW.replace(hour=15,minute=30,second=0)
    trade=closed-dt.timedelta(seconds=1)
    forwarded=routes._forward_event(quote(when=trade),now=closed)
    assert forwarded=={"type":"status","provider":"upstox","symbol":"SENSEX","market":"IN",
                       "status":"MARKET_CLOSED","reason":"CONTINUOUS_SESSION_CLOSED_BEFORE_FORWARD"}
    assert "price" not in forwarded and "freshness" not in forwarded
    before=routes._forward_event(quote(when=trade),now=trade)
    assert before["type"]=="quote" and before["server_forwarded_ts"]


@pytest.mark.parametrize("uri,symbol", [("/api/market/chart-stream?symbol=SENSEX&market=IN","SENSEX"),
                                         ("/api/market/quote-stream?symbols=SENSEX,TCS&market=IN","")])
def test_queue_crossing_close_at_forward_time_releases_all_route_refs(monkeypatch, uri, symbol):
    monkeypatch.setattr(routes.settings,"app_token","fixture-owner")
    original_open=routes.continuous_open
    closure=threading.Event()

    # Initial route and cap checks pass before the queued quote reaches the
    # generator; the consumer-time check then observes a closed session.
    monkeypatch.setattr(routes,"continuous_open",lambda now: not closure.is_set())
    monkeypatch.setattr(routes.resolver,"resolve",lambda sym,market,**kwargs:SENSEX if sym=="SENSEX" else TCS)
    original_forward=routes._forward_event
    def forward(event):
        closure.set()
        return original_forward(event)
    monkeypatch.setattr(routes,"_forward_event",forward)
    class FakeHub:
        def __init__(self):
            self.refs=set()
            self.total=0
        def subscribe(self,sym,market,key,loop,*,mode="full"):
            ref=Subscriber(sym,market,key,loop,mode=mode)
            self.refs.add(ref); self.total+=1
            now=dt.datetime.now(dt.timezone.utc)
            ref.queue.put_nowait(quote(sym,now))
            return ref
        def unsubscribe(self,ref):
            self.refs.discard(ref);ref.abort()
    fake=FakeHub()
    monkeypatch.setattr(routes,"hub",fake)
    app=FastAPI();app.include_router(routes.router)
    response=TestClient(app).get(uri,headers={"Authorization":"Bearer fixture-owner"})
    messages=[json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert not any(event.get("type")=="quote" for event in messages)
    assert messages[-1]["status"]=="MARKET_CLOSED"
    assert messages[-1]["reason"]=="CONTINUOUS_SESSION_CLOSED_BEFORE_FORWARD"
    assert messages[-1]["symbol"]==symbol
    assert fake.total==(1 if symbol else 2)
    assert not fake.refs


@pytest.mark.parametrize("uri",["/api/market/chart-stream?symbol=SENSEX&market=IN",
                                 "/api/market/quote-stream?symbols=SENSEX&market=IN"])
def test_slow_lookup_completion_after_close_cannot_create_hub_reference(monkeypatch,uri):
    monkeypatch.setattr(routes.settings,"app_token","fixture-owner")
    closed=threading.Event()
    monkeypatch.setattr(routes,"continuous_open",lambda now: not closed.is_set())
    def resolve(sym,market,**kwargs):
        closed.set()
        return SENSEX
    monkeypatch.setattr(routes.resolver,"resolve",resolve)
    class NeverHub:
        def subscribe(self,*args,**kwargs):
            pytest.fail("must recheck market after lookup, before subscribing")
    monkeypatch.setattr(routes,"hub",NeverHub())
    app=FastAPI(); app.include_router(routes.router)
    response=TestClient(app).get(uri,headers={"Authorization":"Bearer fixture-owner"})
    messages=[json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert messages[-1]["status"]=="MARKET_CLOSED"
