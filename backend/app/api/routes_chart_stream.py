"""Private fetch-SSE chart display; never shares market credentials with browser."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import threading
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.providers.chart_stream import (
    MAX_AGE_MS, MAX_CLOCK_SKEW_MS, MAX_LTPC_KEYS, SUBSCRIBER_LIFETIME_SEC, StreamUnavailable, continuous_open, hub, resolver,
    status_event,
)
from app.settings import settings  # shared settings singleton for existing test/provider configuration
from app.owner_session import valid_owner_bearer, browser_stream_authorized

security = HTTPBearer(auto_error=False)


def require_chart_owner(request: Request, credentials: Optional[HTTPAuthorizationCredentials] = Security(security)):
    # This is stricter than ordinary loopback dev routes, like private F&O.
    if not valid_owner_bearer(request, credentials):
        raise HTTPException(status_code=401, detail="Private chart stream requires owner authentication.",
                            headers={"Cache-Control": "private, no-store", "WWW-Authenticate": "Bearer"})


router = APIRouter(prefix="/api/market", tags=["Private market display"],
                   dependencies=[Depends(require_chart_owner)])


def _forward_event(data, now=None):
    # Separate provider frame age/trade age from server queue/forward time.
    # Never expose the internal monotonic clock or infer browser latency.
    data = dict(data)
    received_ns = data.pop("_received_monotonic_ns", None)
    if data.get("type") == "quote":
        now = now or dt.datetime.now(dt.timezone.utc)
        # A fresh queued 15:29:59 quote may reach the consumer after 15:30.
        # Re-evaluate the continuous session at *actual forwarding time*,
        # not merely at queue wait/receive time; never leak a fresh closed quote.
        if not continuous_open(now):
            return status_event(data.get("symbol"), data.get("market"), "MARKET_CLOSED",
                                "CONTINUOUS_SESSION_CLOSED_BEFORE_FORWARD")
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
                if not continuous_open(dt.datetime.now(dt.timezone.utc)):
                    yield _sse(status_event(clean, mkt, "MARKET_CLOSED", "CONTINUOUS_SESSION_CLOSED"))
                    return
                # The full hub cap/shutdown/refcount check occurs atomically
                # after resolution; no network I/O runs under the hub condition.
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
                if not await browser_stream_authorized(request) or await request.is_disconnected():
                    return
                if not continuous_open(dt.datetime.now(dt.timezone.utc)):
                    yield _sse(status_event(clean, mkt, "MARKET_CLOSED", "CONTINUOUS_SESSION_CLOSED"))
                    return
                try:
                    data = await asyncio.wait_for(subscriber.queue.get(), timeout=8.)
                    if not await browser_stream_authorized(request):
                        return
                    forwarded = _forward_event(data)
                    yield _sse(forwarded)
                    if forwarded.get("type") == "status" and forwarded.get("status") == "MARKET_CLOSED":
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


# One mobile and one desktop visible quote-list connection per process; each
# represents a batch of keys in the *same* chart-stream hub, not a socket.
_batch_viewers = threading.BoundedSemaphore(2)


@router.get("/quote-stream")
async def visible_quote_stream(request: Request, symbols: str = Query(..., min_length=1, max_length=2000),
                               market: str = Query("IN", max_length=8)):
    """Read-only LTPC for a bounded visible list. No scan/universe/DB reads."""
    mkt = market.strip().upper()
    requested = [s.strip().upper() for s in symbols.split(",")]

    async def events():
        subs = []
        waiting = {}
        limit_acquired = False
        lookups = []
        try:
            if mkt != "IN":
                yield _sse(status_event("", mkt, "UNAVAILABLE", "UPSTOX_INDIAN_MARKET_ONLY"))
                return
            if (not requested or len(requested) > MAX_LTPC_KEYS or
                    any(not s or len(s) > 80 for s in requested)):
                yield _sse(status_event("", mkt, "UNAVAILABLE", "VISIBLE_QUOTE_SYMBOL_CAP"))
                return
            if not continuous_open(dt.datetime.now(dt.timezone.utc)):
                yield _sse(status_event("", mkt, "MARKET_CLOSED", "CONTINUOUS_SESSION_CLOSED"))
                return
            limit_acquired = _batch_viewers.acquire(blocking=False)
            if not limit_acquired:
                yield _sse(status_event("", mkt, "UNAVAILABLE", "VISIBLE_QUOTE_VIEWER_CAP"))
                return

            loop = asyncio.get_running_loop()
            def attach(symbol, key):
                if not continuous_open(dt.datetime.now(dt.timezone.utc)):
                    raise StreamUnavailable("CONTINUOUS_SESSION_CLOSED")
                # Safe after a possibly slow lookup: hub checks accepting/caps
                # against the current refs, rather than a pre-lookup snapshot.
                sub = hub.subscribe(symbol, mkt, key, loop, mode="ltpc")
                subs.append(sub)
                waiting[asyncio.create_task(sub.queue.get())] = ("quote", sub)

            # Resolve the existing, in-memory identities first. The normal
            # REST path already loads the NSE master; no broad market lookup.
            # At most one unresolved symbol may receive one bounded provider
            # search in this stream. Keep resolved-key forwarding independent.
            for clean in dict.fromkeys(requested):
                if await request.is_disconnected():
                    return
                try:
                    key = await asyncio.to_thread(resolver.resolve, clean, mkt, lookup=False)
                    attach(clean, key)
                except StreamUnavailable as exc:
                    if exc.reason == "CONTINUOUS_SESSION_CLOSED":
                        yield _sse(status_event("", mkt, "MARKET_CLOSED", exc.reason))
                        return
                    if exc.reason == "INSTRUMENT_NOT_CACHED" and not lookups:
                        lookups.append(clean)
                    else:
                        yield _sse(status_event(clean, mkt, "UNAVAILABLE", exc.reason))
                except Exception:
                    yield _sse(status_event(clean, mkt, "UNAVAILABLE", "STREAM_CONFIGURATION_UNAVAILABLE"))
            for clean in lookups:
                waiting[asyncio.create_task(asyncio.to_thread(resolver.resolve, clean, mkt))] = ("lookup", clean)
            deadline = time.monotonic() + SUBSCRIBER_LIFETIME_SEC
            while waiting and time.monotonic() < deadline:
                if not await browser_stream_authorized(request) or await request.is_disconnected():
                    return
                if not continuous_open(dt.datetime.now(dt.timezone.utc)):
                    yield _sse(status_event("", mkt, "MARKET_CLOSED", "CONTINUOUS_SESSION_CLOSED"))
                    return
                done, _ = await asyncio.wait(waiting, timeout=8., return_when=asyncio.FIRST_COMPLETED)
                if not await browser_stream_authorized(request):
                    return
                if not done:
                    yield ": heartbeat\n\n"
                    continue
                for task in done:
                    kind, item = waiting.pop(task)
                    if kind == "lookup":
                        try:
                            attach(item, task.result())
                        except StreamUnavailable as exc:
                            if exc.reason == "CONTINUOUS_SESSION_CLOSED":
                                yield _sse(status_event("", mkt, "MARKET_CLOSED", exc.reason))
                                return
                            yield _sse(status_event(item, mkt, "UNAVAILABLE", exc.reason))
                        except Exception:
                            yield _sse(status_event(item, mkt, "UNAVAILABLE", "EXACT_INSTRUMENT_UNAVAILABLE"))
                    else:
                        data = task.result()
                        # The queue coalesces to current value; reject expired
                        # quote at actual forwarding time even on slow clients.
                        forwarded = _forward_event(data)
                        if forwarded.get("status") == "MARKET_CLOSED" and forwarded.get("reason") == "CONTINUOUS_SESSION_CLOSED_BEFORE_FORWARD":
                            # Global market closure invalidates every batch key;
                            # release all refs in finally, send one whole-batch status.
                            yield _sse(status_event("", mkt, "MARKET_CLOSED", forwarded["reason"]))
                            return
                        yield _sse(forwarded)
                        if forwarded.get("type") == "status" and forwarded.get("status") == "MARKET_CLOSED":
                            hub.unsubscribe(item)
                            subs.remove(item)
                        else:
                            waiting[asyncio.create_task(item.queue.get())] = ("quote", item)
            # If every key was rejected, their individual status events already
            # explained the fallback. Otherwise a bounded visible lease ended.
            if waiting:
                yield _sse(status_event("", mkt, "DISCONNECTED", "VISIBLE_QUOTE_STREAM_LEASE_EXPIRED"))
        finally:
            # Release all hub references before awaiting task cancellation.
            # A repeated ASGI cancellation must not leak an upstream ref/lease.
            for sub in subs:
                hub.unsubscribe(sub)
            if limit_acquired:
                _batch_viewers.release()
            for task in waiting:
                task.cancel()
            if waiting:
                await asyncio.gather(*waiting, return_exceptions=True)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "private, no-store, no-cache",
                                      "X-Accel-Buffering": "no", "Connection": "keep-alive"})
