"""Private, read-only *display* market stream. No orders, paper or DB writes."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import math
import re
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
import websocket
from google.protobuf.message import DecodeError

from app.engine.calendars import (
    NSE_TRADING_HOLIDAYS, get_session_hours, is_exchange_holiday,
)
from app.providers.upstox_chart_proto import FeedResponse
from app.providers.upstox_provider import INDEX_INSTRUMENT_MAP
from app.settings import settings

IST = ZoneInfo("Asia/Kolkata")
UTC = dt.timezone.utc
MAX_KEYS = 6  # full-chart unique keys
MAX_LTPC_KEYS = 40  # quote-only visible unique keys
MAX_FULL_REFERENCES = 12
MAX_OBSERVATION_KEYS = 8  # exact saved Swing targets per one bounded lease
OBSERVATION_LEASE_SECONDS = 20 # hard upstream deadline, independent of caller cleanup
MAX_SUBSCRIBERS = 96  # per-key references, not provider connections
LTPC_MIN_INTERVAL_SEC = 0.75
MAX_FRAME = 1_048_576
MAX_AGE_MS = 20_000
# Provider and host clocks need not match precisely. Preserve both original
# timestamps, never substitute receipt time. Reject more than 2s future skew.
MAX_CLOCK_SKEW_MS = 2_000
NORMAL_OPEN = 2
OBSERVATION_KEY = "NSE_INDEX|Nifty 50"
SUBSCRIBER_LIFETIME_SEC = 15 * 60
AUTH_URL = "https://api.upstox.com/v3/feed/market-data-feed/authorize"
SEARCH_URL = "https://api.upstox.com/v2/instruments/search"
_SYMBOL = re.compile(r"[A-Z0-9^&. -]{1,50}\Z")
_ISIN = re.compile(r"IN[A-Z0-9]{9}[0-9]\Z")


class StreamUnavailable(Exception):
    """Only a coarse safe reason; exclude upstream response or auth URL."""
    def __init__(self, reason: str, retry_after: float = 15):
        self.reason = reason
        self.retry_after = retry_after
        super().__init__(reason)


def analytics_token() -> str:
    # Intentionally no fallback to a trading-scoped access token.
    token = str(settings.upstox_analytics_token or "").strip().strip('"').strip("'")
    return "" if not token or token.lower().startswith("your_") or token.lower() == "placeholder" else token


def continuous_open(now: dt.datetime) -> bool:
    local = now.astimezone(IST)
    day = local.date()
    if not any(x.year == day.year for x in NSE_TRADING_HOLIDAYS) or is_exchange_holiday("IN", day):
        return False
    try:
        start, end, _ = get_session_hours("IN", day)
    except ValueError:
        return False
    # Deliberately do not extend to CAS/after-close or unreviewed special sessions.
    return day.weekday() < 5 and start == dt.time(9, 15) and end == dt.time(15, 30) and start <= local.time() < end


def _now() -> dt.datetime:
    return dt.datetime.now(UTC)


def _ms_stamp(ms: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(ms / 1000, UTC)


def _retry_after(response, default=30.) -> float:
    try:
        return max(default, min(300., float(response.headers.get("Retry-After", default))))
    except (ValueError, TypeError):
        return default


def _http_json(url: str, token: str, *, params=None, request_get=requests.get) -> dict:
    try:
        response = request_get(url, params=params, headers={"Authorization": "Bearer " + token,
                               "Accept": "application/json"}, timeout=(4, 8), allow_redirects=False)
        if response.status_code == 429:
            raise StreamUnavailable("UPSTOX_RATE_LIMIT", _retry_after(response, 30.))
        if response.status_code in (401, 403):
            raise StreamUnavailable("ANALYTICS_AUTH_UNAVAILABLE", 120.)
        if response.status_code != 200:
            raise StreamUnavailable("UPSTOX_REQUEST_UNAVAILABLE")
        body = response.json()
        if not isinstance(body, dict) or body.get("status") != "success":
            raise StreamUnavailable("UPSTOX_RESPONSE_UNAVAILABLE")
        return body
    except StreamUnavailable:
        raise
    except Exception:
        # HTTP exceptions can include the authorized socket URL; never log or chain.
        raise StreamUnavailable("UPSTOX_REQUEST_UNAVAILABLE") from None


def _split_symbol(symbol: str) -> tuple[str, str, Optional[str]]:
    s = symbol.strip().upper()
    exchange = None
    if s.startswith(("NSE:", "BSE:")):
        exchange, s = s.split(":", 1)
    if s.endswith((".NS", ".BO")):
        suffix = "NSE" if s.endswith(".NS") else "BSE"
        if exchange and suffix != exchange:
            raise StreamUnavailable("SYMBOL_EXCHANGE_MISMATCH")
        exchange, s = suffix, s[:-3]
    if not _SYMBOL.fullmatch(s) or "|" in s:
        raise StreamUnavailable("UNSUPPORTED_CHART_SYMBOL")
    aliases = {**INDEX_INSTRUMENT_MAP, "NIFTY 50": "NSE_INDEX|Nifty 50", "NIFTY BANK": "NSE_INDEX|Nifty Bank"}
    key = aliases.get(s)
    if key:
        index_exchange = key.split("_", 1)[0]
        if exchange and exchange != index_exchange:
            raise StreamUnavailable("SYMBOL_EXCHANGE_MISMATCH")
        return index_exchange, s, key
    return exchange or "NSE", s, None


class InstrumentResolver:
    """Resolve exact trading symbol + exchange; one bounded GET on cache miss.

    Uses the official instrument search endpoint for BSE (its equity series are
    not always EQ), and NSE symbols absent from the already loaded NSE master.
    Never treat BSE and NSE aliases as interchangeable.
    """
    def __init__(self, token: Callable[[], str] = analytics_token, request_get=requests.get, known=None):
        self.token, self.request_get, self.known = token, request_get, known
        self.lock = threading.Lock()
        self.cache = OrderedDict()
        self.retry_at = 0.
        self.lookup_inflight = False

    def resolve(self, symbol: str, market: str, *, lookup=True) -> str:
        if market != "IN":
            raise StreamUnavailable("UPSTOX_INDIAN_MARKET_ONLY")
        exchange, clean, fixed = _split_symbol(symbol)
        token = self.token()
        if not token:
            raise StreamUnavailable("ANALYTICS_TOKEN_NOT_CONFIGURED")
        if fixed:
            return fixed
        cache_key = (exchange, clean)

        # Only tiny cache/singleflight bookkeeping under this independent lock.
        # The hub condition is never acquired here. In particular, an eight
        # second provider search MUST NOT block already cached subscriptions
        # or live quote publication to another chart.
        def cached_key():
            cached = self.cache.get(cache_key)
            if cached and time.monotonic() < cached[0]:
                self.cache.move_to_end(cache_key)
                if cached[1]:
                    return cached[1]
                raise StreamUnavailable("EXACT_INSTRUMENT_UNAVAILABLE")
            return None

        with self.lock:
            cached = cached_key()
            if cached:
                return cached
        if exchange == "NSE" and self.known is not None:
            key = self.known(clean)
            if isinstance(key, str) and key.startswith("NSE_EQ|") and _ISIN.fullmatch(key.split("|", 1)[1]):
                with self.lock:
                    return self._remember(cache_key, key)
        if not lookup:
            raise StreamUnavailable("INSTRUMENT_NOT_CACHED")

        with self.lock:
            cached = cached_key()
            if cached:
                return cached
            if self.lookup_inflight:
                raise StreamUnavailable("INSTRUMENT_RESOLUTION_BUSY")
            now = time.monotonic()
            if now < self.retry_at:
                raise StreamUnavailable("INSTRUMENT_RESOLUTION_COOLDOWN")
            self.retry_at = now + 1.
            self.lookup_inflight = True
        try:
            try:
                body = _http_json(SEARCH_URL, token, params={
                    "query": clean, "exchanges": exchange, "segments": "EQ,INDEX",
                    "page_number": 1, "records": 30}, request_get=self.request_get)
            except StreamUnavailable as exc:
                with self.lock:
                    self.retry_at = time.monotonic() + exc.retry_after
                raise
            matches = set()
            page = (body.get("meta_data") or {}).get("page") or {}
            if not isinstance(page, dict) or (isinstance(page.get("total_pages"), int) and page["total_pages"] > 1):
                with self.lock:
                    self._remember(cache_key, None)
                raise StreamUnavailable("EXACT_INSTRUMENT_SEARCH_AMBIGUOUS")
            items = body.get("data")
            if not isinstance(items, list):
                raise StreamUnavailable("INSTRUMENT_RESOLUTION_UNAVAILABLE")
            for item in items[:30]:
                if not isinstance(item, dict) or str(item.get("exchange", "")).upper() != exchange:
                    continue
                if str(item.get("trading_symbol", "")).strip().upper() != clean:
                    continue
                segment, key = item.get("segment"), item.get("instrument_key")
                if not isinstance(key, str) or len(key) > 80:
                    continue
                if segment == exchange + "_EQ" and key.startswith(segment + "|") and _ISIN.fullmatch(key.split("|", 1)[1]):
                    if exchange == "NSE" and item.get("instrument_type") != "EQ":
                        continue
                    matches.add(key)
                elif segment == exchange + "_INDEX" and key.startswith(segment + "|"):
                    matches.add(key)
            # Never choose the first partial/ambiguous result, even if only
            # one of many later pages matches the requested alias.
            key = next(iter(matches)) if len(matches) == 1 else None
            with self.lock:
                self._remember(cache_key, key)
            if not key:
                raise StreamUnavailable("EXACT_INSTRUMENT_UNAVAILABLE")
            return key
        finally:
            with self.lock:
                self.lookup_inflight = False

    def _remember(self, cache_key, key):
        self.cache[cache_key] = (time.monotonic() + (86400. if key else 60.), key)
        self.cache.move_to_end(cache_key)
        while len(self.cache) > 256:
            self.cache.popitem(last=False)
        return key


class UpstoxSocket:
    """One authorized market-data socket, no automatic redirects/retries."""
    def __init__(self, token: str):
        body = _http_json(AUTH_URL, token)
        uri = (body.get("data") or {}).get("authorized_redirect_uri")
        if not isinstance(uri, str):
            raise StreamUnavailable("WEBSOCKET_AUTH_URL_UNAVAILABLE")
        parsed = urlparse(uri)
        hostname = (parsed.hostname or "").lower()
        if (parsed.scheme != "wss" or not hostname.endswith(".upstox.com")
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            raise StreamUnavailable("UNEXPECTED_WEBSOCKET_HOST")
        try:
            self.socket = websocket.create_connection(uri, timeout=5., redirect_limit=0)
            self.socket.settimeout(0.75)
        except Exception:
            raise StreamUnavailable("UPSTOX_WEBSOCKET_UNAVAILABLE") from None

    def send(self, method, keys, mode="full"):
        if keys:
            command = {"guid": uuid.uuid4().hex, "method": method,
                       "data": {"mode": mode, "instrumentKeys": sorted(keys)}}
            self.socket.send(json.dumps(command).encode(), opcode=websocket.ABNF.OPCODE_BINARY)

    def receive(self):
        try:
            data = self.socket.recv()
        except websocket.WebSocketTimeoutException:
            return None
        if not data:
            raise StreamUnavailable("UPSTREAM_DISCONNECTED")
        return data

    def close(self):
        try:
            self.socket.close(timeout=0.5)
        except Exception:
            pass


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _normalize_ohlc(feed, provider_ms: int, now: dt.datetime) -> list[dict]:
    day = now.astimezone(IST).date()
    start = dt.datetime.combine(day, dt.time(9, 15), IST)
    end = dt.datetime.combine(day, dt.time(15, 30), IST)
    out = {}
    items = feed.marketOHLC.ohlc if feed.HasField("marketOHLC") else []
    for bar in list(items)[:12]:
        interval = bar.interval
        if interval not in ("1d", "I1", "I30") or not 0 < bar.ts <= provider_ms:
            continue
        try:
            stamp = _ms_stamp(bar.ts).astimezone(IST)
        except (ValueError, OverflowError, OSError):
            continue
        prices = (bar.open, bar.high, bar.low, bar.close)
        if stamp.date() != day or not all(_number(p) and p > 0 for p in prices):
            continue
        o, h, l, c = prices
        if h < max(o, l, c) or l > min(o, h, c):
            continue
        if interval == "1d":
            if stamp.time() != dt.time(0):
                continue
            cutoff = end
        else:
            minutes = 1 if interval == "I1" else 30
            offset = (stamp - start).total_seconds()
            if not start <= stamp < end or offset % (minutes * 60):
                continue
            cutoff = min(stamp + dt.timedelta(minutes=minutes), end)
        # Proto3 omits default zero; do not invent volume for an index.
        volume = bar.vol if bar.vol > 0 else None
        item = {"interval": interval, "time": bar.ts // 1000, "open": o, "high": h,
                "low": l, "close": c, "volume": volume,
                "completed": provider_ms >= int(cutoff.timestamp() * 1000)}
        if interval not in out or item["time"] > out[interval]["time"]:
            out[interval] = item
    return list(out.values())


class FrameNormalizer:
    """Validate instrument, market status and original clock fields, not receipt-time guesses."""
    def __init__(self):
        self.segments = {}
        self.cas = set()
        self.last = {}

    def clear(self, keys):
        for key in keys:
            self.last.pop(key, None)

    def decode(self, raw, desired: set[str] | dict[str, str], now: dt.datetime) -> list[dict]:
        if not isinstance(raw, bytes) or len(raw) > MAX_FRAME or not continuous_open(now):
            return []
        try:
            resp = FeedResponse.FromString(raw)
        except DecodeError:
            return []
        now_ms = int(now.timestamp() * 1000)
        p_ms = resp.currentTs
        if not p_ms or not -MAX_CLOCK_SKEW_MS <= now_ms - p_ms <= MAX_AGE_MS:
            return []
        if resp.type == 2 and resp.HasField("marketInfo"):
            self.segments.update(dict(resp.marketInfo.segmentStatus))
            # CAS can be announced as a status prior to auction; local continuous
            # window is the primary cap and indicative trade fields are rejected.
            self.cas = set(resp.marketInfo.casMarketStatus.keys())
            return []
        if resp.type not in (0, 1):
            return []
        # The legacy set input means full-only (fixture/backward compatibility).
        modes = desired if isinstance(desired, dict) else {key: "full" for key in desired}
        events = []
        for key in set(modes) & set(resp.feeds):
            segment = key.split("|", 1)[0]
            if self.segments.get(segment) != NORMAL_OPEN or segment in self.cas:
                continue
            f = resp.feeds[key]
            ff = None
            if f.HasField("fullFeed"):
                expected = "indexFF" if segment.endswith("_INDEX") else "marketFF"
                wrong = "marketFF" if expected == "indexFF" else "indexFF"
                if f.HasField("ltpc") or not f.fullFeed.HasField(expected) or f.fullFeed.HasField(wrong):
                    continue
                ff = getattr(f.fullFeed, expected)
                if not ff.HasField("ltpc") or (expected == "marketFF" and ff.iep):
                    continue
                ltpc = ff.ltpc
            elif modes[key] == "ltpc" and f.HasField("ltpc"):
                ltpc = f.ltpc
            else:
                # During an LTPC -> full upgrade, a queued LTPC frame must not
                # masquerade as the requested full-chart feed.
                continue
            ltt, price = ltpc.ltt, ltpc.ltp
            if not ltt or ltpc.iep or not _number(price) or price <= 0:
                continue
            if not 0 <= p_ms - ltt <= MAX_AGE_MS or not -MAX_CLOCK_SKEW_MS <= now_ms - ltt <= MAX_AGE_MS:
                continue
            try:
                stamp, provider_at = _ms_stamp(ltt), _ms_stamp(p_ms)
                if not continuous_open(stamp) or stamp.astimezone(IST).date() != now.astimezone(IST).date():
                    continue
            except (ValueError, OverflowError, OSError):
                continue
            previous = self.last.get(key)
            if previous and (ltt < previous[0] or p_ms <= previous[1] or (ltt == previous[0] and price != previous[2])):
                continue
            self.last[key] = (ltt, p_ms, price)
            prior_close = ltpc.cp if _number(ltpc.cp) and ltpc.cp > 0 else None
            events.append({"type": "quote", "instrument_key": key, "provider": "upstox",
                           "prev_close": prior_close,
                           "change": round(price - prior_close, 8) if prior_close else None,
                           "change_pct": round((price - prior_close) / prior_close * 100, 8) if prior_close else None,
                           "price": price, "exchange_ts": stamp.isoformat(),
                           "received_ts": now.isoformat(), "provider_ts": provider_at.isoformat(),
                           "freshness": "FRESH", "realtime": True, "market_session_open": True,
                           "ohlc": _normalize_ohlc(ff, p_ms, now) if ff is not None else [],
                           "feed_mode": "full" if ff is not None else "ltpc"})
        return events


def status_event(symbol, market, status, reason):
    return {"type": "status", "symbol": symbol, "market": market, "provider": "upstox",
            "status": status, "reason": reason}


@dataclass(eq=False)
class Subscriber:
    symbol: str
    market: str
    key: str
    loop: asyncio.AbstractEventLoop
    mode: str = "full"
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=1))
    lock: threading.Lock = field(default_factory=threading.Lock)
    pending: Optional[dict] = None
    scheduled: bool = False
    closed: bool = False
    last_sent: float = 0.

    def publish(self, event: dict):
        # One pending call_soon callback and one latest queue item per viewer.
        # A slow mobile tab cannot accumulate an unbounded thread/async backlog.
        with self.lock:
            if self.closed:
                return
            self.pending = {**event, "symbol": self.symbol, "market": self.market}
            if self.mode == "ltpc":
                # The same full upstream key may be visible in a quote row;
                # never send unnecessary chart OHLC to list consumers.
                self.pending.pop("ohlc", None)
            if self.scheduled:
                return
            self.scheduled = True
        try:
            self.loop.call_soon_threadsafe(self._flush)
        except RuntimeError:
            self.abort()

    def _flush(self):
        with self.lock:
            if self.closed or self.pending is None:
                self.pending, self.scheduled = None, False
                return
            # Visible quote rows use latest-value coalescing (not drop-tail);
            # a quiet final trade still reaches the viewer within the bound.
            elapsed = time.monotonic() - self.last_sent
            if self.mode == "ltpc" and self.pending.get("type") == "quote" and elapsed < LTPC_MIN_INTERVAL_SEC:
                self.loop.call_later(LTPC_MIN_INTERVAL_SEC - elapsed, self._flush)
                return
            data, self.pending, self.scheduled = self.pending, None, False
            self.last_sent = time.monotonic()
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(data)

    def abort(self):
        with self.lock:
            self.closed = True
            self.pending = None


class ChartStreamHub:
    """One upstream connection per process, demand-driven/ref-counted."""

    def __init__(self, *, token=analytics_token, factory=UpstoxSocket, now=_now,
                 max_keys=MAX_KEYS, max_subscribers=MAX_SUBSCRIBERS,
                 max_ltpc_keys=MAX_LTPC_KEYS, max_full_refs=MAX_FULL_REFERENCES):
        self.token, self.factory, self.now = token, factory, now
        self.max_keys, self.max_subscribers = max_keys, max_subscribers
        self.max_ltpc_keys, self.max_full_refs = max_ltpc_keys, max_full_refs
        self.cv = threading.Condition()
        self.subscribers: set[Subscriber] = set()
        self.thread = None
        self.stopping = False
        self.observer = None
        self.observer_active = False
        self.observation_subscribers: set[Subscriber] = set()
        self.observation_states: dict[Subscriber, bool] = {}
        self.observation_deadlines: dict[Subscriber, float] = {}

    def set_observer(self, observer):
        """One optional server-owned, lower-priority NIFTY display-only tap."""
        with self.cv:
            if self.stopping:
                return
            old = self.observer
            self.observer = observer
            self.observer_active = False
            if observer is not None and (self.thread is None or not self.thread.is_alive()):
                self.thread = threading.Thread(target=self._run, name="private_chart_stream", daemon=True)
                self.thread.start()
            self.cv.notify_all()
        if old is not None and old is not observer:
            self._publish_observer(old, {"type": "status", "status": "DISABLED", "reason": "OBSERVER_REMOVED"})

    def subscribe(self, symbol, market, key, loop, *, mode="full") -> Subscriber:
        if mode not in ("full", "ltpc"):
            raise StreamUnavailable("UNSUPPORTED_STREAM_MODE")
        sub = Subscriber(symbol, market, key, loop, mode=mode)
        with self.cv:
            if self.stopping:
                raise StreamUnavailable("STREAM_SHUTTING_DOWN")
            self.subscribers = {s for s in self.subscribers if not s.closed}
            refs = self.subscribers | {sub}
            modes = self._modes(refs)
            if (len(refs) > self.max_subscribers or
                    sum(s.mode == "full" for s in refs) > self.max_full_refs or
                    sum(m == "full" for m in modes.values()) > self.max_keys or
                    len({s.key for s in refs if s.mode == "ltpc"}) > self.max_ltpc_keys):
                raise StreamUnavailable("VISIBLE_CHART_STREAM_CAP")
            self.subscribers.add(sub)
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="private_chart_stream", daemon=True)
                self.thread.start()
            self.cv.notify_all()
        return sub

    def _prune_observations(self):
        """Called under cv. A forgotten/cancelled lease cannot create lasting demand."""
        now = time.monotonic()
        for sub in list(self.observation_subscribers):
            if sub.closed or now >= self.observation_deadlines.get(sub, 0.):
                sub.abort()
                self.observation_subscribers.discard(sub)
                self.observation_states.pop(sub, None)
                self.observation_deadlines.pop(sub, None)

    def subscribe_observation(self, symbol, market, key, loop, *, mode="ltpc") -> Subscriber:
        """Authorised internal evidence only; caller owns a bounded lease.

        Background references cannot consume the visible admission budget.
        Never resolve missing keys here, never request executable depth.
        """
        if (mode != "ltpc" or market != "IN" or not isinstance(key, str)
                or not key.startswith("NSE_EQ|") or not _ISIN.fullmatch(key.split("|", 1)[1])
                or not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol)):
            raise StreamUnavailable("NSE_EQUITY_OBSERVATION_IDENTITY_REQUIRED")
        sub = Subscriber(symbol, market, key, loop, mode="ltpc")
        with self.cv:
            if self.stopping:
                raise StreamUnavailable("STREAM_SHUTTING_DOWN")
            self._prune_observations()
            if (len(self.observation_subscribers) >= MAX_OBSERVATION_KEYS or
                    any(s.key == key for s in self.observation_subscribers)):
                raise StreamUnavailable("BOUNDED_OBSERVATION_CAP")
            self.observation_subscribers.add(sub)
            self.observation_deadlines[sub] = time.monotonic() + OBSERVATION_LEASE_SECONDS
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="private_chart_stream", daemon=True)
                self.thread.start()
            self.cv.notify_all()
        return sub

    def unsubscribe(self, sub):
        sub.abort()
        with self.cv:
            self.subscribers.discard(sub)
            self.observation_subscribers.discard(sub)
            self.observation_states.pop(sub, None)
            self.observation_deadlines.pop(sub, None)
            self.cv.notify_all()

    def startup(self):
        # A new ASGI lifespan may reuse the object in local test servers.
        # Never allow a second worker if an earlier shutdown is still in flight.
        with self.cv:
            if self.stopping and (self.thread is None or not self.thread.is_alive()):
                self.stopping = False
                self.thread = None

    def close(self):
        with self.cv:
            self.stopping = True
            for sub in self.subscribers | self.observation_subscribers:
                sub.abort()
            self.subscribers.clear()
            self.observation_subscribers.clear()
            self.observation_states.clear()
            self.observation_deadlines.clear()
            observer = self.observer
            self.observer = None
            self.observer_active = False
            self.cv.notify_all()
            worker = self.thread
        if observer is not None:
            self._publish_observer(observer, {"type": "status", "status": "DISABLED", "reason": "HUB_SHUTDOWN"})
        if worker and worker is not threading.current_thread():
            worker.join(timeout=6.)

    @staticmethod
    def _modes(refs):
        modes = {}
        for sub in refs:
            if not sub.closed:
                if sub.mode == "full" or sub.key not in modes:
                    modes[sub.key] = sub.mode
        return modes

    def _desired(self):
        with self.cv:
            self.subscribers = {s for s in self.subscribers if not s.closed}
            modes = self._modes(self.subscribers)
            observer = self.observer
            # Browser demand always wins. A new visible quote can displace
            # this optional server tap; it cannot exceed the existing limits.
            ltpc_refs = {s.key for s in self.subscribers if s.mode == "ltpc"}
            active = observer is not None and (
                OBSERVATION_KEY in modes or (
                    len(self.subscribers) < self.max_subscribers
                    and len(ltpc_refs) < self.max_ltpc_keys))
            changed = active != self.observer_active
            self.observer_active = active
            if active:
                modes.setdefault(OBSERVATION_KEY, "ltpc")
                if modes[OBSERVATION_KEY] == "ltpc":
                    ltpc_refs.add(OBSERVATION_KEY)

            # Third priority: bounded exact Swing observation. Share an
            # already-visible key before admitting new LTPC demand; a new
            # visible subscriber is never rejected because of this lease.
            self._prune_observations()
            room = max(0, self.max_subscribers - len(self.subscribers) - int(active))
            states = []
            ordered = sorted(self.observation_subscribers, key=lambda s:(s.key not in modes, s.key))
            for sub in ordered:
                admitted = room > 0 and (sub.key in modes or len(ltpc_refs) < self.max_ltpc_keys)
                if admitted:
                    room -= 1
                    if sub.key not in modes:
                        modes[sub.key] = "ltpc"
                        ltpc_refs.add(sub.key)
                if self.observation_states.get(sub) is not admitted:
                    states.append((sub, admitted))
                self.observation_states[sub] = admitted
        for sub, admitted in states:
            sub.publish({"type": "status", "status": "CONNECTING" if admitted else "CAPACITY",
                         "reason": "SHARED_HUB_ADMITTED" if admitted else "VISIBLE_OR_NIFTY_PRIORITY"})
        if observer is not None and changed:
            self._publish_observer(observer, {"type": "status",
                              "status": "CONNECTING" if active else "CAPACITY",
                              "reason": "SHARED_HUB_ADMITTED" if active else "VISIBLE_CHART_PRIORITY"})
        elif observer is not None and not active:
            self._publish_observer(observer, {"type": "status", "status": "CAPACITY", "reason": "VISIBLE_CHART_PRIORITY"})
        return modes

    @staticmethod
    def _publish_observer(observer, event):
        try:
            observer.publish(event)
        except Exception:
            # An optional observation must not interrupt charts.
            pass

    def _broadcast(self, event, key=None):
        with self.cv:
            viewers = [s for s in self.subscribers if not s.closed and (key is None or s.key == key)]
            observations = [s for s, admitted in self.observation_states.items()
                            if admitted and not s.closed and (key is None or s.key == key)]
            observer = self.observer if self.observer_active and key in (None, OBSERVATION_KEY) else None
        if observer is not None:
            # In-memory, constant-size callback; no external work on receive thread.
            self._publish_observer(observer, event)
        for sub in viewers + observations:
            sub.publish(event)

    def _status(self, status, reason, key=None):
        self._broadcast({"type": "status", "provider": "upstox", "status": status, "reason": reason}, key)

    def _wait(self, seconds=None):
        with self.cv:
            if not self.stopping:
                self.cv.wait(timeout=seconds)

    def _run(self):
        sock = None
        active = {}
        normalizer = FrameNormalizer()
        retry_at, backoff = 0., 5.
        last_valid = {}
        last_ltt_ms = {}
        last_status = {}
        def close():
            nonlocal sock, active, normalizer
            if sock is not None:
                sock.close()
                sock = None
            active = {}
            normalizer = FrameNormalizer()
            last_valid.clear()
            last_ltt_ms.clear()
            last_status.clear()
        try:
            while not self.stopping:
                desired = self._desired()
                if not desired:
                    close()
                    with self.cv:
                        self.cv.wait_for(lambda: self.stopping or bool(self.subscribers) or
                                         ((self.observer is not None or bool(self.observation_subscribers))
                                           and self.max_ltpc_keys > 0 and self.max_subscribers > 0))
                    continue
                if not continuous_open(self.now()):
                    close()
                    self._status("MARKET_CLOSED", "CONTINUOUS_SESSION_CLOSED")
                    self._wait(5.)
                    continue
                if time.monotonic() < retry_at:
                    self._wait(min(1., retry_at - time.monotonic()))
                    continue
                try:
                    if sock is None:
                        self._status("CONNECTING", "OPENING_READ_ONLY_UPSTOX_FEED")
                        token = self.token()
                        if not token:
                            raise StreamUnavailable("ANALYTICS_TOKEN_NOT_CONFIGURED", 120.)
                        sock = self.factory(token)
                    desired = self._desired()
                    if not desired:
                        close()
                        continue
                    removed, added = set(active) - set(desired), set(desired) - set(active)
                    changed = {key for key in set(active) & set(desired) if active[key] != desired[key]}
                    if removed:
                        sock.send("unsub", removed)
                        normalizer.clear(removed)
                        for key in removed:
                            last_valid.pop(key, None)
                            last_ltt_ms.pop(key, None)
                            last_status.pop(key, None)
                    for mode in ("ltpc", "full"):
                        new_keys = {key for key in added if desired[key] == mode}
                        mode_changes = {key for key in changed if desired[key] == mode}
                        if new_keys:
                            sock.send("sub", new_keys, mode)
                            for key in new_keys:
                                last_valid[key] = time.monotonic()
                        if mode_changes:
                            sock.send("change_mode", mode_changes, mode)
                    active = desired
                    raw = sock.receive()
                    received_ns = time.monotonic_ns()
                    received_at = self.now()
                    if raw is not None:
                        wanted_now = self._desired()
                        wanted = {k: wanted_now[k] for k in set(active) & set(wanted_now)}
                        for event in normalizer.decode(raw, wanted, received_at):
                            key = event["instrument_key"]
                            last_valid[key] = time.monotonic()
                            last_ltt_ms[key] = normalizer.last[key][0]
                            last_status[key] = "LIVE"
                            event["_received_monotonic_ns"] = received_ns
                            self._broadcast(event, key)
                            backoff = 5.
                    for key in active:
                        segment = key.split("|", 1)[0]
                        non_open = (segment in normalizer.segments and
                                    normalizer.segments[segment] != NORMAL_OPEN) or segment in normalizer.cas
                        stale = (time.monotonic() - last_valid.get(key, 0.) > MAX_AGE_MS / 1000
                                 or (key in last_ltt_ms and
                                     int(self.now().timestamp()*1000) - last_ltt_ms[key] > MAX_AGE_MS))
                        if (stale or non_open) and last_status.get(key) != "STALE":
                            last_status[key] = "STALE"
                            self._status("STALE", "PROVIDER_CONTINUOUS_SESSION_NOT_OPEN" if non_open
                                         else "NO_FRESH_DISPLAY_QUOTE", key)
                except Exception as exc:
                    reason = exc.reason if isinstance(exc, StreamUnavailable) else "UPSTREAM_DISCONNECTED"
                    delay = exc.retry_after if isinstance(exc, StreamUnavailable) else backoff
                    close()
                    retry_at = time.monotonic() + max(delay, backoff)
                    backoff = min(120., backoff * 2)
                    self._status("DISCONNECTED", reason)
        finally:
            close()


# The existing NSE provider master is reused in-memory only; never invoke its
# refresh path or read/write the database from the streaming service.
def _cached_nse_key(symbol):
    from app.providers.manager import provider_manager
    return provider_manager.upstox.instrument_map.get(symbol)


resolver = InstrumentResolver(known=_cached_nse_key)
hub = ChartStreamHub()
