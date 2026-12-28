"""Offline, isolated fixtures for the private read-only live chart feed."""
import asyncio
import datetime as dt
import json
import queue
import struct
import threading
import time
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.providers.chart_stream import (
    ChartStreamHub, FrameNormalizer, InstrumentResolver, StreamUnavailable,
    Subscriber, continuous_open, status_event,
)
from app.providers.upstox_chart_proto import FeedResponse

IST = ZoneInfo("Asia/Kolkata")
NOW = dt.datetime(2026, 12, 28, 9, 56, 45, tzinfo=IST)
MS = int(NOW.timestamp() * 1000)
SENSEX = "BSE_INDEX|SENSEX"
TCS = "NSE_EQ|INE467B01029"
BSE_TCS = "BSE_EQ|INE467B01029"


def info(*segments):
    response = FeedResponse(type=2, currentTs=MS)
    for segment in segments:
        response.marketInfo.segmentStatus[segment] = 2
    return response.SerializeToString()


def sample(key=SENSEX, *, clock_ms=MS, ltt=None, price=81976.42, wrong_type=False, bar=True):
    response = FeedResponse(type=1, currentTs=clock_ms)
    ff = response.feeds[key].fullFeed
    field = "indexFF" if key.endswith("SENSEX") else "marketFF"
    if wrong_type:
        field = "marketFF" if field == "indexFF" else "indexFF"
    full = getattr(ff, field)
    full.ltpc.ltp, full.ltpc.ltt = price, clock_ms - 250 if ltt is None else ltt
    if bar:
        minute = full.marketOHLC.ohlc.add(interval="I1", open=81994.01, high=81997.63, low=81977.16,
                                         close=81988.81, ts=MS - 105000)
        if key != SENSEX:
            minute.vol = 1355
        full.marketOHLC.ohlc.add(interval="1d", open=82198.13, high=82272.06, low=81864.4,
                                  close=price, ts=int(NOW.replace(hour=0, minute=0, second=0).timestamp()*1000))
    return response


def wire_int(n):
    out = bytearray()
    while n > 127:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def wire_num(k, n):
    return wire_int(k << 3) + wire_int(n)


def wire_msg(k, data):
    return wire_int(k << 3 | 2) + wire_int(len(data)) + data


def test_official_wire_numbers_and_full_feed_without_generated_stub():
    # Independent wire fixture mirrors the official provider proto, not
    # our dynamically generated class, checking field-number compatibility.
    ltpc = wire_int(1 << 3 | 1) + struct.pack("<d", 81976.42) + wire_num(2, MS - 250)
    index_ff = wire_msg(1, ltpc)
    full_feed = wire_msg(2, index_ff)
    feed = wire_msg(2, full_feed)
    map_entry = wire_msg(1, SENSEX.encode()) + wire_msg(2, feed)
    response = wire_num(1, 1) + wire_msg(2, map_entry) + wire_num(3, MS)
    normalizer = FrameNormalizer()
    assert normalizer.decode(response, {SENSEX}, NOW) == []  # wait for authoritative market-info
    normalizer.decode(info("BSE_INDEX"), {SENSEX}, NOW)
    result = normalizer.decode(response, {SENSEX}, NOW)
    assert len(result) == 1
    assert result[0]["price"] == 81976.42
    assert result[0]["instrument_key"] == SENSEX
    assert result[0]["exchange_ts"] != result[0]["received_ts"]
    assert result[0]["provider_ts"] != result[0]["exchange_ts"]


def test_valid_provider_ohlc_and_timestamps_not_invented():
    n = FrameNormalizer()
    n.decode(info("BSE_INDEX", "NSE_EQ"), {SENSEX, TCS}, NOW)
    result = n.decode(sample().SerializeToString(), {SENSEX}, NOW)[0]
    bars = {x["interval"]: x for x in result["ohlc"]}
    assert bars["I1"]["time"] == (MS - 105000) // 1000
    assert bars["I1"]["completed"] is True
    assert bars["I1"]["volume"] is None
    assert bars["1d"]["completed"] is False
    assert bars["I1"]["close"] != result["price"] # completed candle not replaced by newest LTP
    assert result["prev_close"] is result["change"] is result["change_pct"] is None
    invalid = sample(TCS, price=2457.0)
    invalid.feeds[TCS].fullFeed.marketFF.marketOHLC.ohlc[0].high = 1
    valid = n.decode(invalid.SerializeToString(), {TCS}, NOW)[0]
    assert "I1" not in {b["interval"] for b in valid["ohlc"]}


@pytest.mark.parametrize("kind", ["wrong_key", "wrong_type", "stale_ltt", "stale_frame", "future_frame",
                                  "indicative", "cas", "no_open_status", "missing_timestamp", "bad_price"])
