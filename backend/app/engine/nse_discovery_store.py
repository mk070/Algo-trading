"""Local-only NSE discovery cache and bounded/resumable worker.

No SessionLocal, market-data ingestor, DailyBar, paper-study or Neon dependency.
One compressed history blob per NSE ISIN, compact qualification rows for the UI.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import math
import sqlite3
import time
import uuid
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

from app.engine.nse_discovery import (
    MASTER_MAX_AGE_HOURS, MASTER_URL, Candle, DiscoveryPolicy, MasterInstrument,
    ProviderFailure, UpstoxDiscoveryClient, completed_session, parse_master, qualify,
)
from app.engine.corporate_actions import VERIFIED_SPLITS
from app.settings import DATA_DIR, settings

logger = logging.getLogger(__name__)
TRANSIENT = ("FETCH_ERROR", "RATE_LIMITED", "AUTH_REQUIRED", "STALE_DATA", "REFETCH_REQUIRED", "DATA_ERROR")
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS instruments (
 identity TEXT PRIMARY KEY, symbol TEXT NOT NULL, tier TEXT NOT NULL,
 eligible INTEGER NOT NULL, master_status TEXT NOT NULL, reason TEXT NOT NULL,
 signature TEXT NOT NULL, payload TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_discovery_active ON instruments(active,eligible,symbol);
CREATE TABLE IF NOT EXISTS history (
 identity TEXT PRIMARY KEY, candles BLOB NOT NULL, latest_session TEXT NOT NULL,
 bars_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
 identity TEXT PRIMARY KEY, target_session TEXT NOT NULL, signature TEXT NOT NULL,
 policy_signature TEXT NOT NULL, status TEXT NOT NULL, metrics TEXT NOT NULL,
 latest_session TEXT, has_data INTEGER NOT NULL, fresh INTEGER NOT NULL,
 enough_history INTEGER NOT NULL, liquid INTEGER NOT NULL, qualified INTEGER NOT NULL,
 updated_at REAL NOT NULL, retry_at REAL, attempts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_discovery_results ON results(target_session,status,retry_at);
CREATE TABLE IF NOT EXISTS request_ledger (
 id INTEGER PRIMARY KEY AUTOINCREMENT, identity TEXT NOT NULL, target_session TEXT NOT NULL,
 started_at REAL NOT NULL, outcome TEXT
);
CREATE INDEX IF NOT EXISTS ix_discovery_requests_time ON request_ledger(started_at);
"""


def discovery_path() -> Path:
    configured = getattr(settings, "nse_discovery_db_path", None)
    return Path(configured).expanduser() if configured else DATA_DIR / "nse_discovery" / "discovery.sqlite3"


@dataclass(frozen=True)
class RequestBudget:
    per_batch: int = 60
    min_interval_seconds: float = 2.0
    rolling_30min: int = 300
    rolling_24h: int = 4000

    def __post_init__(self):
        if not (1 <= self.per_batch <= self.rolling_24h <= 4000):
            raise ValueError("Batch must fit the conservative rolling daily request budget (max 4000)")
        if not math.isfinite(self.min_interval_seconds) or self.min_interval_seconds < 2.0 or not 1 <= self.rolling_30min <= 300:
            raise ValueError("Discovery cannot exceed one request per 2s / 300 per rolling 30 minutes")


