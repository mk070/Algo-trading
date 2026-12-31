"""Disabled-by-default signed actual F&O paper slot dispatcher.

Not the timing-only probe. No caller-supplied snapshot, clock, broker request
or raw account result returned to QStash.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from qstash import Receiver
from qstash.errors import SignatureError
from starlette.concurrency import run_in_threadpool

from app.fno.scheduler_claim import SlotIntent, admit, finish
from app.settings import settings

PATH = "/api/internal/qstash/fno-slot"
MAX_BODY = 1024
ID_RE = re.compile(r"[A-Za-z0-9:_-]{1,200}\Z")


@dataclass(frozen=True)
class SlotConfig:
    url: str
    current_key: str = field(repr=False)
    next_key: str = field(repr=False)

    def __post_init__(self):
        parsed = urlsplit(self.url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.path != PATH or parsed.query
                or parsed.fragment or parsed.port is not None
                or self.url != f"https://{parsed.hostname}{PATH}"):
            raise ValueError("Exact HTTPS strategy slot URL required")
        if min(len(self.current_key), len(self.next_key)) < 32:
            raise ValueError("Both QStash signing keys required")

    @classmethod
    def from_env(cls):
        if (not settings.fno_scheduler_guard_enabled or settings.fno_scheduler_mode != "qstash"
                or os.getenv("NITIARC_QSTASH_FNO_EVALUATION") != "true"):
            return None
        try:
            return cls(os.environ["NITIARC_QSTASH_FNO_URL"],
                       os.environ["QSTASH_CURRENT_SIGNING_KEY"],
                       os.environ["QSTASH_NEXT_SIGNING_KEY"])
        except (KeyError, ValueError):
            return None


def _now():
    return dt.datetime.now(dt.timezone.utc)


def dispatch(intent, clock=_now):
    from app.db import SessionLocal
    from app.api.routes_fno import run_paper_job
    now = clock()
    if not settings.fno_scheduler_guard_enabled or settings.fno_scheduler_mode != "qstash":
        return {"status": "SCHEDULER_GUARD_BLOCKED"}
    if not (settings.fno_paper_enabled and not settings.fno_risk_monitor_enabled):
        return {"status": "PAPER_SCOPE_BLOCKED"}
    # Both the runtime mode and the durable exact session/config authority
    # must agree. A mismatched old instance always refuses the other writer.
    with SessionLocal() as db:
        claim = admit(db, writer="qstash", runtime_mode=settings.fno_scheduler_mode, now=now, intent=intent,
                      guard_enabled=True)
        if not claim.granted:
            return {"status": claim.status}
        try:
            # Never pass the intended slot time as the actual observation time.
            result = (run_paper_job(now, db, scheduled_slot=intent) if intent.phase == "primary"
                      else run_paper_job(now, db, scheduled_slot=intent, followup_lineage=claim.lineage))
            terminal = finish(db, claim, clock(), result)
        except Exception:
            db.rollback()
            return {"status": "RECONCILIATION_REQUIRED"}
        return {"status": "ATTEMPT_RETURNED" if terminal == "RECORDED" else terminal,
                "result_status": result.get("status") if terminal == "RECORDED" else None,
                "monitor_audit_status": result.get("monitor_audit_status") if terminal == "RECORDED" else None}


def create_router(*, config_loader=SlotConfig.from_env, clock=_now, execute=dispatch):
    router = APIRouter()

    def answer(status, code=200):
        return JSONResponse({"status": status}, status_code=code, headers={"Cache-Control": "private, no-store"})

    @router.post(PATH, include_in_schema=False)
    async def evaluate(request: Request):
        config = config_loader()
        if config is None:
            return answer("NOT_CONFIGURED", 404)
        if (request.url.query or request.scope.get("raw_path", PATH.encode("ascii")) != PATH.encode("ascii")
                or request.headers.getlist("host") != [urlsplit(config.url).netloc]
                or request.headers.get("content-encoding", "identity").lower() != "identity"):
            return answer("INVALID_REQUEST", 400)

        def one(name):
            values = request.headers.getlist(name)
            return values[0] if len(values) == 1 else ""

        signature = one("upstash-signature")
        if not signature or len(signature) > 8192:
            return answer("UNVERIFIED", 401)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_BODY:
                return answer("INVALID_REQUEST", 413)
            raw.extend(chunk)
        try:
            body = raw.decode("utf-8")
            Receiver(config.current_key, config.next_key).verify(
                signature=signature, body=body, url=config.url, clock_tolerance=0)
        except (UnicodeDecodeError, SignatureError, ValueError):
            return answer("UNVERIFIED", 401)
        # One-off delayed publish only. A recurring schedule's static body
        # cannot encode a new signed date or UTC slot on every occurrence.
        if (not ID_RE.fullmatch(one("upstash-message-id"))
                or not re.fullmatch(r"\d{1,3}", one("upstash-retried"))
                or request.headers.getlist("upstash-schedule-id")):
            return answer("INVALID_METADATA", 400)
        try:
            intent = SlotIntent.parse(body)
        except ValueError:
            return answer("INVALID_SLOT", 400)
        if not intent.permitted(clock()):
            return answer("SLOT_OUTSIDE_WINDOW")
        result = await run_in_threadpool(execute, intent, clock)
        return JSONResponse({**result, "intended_at": intent.intended.isoformat(), "slot_index": intent.slot_index, "phase": intent.phase},
                            headers={"Cache-Control": "private, no-store"})

    return router


router = create_router()