def test_bad_frame_never_looks_fresh(kind):
    n = FrameNormalizer()
    if kind != "no_open_status":
        n.decode(info("BSE_INDEX"), {SENSEX}, NOW)
    msg = sample()
    keys = {SENSEX}
    if kind == "wrong_key":
        keys = {TCS}
    elif kind == "wrong_type":
        msg = sample(wrong_type=True)
    elif kind == "stale_ltt":
        msg = sample(ltt=MS - 25000)
    elif kind == "stale_frame":
        msg = sample(clock_ms=MS - 25000)
    elif kind == "future_frame":
        msg = sample(clock_ms=MS + 3000)
    elif kind == "indicative":
        msg.feeds[SENSEX].fullFeed.indexFF.ltpc.iep = b"indicative"
    elif kind == "cas":
        status = FeedResponse(type=2, currentTs=MS)
        status.marketInfo.segmentStatus["BSE_INDEX"] = 2
        status.marketInfo.casMarketStatus["BSE_INDEX"] = b"cas"
        n.decode(status.SerializeToString(), {SENSEX}, NOW)
    elif kind == "missing_timestamp":
        msg.feeds[SENSEX].fullFeed.indexFF.ltpc.ltt = 0
    elif kind == "bad_price":
        msg.feeds[SENSEX].fullFeed.indexFF.ltpc.ltp = float("nan")
    assert n.decode(msg.SerializeToString(), keys, NOW) == []


def test_ordering_and_provider_session_gate():
    n = FrameNormalizer()
    n.decode(info("BSE_INDEX"), {SENSEX}, NOW)
    assert len(n.decode(sample().SerializeToString(), {SENSEX}, NOW)) == 1
    assert n.decode(sample().SerializeToString(), {SENSEX}, NOW) == [] # duplicate
    assert n.decode(sample(clock_ms=MS + 200, ltt=MS - 300).SerializeToString(), {SENSEX}, NOW) == []
    assert n.decode(sample(clock_ms=MS + 200, ltt=MS - 250, price=9).SerializeToString(), {SENSEX}, NOW) == []
    closed = FeedResponse(type=2, currentTs=MS + 100)
    closed.marketInfo.segmentStatus["BSE_INDEX"] = 3
    n.decode(closed.SerializeToString(), {SENSEX}, NOW)
    assert n.decode(sample(clock_ms=MS + 500).SerializeToString(), {SENSEX}, NOW) == []
    for date in (NOW.replace(hour=8), NOW.replace(hour=15, minute=30), NOW.replace(day=25), NOW.replace(day=26)):
        assert not continuous_open(date)
        assert n.decode(sample().SerializeToString(), {SENSEX}, date) == []


class SearchResponse:
    status_code = 200
    headers = {}

    def json(self):
        return {"status": "success", "data": [
            {"symbol": "wrong", "trading_symbol": "TCS", "exchange": "NSE", "segment": "NSE_EQ",
             "instrument_type": "EQ", "instrument_key": TCS},
            {"trading_symbol": "TCS", "exchange": "BSE", "segment": "BSE_EQ",
             "instrument_type": "A", "instrument_key": BSE_TCS},
            {"trading_symbol": "TCS", "exchange": "BSE", "segment": "BSE_FO", "instrument_key": "BSE_FO|42"},
        ]}


def test_resolver_no_bse_nse_substitution_and_bounded_search():
    calls = []
    def get(url, **kwargs):
        calls.append(kwargs["params"])
        return SearchResponse()
    r = InstrumentResolver(token=lambda: "fake-analytics", request_get=get, known=lambda x: TCS if x == "TCS" else None)
    assert r.resolve("SENSEX", "IN") == SENSEX
    assert r.resolve("BSE:SENSEX", "IN") == SENSEX
    assert r.resolve("NSE:TCS", "IN") == TCS
    assert r.resolve("BSE:TCS", "IN") == BSE_TCS
    assert r.resolve("TCS.BO", "IN") == BSE_TCS
    assert len(calls) == 1 and calls[0]["exchanges"] == "BSE"
    for symbol, market in (("NSE:SENSEX", "IN"), ("BSE:TCS.NS", "IN"),
                           ("NSE_EQ|INE467B01029", "IN"), ("TCS", "US")):
        with pytest.raises(StreamUnavailable):
            r.resolve(symbol, market)
    assert len(calls) == 1


class FakeSocket:
    def __init__(self):
        self.commands = []
        self.messages = queue.Queue()
        self.closed = threading.Event()

    def send(self, method, keys, mode="full"):
        self.commands.append((method, set(keys)))
        if method == "sub":
            self.messages.put(info("BSE_INDEX", "NSE_EQ"))
            for key in keys:
                self.messages.put(sample(key).SerializeToString())

    def receive(self):
        try:
            return self.messages.get(timeout=0.015)
        except queue.Empty:
            return None

    def close(self):
        self.closed.set()


async def wait_until(fn):
    for _ in range(150):
        if fn():
            return
        await asyncio.sleep(0.01)
    pytest.fail("condition never achieved")


