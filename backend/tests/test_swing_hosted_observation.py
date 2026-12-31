'''Offline, fake provider and owner-route fixtures for hosted evidence pilot.'''
import asyncio
import datetime as dt
from unittest.mock import AsyncMock, MagicMock
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.lab import swing_shadow as shadow, swing_hosted_observation as hosted
from app.providers.chart_stream import ChartStreamHub, OBSERVATION_KEY, StreamUnavailable
from app.settings import settings
from app.main import app

TCS="NSE_EQ|INE467B01029"
RIL="NSE_EQ|INE002A01018"
OTHER="NSE_EQ|INE009A01021"
NOW=dt.datetime(2026,12,29,4,21,tzinfo=dt.timezone.utc)
STUDY="fixture-study"
TOKEN="fixture-only-owner"

def inert_hub(**kwargs):
    # No worker/network: inspect real admission and publication decisions.
    hub=ChartStreamHub(token=lambda:"fixture",factory=lambda *_:pytest.fail("network"),**kwargs)
    hub.thread=MagicMock()
    hub.thread.is_alive.return_value=True
    return hub

def test_visible_browser_first_existing_nifty_second_bounded_swing_third():
    async def check():
        hub=inert_hub(max_ltpc_keys=2,max_subscribers=4)
        loop=asyncio.get_running_loop()
        nifty=MagicMock()
        hub.set_observer(nifty)
        swing=hub.subscribe_observation("TCS","IN",TCS,loop)
        assert hub._desired()=={OBSERVATION_KEY:"ltpc",TCS:"ltpc"}
        assert hub.observation_states[swing] is True
        visible=hub.subscribe("RIL","IN",RIL,loop,mode="ltpc")
        assert hub._desired()=={OBSERVATION_KEY:"ltpc",RIL:"ltpc"}
        assert hub.observation_states[swing] is False
        assert swing.pending["status"]=="CAPACITY"
        # New actual chart wins even when a server tap was previously admitted.
        other=hub.subscribe("OTHER","IN",OTHER,loop,mode="ltpc")
        assert hub._desired()=={RIL:"ltpc",OTHER:"ltpc"}
        assert hub.observer_active is False
        assert hub.observation_states[swing] is False
        # Releasing visible demand permits the lower-priority Swing key again.
        hub.unsubscribe(other);hub.unsubscribe(visible)
        assert hub._desired()=={OBSERVATION_KEY:"ltpc",TCS:"ltpc"}
        assert hub.observation_states[swing] is True
        hub.unsubscribe(swing)
        assert hub._desired()=={OBSERVATION_KEY:"ltpc"}
        assert not hub.observation_subscribers and not hub.observation_states
        hub.close()
    asyncio.run(check())

def test_share_existing_full_key_never_upgrade_or_displace_visible_chart():
    async def check():
        hub=inert_hub(max_ltpc_keys=1,max_subscribers=2)
        loop=asyncio.get_running_loop()
        visible=hub.subscribe("TCS","IN",TCS,loop,mode="full")
        obs=hub.subscribe_observation("TCS","IN",TCS,loop)
        assert hub._desired()=={TCS:"full"} and hub.observation_states[obs]
        hub._broadcast({"type":"quote","price":100,"ohlc":[1],"instrument_key":TCS},TCS)
        assert "ohlc" in visible.pending and "ohlc" not in obs.pending
        another=hub.subscribe("RIL","IN",RIL,loop,mode="ltpc")
        assert hub._desired()=={TCS:"full",RIL:"ltpc"}
        assert not hub.observation_states[obs]
        hub._broadcast({"type":"quote","price":101,"instrument_key":TCS},TCS)
        assert obs.pending["status"]=="CAPACITY"
        assert visible.pending["price"]==101
        hub.close()
        assert obs.closed and another.closed
    asyncio.run(check())

