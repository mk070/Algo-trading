"""Private, explicitly saved, compact chart annotations; no market or broker data."""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import re
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, text as sql_text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from app.api.routes_chart_stream import require_chart_owner
from app.db import get_db
from app.models import SettingKV

router = APIRouter(prefix="/api/market", tags=["Private chart drawings"],
                   dependencies=[Depends(require_chart_owner)])
PREFIX = "chart-drawings:v1:"
MAX_DOCS = 256
MAX_PATH_POINTS = 64
MAX_BYTES = 32 * 1024
MAX_REQUEST = MAX_BYTES + 1024
LOCK_ID = 435218337566228737
TIMEFRAMES = {"1m", "5m", "15m", "1h", "1D", "1W"}
BASES = {
    *("provider_reported_ohlc@" + p for p in ("upstox", "angelone", "yfinance")),
    *("stored_provider_ohlc@persisted:" + p for p in ("upstox", "angelone", "yfinance")),
    "raw_research@persisted_research", "raw_option@upstox_option",
}
INSTRUMENT = re.compile(r"IN:(?:(?:NSE|BSE):[A-Z0-9][A-Z0-9.&_-]{0,39}|(?:NSE|BSE)_EQ\|[A-Z]{2}[A-Z0-9]{9}[0-9]|(?:NSE|BSE)_FO\|[0-9]{1,16})\Z")
TimeAnchor = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")] | Annotated[int, Field(ge=315532800, le=4102444800)]

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

class Anchor(StrictModel):
    time: TimeAnchor
    price: Annotated[float, Field(gt=0, le=1e12, allow_inf_nan=False)]

    @field_validator("time")
    @classmethod
    def valid_date(cls, value):
        if isinstance(value, str) and not dt.date(1980, 1, 1) <= dt.date.fromisoformat(value) <= dt.date(2100, 1, 1):
            raise ValueError("Unsupported anchor date")
        return value

class Style(StrictModel):
    color: Annotated[str, Field(pattern=r"^#[A-Fa-f0-9]{6}$")]
    width: Annotated[int, Field(ge=1, le=4)]
    dash: Literal["solid", "dashed", "dotted"]

class Drawing(StrictModel):
    id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    type: Literal["hline", "vline", "trendline", "ray", "rect", "fib", "text", "marker", "long_position", "short_position", "path"]
    anchors: Annotated[list[Anchor], Field(min_length=1, max_length=MAX_PATH_POINTS)]
    style: Style
    text: Annotated[str, Field(max_length=160)] | None = None
    locked: bool = False
    hidden: bool = False

    @model_validator(mode="after")
    def shape(self):
        position = self.type in {"long_position", "short_position"}
        count = 3 if position else 2 if self.type in {"trendline", "ray", "rect", "fib"} else 1
        if self.type == "path":
            if not 2 <= len(self.anchors) <= MAX_PATH_POINTS:
                raise ValueError("Path requires 2 to 64 points")
            if any(a.time == b.time and a.price == b.price for a, b in zip(self.anchors, self.anchors[1:])):
                raise ValueError("Adjacent path points must differ")
        elif len(self.anchors) != count:
            raise ValueError("Wrong anchor count")
        if position:
            # Visual only: entry, stop, target. Never an executable order.
            entry, stop, target = self.anchors
            ordered = stop.price < entry.price < target.price if self.type == "long_position" else target.price < entry.price < stop.price
            if not ordered:
                raise ValueError("Invalid visual position price ordering")
            if type(entry.time) is not type(target.time) or target.time <= entry.time:
                raise ValueError("Visual position target time must follow entry")
        if self.type == "text" and not (self.text or "").strip():
            raise ValueError("Text label required")
        if self.text and any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in self.text):
            raise ValueError("Control characters not allowed")
        return self

class Save(StrictModel):
    schema_version: Literal[1]
    base_revision: Annotated[int, Field(ge=0, le=2147483646)]
    drawings: Annotated[list[Drawing], Field(max_length=100)]

    @field_validator("schema_version", mode="before")
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("Invalid schema version")
        return value

    @model_validator(mode="after")
    def unique_ids(self):
        if len({d.id for d in self.drawings}) != len(self.drawings):
            raise ValueError("Duplicate drawing ID")
        return self

def _scope(instrument: str, basis: str, scope: str) -> dict:
    # Exact IN-only scope. Token rotation must not orphan saved documents.
    if not INSTRUMENT.fullmatch(instrument) or basis not in BASES or scope not in TIMEFRAMES:
        raise HTTPException(422, "Unsupported chart drawing scope")
    if ("_FO|" in instrument) != (basis == "raw_option@upstox_option"):
        raise HTTPException(422, "Instrument and price basis must match")
    return {"instrument": instrument, "basis": basis, "scope": scope}

def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)

def _key(scope):
    return PREFIX + hashlib.sha256(_encode(scope).encode("utf-8")).hexdigest()