class DiscoveryStore:
    def __init__(self, path: Optional[Path] = None, clock=None, sleeper=None):
        self.path = Path(path or discovery_path())
        self.clock = clock or time.time
        self.sleep = sleeper or time.sleep

    @contextlib.contextmanager
    def connect(self, write: bool = False):
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(str(self.path), timeout=10)
        else:
            connection = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            if write:
                connection.commit()
        except BaseException:
            if write:
                connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self):
        with self.connect(write=True) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @staticmethod
    def _meta(db, key: str, default=None):
        row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row is not None else default

    @staticmethod
    def _set_meta(db, key: str, value: Any):
        db.execute("INSERT INTO meta(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, json.dumps(value, separators=(",", ":"))))

    def acquire_lease(self) -> Optional[str]:
        self.initialize()
        owner = uuid.uuid4().hex
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            lease = self._meta(db, "lease", {})
            if lease.get("until", 0) > self.clock():
                return None
            self._set_meta(db, "lease", {"owner": owner, "until": self.clock() + 120})
        return owner

    def _renew_lease(self, db, owner: str):
        lease = self._meta(db, "lease", {})
        if lease.get("owner") != owner or lease.get("until", 0) <= self.clock():
            raise RuntimeError("Discovery worker lease lost")
        self._set_meta(db, "lease", {"owner": owner, "until": self.clock() + 120})

    def release_lease(self, owner: str):
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            if self._meta(db, "lease", {}).get("owner") == owner:
                self._set_meta(db, "lease", {})

    def store_master(self, instruments: list[MasterInstrument], metadata: dict, owner: str):
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            self._renew_lease(db, owner)
            old = self._meta(db, "master", {})
            old_count = int(old.get("eligible_equities", 0))
            if old_count >= 100 and metadata["eligible_equities"] < old_count * 0.5:
                raise ValueError("Unexpected eligible master shrink; preserved previous master for manual review")
            db.execute("UPDATE instruments SET active=0")
            db.executemany(
                """INSERT INTO instruments(identity,symbol,tier,eligible,master_status,reason,signature,payload,active)
                   VALUES (?,?,?,?,?,?,?,?,1) ON CONFLICT(identity) DO UPDATE SET
                   symbol=excluded.symbol,tier=excluded.tier,eligible=excluded.eligible,
                   master_status=excluded.master_status,reason=excluded.reason,
                   signature=excluded.signature,payload=excluded.payload,active=1""",
                [(i.identity, i.symbol, i.tier, int(i.eligible), i.master_status, i.reason, i.signature,
                  json.dumps(asdict(i), separators=(",", ":"), ensure_ascii=False)) for i in instruments],
            )
            self._set_meta(db, "master", {**metadata, "fetched_at": self.clock(), "source": MASTER_URL})
            self._set_meta(db, "master_error", None)

    def refresh_master(self, client: UpstoxDiscoveryClient, tier_tags: Optional[dict[str, str]] = None):
        owner = self.acquire_lease()
        if owner is None:
            return {"status": "BUSY", "reason": "Another local discovery worker owns the cache lease"}
        try:
            instruments, meta = parse_master(client.download_master(), tier_tags)
            self.store_master(instruments, meta, owner)
            return {"status": "OK", **meta, "source": MASTER_URL}
        except Exception as exc:
            with self.connect(write=True) as db:
                self._set_meta(db, "master_error", f"{type(exc).__name__}: master refresh failed; previous cache preserved")
            return {"status": "MASTER_FETCH_ERROR", "reason": "Public master unavailable or invalid; previous cache preserved"}
        finally:
            self.release_lease(owner)

    def master_metadata(self) -> dict:
        if not self.path.exists():
            return {}
        with self.connect() as db:
            return self._meta(db, "master", {})

    def _master_is_stale(self, metadata: dict) -> bool:
        age = self.clock() - float(metadata.get("fetched_at", 0))
        return age < 0 or age > MASTER_MAX_AGE_HOURS * 3600

    def candidates(self, target: dt.date, policy: DiscoveryPolicy, symbols: Optional[list[str]] = None):
        retry_states = ",".join("?" for _ in TRANSIENT)
        where = f"""m.active=1 AND m.eligible=1 AND (
                    r.identity IS NULL OR r.target_session<>? OR r.signature<>m.signature
                    OR r.policy_signature<>? OR (r.status IN ({retry_states}) AND r.retry_at IS NOT NULL AND r.retry_at<=?))"""
        args: list[Any] = [target.isoformat(), policy.signature, *TRANSIENT, self.clock()]
        if symbols:
            where += " AND m.symbol IN (" + ",".join("?" for _ in symbols) + ")"
            args.extend(symbols)
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT m.payload, r.status AS previous_status,r.target_session AS previous_target,
                           r.signature AS previous_signature,r.policy_signature AS previous_policy
                    FROM instruments m LEFT JOIN results r ON m.identity=r.identity WHERE {where}
                    ORDER BY (r.identity IS NOT NULL), COALESCE(r.updated_at,0),m.symbol,m.identity""", args
            ).fetchall()
        return [(MasterInstrument(**{**json.loads(row["payload"]), "aliases": tuple(json.loads(row["payload"])["aliases"])}),
                 row["previous_status"], row["previous_target"], row["previous_signature"], row["previous_policy"])
                for row in rows]

    def history(self, identity: str) -> list[Candle]:
        with self.connect() as db:
            row = db.execute("SELECT candles FROM history WHERE identity=?", (identity,)).fetchone()
        if row is None:
            return []
        try:
            return [Candle(**x) for x in json.loads(zlib.decompress(row[0]))]
        except (ValueError, TypeError, zlib.error):
            logger.warning("Invalid cached discovery history; next worker uses full historical refill")
            return []

    def reserve_request(self, instrument: MasterInstrument, target: dt.date, budget: RequestBudget, owner: str):
        """Persist reservations before external reads, even if the request or process fails."""
        while True:
            with self.connect(write=True) as db:
                db.execute("BEGIN IMMEDIATE")
                self._renew_lease(db, owner)
                now = self.clock()
                if float(self._meta(db, "cooldown_until", 0)) > now:
                    return None, "RATE_LIMIT_COOLDOWN"
                recent = db.execute(
                    """SELECT COUNT(*) AS daily, SUM(CASE WHEN started_at>? THEN 1 ELSE 0 END) AS halfhour,
                              MAX(started_at) AS last FROM request_ledger WHERE started_at>?""",
                    (now - 1800, now - 86400),
                ).fetchone()
                if recent["daily"] >= budget.rolling_24h or (recent["halfhour"] or 0) >= budget.rolling_30min:
                    return None, "ROLLING_REQUEST_BUDGET"
                wait = budget.min_interval_seconds - (now - recent["last"]) if recent["last"] is not None else 0
                if wait <= 0:
                    cursor = db.execute("INSERT INTO request_ledger(identity,target_session,started_at) VALUES (?,?,?)",
                                        (instrument.identity, target.isoformat(), now))
                    return cursor.lastrowid, None
                if wait > 120:
                    return None, "CLOCK_CHANGED"
            self.sleep(wait)

    def record_result(self, instrument: MasterInstrument, target: dt.date, policy: DiscoveryPolicy,
                      result: dict, owner: str, request_id=None, history: Optional[list[Candle]] = None,
                      retry_seconds: Optional[float] = None, cooldown: bool = False):
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            self._renew_lease(db, owner)
            now = self.clock()
            if history:
                payload = zlib.compress(json.dumps([asdict(c) for c in history], separators=(",", ":"), allow_nan=False).encode(), level=6)
                db.execute(
                    """INSERT INTO history(identity,candles,latest_session,bars_count) VALUES (?,?,?,?)
                       ON CONFLICT(identity) DO UPDATE SET candles=excluded.candles,
                       latest_session=excluded.latest_session,bars_count=excluded.bars_count""",
                    (instrument.identity, payload, history[-1].date, len(history)),
                )
            previous = db.execute("SELECT target_session,attempts FROM results WHERE identity=?", (instrument.identity,)).fetchone()
            attempts = (previous["attempts"] + 1 if previous and previous["target_session"] == target.isoformat() else 1)
            db.execute(
                """INSERT INTO results(identity,target_session,signature,policy_signature,status,metrics,
                   latest_session,has_data,fresh,enough_history,liquid,qualified,updated_at,retry_at,attempts)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(identity) DO UPDATE SET
                   target_session=excluded.target_session,signature=excluded.signature,
                   policy_signature=excluded.policy_signature,status=excluded.status,metrics=excluded.metrics,
                   latest_session=excluded.latest_session,has_data=excluded.has_data,fresh=excluded.fresh,
                   enough_history=excluded.enough_history,liquid=excluded.liquid,qualified=excluded.qualified,
                   updated_at=excluded.updated_at,retry_at=excluded.retry_at,attempts=excluded.attempts""",
                (instrument.identity, target.isoformat(), instrument.signature, policy.signature, result["status"],
                 json.dumps(result, separators=(",", ":"), allow_nan=False), result.get("latest_session"),
                 int(bool(result.get("has_data"))), int(bool(result.get("fresh"))),
                 int(bool(result.get("enough_history"))), int(bool(result.get("liquid"))),
                 int(bool(result.get("qualified"))), now, now + retry_seconds if retry_seconds is not None else None, attempts),
            )
            if request_id is not None:
                db.execute("UPDATE request_ledger SET outcome=? WHERE id=?", (result["status"], request_id))
            if cooldown:
                self._set_meta(db, "cooldown_until", now + max(60.0, retry_seconds or 300.0))

    def report(self, target: Optional[dt.date] = None, policy: Optional[DiscoveryPolicy] = None,
               limit: Optional[int] = 100, offset: int = 0, status_filter: Optional[str] = None) -> dict:
        """Read cached compact results only; never instantiate a DB session/provider."""
        target = target or completed_session()
        policy = policy or DiscoveryPolicy.configured()
        empty = {"market": "IN", "coverage_mode": "NSE_DISCOVERY", "coverage_state": "MASTER_NOT_READY",
                 "master_detail": "Download the official master and run bounded local discovery batches first.",
                 "target_session": target.isoformat(), "policy": asdict(policy), "paper_study_unchanged": True,
                 "storage_mode": "LOCAL_PRIVATE_SQLITE", "hosted_sync_ready": False,
                 "trade_ready": False, "total_listed": 0, "series_excluded": 0, "equities_eligible": 0,
                 "status_counts": {}, "tier_breakdown": {}, "pipeline": [], "items": [],
                 "pagination": {"offset": offset, "limit": limit, "total_items": 0}}
        if not self.path.exists():
            return empty
        try:
            with self.connect() as db:
                # One read snapshot keeps counts/page/master version consistent if a worker commits concurrently.
                db.execute("BEGIN")
                meta = self._meta(db, "master", {})
                if not meta:
                    return empty
                stale_master = self._master_is_stale(meta)
                cte = """WITH audit AS (
                    SELECT m.identity,m.symbol,m.tier,m.eligible,m.payload,m.master_status,m.reason AS master_reason,
                           r.status AS previous_status,r.metrics,r.latest_session,r.target_session AS result_target,
                           r.has_data,r.fresh,r.enough_history,r.liquid,r.qualified,r.updated_at,
                           (r.identity IS NOT NULL AND r.target_session=? AND r.signature=m.signature AND r.policy_signature=?) AS current,
                           CASE WHEN m.eligible=0 THEN m.master_status
                                WHEN ? THEN 'MASTER_STALE' WHEN r.identity IS NULL THEN 'UNSCANNED'
                                WHEN r.target_session<>? OR r.signature<>m.signature OR r.policy_signature<>? THEN 'STALE_DATA'
                                ELSE r.status END AS status
                    FROM instruments m LEFT JOIN results r ON m.identity=r.identity WHERE m.active=1
                ) """
                args = (target.isoformat(), policy.signature, int(stale_master), target.isoformat(), policy.signature)
                counts = {row["status"]: row["n"] for row in db.execute(cte + "SELECT status,COUNT(*) n FROM audit GROUP BY status", args)}
                tiers = {row["tier"]: row["n"] for row in db.execute(cte + "SELECT tier,COUNT(*) n FROM audit WHERE eligible=1 GROUP BY tier", args)}
                stages = db.execute(cte + """SELECT COUNT(*) listed,SUM(eligible) eligible,
                    SUM(CASE WHEN eligible=1 AND current THEN 1 ELSE 0 END) attempted,
                    SUM(CASE WHEN eligible=1 AND current AND has_data=1 AND fresh=1 THEN 1 ELSE 0 END) fresh,
                    SUM(CASE WHEN eligible=1 AND current AND fresh=1 AND enough_history=1 THEN 1 ELSE 0 END) history,
                    SUM(CASE WHEN eligible=1 AND current AND fresh=1 AND enough_history=1 AND liquid=1 THEN 1 ELSE 0 END) liquid
                    FROM audit""", args).fetchone()
                eligible, listed = int(stages["eligible"] or 0), int(stages["listed"] or 0)
                terminal = sum(n for st, n in counts.items() if st in {
                    "QUALIFIED", "NO_DATA", "INSUFFICIENT_HISTORY (<252 bars)", "HISTORY_GAPS", "ILLIQUID",
                    "PRICE_FLOOR", "UNAFFORDABLE", "VOLATILITY_CAP", "CORPORATE_ACTION_REVIEW"})
                state = "MASTER_STALE" if stale_master else ("COMPLETE" if terminal == eligible else "PARTIAL")
                clause = "" if not status_filter or status_filter == "ALL" else " WHERE status=?"
                params = args + ((status_filter,) if clause else ())
                total = db.execute(cte + "SELECT COUNT(*) FROM audit" + clause, params).fetchone()[0]
                sql = cte + "SELECT * FROM audit" + clause + " ORDER BY symbol,identity"
                if limit is not None:
                    sql += " LIMIT ? OFFSET ?"
                    params += (limit, offset)
                rows = db.execute(sql, params).fetchall()
                last_error = self._meta(db, "master_error", None)
                recent = db.execute(
                    "SELECT COUNT(*) daily,SUM(CASE WHEN started_at>? THEN 1 ELSE 0 END) halfhour FROM request_ledger WHERE started_at>?",
                    (self.clock()-1800, self.clock()-86400),
                ).fetchone()
                cooldown = self._meta(db, "cooldown_until", 0)
        except sqlite3.Error:
            return {**empty, "coverage_state": "CACHE_UNAVAILABLE", "master_detail": "Local discovery cache could not be opened; check private cache access or repair the local worker."}
        items = []
        for row in rows:
            m = json.loads(row["payload"])
            metrics = json.loads(row["metrics"]) if row["metrics"] else {}
            status = row["status"]
            reason = metrics.get("reason", row["master_reason"])
            if not row["eligible"]:
                reason = row["master_reason"]
            elif status == "MASTER_STALE":
                reason = "Public master cache is stale; refresh master before current qualification"
            elif status == "UNSCANNED":
                reason = "Eligible identity has not received a discovery history request"
            elif not row["current"]:
                reason = "Previous qualification is not for the latest completed NSE session/current policy"
            item = {**m, **metrics, "status": status, "reason": reason,
                    "previous_status": row["previous_status"], "result_target_session": row["result_target"],
                    "qualified": status == "QUALIFIED", "latest_session": row["latest_session"],
                    "bars_count": metrics.get("bars_count", 0)}
            items.append(item)
        current = not stale_master
        pipeline = [
            {"stage": "Listed master identities", "count": listed, "description": "Unique NSE_EQ instrument identities, including excluded series"},
            {"stage": "Eligible regular equities", "count": eligible, "description": "EQ / NORMAL / INE; funds, trusts and ambiguous identities excluded"},
            {"stage": "Attempted for session", "count": int(stages["attempted"] or 0) if current else 0, "description": "Current-policy history attempts, including provider errors"},
            {"stage": "Fresh daily data", "count": int(stages["fresh"] or 0) if current else 0, "description": "Actual valid bar through latest completed NSE session"},
            {"stage": "Complete history", "count": int(stages["history"] or 0) if current else 0, "description": "All required annual sessions present"},
            {"stage": "Liquid", "count": int(stages["liquid"] or 0) if current else 0, "description": "Meets configured 20-day turnover"},
            {"stage": "Qualified for discovery", "count": counts.get("QUALIFIED", 0), "description": "Preliminary screening passed; no strategy or broker trade run"},
        ]
        return {**empty, "coverage_state": state, "master_detail": last_error,
                "master": {**meta, "fetched_at": dt.datetime.fromtimestamp(meta["fetched_at"], dt.timezone.utc).isoformat()},
                "master_stale": stale_master, "total_listed": listed, "series_excluded": listed-eligible,
                "equities_eligible": eligible, "status_counts": counts, "tier_breakdown": tiers, "pipeline": pipeline,
                "items": items, "pagination": {"offset": offset, "limit": limit, "total_items": total},
                "request_budget": {"used_30min": int(recent["halfhour"] or 0), "used_24h": int(recent["daily"] or 0),
                                   "cooldown_until": dt.datetime.fromtimestamp(cooldown, dt.timezone.utc).isoformat() if cooldown else None}}


def _failure_metrics(history: list[Candle], status: str, message: str) -> dict:
    return {"status": status, "reason": message, "latest_session": history[-1].date if history else None,
            "bars_count": len(history), "has_data": bool(history), "fresh": False, "enough_history": False,
            "liquid": False, "qualified": False, "is_affordable": False, "last_price": history[-1].close if history else None,
            "avg_turnover": None, "atr_pct": None, "corporate_action_status": "NOT_CHECKED"}


def merge_incremental(old: list[Candle], incoming: list[Candle]) -> Optional[list[Candle]]:
    """A vendor history revision can invalidate an incremental cache. Refill, don't blend."""
    if not incoming:
        return old
    old_map = {c.date: c for c in old}
    overlap = [c for c in incoming if c.date in old_map]
    if not overlap:
        return None
    for c in overlap:
        b = old_map[c.date]
        if any(abs(getattr(c, field) / getattr(b, field) - 1) > 0.02 for field in ("open","high","low","close")):
            return None
    old_map.update({c.date: c for c in incoming})
    return [old_map[k] for k in sorted(old_map)]


def run_batch(store: DiscoveryStore, client: UpstoxDiscoveryClient, target: Optional[dt.date] = None,
              policy: Optional[DiscoveryPolicy] = None, budget: Optional[RequestBudget] = None,
              symbols: Optional[list[str]] = None) -> dict:
    """Resume a bounded batch. No fixed universe size, no fallback provider or trading jobs."""
    target = target or completed_session()
    policy, budget = policy or DiscoveryPolicy.configured(), budget or RequestBudget()
    if target > completed_session():
        return {"status": "INVALID_TARGET", "reason": "Only completed NSE sessions may be scanned"}
    owner = store.acquire_lease()
    if owner is None:
        return {"status": "BUSY", "requests": 0, "evaluated": 0}
    made = evaluated = 0
    status_counts: dict[str, int] = {}
    stop_reason = "NO_PENDING_IDENTITIES"
    try:
        meta = store.master_metadata()
        if not meta or store._master_is_stale(meta):
            return {"status": "MASTER_NOT_READY" if not meta else "MASTER_STALE", "requests": 0, "evaluated": 0}
        if not client.configured():
            return {"status": "AUTH_REQUIRED", "requests": 0, "evaluated": 0}
        candidates = store.candidates(target, policy, symbols)
        cutoff = target - dt.timedelta(days=policy.history_days)
        for instrument, previous_status, previous_target, previous_sig, previous_policy in candidates:
            if made >= budget.per_batch or evaluated >= budget.per_batch * 2:
                stop_reason = "BATCH_BUDGET"
                break
            history = [c for c in store.history(instrument.identity)
                       if cutoff.isoformat() <= c.date <= target.isoformat()]
            if history and history[-1].date == target.isoformat() and previous_status != "REFETCH_REQUIRED" and (
                    previous_sig != instrument.signature or previous_policy != policy.signature):
                result = qualify(instrument, history, target, policy)
                store.record_result(instrument, target, policy, result, owner)
            else:
                incremental = bool(history and len(history) >= policy.min_history and previous_status != "REFETCH_REQUIRED"
                                   and (target - dt.date.fromisoformat(history[-1].date)).days <= 30)
                if incremental and any(history[-1].date < a["ex_date"].isoformat() <= target.isoformat()
                                       for a in VERIFIED_SPLITS.get(instrument.symbol, [])):
                    incremental = False
                start = max(cutoff, dt.date.fromisoformat(history[-1].date) - dt.timedelta(days=7)) if incremental else cutoff
                request_id, blocked = store.reserve_request(instrument, target, budget, owner)
                if blocked:
                    stop_reason = blocked
                    break
                made += 1
                try:
                    fetched = client.fetch_history(instrument, start, target)
                    merged = merge_incremental(history, fetched) if incremental else fetched
                    if merged is None:
                        result = _failure_metrics(history, "REFETCH_REQUIRED", "Historical overlap changed; next bounded attempt must refill full history")
                        store.record_result(instrument, target, policy, result, owner, request_id, retry_seconds=0)
                    elif not merged:
                        result = qualify(instrument, [], target, policy)
                        store.record_result(instrument, target, policy, result, owner, request_id)
                    else:
                        merged = [c for c in merged if cutoff.isoformat() <= c.date <= target.isoformat()]
                        result = qualify(instrument, merged, target, policy)
                        retry = 1800 if result["status"] == "STALE_DATA" else None
                        store.record_result(instrument, target, policy, result, owner, request_id, history=merged, retry_seconds=retry)
                except ProviderFailure as exc:
                    result = _failure_metrics(history, exc.status, str(exc))
                    store.record_result(instrument, target, policy, result, owner, request_id,
                                        retry_seconds=exc.retry_seconds, cooldown=exc.status == "RATE_LIMITED")
                    if exc.halt:
                        stop_reason = exc.status
                        evaluated += 1
                        status_counts[result["status"]] = status_counts.get(result["status"], 0) + 1
                        break
            evaluated += 1
            status_counts[result["status"]] = status_counts.get(result["status"], 0) + 1
        if symbols and stop_reason == "NO_PENDING_IDENTITIES":
            stop_reason = "SAMPLE_COMPLETE"
        coverage = store.report(target, policy, limit=0)
        return {"status": stop_reason, "scope": "DIAGNOSTIC_SAMPLE" if symbols else "FULL_DISCOVERY",
                "target_session": target.isoformat(), "requests": made,
                "evaluated": evaluated, "status_counts": status_counts,
                "coverage_state": coverage["coverage_state"], "equities_eligible": coverage["equities_eligible"],
                "pending_candidates_at_start": len(candidates), "paper_study_unchanged": True}
    finally:
        store.release_lease(owner)
