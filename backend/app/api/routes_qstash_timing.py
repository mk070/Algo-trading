"""Opt-in timing-only QStash route, with no DB, provider, strategy or execution imports."""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from qstash import Receiver
from qstash.errors import SignatureError

PATH = "/api/internal/qstash/timing"
MAX_BODY = 1024
ID_RE = re.compile(r"[A-Za-z0-9:_-]{1,200}\Z")
UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30))


@dataclass(frozen=True)
class ProbeConfig:
    url: str
    current_key: str = field(repr=False)
    next_key: str = field(repr=False)
    session: date

    def __post_init__(self):
        parsed = urlsplit(self.url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.path != PATH or parsed.query
                or parsed.fragment or parsed.port is not None
                or self.url != f"https://{parsed.hostname}{PATH}"):
            raise ValueError("Configure the exact HTTPS public probe URL")
        if min(len(self.current_key), len(self.next_key)) < 32:
            raise ValueError("Both QStash signing keys must be configured")
        if self.session.weekday() > 4 or self.session.year < 2026:
            raise ValueError("Trial requires a reviewed regular NSE weekday")

    @property
    def test_id(self) -> str:
        return f"nitiarc-qstash-timing-v1-{self.session.isoformat()}"

    def body(self, kind: str) -> str:
        return json.dumps({"test_id": self.test_id, "kind": kind},
                          separators=(",", ":"), sort_keys=True)

    @property
    def cron(self) -> str:
        return f"2,17,32,47 4-9 {self.session.day} {self.session.month} *"

    @classmethod
    def from_env(cls):
        # A missing or invalid config disables the probe rather than exposing it.
        if os.getenv("NITIARC_QSTASH_TIMING_ONLY") != "true":
            return None
        try:
            return cls(
                os.environ["NITIARC_QSTASH_TIMING_URL"],
                os.environ["QSTASH_CURRENT_SIGNING_KEY"],
                os.environ["QSTASH_NEXT_SIGNING_KEY"],
                date.fromisoformat(os.environ["NITIARC_QSTASH_TIMING_DATE"]),
            )
        except (KeyError, ValueError):
            return None


def expected_slots(session: date) -> list[int]:
    start = datetime.combine(session, datetime.min.time(), UTC).replace(hour=4, minute=2)
    return [int((start + timedelta(minutes=15 * i)).timestamp() * 1000)
            for i in range(24)]


def current_ms() -> int:
    return int(datetime.now(UTC).timestamp() * 1000)


def create_router(*, config_loader=ProbeConfig.from_env, clock=current_ms,
                  emit=lambda row: print(json.dumps(row, separators=(",", ":"), sort_keys=True), flush=True)):
    """Only this route uses QStash signature authentication instead of APP_TOKEN."""
    router = APIRouter()

    @router.post(PATH, include_in_schema=False)
    async def timing(request: Request):
        # Capture receipt before body/signature processing. Never use this as an
        # intended cron timestamp; later correlate with QStash CREATED event.
        received_ms = clock()
        config = config_loader()
        if config is None:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        receiver = Receiver(config.current_key, config.next_key)
        # Compare the real path/Host with the configured canonical URL; don't
        # trust X-Forwarded-Host or infer the signed URL from proxy headers.
        raw_path = request.scope.get("raw_path", PATH.encode("ascii"))
        if (request.url.query or raw_path != PATH.encode("ascii")
                or request.headers.getlist("host") != [urlsplit(config.url).netloc]):
            return JSONResponse({"status": "INVALID_REQUEST"}, status_code=400)
        if request.headers.get("content-encoding", "identity").lower() != "identity":
            return JSONResponse({"status": "INVALID_REQUEST"}, status_code=400)

        def one_header(name):
            values = request.headers.getlist(name)
            return values[0] if len(values) == 1 else ""

        signature = one_header("upstash-signature")
        if not signature or len(signature) > 8192:
            return JSONResponse({"status": "UNVERIFIED"}, status_code=401)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_BODY:
                return JSONResponse({"status": "INVALID_REQUEST"}, status_code=413)
            raw.extend(chunk)
        try:
            body = raw.decode("utf-8")
            receiver.verify(signature=signature, body=body, url=config.url,
                            clock_tolerance=0)
        except (UnicodeDecodeError, SignatureError):
            return JSONResponse({"status": "UNVERIFIED"}, status_code=401)
        # Exact body identity distinguishes trial from all other signed messages.
        if body == config.body("scheduled"):
            kind = "scheduled"
        elif body == config.body("smoke"):
            kind = "smoke"
        else:
            return JSONResponse({"status": "WRONG_TEST_ID"}, status_code=400)

        message_id = one_header("upstash-message-id")
        schedule_id = one_header("upstash-schedule-id")
        retried = one_header("upstash-retried")
        if (not ID_RE.fullmatch(message_id)
                or not re.fullmatch(r"\d{1,3}", retried)
                or (kind == "scheduled" and not ID_RE.fullmatch(schedule_id))
                or (kind == "smoke" and schedule_id)):
            return JSONResponse({"status": "INVALID_METADATA"}, status_code=400)

        local_date = datetime.fromtimestamp(received_ms / 1000, IST).date()
        if kind == "smoke":
            valid_date = local_date in (config.session - timedelta(days=1), config.session)
        else:
            valid_date = local_date == config.session
        status = "RECEIVED_ONLY" if valid_date else "OUTSIDE_TRIAL_DATE_NOOP"
        row = {
            "event": "nitiarc_qstash_timing_receipt_v1", "status": status,
            "test_id": config.test_id, "kind": kind, "message_id": message_id,
            "schedule_id": schedule_id or None, "retried": int(retried),
            "received_ms": received_ms,
        }
        # Log only bounded, non-secret metadata. In particular no request body,
        # headers, signing material, broker info, symbols, or account data.
        emit(row)
        # Every authenticated valid test is a no-op, even if late or duplicated.
        # We retain each receipt for reconciliation; never call a trade evaluator.
        return JSONResponse(row, status_code=200)

    return router


router = create_router()
