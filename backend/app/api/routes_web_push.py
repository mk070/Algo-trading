"""Owner-authenticated subscriptions/inbox and separate signed queue endpoint."""
import hmac
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field
from qstash import Receiver
from sqlalchemy import inspect
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.db import get_db
from app.models import PushDevice
from app.notify import web_push
from app.notify.signal_delivery import paper_alerts_enabled
from app.settings import settings

router = APIRouter(prefix="/api/push", tags=["Owner notifications"])
queue_router = APIRouter(tags=["Signed notification queue"])
QUEUE_PATH = "/api/internal/push-dispatch"
QUEUE_BODY = '{"v":1,"task":"paper-push-dispatch"}'


def _owner(request: Request, authorization: Annotated[str | None, Header()] = None):
    token = (settings.app_token or "").strip()
    if not token or token == "demo-token-change-in-prod" or not authorization:
        raise HTTPException(401, "Owner access required")
    prefix, sep, value = authorization.partition(" ")
    if prefix.lower() != "bearer" or not sep:
        raise HTTPException(401, "Owner access required")
    if settings.is_production:
        # The application's shared owner guard also accepts the future revocable
        # browser access grant. Do not create a separate token system for push.
        # Import at request time to avoid a router/main import cycle.
        from app.main import verify_token
        verify_token(request, HTTPAuthorizationCredentials(scheme="Bearer", credentials=value))
    elif not hmac.compare_digest(value, token):
        raise HTTPException(401, "Owner access required")


def _private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(min_length=1, max_length=2048)


class Subscription(Endpoint):
    p256dh: str = Field(min_length=1, max_length=100)
    auth: str = Field(min_length=1, max_length=32)


@router.get("/status", dependencies=[Depends(_owner)])
def status(response: Response, db: Session = Depends(get_db)):
    _private(response)
    configured = web_push.configured()
    # Disabled mode never queries new tables. Existing mobile build can render
    # this as unavailable before enabling any push settings.
    return {"configured": configured, "paper_alerts": paper_alerts_enabled(db) if configured else False,
            "delivery_ready": web_push.ready(),
            "public_key": settings.web_push_vapid_public_key if configured else None,
            "device_count": db.query(PushDevice).filter(PushDevice.active.is_(True)).count() if configured else 0,
            "device_limit": web_push.MAX_DEVICES,
            "paper_only": True,
            "worker": "signed_hosted" if settings.web_push_qstash_enabled else "backend_awake"}


@router.post("/subscription/status", dependencies=[Depends(_owner)])
def subscription_status(body: Endpoint, response: Response, db: Session = Depends(get_db)):
    _private(response)
    if not web_push.configured():
        return {"registered": False}
    try:
        return web_push.registration_status(db, body.endpoint)
    except ValueError:
        raise HTTPException(422, "Unsupported push subscription") from None


@router.put("/subscription", dependencies=[Depends(_owner)])
def subscribe(body: Subscription, response: Response, db: Session = Depends(get_db)):
    _private(response)
    if not web_push.configured():
        raise HTTPException(503, "Web Push is not configured")
    try:
        return web_push.register(db, body.endpoint, body.p256dh, body.auth)
    except ValueError:
        raise HTTPException(422, "Unsupported push subscription or device limit reached") from None


@router.post("/unsubscribe", dependencies=[Depends(_owner)])
def unsubscribe(body: Endpoint, response: Response, db: Session = Depends(get_db)):
    _private(response)
    try:
        # A staged code-only rollout may have no push tables yet. Validate the
        # endpoint and return an idempotent opt-out without accessing them.
        # Once tables exist, revocation must work even while delivery is off.
        if not web_push.configured() and not inspect(db.connection()).has_table("push_devices"):
            web_push.validate_endpoint(body.endpoint)
            return {"registered": False}
        return web_push.revoke(db, body.endpoint)
    except ValueError:
        raise HTTPException(422, "Unsupported push subscription") from None


@router.post("/subscription/test", dependencies=[Depends(_owner)])
def test_notification(body: Endpoint, response: Response, db: Session = Depends(get_db)):
    _private(response)
    try:
        return web_push.send_connection_test(db, body.endpoint)
    except web_push.ConnectionTestCooldown as exc:
        raise HTTPException(429, f"TEST_COOLDOWN:{exc.retry_after}",
                            headers={"Retry-After": str(exc.retry_after)}) from None
    except RuntimeError:
        raise HTTPException(503, "Push delivery unavailable") from None
    except ValueError:
        raise HTTPException(409, "This device is not registered for the current push configuration") from None


@router.get("/inbox", dependencies=[Depends(_owner)])
def get_inbox(response: Response, notice: int | None = None, db: Session = Depends(get_db)):
    _private(response)
    return {"items": web_push.inbox(db, notice=notice) if web_push.configured() else []}


@queue_router.post(QUEUE_PATH)
async def queue_dispatch(request: Request, response: Response):
    """An isolated delivery-only callback; authenticates exact payload and URL.

    No owner bearer credential is required or forwarded to the queue. A valid
    (replayed) callback can only drain bounded, independently deduped work.
    Never evaluates strategies or writes any trading ledger state.
    """
    _private(response)
    url = settings.web_push_qstash_url or ""
    parts = urlsplit(url)
    if not (web_push.ready() and settings.web_push_qstash_enabled
            and settings.web_push_qstash_current_key and settings.web_push_qstash_next_key
            and parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
            and parts.path == QUEUE_PATH and not parts.query and not parts.fragment):
        raise HTTPException(503, "Queue delivery not configured")
    signature = request.headers.get("upstash-signature")
    if not signature or len(signature) > 4096:
        raise HTTPException(401, "Invalid queue signature")
    body = b""
    async for chunk in request.stream():
        if len(body) + len(chunk) > 512:
            raise HTTPException(413, "Queue payload too large")
        body += chunk
    try:
        raw = body.decode("utf-8")
        Receiver(settings.web_push_qstash_current_key, settings.web_push_qstash_next_key).verify(
            signature=signature, body=raw, url=url,
        )
    except Exception:
        raise HTTPException(401, "Invalid queue signature") from None
    if raw != QUEUE_BODY:
        raise HTTPException(422, "Unsupported queue payload")

    def execute():
        from app.db import SessionLocal
        with SessionLocal() as db:
            try:
                return web_push.drain(db)
            except Exception:
                db.rollback()
                # QStash may retry transport/DB failure; outbox remains durable.
                raise HTTPException(503, "Notification worker unavailable") from None
    return await run_in_threadpool(execute)
