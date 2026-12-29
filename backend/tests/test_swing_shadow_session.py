import asyncio
import datetime as dt
from unittest.mock import AsyncMock, MagicMock

from app.lab.swing_shadow import ShadowObserver, Plan, IST
from app.lab.swing_shadow_session import ShadowSession


def test_late_closed_duplicate_stop_and_manual_exclusion():
    async def run():
        owner=ShadowObserver(); runner=ShadowSession(owner)
        closed=dt.datetime(2026,12,29,15,29,50,tzinfo=IST)
        assert runner.start('s',clock=lambda:closed)['status']=='MARKET_CLOSED_OR_TOO_LATE'
        now=dt.datetime(2026,12,29,10,0,tzinfo=IST)
        sampler=AsyncMock(return_value={"status":"UNAVAILABLE","records":[]}); entered=asyncio.Event()
        async def wait(_):
            entered.set(); await asyncio.Future()
        runner.start('s',clock=lambda:now,sleep=wait,loader=MagicMock(return_value=Plan('READY',None,'s','2026-12-29')),sampler=sampler)
        assert runner.start('other',clock=lambda:now)['status']=='BUSY'
        assert (await owner.sample('s',clock=lambda:now))['status']=='BUSY'
        await entered.wait()
        assert runner.status('s')['missed_windows']==45
        assert (await runner.stop('other'))['status']=='NOT_STARTED'
        assert (await runner.stop('s'))['status']=='STOPPED'
        assert not owner.lock.locked()
        sampler.assert_awaited_once()
    asyncio.run(run())


def test_synthetic_clock_skips_missed_windows_and_counts_gaps():
    async def run():
        owner=ShadowObserver(); runner=ShadowSession(owner)
        now=dt.datetime(2026,12,29,15,25,tzinfo=IST)
        start=now
        def clock():return now
        async def sleep(seconds):
            nonlocal now
            now+=dt.timedelta(seconds=seconds)
        sequence=iter([{'status':'SAMPLE_FINISHED','records':[],'coverage':'ALL_TARGETS_SAMPLED','observed_target_count':1}, {'status':'CAPACITY','records':[]}, {'status':'SAMPLE_FINISHED','records':[],'coverage':'NO_OBSERVATIONS','observed_target_count':0}])
        async def sample(plan,clock):
            nonlocal now
            result=next(sequence)
            now+=dt.timedelta(seconds=20 if result['status']!='CAPACITY' else 140)
            return result
        runner.start('s',clock=clock,sleep=sleep,monotonic=lambda:(now-start).total_seconds(),loader=lambda *_:Plan('READY',None,'s','2026-12-29'),sampler=sample)
        await runner.task; await asyncio.sleep(0)
        result=runner.status('s')
        assert result['status']=='COMPLETED'
        assert result['attempted']==3 and result['observed_windows']==1 and result['unavailable_windows']==2
        assert result['missed_windows']==372
        assert not owner.lock.locked()
    asyncio.run(run())


def test_cancel_before_first_lease_releases_owner_lock():
    async def run():
        owner=ShadowObserver(); runner=ShadowSession(owner)
        now=dt.datetime(2026,12,29,10,0,tzinfo=IST)
        sampler=AsyncMock(); runner.start('s',clock=lambda:now,sampler=sampler)
        assert (await runner.stop('s'))['status']=='STOPPED'
        assert not owner.lock.locked(); sampler.assert_not_awaited()
    asyncio.run(run())


def test_session_endpoints_local_owner_and_default_disabled(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.settings import settings
    from app.lab.swing_shadow_session import session
    monkeypatch.setattr(settings,'app_token','shadow-session-fixture')
    monkeypatch.setattr(settings,'env','test')
    monkeypatch.setattr(settings,'swing_shadow_observer_enabled',False)
    start=MagicMock(return_value={'status':'RUNNING','study_id':'s','records':[]})
    stop=AsyncMock(return_value={'status':'STOPPED','study_id':'s','records':[]})
    monkeypatch.setattr(session,'start',start);monkeypatch.setattr(session,'stop',stop)
    path='/api/lab/swing-shadow/session/'
    auth={'Authorization':'Bearer shadow-session-fixture'}
    local=TestClient(app,client=('127.0.0.1',12345)); remote=TestClient(app,client=('192.0.2.10',12345))
    assert local.get(path+'status',params={'study_id':'s'}).status_code==401
    assert local.get(path+'status',params={'study_id':'s'},headers=auth).json()['status']=='DISABLED'
    assert local.post(path+'start',params={'study_id':'s'},headers=auth).status_code==403
    monkeypatch.setattr(settings,'swing_shadow_observer_enabled',True)
    assert remote.post(path+'start',params={'study_id':'s'},headers=auth).status_code==403
    assert local.get(path+'status',params={'study_id':'s'},headers=auth).json()['status']=='NOT_STARTED'
    start.assert_not_called()
    assert local.post(path+'start',params={'study_id':'s'},headers=auth).json()['status']=='RUNNING'
    assert local.post(path+'stop',params={'study_id':'s'},headers=auth).json()['status']=='STOPPED'
    start.assert_called_once();stop.assert_awaited_once_with('s')
