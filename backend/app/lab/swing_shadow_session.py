"""Explicit local process session runner. No startup task or durable evidence."""
from __future__ import annotations

import asyncio
import datetime as dt
import threading
import time

from app.lab.swing_shadow import (
    COOLDOWN_SECONDS, SAMPLE_SECONDS, IST, continuous_open, now_utc,
    observer, read_plan, sample_plan,
)

SLOTS = 375
LATE_SECONDS = 5


class ShadowSession:
    def __init__(self, sampler_owner=observer):
        self.owner = sampler_owner
        self.guard = threading.Lock()
        self.task = None
        self.state = None

    def status(self, study_id):
        with self.guard:
            if self.state and self.state['study_id'] == study_id:
                return self.state.copy()
            return {'study_id': study_id, 'status': 'NOT_STARTED', 'records': []}

    def _set(self, **fields):
        with self.guard:
            self.state.update(fields)

    def start(self, study_id, *, clock=now_utc, sleep=asyncio.sleep,
              monotonic=time.monotonic, loader=read_plan, sampler=sample_plan,
              enabled=lambda: True):
        now = clock()
        local = now.astimezone(IST)
        opening = local.replace(hour=9, minute=15, second=0, microsecond=0)
        cutoff = opening + dt.timedelta(minutes=SLOTS)
        if not enabled() or not continuous_open(now) or now + dt.timedelta(seconds=SAMPLE_SECONDS) > cutoff:
            return {'study_id': study_id, 'status': 'MARKET_CLOSED_OR_TOO_LATE', 'records': []}
        if not self.owner.lock.acquire(blocking=False):
            return {'study_id': study_id, 'status': 'BUSY', 'records': []}
        with self.guard:
            self.state = {'study_id': study_id, 'status': 'RUNNING', 'records': [],
                          'session_date': local.date().isoformat(), 'started_at': now.isoformat(),
                          'cutoff_at': cutoff.isoformat(), 'slots_total': SLOTS,
                          'attempted': 0, 'observed_windows': 0, 'partial_windows': 0,
                          'unavailable_windows': 0, 'missed_windows': 0, 'last_window_at': None}
        self.task = asyncio.create_task(self._run(study_id, opening, cutoff, clock, sleep,
                                                  monotonic, loader, sampler, enabled))
        self.task.add_done_callback(self._done)
        return self.status(study_id)

    def _done(self, task):
        # Also handles cancellation before the coroutine first executes.
        if task.cancelled():
            self._set(status='STOPPED', reason='OWNER_STOP_OR_PROCESS_SHUTDOWN')
        elif task.exception() is not None:
            self._set(status='FAILED', reason='SESSION_RUNNER_UNAVAILABLE')
        self.owner.lock.release()

    async def stop(self, study_id):
        if self.task and not self.task.done() and self.status(study_id)['status'] == 'RUNNING':
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        return self.status(study_id)

    async def _run(self, study_id, opening, cutoff, clock, sleep, monotonic, loader, sampler, enabled):
        slot = 0
        try:
            while slot < SLOTS:
                now = clock()
                if not enabled():
                    self._set(status='STOPPED', reason='LOCAL_ENABLE_REVOKED'); return
                if now >= cutoff:
                    self._set(status='COMPLETED', reason='SESSION_CUTOFF', missed_windows=self.state['missed_windows'] + SLOTS-slot); return
                if not continuous_open(now) or now.astimezone(IST).date()!=opening.date():
                    self._set(status='UNAVAILABLE', reason='SESSION_CLOCK_NOT_VERIFIED'); return
                due = opening + dt.timedelta(minutes=slot)
                if now < due:
                    await sleep(min(5., (due-now).total_seconds())); continue
                if (now-due).total_seconds() > LATE_SECONDS or now+dt.timedelta(seconds=SAMPLE_SECONDS)>cutoff or monotonic()<self.owner.retry_at:
                    self._set(missed_windows=self.state['missed_windows']+1)
                    slot += 1; continue
                self.owner.retry_at=monotonic()+COOLDOWN_SECONDS
                self._set(attempted=self.state['attempted']+1, last_window_at=now.isoformat())
                slot += 1
                try:
                    plan=await asyncio.wait_for(asyncio.to_thread(loader,study_id,now), timeout=LATE_SECONDS)
                    # No delayed lease if the DB read exceeded the window tolerance.
                    actual=clock()
                    if plan.status!='READY' or (actual-due).total_seconds()>LATE_SECONDS or not continuous_open(actual):
                        result={'records':[], 'status':plan.status, 'reason':plan.reason}
                    else:
                        result=await sampler(plan,clock=clock)
                except Exception:
                    result={'records':[], 'status':'UNAVAILABLE', 'reason':'WINDOW_UNAVAILABLE'}
                count=result.get('observed_target_count',0)
                field=('observed_windows' if count and result.get('coverage')=='ALL_TARGETS_SAMPLED' else
                       'partial_windows' if count else 'unavailable_windows')
                self._set(**{field:self.state[field]+1}, records=result.get('records',[]),
                          last_window_status=result.get('status'), last_window_reason=result.get('reason'))
            self._set(status='COMPLETED', reason='SESSION_CUTOFF')
        except asyncio.CancelledError:
            self._set(status='STOPPED', reason='OWNER_STOP_OR_PROCESS_SHUTDOWN'); raise
        finally:
            self._set(finished_at=clock().isoformat())


session=ShadowSession()
