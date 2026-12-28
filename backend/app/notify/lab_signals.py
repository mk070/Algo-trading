"""Outbound, paper-only Strategy Lab notifications for the owner's Telegram bot.

Only a successful, committed evaluation of the last completed NSE session can
produce a notification, before the next session's open. The Alert table is a
persistent delivery ledger: claim each signal under the study's DB row lock,
commit, then attempt delivery. Telegram's send API has no client idempotency
key, so an uncertain/failed send is deliberately not auto-retried. This favors
at-most-once messages over duplicate or misleading trading alerts.
"""
import datetime as dt
import hashlib
import html
import json
import logging
import math
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from app.engine.calendars import (
    get_expected_trading_days, get_last_completed_trading_session, get_session_hours,
)
from app.lab.models_lab import LabEvaluation, LabPaperDaily, LabPaperTrade, LabStudy, LabStudyStrategy, LabTomorrowOrder
from app.lab.paper_watchlist import lifecycle, setup_reason_text
from app.lab.paper_target_display import paper_target_display, time_exit_text
from app.models import Alert
from app.notify.telegram import telegram_notifier
from app.settings import settings

logger = logging.getLogger(__name__)
_ALERT_TYPE = "LAB_PAPER_SIGNAL"
_MAX_MESSAGE = 3500
_MARKET = "IN"


def _now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _enabled() -> bool:
    return bool(settings.alerts_enabled and settings.lab_paper_enabled
                and settings.lab_telegram_signals_enabled and not settings.forward_paper_trading_enabled)


def _positive(value: Any) -> Optional[float]:
    try:
        n = float(value)
        return n if math.isfinite(n) and n > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def _money(value):
    return "₹" + f"{value:,.2f}"


def _target_line(entry, stop, *, modeled_target=None):
    target = paper_target_display(entry, stop, modeled_target=modeled_target)
    if target["kind"] == "MODEL_TARGET":
        return "Model target " + _money(target["price"])
    if target["kind"] == "REFERENCE_2R":
        return "2R reference target " + _money(target["price"]) + " (not model exit; no fixed target)"
    return ("Reference target unavailable; no fixed target"
            if target["fixed_model_target"] is False else "Model target not verified")


def _finite(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError, OverflowError):
        return None


def _report(status: str, reason: Optional[str] = None, **counts) -> Dict[str, Any]:
    return {"status": status, "reason": reason, "claimed": 0, "delivered": 0, "duplicates": 0, **counts}


def _signal(study_id, strategy_id, symbol, signal_date, session, kind, body, evaluation_id):
    # Reruns create new evaluation IDs and may replace pending rows. Identity
    # depends on the frozen study, strategy, signal, symbol, type and session.
    identity = json.dumps([study_id, strategy_id, symbol, str(signal_date), _MARKET, str(session), kind], separators=(",", ":"))
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return {
        "title": f"Paper {kind} {symbol} {strategy_id} {session} | {key}",
        "body": body,
        "symbol": symbol,
        "payload": {"dedupe_key": key, "study_id": study_id, "strategy_id": strategy_id,
                    "signal_date": str(signal_date), "market_session": str(session), "kind": kind,
                    "evaluation_id": evaluation_id, "paper_only": True, "delivery_status": "CLAIMED"},
    }