def test_observation_keys_are_bounded_exact_nse_only():
    async def check():
        hub=inert_hub(max_ltpc_keys=40)
        loop=asyncio.get_running_loop()
        for key in ("BSE_EQ|INE467B01029",OBSERVATION_KEY,"NSE_EQ|bad"):
            with pytest.raises(StreamUnavailable):
                hub.subscribe_observation("TCS","IN",key,loop)
        with pytest.raises(StreamUnavailable):
            hub.subscribe_observation("TCS","IN",TCS,loop,mode="full")
        subs=[hub.subscribe_observation("FIX"+str(i),"IN","NSE_EQ|INE"+f"{i:09d}",loop) for i in range(8)]
        with pytest.raises(StreamUnavailable):
            hub.subscribe_observation("EXTRA","IN","NSE_EQ|INE000000999",loop)
        with pytest.raises(StreamUnavailable):
            hub.subscribe_observation("OTHER","IN",subs[0].key,loop)
        assert len(hub._desired())==8
        hub.close()
    asyncio.run(check())

def test_real_synthetic_hub_single_socket_preempts_swing_then_readmits():
    # Reuse the genuine compressed-wire synthetic socket from the NIFTY pilot.
    from test_fno_continuous_observation import FixtureSocket, until, NOW as QUOTE_TIME
    async def check():
        sockets=[]
        def factory(token):
            sock=FixtureSocket();sockets.append(sock);return sock
        hub=ChartStreamHub(token=lambda:"fixture",factory=factory,now=lambda:QUOTE_TIME,max_ltpc_keys=2)
        loop=asyncio.get_running_loop()
        hub.set_observer(MagicMock())
        swing=hub.subscribe_observation("TCS","IN",TCS,loop)
        try:
            await until(lambda:not swing.queue.empty() and swing.queue._queue[-1]["type"]=="quote")
            assert len(sockets)==1
            visible=hub.subscribe("RIL","IN",RIL,loop,mode="ltpc")
            await until(lambda:not visible.queue.empty() and visible.queue._queue[-1]["type"]=="quote")
            assert len(sockets)==1 and not hub.observation_states[swing]
            assert any(cmd[0]=="unsub" and TCS in cmd[1] for cmd in sockets[0].commands)
            hub.unsubscribe(visible)
            await until(lambda:hub.observation_states.get(swing) is True)
            assert len(sockets)==1
            hub.unsubscribe(swing)
            await until(lambda:sum(cmd[0]=="unsub" and TCS in cmd[1] for cmd in sockets[0].commands)>=2)
            assert len(sockets)==1
        finally:
            hub.close()
    asyncio.run(check())

def test_hosted_adapter_uses_only_spare_subscription_and_ltp_touch_evidence():
    def q(price,offset):
        stamp=(NOW+dt.timedelta(seconds=offset)).isoformat()
        return dict(type="quote",provider="upstox",market="IN",symbol="TCS",instrument_key=TCS,
                    freshness="FRESH",realtime=True,market_session_open=True,feed_mode="ltpc",
                    price=price,exchange_ts=stamp,provider_ts=stamp,received_ts=stamp)
    class FakeShared:
        def __init__(self):self.subs=[];self.unsubs=[]
        def subscribe(self,*a,**k):pytest.fail("visible demand")
        def subscribe_observation(self,symbol,market,key,loop,*,mode):
            assert symbol=="TCS" and market=="IN" and key==TCS and mode=="ltpc"
            queue=asyncio.Queue()
            for e in [q(101,0),{"type":"status","status":"CAPACITY","reason":"VISIBLE_OR_NIFTY_PRIORITY"},q(84,1),q(84,1)]:
                queue.put_nowait(e)
            sub=SimpleNamespace(queue=queue);self.subs.append(sub);return sub
        def unsubscribe(self,sub):self.unsubs.append(sub)
    class CachedResolver:
        def resolve(self,symbol,market,*,lookup):
            assert not lookup and symbol=="TCS" and market=="IN"
            return TCS
    p=shadow.Plan("READY",None,STUDY,"2026-12-29","2026-12-28",targets=(
        shadow.Target("order","PENDING_SETUP","S01","hash","TCS",100.,95.,2,"2026-12-29","PENDING"),
        shadow.Target("holding:1","RECORDED_HOLDING","S01","hash","TCS",90.,85.,2,"2026-12-28","OPEN_HOLDING"),
    ))
    shared=FakeShared()
    result=asyncio.run(shadow.sample_plan(p,clock=lambda:NOW,stream_hub=hosted.SpareChartHub(shared),
        instrument_resolver=CachedResolver(),duration=.02))
    assert len(shared.subs)==len(shared.unsubs)==1
    pending,holding=result["records"]
    assert pending["first_pending_entry_touch"]["price"]==101 and pending["first_holding_stop_touch"] is None
    assert holding["first_holding_stop_touch"]["price"]==84 and holding["first_pending_entry_touch"] is None
    assert all(x["sample_count"]==2 and x["observed_gap_transitions"]==1 for x in result["records"])
    assert all(x["candidate_validation"]==x["risk_validation"]=="NOT_EVALUATED" for x in result["records"])
    assert not result["continuity_proven"] and result["coverage_kind"]=="BOUNDED_SAMPLE_NOT_CONTINUOUS"

