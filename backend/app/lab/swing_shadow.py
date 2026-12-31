"""Development-only, bounded prospective Swing price observations.

No strategy evaluator, execution, order, alert or database write. A sampled
last-traded price is not an executable quote or confirmation of a strategy.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import math
import re
import threading
import time
from dataclasses import asdict, dataclass

from app.engine.calendars import get_last_completed_trading_session
from app.lab.evaluator import make_order_key
from app.lab.models_lab import LabEvaluation, LabPaperDaily, LabPaperHolding, LabStudy, LabStudyStrategy, LabTomorrowOrder
from app.lab.paper_watchlist import lifecycle, next_session
from app.paper_monitor import utc_time
from app.providers.chart_stream import (
    IST, MAX_AGE_MS, MAX_CLOCK_SKEW_MS, StreamUnavailable, continuous_open, hub, resolver,
)
from app.virtual_capital import VIRTUAL_CAPITAL_INR

UTC = dt.timezone.utc
MAX_ROWS = 24
MAX_SYMBOLS = 8
SAMPLE_SECONDS = 20
COOLDOWN_SECONDS = 60
MAX_SAMPLES_PER_SYMBOL = 24
_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9&-]{0,39}\Z")
_KEY = re.compile(r"NSE_EQ\|IN[A-Z0-9]{9}[0-9]\Z")


def now_utc():
    return dt.datetime.now(UTC)


def positive(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def quantity(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


@dataclass(frozen=True)
class Target:
    target_id: str
    kind: str
    strategy_id: str
    config_hash: str
    symbol: str
    reference_entry: float
    stop_price: float | None
    qty: int
    reference_date: str
    recorded_paper_state: str


@dataclass(frozen=True)
class Plan:
    status: str
    reason: str | None
    study_id: str
    session_date: str
    data_through_date: str | None = None
    targets: tuple[Target, ...] = ()
    excluded_count: int = 0


def load_plan(db, study_id: str, now: dt.datetime) -> Plan:
    """Read exact current persisted study cohort and prior finalized session."""
    today = now.astimezone(IST).date()
    base = dict(study_id=study_id, session_date=today.isoformat())
    if not continuous_open(now):
        return Plan("MARKET_CLOSED", "REGULAR_NSE_CONTINUOUS_SESSION_REQUIRED", **base)
    study = db.query(LabStudy).filter(LabStudy.id == study_id).first()
    if (not study or study.status != "ACTIVE" or study.is_test is not False
            or study.capital != VIRTUAL_CAPITAL_INR or not study.start_date
            or today < study.start_date or (study.planned_end_date and today > study.planned_end_date)):
        return Plan("NO_ELIGIBLE_STUDY", "CURRENT_ACTIVE_FROZEN_STUDY_REQUIRED", **base)
    prior = get_last_completed_trading_session("IN", now)
    evaluation = (db.query(LabEvaluation).filter(LabEvaluation.study_id == study_id)
                  .order_by(LabEvaluation.started_at.desc(), LabEvaluation.id.desc()).first())
    completed=utc_time(evaluation.completed_at) if evaluation else None
    begun=utc_time(evaluation.started_at) if evaluation else None
    if (not evaluation or evaluation.status != "DONE" or evaluation.data_through_date != prior
            or not begun or not completed or not begun <= completed <= now):
        return Plan("NOT_READY", "PRIOR_FINALIZED_EVALUATION_NOT_CERTIFIED", **base)
    base["data_through_date"] = prior.isoformat()
    rows = db.query(LabStudyStrategy).filter(LabStudyStrategy.study_id == study_id).limit(MAX_ROWS + 1).all()
    cohort = {r.strategy_id: r.config_hash for r in rows}
    if not rows or len(rows) > MAX_ROWS or len(cohort) != len(rows) or not all(cohort.values()):
        return Plan("NOT_READY", "AMBIGUOUS_OR_OVERSIZED_FROZEN_COHORT", **base)
    ledger=db.query(LabPaperDaily).filter(LabPaperDaily.study_id==study_id,
                                         LabPaperDaily.session_date==prior).limit(MAX_ROWS+1).all()
    if len(ledger)!=len(cohort) or {r.strategy_id for r in ledger}!=set(cohort):
        return Plan("NOT_READY","PRIOR_DAILY_COHORT_LEDGER_INCOMPLETE",**base)
    pending = db.query(LabTomorrowOrder).filter(LabTomorrowOrder.study_id == study_id,
                                                 LabTomorrowOrder.status == "PENDING").limit(MAX_ROWS+1).all()
    holdings = db.query(LabPaperHolding).filter(LabPaperHolding.study_id == study_id).limit(MAX_ROWS+1).all()
    if len(pending) + len(holdings) > MAX_ROWS:
        return Plan("CAPACITY", "TARGET_ROW_CAP_EXCEEDED_NO_SAMPLING", **base)

    if any(h.strategy_id not in cohort for h in holdings) or any(
            row.open_positions != sum(h.strategy_id==row.strategy_id for h in holdings) for row in ledger):
        return Plan("NOT_READY","PRIOR_HOLDING_LEDGER_MISMATCH",**base)

    targets: list[Target] = []
    excluded = 0
    def valid_levels(entry, stop, qty):
        return positive(entry) and (stop is None or positive(stop) and stop < entry) and quantity(qty)
    for row in pending:
        planned = next_session(row.signal_date)
        stored = lifecycle(row).get("next_session")
        if (study.kill_switch_triggered or row.strategy_id not in cohort
                or cohort[row.strategy_id] != row.config_hash
                or not _SYMBOL.fullmatch(row.symbol or "")
                or row.signal_date != prior or row.data_through_date != prior
                or planned != today or (stored is not None and stored != today.isoformat())
                or not valid_levels(row.planned_entry, row.stop_price, row.research_qty)
                or row.order_key != make_order_key(study_id, row.strategy_id, row.config_hash, row.symbol, row.signal_date)):
            excluded += 1
            continue
        targets.append(Target(row.order_key, "PENDING_SETUP", row.strategy_id, row.config_hash,
                              row.symbol, row.planned_entry, row.stop_price, row.research_qty,
                              today.isoformat(), "PENDING"))
    for row in holdings:
        if (row.strategy_id not in cohort or not _SYMBOL.fullmatch(row.symbol or "")
                or not row.entry_date or not study.start_date <= row.entry_date <= prior
                or not valid_levels(row.entry_price, row.stop_price, row.qty)
                or not quantity(row.id)):
            excluded += 1
            continue
        targets.append(Target("holding:"+str(row.id), "RECORDED_HOLDING", row.strategy_id,
                              cohort[row.strategy_id], row.symbol, row.entry_price, row.stop_price,
                              row.qty, row.entry_date.isoformat(), "OPEN_HOLDING"))
    keys = [t.target_id for t in targets]
    if len(keys) != len(set(keys)):
        return Plan("NOT_READY", "DUPLICATE_TARGET_IDENTITY", **base, excluded_count=len(keys)+excluded)
    if len({t.symbol for t in targets}) > MAX_SYMBOLS:
        return Plan("CAPACITY", "SYMBOL_CAP_EXCEEDED_NO_SAMPLING", **base,
                    excluded_count=len(targets)+excluded)
    if not targets:
        return Plan("NO_ELIGIBLE_TARGETS", "NO_CERTIFIED_CURRENT_SETUP_OR_HOLDING", **base,
                    excluded_count=excluded)
    return Plan("READY", None, **base, targets=tuple(targets), excluded_count=excluded)


def read_plan(study_id, now):
    # Detached primitive snapshot, release DB connection before network wait.
    from app.db import SessionLocal
    with SessionLocal() as db:
        return load_plan(db, study_id, now)


def strict_stamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def verify_quote(event, symbol, key, started, now, previous_trade=None):
    """Validate original market clocks and future/stale/session/identity gates."""
    if (not isinstance(event, dict) or event.get("type") != "quote"
            or event.get("provider") != "upstox" or event.get("market") != "IN"
            or event.get("symbol") != symbol or event.get("instrument_key") != key
            or event.get("freshness") != "FRESH" or event.get("realtime") is not True
            or event.get("market_session_open") is not True
            or event.get("feed_mode") not in ("ltpc", "full") or not _KEY.fullmatch(key)
            or not positive(event.get("price")) or not continuous_open(now)):
        return None
    exchange, provider, received = map(strict_stamp, (event.get("exchange_ts"), event.get("provider_ts"), event.get("received_ts")))
    if exchange is None or provider is None or received is None:
        return None
    # Strictly post-start exchange observations: do not reinterpret a freshly
    # forwarded older last trade as a prospective newly observed market event.
    if exchange < started or received < started or previous_trade is not None and exchange <= previous_trade:
        return None
    if not all(continuous_open(t) and t.astimezone(IST).date()==now.astimezone(IST).date()
               for t in (exchange, provider, received)):
        return None
    deltas = [(now-t).total_seconds()*1000 for t in (exchange, provider, received)]
    if not all(-MAX_CLOCK_SKEW_MS<=age<=MAX_AGE_MS for age in deltas):
        return None
    if not 0 <= (provider-exchange).total_seconds()*1000 <= MAX_AGE_MS:
        return None
    if not -MAX_CLOCK_SKEW_MS <= (received-provider).total_seconds()*1000 <= MAX_AGE_MS:
        return None
    return {"price":event["price"], "instrument_key":key, "source":"UPSTOX_LTPC_DISPLAY",
            "price_kind":"LAST_TRADED_PRICE_NOT_EXECUTABLE", "exchange_ts":exchange.isoformat(),
            "provider_ts":provider.isoformat(), "received_ts":received.isoformat(),
            "observed_at":now.isoformat()}


def relation(target, quote):
    price = quote["price"]
    return {**quote,
            "entry_relation":"AT_OR_ABOVE_ENTRY_REFERENCE" if price >= target.reference_entry else "BELOW_ENTRY_REFERENCE",
            "stop_relation":("AT_OR_BELOW_STOP_REFERENCE" if price <= target.stop_price else "ABOVE_STOP_REFERENCE")
                            if target.stop_price is not None else "NO_RECORDED_STOP"}


async def sample_plan(plan: Plan, *, clock=now_utc, stream_hub=hub, instrument_resolver=resolver,
                      duration=SAMPLE_SECONDS):
    started = clock()
    samples = {t.target_id:{**asdict(t), "state":"NO_OBSERVATION", "reason":"NO_FRESH_POST_START_QUOTE",
                            "sample_count":0, "first":None, "last":None,
                            "first_pending_entry_touch":None, "first_holding_stop_touch":None,
                            "last_feed_status":None, "observed_gap_transitions":0, "last_observed_gap":None,
                            "candidate_validation":"NOT_EVALUATED", "risk_validation":"NOT_EVALUATED"}
               for t in plan.targets}
    grouped = {}
    for t in plan.targets:
        grouped.setdefault(t.symbol, []).append(t)
    def mark(symbol, reason):
        for t in grouped[symbol]:
            row = samples[t.target_id]
            if not row["sample_count"]:
                row["reason"] = reason

    subscribers = {}
    tasks = {}
    previous = {}
    finish_reason = "BOUNDED_LEASE_COMPLETED"
    loop = asyncio.get_running_loop()
    deadline = loop.time() + min(SAMPLE_SECONDS, max(0., float(duration)))
    try:
        resolved = {}
        collisions = set()
        if plan.status != "READY" or plan.session_date != started.astimezone(IST).date().isoformat() or not continuous_open(started):
            finish_reason = "MARKET_CLOSED_OR_PLAN_UNAVAILABLE"
        else:
            for symbol in grouped:
                try:
                    # Cached NSE equity identity only. No provider master search,
                    # REST quote, history, or trading-scoped token fallback.
                    key = instrument_resolver.resolve(symbol, "IN", lookup=False)
                    if not isinstance(key,str) or not _KEY.fullmatch(key):
                        raise StreamUnavailable("NSE_EQUITY_IDENTITY_NOT_VERIFIED")
                    if key in resolved.values():
                        collisions.add(key)
                    resolved[symbol]=key
                except StreamUnavailable as exc:
                    mark(symbol, exc.reason)
                except Exception:
                    mark(symbol, "CACHED_IDENTITY_UNAVAILABLE")
            for symbol,key in resolved.items():
                if key in collisions:
                    mark(symbol, "AMBIGUOUS_CACHED_IDENTITY")
                    continue
                if loop.time() >= deadline or not continuous_open(clock()):
                    mark(symbol, "LEASE_OR_SESSION_ENDED")
                    continue
                try:
                    sub=stream_hub.subscribe(symbol,"IN",key,loop,mode="ltpc")
                    subscribers[symbol]=sub
                    tasks[asyncio.create_task(sub.queue.get())]=(symbol,key)
                except StreamUnavailable as exc:
                    mark(symbol,exc.reason)
                except Exception:
                    mark(symbol,"STREAM_SUBSCRIPTION_UNAVAILABLE")
            while tasks and loop.time()<deadline:
                if not continuous_open(clock()):
                    finish_reason="SESSION_ENDED"
                    break
                done,_=await asyncio.wait(tasks,timeout=min(1.,max(0.,deadline-loop.time())),
                                          return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    symbol,key=tasks.pop(task)
                    event=task.result()
                    at=clock()
                    if isinstance(event,dict) and event.get("type")=="status":
                        reason = str(event.get("reason") or "STREAM_STATUS_UNAVAILABLE")[:80]
                        state = event.get("status")
                        mark(symbol, reason)
                        if state in ("CONNECTING","CAPACITY","STALE","DISCONNECTED","MARKET_CLOSED","DISABLED"):
                            for t in grouped[symbol]:
                                row = samples[t.target_id]
                                # Count only observed transitions, not an assertion
                                # that every upstream dropout was delivered.
                                if row["last_feed_status"] == "FRESH" and state != "MARKET_CLOSED":
                                    row["observed_gap_transitions"] += 1
                                    row["last_observed_gap"] = {"at":at.isoformat(),"reason":reason}
                                row["last_feed_status"] = state
                        if state=="MARKET_CLOSED":
                            finish_reason="SESSION_ENDED"
                            continue
                    item=verify_quote(event,symbol,key,started,at,previous.get(symbol))
                    if item is not None:
                        previous[symbol]=strict_stamp(item["exchange_ts"])
                        for t in grouped[symbol]:
                            row=samples[t.target_id]
                            fact=relation(t,item)
                            row["state"]="PRICE_OBSERVED"
                            row["reason"]=None
                            row["sample_count"]+=1
                            row["first"]=row["first"] or fact
                            row["last"]=fact
                            row["last_feed_status"]="FRESH"
                            if t.kind=="PENDING_SETUP" and fact["entry_relation"]=="AT_OR_ABOVE_ENTRY_REFERENCE":
                                row["first_pending_entry_touch"]=row["first_pending_entry_touch"] or fact
                            if t.kind=="RECORDED_HOLDING" and fact["stop_relation"]=="AT_OR_BELOW_STOP_REFERENCE":
                                row["first_holding_stop_touch"]=row["first_holding_stop_touch"] or fact
                    if samples[grouped[symbol][0].target_id]["sample_count"] < MAX_SAMPLES_PER_SYMBOL:
                        tasks[asyncio.create_task(subscribers[symbol].queue.get())]=(symbol,key)
                    else:
                        stream_hub.unsubscribe(subscribers.pop(symbol))
                if finish_reason=="SESSION_ENDED":
                    break
    finally:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks,return_exceptions=True)
        for sub in subscribers.values():
            stream_hub.unsubscribe(sub)
    observed=sum(bool(r["sample_count"]) for r in samples.values())
    return {"status":"SAMPLE_FINISHED","reason":finish_reason,"study_id":plan.study_id,
            "session_date":plan.session_date,"data_through_date":plan.data_through_date,
            "started_at":started.isoformat(),"finished_at":clock().isoformat(),
            "target_count":len(samples),"observed_target_count":observed,"excluded_count":plan.excluded_count,
            "coverage_kind":"BOUNDED_SAMPLE_NOT_CONTINUOUS","continuity_proven":False,
            "coverage":"ALL_TARGETS_SAMPLED" if samples and observed==len(samples) and not plan.excluded_count else
                       "PARTIAL_TARGET_SAMPLE" if observed else "NO_OBSERVATIONS",
            "records":list(samples.values())}


class ShadowObserver:
    """One in-process lease and one memory-only result, no scheduler or persistence."""
    def __init__(self):
        self.lock=threading.Lock()
        self.state_lock=threading.Lock()
        self.result=None
        self.retry_at=0.
        self.running_study=None

    def status(self, study_id):
        with self.state_lock:
            if self.running_study==study_id:
                return {"status":"SAMPLING","study_id":study_id,"records":[]}
            if self.result and self.result["study_id"]==study_id:
                return self.result.copy()
            return {"status":"NO_SAMPLE","study_id":study_id,"records":[]}

    async def sample(self,study_id, *, clock=now_utc, loader=read_plan, sampler=sample_plan,
                     loader_timeout=None):
        if not continuous_open(clock()):
            return {"status":"MARKET_CLOSED","study_id":study_id,"records":[]}
        if not self.lock.acquire(blocking=False):
            return {"status":"BUSY","study_id":study_id,"records":[]}
        try:
            if time.monotonic()<self.retry_at:
                return {"status":"COOLDOWN","study_id":study_id,"records":[]}
            self.retry_at=time.monotonic()+COOLDOWN_SECONDS
            with self.state_lock:
                self.running_study=study_id
            try:
                load=asyncio.to_thread(loader,study_id,clock())
                plan=await load if loader_timeout is None else await asyncio.wait_for(load,timeout=loader_timeout)
                if plan.status!="READY":
                    result={**asdict(plan),"records":[]}
                    result.pop("targets",None)
                else:
                    result=await sampler(plan,clock=clock)
            except Exception:
                result={"status":"UNAVAILABLE","reason":"SHADOW_SAMPLE_UNAVAILABLE","study_id":study_id,"records":[]}
            with self.state_lock:
                self.result=result
            return result
        finally:
            with self.state_lock:
                self.running_study=None
            self.lock.release()


observer=ShadowObserver()
