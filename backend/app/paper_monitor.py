"""Shared read-only paper monitoring time and bounded diagnostic helpers."""
from __future__ import annotations

import datetime as dt
import hmac
from fastapi import HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from typing import Optional
from app.settings import settings
from zoneinfo import ZoneInfo
from app.engine.calendars import NSE_TRADING_HOLIDAYS, get_session_hours, is_exchange_holiday

IST = ZoneInfo("Asia/Kolkata")
UTC = dt.timezone.utc


def utc_time(value):
    if value is None:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
        if not isinstance(parsed, dt.datetime):
            return None
        # SQLAlchemy's SQLite fixture and existing DB datetime columns may return naive UTC.
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, TypeError, OverflowError):
        return None


def iso(value):
    parsed = utc_time(value)
    return parsed.isoformat() if parsed else None


def day_bounds(day):
    start = dt.datetime.combine(day, dt.time(), IST).astimezone(UTC)
    return start, start + dt.timedelta(days=1)


def on_day(value, day):
    parsed = utc_time(value)
    return parsed is not None and parsed.astimezone(IST).date() == day


def brief(value, limit=280):
    return value[:limit] if isinstance(value, str) else None


def next_intended(now, *, intraday):
    """Configured workflow expectation, not an actual queued run guarantee."""
    local = utc_time(now).astimezone(IST)
    if intraday:
        times = [dt.time(9 + (32 + 15*i)//60, (32 + 15*i)%60) for i in range(24)]
        # 09:32 through 15:17 IST, on verified regular NSE weekdays.
    else:
        # Match the literal workflow cron '45 11,13 * * 1-5' (UTC).
        times = [dt.time(17, 15), dt.time(19, 15)]
    for offset in range(10):
        day = local.date() + dt.timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        if intraday:
            if not any(d.year == day.year for d in NSE_TRADING_HOLIDAYS) or is_exchange_holiday("IN", day):
                continue
            opened, closed, _ = get_session_hours("IN", day)
            if (opened, closed) != (dt.time(9, 15), dt.time(15, 30)):
                continue
        for when in times:
            candidate = dt.datetime.combine(day, when, IST)
            if candidate >= local:
                return candidate.astimezone(UTC).isoformat()
    return None


def sort_activity(items):
    # No timestamp is synthesized for date-only daily ledger facts.
    return sorted(items, key=lambda row: row.get("at") or "", reverse=True)


_monitor_security = HTTPBearer(auto_error=False)


def require_monitor_owner(credentials: Optional[HTTPAuthorizationCredentials] = Security(_monitor_security)):
    token = (settings.app_token or "").strip()
    supplied = credentials.credentials.strip() if credentials and credentials.credentials else ""
    if (not token or token == "demo-token-change-in-prod" or token.lower().startswith("your_")
            or not hmac.compare_digest(token.encode(), supplied.encode())):
        raise HTTPException(status_code=401, detail="Private paper monitor requires a valid owner API Bearer token.",
                            headers={"Cache-Control":"private, no-store"})