def _deliver_persisted_lab_signals(db, study_id: str, evaluation_id: str, now: dt.datetime) -> Dict[str, Any]:
    if not _enabled():
        return _report("SUPPRESSED", "LAB_SIGNAL_GATE_DISABLED")
    if not telegram_notifier.is_configured():
        return _report("SUPPRESSED", "TELEGRAM_NOT_CONFIGURED")
    if now.tzinfo is None:
        return _report("SUPPRESSED", "TIMEZONE_REQUIRED")
    session = get_last_completed_trading_session(_MARKET, now)
    upcoming = get_expected_trading_days(_MARKET, session + dt.timedelta(days=1), session + dt.timedelta(days=14))
    if not upcoming:
        return _report("SUPPRESSED", "NEXT_SESSION_UNKNOWN")
    next_session = upcoming[0]
    opens, _, _ = get_session_hours(_MARKET, next_session)
    next_open = dt.datetime.combine(next_session, opens, tzinfo=ZoneInfo("Asia/Kolkata"))
    if now >= next_open:
        return _report("SUPPRESSED", "NEXT_SESSION_ALREADY_OPEN")

    # This function is invoked only after the evaluation commit. Locking the
    # same study row serializes all claims across scheduler/manual processes.
    study = db.query(LabStudy).filter(LabStudy.id == study_id).with_for_update().first()
    if not study or study.status != "ACTIVE" or study.is_test or study.kill_switch_triggered:
        db.rollback()
        return _report("SUPPRESSED", "STUDY_NOT_ELIGIBLE")
    study_name = str(study.name)[:120]
    if study.planned_end_date is not None and session > study.planned_end_date:
        db.rollback()
        return _report("SUPPRESSED", "STUDY_WINDOW_ENDED")
    allow_next_entry = study.planned_end_date is None or next_session <= study.planned_end_date
    evaluation = (db.query(LabEvaluation).filter(LabEvaluation.study_id == study_id)
                  .order_by(LabEvaluation.completed_at.desc(), LabEvaluation.started_at.desc(), LabEvaluation.id.desc()).first())
    if (not evaluation or evaluation.id != evaluation_id or evaluation.status != "DONE"
            or evaluation.data_through_date != session or not evaluation.equity_row_count):
        db.rollback()
        return _report("SUPPRESSED", "NO_FRESH_SUCCESSFUL_EVALUATION")
    required = {r[0] for r in db.query(LabStudyStrategy.strategy_id).filter(LabStudyStrategy.study_id == study_id).all()}
    daily = {r[0] for r in db.query(LabPaperDaily.strategy_id).filter(
        LabPaperDaily.study_id == study_id, LabPaperDaily.session_date == session).distinct().all()}
    if not required or not required.issubset(daily):
        db.rollback()
        return _report("SUPPRESSED", "NO_COMPLETE_SESSION_EQUITY")

    signals = []
    orders = (db.query(LabTomorrowOrder).filter(
        LabTomorrowOrder.study_id == study_id, LabTomorrowOrder.status == "PENDING",
        LabTomorrowOrder.signal_date == session, LabTomorrowOrder.data_through_date == session,
        LabTomorrowOrder.strategy_id.in_(sorted(required)),
    ).order_by(LabTomorrowOrder.strategy_id, LabTomorrowOrder.symbol, LabTomorrowOrder.id).all())
    for order in orders if allow_next_entry else []:
        entry = _positive(order.planned_entry)
        qty = _positive(order.research_qty)
        stop = _positive(order.stop_price)
        if not (entry and qty and qty.is_integer() and order.symbol and order.order_key):
            continue
        if order.stop_price is not None and (not stop or stop >= entry):
            continue
        risk_line = ("Est. stop risk " + _money((entry-stop)*int(qty)) + " before fees/gaps"
                     if stop is not None else "No explicit model stop")
        body = (f"WATCH ONLY | {order.symbol} ({order.strategy_id})\n"
                f"Next NSE: {next_session} • paper setup\n"
                f"Ref {_money(entry)} | SL {_money(stop) if stop is not None else 'none'} | Qty {int(qty)}\n"
                f"{_target_line(order.planned_entry,order.stop_price)}\n"
                f"{time_exit_text(order.holding_days_target,order.stop_price)}\n"
                f"{risk_line}\nAwait next EOD check; no buy yet.")
        if order.signal_reason:
            body += f"\n{str(order.signal_reason)[:100]}"
        signal = _signal(study_id, order.strategy_id, order.symbol, order.signal_date, session, "ENTRY", body, evaluation_id)
        signal["payload"]["order_key"] = order.order_key
        signals.append(signal)

    # Only lifecycle facts committed to the previously published setup row can
    # produce BUY/skip/cancel alerts. A missing old pending row or historical
    # replay-only entry never fabricates a notification.
    recent_setups = (db.query(LabTomorrowOrder).filter(
        LabTomorrowOrder.study_id == study_id,
        LabTomorrowOrder.status.in_(["FILLED", "EXITED", "SKIPPED", "CANCELLED", "UNRESOLVED"]),
        LabTomorrowOrder.signal_date >= session-dt.timedelta(days=30),
        LabTomorrowOrder.signal_date <= session,
        LabTomorrowOrder.strategy_id.in_(sorted(required)),
    ).order_by(LabTomorrowOrder.strategy_id, LabTomorrowOrder.symbol, LabTomorrowOrder.id).all())
    certified_evaluations = {evaluation.id}
    if recent_setups:
        certified_evaluations.update(row[0] for row in db.query(LabEvaluation.id).filter(
            LabEvaluation.study_id == study_id, LabEvaluation.status == "DONE",
            LabEvaluation.data_through_date == session,
        ).all())
    for order in recent_setups:
        value = lifecycle(order)
        fill = value.get("fill")
        if (order.status in ("FILLED", "EXITED") and isinstance(fill, dict) and fill.get("entry_date") == str(session)
                and fill.get("data_through_date") == str(session) and fill.get("recorded_at")
                and fill.get("evaluation_id") in certified_evaluations):
            px, qty = _positive(fill.get("entry_price")), _positive(fill.get("qty"))
            sl = _positive(fill.get("stop_price"))
            if px and qty and qty.is_integer() and fill.get("trade_key") and order.order_key and order.signal_date < session:
                body = (f"PAPER BUY RECORDED | {order.symbol} ({order.strategy_id})\n"
                        f"Session {session} • confirmed in EOD evaluation\n"
                        f"Model fill {_money(px)} | Qty {int(qty)} | SL {_money(sl) if sl else 'none'}\n"
                        f"{_target_line(fill.get('entry_price'),fill.get('stop_price'))}\n"
                        f"{time_exit_text(order.holding_days_target,fill.get('stop_price'))}")
                signal = _signal(study_id, order.strategy_id, order.symbol, order.signal_date, session, "BUY", body, evaluation_id)
                signal["payload"].update(order_key=order.order_key, trade_key=fill["trade_key"])
                signals.append(signal)
        outcome = value.get("outcome")
        if (isinstance(outcome, dict) and outcome.get("status") in ("SKIPPED", "CANCELLED", "UNRESOLVED")
                and order.status == outcome.get("status") and outcome.get("reason")
                and outcome.get("session_date") == str(session) and outcome.get("data_through_date") == str(session)
                and outcome.get("recorded_at") and outcome.get("evaluation_id") in certified_evaluations):
            kind = outcome["status"]
            label = "NOT VERIFIED" if kind == "UNRESOLVED" else kind
            body = (f"PAPER SETUP {label} | {order.symbol} ({order.strategy_id})\n"
                    f"Session {session} • EOD outcome\nReason: {setup_reason_text(outcome['reason'])}")
            signal = _signal(study_id, order.strategy_id, order.symbol, order.signal_date, session, kind, body, evaluation_id)
            signal["payload"]["order_key"] = order.order_key
            signals.append(signal)

    exits = (db.query(LabPaperTrade).filter(
        LabPaperTrade.study_id == study_id, LabPaperTrade.side == "SELL",
        LabPaperTrade.exec_date == session, LabPaperTrade.data_through_date == session,
        LabPaperTrade.strategy_id.in_(sorted(required)),
    ).order_by(LabPaperTrade.strategy_id, LabPaperTrade.symbol, LabPaperTrade.id).all())
    for trade in exits:
        price, qty = _positive(trade.fill_price), _positive(trade.qty)
        if not (price and qty and qty.is_integer() and trade.symbol and trade.trade_key and trade.signal_date):
            continue
        body = (f"PAPER EXIT RECORDED | {trade.symbol} ({trade.strategy_id})\n"
                f"Session {session} • model fill {_money(price)} | Qty {int(qty)}\n"
                f"Reason: {str(trade.exit_reason or 'exit')[:80]}")
        net = _finite(trade.net_pnl)
        if net is not None:
            body += f"\nRealized paper net P&L: {'+' if net>=0 else '−'}{_money(abs(net))}"
        signal = _signal(study_id, trade.strategy_id, trade.symbol, trade.signal_date, session, "EXIT", body, evaluation_id)
        signal["payload"]["trade_key"] = trade.trade_key
        signals.append(signal)

    if not signals:
        db.rollback()
        return _report("NO_SIGNALS", "NO_CURRENT_SESSION_SIGNALS")
    titles = {s["title"] for s in signals}
    already = {r[0] for r in db.query(Alert.title).filter(Alert.type == _ALERT_TYPE, Alert.title.in_(sorted(titles))).all()}
    claims = []
    duplicate_count = 0
    for signal in signals:
        if signal["title"] in already:
            duplicate_count += 1
            continue
        already.add(signal["title"])
        row = Alert(type=_ALERT_TYPE, symbol=signal["symbol"], market=_MARKET,
                    title=signal["title"], body=signal["body"], payload_json=json.dumps(signal["payload"]),
                    delivered_telegram=False, acknowledged=False, retry_count=0)
        db.add(row)
        claims.append((row, signal["body"], signal["payload"]))
    if not claims:
        db.rollback()
        return _report("DEDUPLICATED", "ALREADY_CLAIMED", duplicates=duplicate_count)
    db.flush()
    # Read IDs before commit, after which SQLAlchemy may expire these objects.
    claimed = [(row.id, body, payload) for row, body, payload in claims]
    db.commit()

    # Bundle signals from this study into bounded messages rather than sending
    # a separate chat ping for each symbol. Each component still has a durable
    # per-signal claim, including when a session is re-evaluated.
    header = (f"<b>Strategy Lab | PAPER ONLY</b>\nStudy: {html.escape(study_name)}\n"
              f"NSE EOD: {session} | No live broker order.\n\n")
    groups = []
    group, size = [], len(header)
    for claim in claimed:
        block = html.escape(claim[1])
        if group and size + len(block) + 2 > _MAX_MESSAGE:
            groups.append(group)
            group, size = [], len(header)
        group.append(claim)
        size += len(block) + 2
    if group:
        groups.append(group)

    delivered_count = 0
    for batch in groups:
        message = header + "\n\n".join(html.escape(c[1]) for c in batch)
        sent = False
        try:
            if _enabled():
                # No retry on unknown/failed delivery. An HTTP timeout can mean
                # Telegram delivered the message, so retrying could duplicate it.
                sent = bool(telegram_notifier.send_message(message))
        except Exception as exc:
            logger.warning("Lab Telegram delivery unconfirmed (%s)", type(exc).__name__)
        if sent:
            delivered_count += len(batch)
        try:
            by_id = {item[0]: item[2] for item in batch}
            for row in db.query(Alert).filter(Alert.id.in_(list(by_id))).all():
                row.delivered_telegram = sent
                row.payload_json = json.dumps({**by_id[row.id], "delivery_status": "DELIVERED" if sent else "UNCONFIRMED"})
            db.commit()
        except Exception as exc:
            # The claim was already committed, so even an audit-write failure
            # cannot trigger a duplicate message on the next run.
            db.rollback()
            logger.warning("Lab Telegram delivery audit update failed (%s)", type(exc).__name__)
    status = "DELIVERED" if delivered_count == len(claimed) else ("PARTIAL" if delivered_count else "UNCONFIRMED")
    return _report(status, claimed=len(claimed), delivered=delivered_count, duplicates=duplicate_count)


def deliver_persisted_lab_signals(db, study_id: str, evaluation_id: str, *, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Best-effort delivery after COMMIT; never alters evaluation success status."""
    try:
        return _deliver_persisted_lab_signals(db, study_id, evaluation_id, now or _now_utc())
    except Exception as exc:
        db.rollback()
        logger.warning("Lab paper signal delivery failed closed (%s)", type(exc).__name__)
        return _report("ERROR", "DELIVERY_LEDGER_OR_QUERY_FAILED")
