"""Strategy-managed watchlist from actually published Swing paper setups.

Lifecycle facts live in the same LabTomorrowOrder row; no manual watchlist,
new order ledger, new tables, or historical reconstruction.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import logging
from collections import defaultdict
from sqlalchemy import or_
from app.engine.calendars import get_expected_trading_days
from app.lab.models_lab import LabTomorrowOrder, LabStudy, LabEvaluation, LabPaperTrade
from app.lab.evaluator import make_order_key, make_trade_key
from app.lab.paper_target_display import paper_target_display, time_exit_text
from app.paper_monitor import IST, iso

logger = logging.getLogger(__name__)
LIFECYCLE_KEY = "paper_setup_lifecycle"
MAX_WATCHLIST_ROWS = 250
HISTORY_DAYS = 90


def daystr(value):
    return value.isoformat() if isinstance(value, dt.date) else str(value) if value else None


def _finite(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError, OverflowError):
        return None


def setup_reason_text(code):
    reasons = {
        "SYMBOL_ALREADY_HELD": "Symbol already held",
        "MAX_POSITIONS_REACHED": "Position limit reached",
        "NO_ACTUAL_ENTRY_BAR": "No actual entry-session bar",
        "EVALUATION_DID_NOT_CERTIFY_PUBLISHED_SETUP_OUTCOME": "No verified setup outcome; do not assume entry",
        "CONFLICTING_EVALUATOR_ENTRY_EVIDENCE": "Conflicting entry evidence; outcome not verified",
        "STORED_FILL_PROOF_UNAVAILABLE": "Stored paper entry proof unavailable",
        "PUBLISHED_FILL_NOT_CERTIFIED_OPEN_OR_EXITED": "Open/exit status not verified",
        "INVALID_ENTRY_CAPITAL_RISK_OR_CASH": "Invalid entry/capital/risk/cash value",
        "NONPOSITIVE_ENTRY_CAPITAL_RISK_OR_CASH": "Nonpositive entry/capital/risk/cash",
        "INVALID_ACTUAL_OPEN_STOP": "Invalid stop at actual open",
        "NONPOSITIVE_RISK_PER_SHARE": "Nonpositive risk per share",
        "BUY_COSTS_EXCEED_AVAILABLE_CASH": "Entry plus modeled buy fees exceed cash",
        "ROUND_TRIP_COST_EXCEEDS_25PCT_RISK": "Modeled round-trip costs exceed 25% of risk",
        "ACTUAL_OPEN_SIZING_GATE_REJECTED": "Actual-open sizing gate rejected",
        "STUDY_DRAWDOWN_KILL_SWITCH": "Study drawdown kill switch triggered",
    }
    if code in reasons:
        return reasons[code]
    if isinstance(code, str) and code.startswith("NO_WHOLE_SHARE_FITS_") and code.endswith("_CAP"):
        limits = code.removeprefix("NO_WHOLE_SHARE_FITS_").removesuffix("_CAP")
        return "No whole share fits " + "/".join(limits.lower().split("_")) + " cap"
    return str(code or "Recorded outcome")[:120]


def _context(order):
    try:
        obj = json.loads(order.signal_context_json or "{}")
        return obj if isinstance(obj, dict) else None
    except (ValueError,TypeError):
        return None


def lifecycle(order):
    ctx = _context(order)
    if ctx is None:
        return {}
    value = ctx.get(LIFECYCLE_KEY)
    return dict(value) if isinstance(value, dict) else {}


def next_session(signal_date):
    if not isinstance(signal_date, dt.date):
        return None
    sessions = get_expected_trading_days("IN",signal_date+dt.timedelta(days=1),signal_date+dt.timedelta(days=14))
    return sessions[0] if sessions else None


def _record(order, status, value, now):
    ctx = _context(order)
    if ctx is None:
        # Do not overwrite malformed original signal evidence.
        order.status = "UNRESOLVED"
        order.updated_at = now
        return
    ctx[LIFECYCLE_KEY] = value
    try:
        encoded = json.dumps(ctx, allow_nan=False, separators=(",",":"), default=str)
    except (ValueError,TypeError,OverflowError):
        # Corrupt historic context must not change the evaluator's paper result.
        order.status = "UNRESOLVED"
        order.updated_at = now
        return
    order.signal_context_json = encoded
    order.status = status
    order.updated_at = now


def _identity(order):
    return (order.study_id,order.strategy_id,order.config_hash,order.symbol,daystr(order.signal_date))


def _outcome(stamp, status, reason, evaluation_id, through, now):
    return {"session_date": daystr(stamp), "status":status,"reason":reason,
            "evaluation_id":evaluation_id,"data_through_date":daystr(through),"recorded_at":iso(now)}


def _fill_facts(order, dto, eval_id, through, now):
    key = getattr(dto,"trade_key",None)
    entry_date = getattr(dto,"entry_date",None)
    if (order.order_key != make_order_key(order.study_id,order.strategy_id,order.config_hash,order.symbol,order.signal_date)
        or getattr(dto,"strategy_id",None)!=order.strategy_id or getattr(dto,"symbol",None)!=order.symbol or
        daystr(getattr(dto,"signal_date",None))!=daystr(order.signal_date) or not entry_date or
        not order.signal_date < entry_date <= through or
        key!=make_trade_key(order.study_id,order.strategy_id,order.config_hash,order.symbol,entry_date)):
        return None
    price=_finite(getattr(dto,"entry_price",None));qty=_finite(getattr(dto,"qty",None))
    if not price or price<=0 or not qty or qty<=0 or not qty.is_integer():
        return None
    return {"entry_date":daystr(entry_date),"entry_price":price,"qty":int(qty),
            "stop_price":_finite(getattr(dto,"stop_price",None)),"trade_key":key,
            "recorded_at":iso(now),"evaluation_id":eval_id,"data_through_date":daystr(through)}


def _exit_facts(db, order, fill, closed, through, now, eval_id):
    if not closed or closed.trade_key != fill.get("trade_key"):
        return None
    # The existing SELL ledger is authoritative, not newly recomputed P&L.
    trade=db.query(LabPaperTrade).filter(LabPaperTrade.trade_key==closed.trade_key,
        LabPaperTrade.study_id==order.study_id,LabPaperTrade.strategy_id==order.strategy_id,
        LabPaperTrade.symbol==order.symbol,LabPaperTrade.signal_date==order.signal_date,
        LabPaperTrade.side=="SELL").first()
    if not trade or trade.exec_date>through or daystr(trade.exec_date)<fill["entry_date"]:
        return None
    price, qty = _finite(trade.fill_price), _finite(trade.qty)
    if not price or price<=0 or not qty or not qty.is_integer() or qty!=fill.get("qty"):
        return None
    return {"exit_date":daystr(trade.exec_date),"exit_price":price,
            "qty":int(qty),"net_pnl":_finite(trade.net_pnl),"reason":trade.exit_reason,
            "trade_id":trade.id,"recorded_at":iso(now),"evaluation_id":eval_id,
            "data_through_date":daystr(through)}


def reconcile_setups(db, study_id, result, evaluation_id, through, now):
    """Retain published setup identities and transition only proved outcomes.

    Called inside existing complete evaluation transaction and study row lock.
    Incomplete evaluations never invoke this or change pending/terminal setup.
    """
    tomorrow=result.get("tomorrow_orders") or {}
    incoming={order.get("order_key"):(strategy_id,order) for strategy_id,orders in tomorrow.items()
              for order in orders if order.get("order_key")}
    active=list(db.query(LabTomorrowOrder).filter(LabTomorrowOrder.study_id==study_id,
        LabTomorrowOrder.status.in_(["PENDING","FILLED"])).all())
    rows_by_key=defaultdict(list)
    for row in active:
        rows_by_key[row.order_key].append(row)
    # Include previously terminal identities when re-evaluating the same signal day.
    if incoming:
        for row in db.query(LabTomorrowOrder).filter(LabTomorrowOrder.study_id==study_id,
                LabTomorrowOrder.order_key.in_(list(incoming))).all():
            if not any(old.id==row.id for old in rows_by_key[row.order_key]):
                rows_by_key[row.order_key].append(row)
    evidence=result.get("entry_outcomes") or {}
    closed={t.trade_key:t for t in (result.get("closed_trades") or []) if t.trade_key}
    current_open={p.trade_key for p in (result.get("open_positions") or []) if p.trade_key}
    dtos={}
    for dto in list(result.get("open_positions") or [])+list(closed.values()):
        # Derive only matching actual persisted setup identity, never create
        # setup rows from historical replay-only signals.
        if not getattr(dto,"signal_date",None):
            continue
        dtos.setdefault((dto.strategy_id,dto.symbol,daystr(dto.signal_date)),[]).append(dto)

    for order in active:
        if len(rows_by_key[order.order_key])!=1:
            # Ambiguous historic duplicates are not silently selected.
            continue
        value=lifecycle(order)
        if order.status=="FILLED":
            fill=value.get("fill")
            if not through:
                continue
            if not isinstance(fill,dict) or not fill.get("trade_key"):
                value["outcome"]=_outcome(through,"UNRESOLVED","STORED_FILL_PROOF_UNAVAILABLE",evaluation_id,through,now)
                _record(order,"UNRESOLVED",value,now)
                continue
            exit_data=_exit_facts(db,order,fill,closed.get(fill.get("trade_key")),through,now,evaluation_id)
            if exit_data:
                value["exit"]=exit_data
                _record(order,"EXITED",value,now)
            elif fill["trade_key"] not in current_open:
                value["outcome"]=_outcome(through,"UNRESOLVED","PUBLISHED_FILL_NOT_CERTIFIED_OPEN_OR_EXITED",
                                          evaluation_id,through,now)
                _record(order,"UNRESOLVED",value,now)
            continue
        if order.status!="PENDING" or not through:
            continue
        # Repeated same published setup, still pending: keep original reference
        # and database identity; no duplicate row and no changing prior alert.
        if order.order_key in incoming:
            continue
        expected = value.get("next_session") or daystr(next_session(order.signal_date))
        # A same-day rerun cannot resolve a setup intended for a future session.
        # Do not infer cancellation merely because the latest preview disappeared.
        if order.signal_date >= through or (expected and daystr(through) < expected):
            continue
        if expected:
            value.setdefault("next_session", expected)
        ev=evidence.get(order.order_key)
        if not isinstance(ev,dict) or (ev.get("strategy_id"),ev.get("config_hash"),ev.get("symbol"),daystr(ev.get("signal_date"))) != _identity(order)[1:]:
            ev=None
        # Exact matching simulated holdings/closed trade also prove a fill
        # even when the optional audit metadata was not produced (e.g. a prior
        # published setup before this feature). No invented new setup.
        fills=[v for dto in dtos.get((order.strategy_id,order.symbol,daystr(order.signal_date)),[])
               if (v:=_fill_facts(order,dto,evaluation_id,through,now))]
        if len(fills)==1:
            fill=fills[0]
            if ev and (ev.get("status")!="FILLED" or
                       daystr(ev.get("entry_date"))!=fill["entry_date"] or
                       ev.get("trade_key")!=fill["trade_key"] or _finite(ev.get("entry_price"))!=fill["entry_price"]
                       or ev.get("qty")!=fill["qty"]):
                value["outcome"]=_outcome(through,"UNRESOLVED","CONFLICTING_EVALUATOR_ENTRY_EVIDENCE",
                                          evaluation_id,through,now)
                _record(order,"UNRESOLVED",value,now)
                continue
            value["fill"]=fill
            value["outcome"]=_outcome(fill["entry_date"],"FILLED","ACTUAL_OPEN_WITH_MODEL_SLIPPAGE",
                                      evaluation_id,through,now)
            exit_data=_exit_facts(db,order,fill,closed.get(fill["trade_key"]),through,now,evaluation_id)
            if exit_data:
                value["exit"]=exit_data
                _record(order,"EXITED",value,now)
            elif fill["trade_key"] in current_open:
                _record(order,"FILLED",value,now)
            else:
                value["outcome"]=_outcome(through,"UNRESOLVED","PUBLISHED_FILL_NOT_CERTIFIED_OPEN_OR_EXITED",
                                          evaluation_id,through,now)
                _record(order,"UNRESOLVED",value,now)
        elif not fills and ev and ev.get("status") in ("SKIPPED","CANCELLED","UNRESOLVED"):
            session=daystr(ev.get("session_date"))
            if session and order.signal_date.isoformat()<=session<=through.isoformat() and isinstance(ev.get("reason"),str):
                value["outcome"]=_outcome(session,ev["status"],ev["reason"],evaluation_id,through,now)
                _record(order,ev["status"],value,now)
        else:
            # Previous PENDING rows used to disappear on successful replay.
            # Their absence today cannot prove a skip/fill/cancellation reason.
            value["outcome"]=_outcome(through,"UNRESOLVED","EVALUATION_DID_NOT_CERTIFY_PUBLISHED_SETUP_OUTCOME",
                                      evaluation_id,through,now)
            _record(order,"UNRESOLVED",value,now)

    for order_key,(strategy_id,order) in incoming.items():
        if rows_by_key.get(order_key):
            continue
        context_json = order.get("signal_context_json")
        try:
            context = json.loads(context_json or "{}")
            if isinstance(context, dict):
                context[LIFECYCLE_KEY] = {"next_session": daystr(next_session(order.get("signal_date")))}
                context_json = json.dumps(context, allow_nan=False, separators=(",",":"))
        except (ValueError, TypeError, OverflowError):
            pass  # preserve original malformed/unserializable signal evidence
        db.add(LabTomorrowOrder(order_key=order_key,study_id=study_id,strategy_id=strategy_id,
            config_hash=order.get("config_hash",""),symbol=order.get("symbol",""),signal_date=order.get("signal_date"),
            signal_reason=order.get("signal_reason"),signal_context_json=context_json,
            planned_entry=order.get("planned_entry",0.0),stop_price=order.get("stop_price"),
            research_qty=order.get("research_qty"),practical_qty=order.get("practical_qty"),
            planned_exit_date=order.get("planned_exit_date"),holding_days_target=order.get("holding_days_target"),
            data_through_date=through,status="PENDING"))


def _setup_view(row, study):
    if not isinstance(row.order_key,str) or not row.order_key or row.status not in (
            "PENDING","FILLED","SKIPPED","CANCELLED","EXITED","UNRESOLVED"):
        raise ValueError("Invalid published paper setup identity/status")
    value=lifecycle(row)
    outcome=value.get("outcome")
    if isinstance(outcome,dict) and outcome.get("reason"):
        outcome={**outcome,"reason_code":outcome["reason"],"reason":setup_reason_text(outcome["reason"])}
    qty=row.research_qty
    entry,stop=_finite(row.planned_entry),_finite(row.stop_price)
    # Current evaluator intentionally has no fixed take-profit; keep hypothetical
    # reference arithmetic separate from the persisted setup/fill facts.
    target=paper_target_display(row.planned_entry,row.stop_price)
    fill=value.get("fill")
    fill_target=(paper_target_display(fill.get("entry_price"),fill.get("stop_price"))
                 if isinstance(fill,dict) else None)
    risk=(entry-stop)*qty if entry and stop and entry>stop and qty and qty>0 else None
    return {"order_key":row.order_key,"study_id":row.study_id,"study_name":study.name,
            "strategy_id":row.strategy_id,"symbol":row.symbol,"signal_date":daystr(row.signal_date),
            "next_session":value.get("next_session") or daystr(next_session(row.signal_date)),
            "data_through_date":daystr(row.data_through_date),
            "planned_entry":entry,"stop_price":stop,"research_qty":qty,"practical_qty":row.practical_qty,
            "risk_qty":qty,"estimated_stop_risk":round(risk,2) if risk is not None else None,
            "initial_capital":study.capital,"planned_exit_date":daystr(row.planned_exit_date),
            "holding_days_target":row.holding_days_target,"planned_target":target,"fill_target":fill_target,
            "model_exit_rule":time_exit_text(row.holding_days_target,row.stop_price),
            "fill_model_exit_rule":(time_exit_text(row.holding_days_target,fill.get("stop_price")) if isinstance(fill,dict) else None),
            "signal_reason":row.signal_reason,"status":row.status,"fill":value.get("fill"),
            "exit":value.get("exit"),"outcome":outcome,
            "created_at":iso(row.created_at),"updated_at":iso(row.updated_at)}


def watchlist_summary(db, now, study_id=None):
    today=now.astimezone(IST).date()
    base={"server_time":iso(now),"session_date":today.isoformat(),"source_data_through_date":None,
          "storage_available":False,"setups":[],"coverage":{"history_complete":False,
          "reason":"Recorded published setups only; older replaced orders were not retained."}}
    try:
        query=db.query(LabStudy).filter(LabStudy.status=="ACTIVE",LabStudy.is_test==False)
        if study_id:
            query=query.filter(LabStudy.id==study_id)
        studies={s.id:s for s in query.limit(33).all()}
        if len(studies)>32:
            raise ValueError("Active study coverage exceeds monitor limit")
        if not studies:
            return {**base,"storage_available":True}
        ids=list(studies)
        latest=db.query(LabEvaluation).filter(LabEvaluation.study_id.in_(ids),LabEvaluation.status=="DONE",
            LabEvaluation.data_through_date.isnot(None)).order_by(LabEvaluation.data_through_date.desc()).first()
        # Keep current pending/open-equivalent setups ahead of recent terminal history.
        rows=(db.query(LabTomorrowOrder).filter(LabTomorrowOrder.study_id.in_(ids),
            or_(LabTomorrowOrder.status.in_(["PENDING","FILLED"]),
                LabTomorrowOrder.signal_date>=today-dt.timedelta(days=HISTORY_DAYS)))
            .order_by(LabTomorrowOrder.status.in_(["PENDING","FILLED"]).desc(),
                      LabTomorrowOrder.signal_date.desc(),LabTomorrowOrder.id.desc()).limit(MAX_WATCHLIST_ROWS+1).all())
        over=len(rows)>MAX_WATCHLIST_ROWS
        sets=[];keys=set();duplicates=False
        for row in rows[:MAX_WATCHLIST_ROWS]:
            if row.order_key in keys:
                duplicates=True
                continue
            keys.add(row.order_key)
            view=_setup_view(row,studies[row.study_id])
            sets.append(view)
        if duplicates:
            # No misleading duplicate status or first-row selection.
            base["coverage"]["reason"]="Conflicting duplicate setup identity; watchlist unavailable."
            return base
        return {**base,"storage_available":True,"setups":sets,"source_data_through_date":daystr(latest.data_through_date) if latest else None,
                "coverage":{"history_complete":False,"truncated":over,
                    "reason":"Recorded published setups only; older replaced orders unavailable. Paper fills/outcomes confirmed only after completed daily evaluation."}}
    except Exception as exc:
        db.rollback()
        logger.warning("Paper setup watchlist unavailable (%s)",type(exc).__name__)
        base["coverage"]["reason"]="Paper setup watchlist storage unavailable."
        return base
