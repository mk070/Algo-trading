"""Optional awake-backend risk polling. Not an always-on WebSocket worker.

No calls outside the verified regular market; never scans new candidates or
claims 15-minute opportunity coverage. Process-local diagnostics reset on
restart, which must not be represented as durable or continuous evidence.
"""
from __future__ import annotations

import datetime as dt
from threading import Lock

from app.settings import settings
from app.fno.engine import regular_market_open

POLL_SECONDS = 10
_lock = Lock()
_last = None


def status():
    with _lock:
        last = None if _last is None else dict(_last)
    return {"enabled": bool(settings.fno_paper_enabled and settings.fno_risk_monitor_enabled),
            "mode": "AWAKE_BACKEND_BOUNDED_BOOK_POLLING",
            "interval_seconds": POLL_SECONDS, "always_on": False,
            "entry_scans": False, "paper_only": True, "durable_coverage": False,
            "last_check": last}


def scheduled_risk_check():
    global _last
    if not (settings.fno_paper_enabled and settings.fno_risk_monitor_enabled):
        return
    now = dt.datetime.now(dt.timezone.utc)
    if not regular_market_open(now):
        return
    from app.db import SessionLocal
    from app.fno.service import run_open_risk_observation
    with SessionLocal() as db:
        result = run_open_risk_observation(db)
    with _lock:
        _last = {**result, "checked_at": dt.datetime.now(dt.timezone.utc).isoformat()}