def test_owner_hosted_gate_and_no_implicit_provider_demand(monkeypatch):
    monkeypatch.setattr(settings,"app_token",TOKEN)
    monkeypatch.setattr(settings,"env","production")
    monkeypatch.setattr(settings,"swing_hosted_observation_enabled",False)
    monkeypatch.setattr(settings,"lab_paper_enabled",True)
    monkeypatch.setattr(settings,"forward_paper_trading_enabled",False)
    fake=AsyncMock(return_value={"status":"SAMPLE_FINISHED","study_id":STUDY,"records":[]})
    monkeypatch.setattr(hosted.hosted_observer,"sample",fake)
    client=TestClient(app)
    path="/api/lab/swing-observation/"
    params={"study_id":STUDY}
    headers={"Authorization":"Bearer "+TOKEN}
    assert client.get(path+"status",params=params).status_code==401
    data=client.get(path+"status",params=params,headers=headers).json()
    assert data["status"]=="DISABLED" and data["paper_only"] and not data["executable_depth"]
    assert client.get(path+"scope",params=params,headers=headers).json()["status"]=="DISABLED"
    assert client.post(path+"sample",params=params,headers=headers).status_code==403
    fake.assert_not_awaited()
    monkeypatch.setattr(settings,"swing_hosted_observation_enabled",True)
    monkeypatch.setattr(settings,"forward_paper_trading_enabled",True)
    assert client.post(path+"sample",params=params,headers=headers).status_code==403
    monkeypatch.setattr(settings,"forward_paper_trading_enabled",False)
    get=client.get(path+"status",params=params,headers=headers)
    assert get.status_code==200 and "no-store" in get.headers["cache-control"]
    fake.assert_not_awaited()
    response=client.post(path+"sample",params=params,headers=headers)
    assert response.status_code==200
    result=response.json()
    assert result["status"]=="SAMPLE_FINISHED" and result["enabled"]
    assert result["paper_only"] and result["observation_only"] and not result["always_on"]
    assert not result["entry_scans"] and not result["executable_depth"] and not result["durable_coverage"]
    fake.assert_awaited_once()

def test_independent_hub_expiry_releases_hidden_demand_even_without_caller_cleanup():
    import time
    async def check():
        hub=inert_hub()
        sub=hub.subscribe_observation("TCS","IN",TCS,asyncio.get_running_loop())
        assert hub._desired()=={TCS:"ltpc"}
        assert 0 < hub.observation_deadlines[sub]-time.monotonic() <= 20
        hub.observation_deadlines[sub]=time.monotonic()-1
        assert hub._desired()=={}
        assert sub.closed and not hub.observation_subscribers and not hub.observation_states and not hub.observation_deadlines
        hub.close()
    asyncio.run(check())
