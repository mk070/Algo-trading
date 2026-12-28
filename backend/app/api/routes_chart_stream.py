"""Private fetch-SSE chart display; never shares market credentials with browser."""
from __future__ import annotations

import asyncio
import datetime as dt
import hmac
import json
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.providers.chart_stream import (
    MAX_AGE_MS, MAX_CLOCK_SKEW_MS, SUBSCRIBER_LIFETIME_SEC, StreamUnavailable, continuous_open, hub, resolver,
    status_event,
)
from app.settings import settings

security = HTTPBearer(auto_error=False)


def require_chart_owner(credentials: Optional[HTTPAuthorizationCredentials] = Security(security)):
    # This is stricter than ordinary loopback dev routes, like private F&O.
    token = (settings.app_token or "").strip()
    supplied = credentials.credentials.strip() if credentials and credentials.credentials else ""
    if (not token or token == "demo-token-change-in-prod" or token.lower().startswith("your_")
            or not hmac.compare_digest(token.encode("utf-8"), supplied.encode("utf-8"))):
        raise HTTPException(status_code=401, detail="Private chart stream requires owner authentication.",
                            headers={"Cache-Control": "private, no-store", "WWW-Authenticate": "Bearer"})


router = APIRouter(prefix="/api/market", tags=["Private market display"],
                   dependencies=[Depends(require_chart_owner)])


def _forward_event(data):
    # Separate provider frame age/trade age from server queue/forward time.
    # Never expose the internal monotonic clock or infer browser latency.
    data = dict(data)
    received_ns = data.pop("_received_monotonic_ns", None)
    if data.get("type") == "quote":
        now = dt.datetime.now(dt.timezone.utc)
        try:
            ltt = dt.datetime.fromisoformat(data["exchange_ts"])
            age_ms = (now - ltt).total_seconds() * 1000
            if not -MAX_CLOCK_SKEW_MS <= age_ms <= MAX_AGE_MS:
                return status_event(data["symbol"], data["market"], "STALE", "QUOTE_EXPIRED_BEFORE_FORWARD")
        except (ValueError, KeyError, TypeError):
            return status_event(data.get("symbol"), data.get("market"), "STALE", "QUOTE_TIMESTAMP_UNAVAILABLE")
        data["server_forwarded_ts"] = now.isoformat()
        if isinstance(received_ns, int):
            data["server_processing_ms"] = round(max(0., (time.monotonic_ns() - received_ns)/1e6), 3)
    return data


def _sse(data):
    return "data: " + json.dumps(data, allow_nan=False, separators=(",", ":")) + "\n\n"


@router.get("/chart-stream")
async def chart_stream(request: Request, symbol: str = Query(..., min_length=1, max_length=80),
                       market: str = Query("IN", max_length=8)):
    clean, mkt = symbol.strip().upper(), market.strip().upper()

    async def events():
        subscriber = None
        try:
            if mkt != "IN":
                yield _sse(status_event(clean, mkt, "UNAVAILABLE", "UPSTOX_INDIAN_MARKET_ONLY"))
                return
            if not continuous_open(dt.datetime.now(dt.timezone.utc)):
                yield _sse(status_event(clean, mkt, "MARKET_CLOSED", "CONTINUOUS_SESSION_CLOSED"))
                return
            yield _sse(status_event(clean, mkt, "CONNECTING", "EXACT_INSTRUMENT_RESOLUTION"))
            try:
                key = await asyncio.to_thread(resolver.resolve, clean, mkt)
                if await request.is_disconnected():
                    return
                subscriber = hub.subscribe(clean, mkt, key, asyncio.get_running_loop())
            except StreamUnavailable as exc:
                yield _sse(status_event(clean, mkt, "UNAVAILABLE", exc.reason))
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                yield _sse(status_event(clean, mkt, "UNAVAILABLE", "STREAM_CONFIGURATION_UNAVAILABLE"))
                return

            deadline = time.monotonic() + SUBSCRIBER_LIFETIME_SEC
            while time.monotonic() < deadline:
                if await request.is_disconnected():
                    return
                if not continuous_open(dt.datetime.now(dt.timezone.utc)):
                    yield _sse(status_event(clean, mkt, "MARKET_CLOSED", "CONTINUOUS_SESSION_CLOSED"))
                    return
                try:
                    data = await asyncio.wait_for(subscriber.queue.get(), timeout=8.)
                    yield _sse(_forward_event(data))
                    if data.get("type") == "status" and data.get("status") == "MARKET_CLOSED":
                        return
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
            yield _sse(status_event(clean, mkt, "DISCONNECTED", "VISIBLE_CHART_STREAM_LEASE_EXPIRED"))
        finally:
            if subscriber is not None:
                hub.unsubscribe(subscriber)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "private, no-store, no-cache",
                                      "X-Accel-Buffering": "no", "Connection": "keep-alive"})