def test_shared_hub_refcount_key_cap_disconnect_cleanup():
    async def check():
        sockets = []
        def factory(_):
            socket = FakeSocket()
            sockets.append(socket)
            return socket
        hub = ChartStreamHub(token=lambda: "fixture", factory=factory, now=lambda: NOW, max_keys=2,
                             max_subscribers=3)
        loop = asyncio.get_running_loop()
        a = hub.subscribe("SENSEX", "IN", SENSEX, loop)
        b = hub.subscribe("BSE:SENSEX", "IN", SENSEX, loop)
        c = hub.subscribe("TCS", "IN", TCS, loop)
        try:
            await wait_until(lambda: len(sockets) == 1 and all(not x.queue.empty() for x in (a,b,c)))
            await wait_until(lambda: a.queue._queue[-1]["type"] == b.queue._queue[-1]["type"] == c.queue._queue[-1]["type"] == "quote")
            assert a.queue.get_nowait()["symbol"] == "SENSEX"
            assert b.queue.get_nowait()["symbol"] == "BSE:SENSEX"
            assert c.queue.get_nowait()["instrument_key"] == TCS
            with pytest.raises(StreamUnavailable, match="CAP"):
                hub.subscribe("BSE:TCS", "IN", BSE_TCS, loop)
            assert len(sockets)==1
            socket = sockets[0]
            assert sum(SENSEX in keys for method, keys in socket.commands if method == "sub") == 1
            hub.unsubscribe(a)
            await asyncio.sleep(0.05)
            assert ("unsub", {SENSEX}) not in socket.commands
            hub.unsubscribe(b)
            await wait_until(lambda: ("unsub", {SENSEX}) in socket.commands)
            assert not socket.closed.is_set()
            hub.unsubscribe(c)
            await wait_until(socket.closed.is_set)
            assert len(sockets)==1
        finally:
            hub.close()
    asyncio.run(check())


def test_slow_client_queue_is_bounded_ahead_of_event_loop():
    async def check():
        sub = Subscriber("SENSEX", "IN", SENSEX, asyncio.get_running_loop())
        for i in range(1000):
            sub.publish({"type": "quote", "i": i})
        assert sub.scheduled and sub.pending["i"] == 999
        await asyncio.sleep(0)
        assert sub.queue.qsize() == 1
        assert sub.queue.get_nowait()["i"] == 999
        sub.abort()
        sub.publish({"type": "quote", "i": 1000})
        await asyncio.sleep(0)
        assert sub.queue.empty()
    asyncio.run(check())


def test_authenticated_route_fallback_and_disconnect(monkeypatch):
    from app.api import routes_chart_stream as routes
    monkeypatch.setattr(routes.settings, "app_token", "owner-private-chart-fixture")
    monkeypatch.setattr(routes, "continuous_open", lambda now: True)
    monkeypatch.setattr(routes.resolver, "resolve", lambda symbol, market: SENSEX)
    class RouteHub:
        subscribed = 0
        cleaned = 0
        def subscribe(self, symbol, market, key, loop):
            self.subscribed += 1
            sub = Subscriber(symbol, market, key, loop)
            sub.queue.put_nowait(status_event(symbol, market, "MARKET_CLOSED", "FIXTURE_STOP"))
            return sub
        def unsubscribe(self, sub):
            sub.abort()
            self.cleaned += 1
    fake = RouteHub()
    monkeypatch.setattr(routes, "hub", fake)
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    path = "/api/market/chart-stream?symbol=SENSEX&market=IN"
    assert client.get(path).status_code == 401
    assert client.get(path + "&token=owner-private-chart-fixture").status_code == 401
    assert fake.subscribed == 0
    headers = {"Authorization": "Bearer owner-private-chart-fixture"}
    closed = client.get(path, headers=headers)
    assert closed.status_code == 200 and "text/event-stream" in closed.headers["content-type"]
    assert "no-store" in closed.headers["cache-control"]
    data = [json.loads(line[6:]) for line in closed.text.splitlines() if line.startswith("data: ")]
    assert [e["status"] for e in data] == ["CONNECTING", "MARKET_CLOSED"]
    assert fake.subscribed == fake.cleaned == 1
    unavailable = client.get(path.replace("market=IN", "market=US"), headers=headers)
    assert '"status":"UNAVAILABLE"' in unavailable.text
    assert fake.subscribed == fake.cleaned == 1


def test_actual_previous_close_and_server_forward_timing(monkeypatch):
    from app.api.routes_chart_stream import _forward_event
    n = FrameNormalizer()
    n.decode(info("BSE_INDEX"), {SENSEX}, NOW)
    m = sample()
    m.feeds[SENSEX].fullFeed.indexFF.ltpc.cp = 82000
    event = n.decode(m.SerializeToString(), {SENSEX}, NOW)[0]
    assert event["prev_close"] == 82000
    assert event["change"] == pytest.approx(-23.58)
    assert event["change_pct"] == pytest.approx(-23.58 / 82000 * 100)
    now = NOW.astimezone(dt.timezone.utc)
    event.update(symbol="SENSEX", market="IN", exchange_ts=now.isoformat(),
                 _received_monotonic_ns=time.monotonic_ns())
    forwarded = _forward_event(event, now=now)
    assert "_received_monotonic_ns" not in forwarded
    assert forwarded["server_processing_ms"] >= 0
    assert forwarded["server_forwarded_ts"]
    event["exchange_ts"] = (now - dt.timedelta(seconds=25)).isoformat()
    assert _forward_event(event, now=now)["status"] == "STALE"