def _validate_anchors(drawings, scope):
    date_scope = scope["scope"] in ("1D", "1W")
    if any(isinstance(a.time, str) != date_scope for d in drawings for a in d.anchors):
        raise HTTPException(422, "Anchor time must match chart timeframe")

def _document(scope, revision=0, drawings=None, updated=None):
    return {"schema_version": 1, "scope": scope, "revision": revision,
            "drawings": [] if drawings is None else drawings, "updated_at": updated}

def _load(db, key, scope):
    row = db.get(SettingKV, key)
    if row is None:
        return None, _document(scope)
    # Fail closed on malformed/unknown documents rather than overwrite.
    try:
        if len(row.value_json.encode("utf-8")) > MAX_BYTES:
            raise ValueError("oversized")
        stored = json.loads(row.value_json)
        if set(stored) != {"schema_version", "scope", "revision", "drawings", "updated_at"}:
            raise ValueError("unknown fields")
        if stored["scope"] != scope or type(stored["revision"]) is not int or not 1 <= stored["revision"] <= 2147483647:
            raise ValueError("invalid stored scope/revision")
        if not isinstance(stored["updated_at"], str) or dt.datetime.fromisoformat(stored["updated_at"]).tzinfo is None:
            raise ValueError("invalid timestamp")
        validated = Save.model_validate({"schema_version": stored["schema_version"], "base_revision": 0, "drawings": stored["drawings"]})
        _validate_anchors(validated.drawings, scope)
        return row, stored
    except (ValueError, TypeError, KeyError, RecursionError, HTTPException):
        raise HTTPException(503, "Stored drawing document requires repair") from None

def _db_error(db):
    db.rollback()
    raise HTTPException(503, "Drawing storage temporarily unavailable")

def _locked(db):
    # Transaction scoped advisory lock safe with pooled PostgreSQL, serializing
    # count and revision guards across workers. SQLite serializes its writers.
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        if not db.execute(sql_text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": LOCK_ID}).scalar():
            raise HTTPException(503, "Drawing storage busy; retry Save")
    elif dialect == "sqlite":
        db.execute(sql_text("BEGIN IMMEDIATE"))
    else:
        raise HTTPException(503, "Drawing storage backend unsupported")

def _save(db, scope, payload):
    try:
        _locked(db)
        key = _key(scope)
        row, current = _load(db, key, scope)
        drawings = [d.model_dump(mode="json") for d in payload.drawings]
        # Identical retry after a lost response performs no write or revision bump.
        if drawings == current["drawings"]:
            db.rollback()
            return current
        if payload.base_revision != current["revision"]:
            raise HTTPException(409, {"message": "Drawing revision conflict", "current_revision": current["revision"]})
        if current["revision"] >= 2147483647:
            raise HTTPException(409, "Drawing document revision limit reached")
        if row is None:
            count = db.scalar(select(func.count()).select_from(SettingKV).where(SettingKV.key.startswith(PREFIX, autoescape=True)))
            if count >= MAX_DOCS:
                raise HTTPException(409, "Drawing document limit reached; existing documents remain intact")
        # Empty noninitial docs retain revision as tombstones, preventing resurrection.
        now = dt.datetime.now(dt.timezone.utc)
        document = _document(scope, current["revision"] + 1, drawings, now.isoformat())
        serialized = _encode(document)
        if len(serialized.encode("utf-8")) > MAX_BYTES:
            raise HTTPException(413, "Drawing document exceeds 32 KiB")
        if row is None:
            db.add(SettingKV(key=key, value_json=serialized, updated_at=now))
        else:
            row.value_json, row.updated_at = serialized, now
        db.commit()
        return document
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError:
        _db_error(db)

@router.get("/chart-drawings")
def get_drawings(response: Response, instrument: str = Query(max_length=64),
                 basis: str = Query(max_length=64), scope: str = Query(max_length=8),
                 db: Session = Depends(get_db)):
    scope_key = _scope(instrument, basis, scope)
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return _load(db, _key(scope_key), scope_key)[1]
    except SQLAlchemyError:
        _db_error(db)

def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result

@router.put("/chart-drawings")
async def save_drawings(request: Request, response: Response, instrument: str = Query(max_length=64),
                        basis: str = Query(max_length=64), scope: str = Query(max_length=8),
                        db: Session = Depends(get_db)):
    scope_key = _scope(instrument, basis, scope)
    # Check streamed bytes, not just client-supplied Content-Length.
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST:
            raise HTTPException(413, "Drawing payload exceeds 33 KiB")
        body.extend(chunk)
    try:
        payload = Save.model_validate(json.loads(body, object_pairs_hook=_unique_object))
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise HTTPException(422, "Invalid drawing document") from None
    _validate_anchors(payload.drawings, scope_key)
    response.headers["Cache-Control"] = "private, no-store"
    return await run_in_threadpool(_save, db, scope_key, payload)
