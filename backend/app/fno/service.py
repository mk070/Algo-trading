"""Durable, isolated virtual F&O research accounts. No order placement or live execution.

Versioned SettingKV state row is locked by transaction; each event has its own deterministic
key. A new signal cannot fill until another genuine executable quote is observed. Incomplete
market data never invents a fill, including near the closing cutoff. Telegram is outbound
paper-only and a committed notification attempt is never retried after an uncertain send.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import logging
import math
import re
import time
import uuid
from threading import Lock
from typing import Any, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import Alert, SettingKV
from app.settings import settings
from app.notify.telegram import telegram_notifier
from app.notify.signal_delivery import paper_alerts_enabled
from app.notify.web_push import ready as push_ready, request_awake_drain
from app.virtual_capital import VIRTUAL_CAPITAL_INR
from app.fno.strategy_rules import (BASE_STRATEGIES, MAX_STRATEGIES, VARIANT_ID, default_parameters,
                                    template_catalog, validate_name, validate_parameters)
from app.fno.engine import (
    VERSION, STRATEGIES, IST, UTC, MAX_PREMIUM_RISK, ENTRY_CUTOFF, CLOSE_CUTOFF, MARKET_CLOSE, MAX_QUOTE_AGE_SECONDS,
    HOLD_MINUTES, PENDING_MINUTES, STOP_FRACTION, FEE_SOURCE, FEE_MODEL_DATE,
    aware_time, regular_market_open, evaluate_snapshot, snapshot_has_observed_market,
    validate_contract, executable_price, option_fees, size_one_lot,
)

logger = logging.getLogger(__name__)
STATE_KEY = "fno_paper:v1:state"
EVENT_PREFIX = "fno_paper:v1:event:"
NOTIFY_KINDS = {"SIGNAL", "ENTRY", "EXIT", "REVIEW_REQUIRED"}
_run_lock = Lock()


def _enabled() -> bool:
    return bool(getattr(settings, "fno_paper_enabled", False))


def _telegram_enabled() -> bool:
    return bool(_enabled() and getattr(settings, "fno_telegram_enabled", False) and getattr(settings, "alerts_enabled", False))


def _config() -> dict:
    return {"enabled": _enabled(), "telegram_enabled": _telegram_enabled(), "paper_only": True,
            "virtual_capital_per_strategy": VIRTUAL_CAPITAL_INR, "max_premium_risk": MAX_PREMIUM_RISK,
            "entry_cutoff_ist": ENTRY_CUTOFF.isoformat(timespec="minutes"), "close_cutoff_ist": CLOSE_CUTOFF.isoformat(timespec="minutes"),
            "hold_minutes": HOLD_MINUTES, "pending_minutes": PENDING_MINUTES, "stop_fraction": STOP_FRACTION,
            "fee_model_verified_on": FEE_MODEL_DATE, "fee_source": FEE_SOURCE,
            "disclaimer": "Long-option research simulation only; no broker orders, no overnight execution, no profit claim."}


def _account(sid: str, name: str, initialized: bool, *, template: Optional[str] = None,
             parameters: Optional[dict] = None, enabled: bool = True) -> dict:
    capital = VIRTUAL_CAPITAL_INR if initialized else None
    template = template or BASE_STRATEGIES[sid][1]
    params = default_parameters(template) if parameters is None else validate_parameters(template, parameters)
    return {"strategy_id": sid, "strategy_name": name, "initial_capital": VIRTUAL_CAPITAL_INR,
            "template": template, "parameters": params, "revision": 1, "enabled": enabled, "cash": capital, "equity": capital, "worst_case_equity": capital, "realized_pnl": 0.0 if initialized else None,
            "open_position": None, "pending_signal": None, "last_status": "NO_SIGNAL" if initialized else "NOT_STARTED",
            "last_reason": "No candidate observed", "candidate_session": None}


def _initial_state() -> dict:
    return {"version": VERSION, "initialized": True, "accounts": {sid: _account(sid, name, True) for sid, name in STRATEGIES.items()},
            "last_observation": None, "candidates": []}


def _json(data: dict) -> str:
    return json.dumps(data, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _decode(row: SettingKV) -> dict:
    payload = json.loads(row.value_json)
    if not isinstance(payload, dict):
        raise ValueError("Invalid versioned F&O paper state")
    return payload


def _state(row: Optional[SettingKV]) -> Optional[dict]:
    if row is None:
        return None
    data = _decode(row)
    accounts = data.get("accounts")
    if (data.get("version") != VERSION or not isinstance(accounts, dict)
            or not set(STRATEGIES).issubset(accounts) or len(accounts) > MAX_STRATEGIES):
        raise ValueError("Unsupported F&O paper state version")
    for sid, account in accounts.items():
        if not isinstance(account, dict) or account.get("strategy_id") != sid:
            raise ValueError("Invalid F&O strategy identity")
        if sid in BASE_STRATEGIES:
            # Hydrate the pre-Lab state without changing its balance or history.
            template = BASE_STRATEGIES[sid][1]
            account.setdefault("template", template)
            account.setdefault("parameters", default_parameters(template))
            account.setdefault("revision", 1)
            account.setdefault("enabled", True)
            if account["template"] != template:
                raise ValueError("Invalid base strategy template")
        elif not VARIANT_ID.fullmatch(sid):
            raise ValueError("Invalid variant identity")
        if (type(account.get("revision")) is not int or account["revision"] < 1
                or type(account.get("enabled")) is not bool):
            raise ValueError("Invalid F&O strategy revision or state")
        account["parameters"] = validate_parameters(account.get("template"), account.get("parameters"))
        if validate_name(account.get("strategy_name")) != account["strategy_name"]:
            raise ValueError("Invalid F&O strategy name")
        if account.get("initial_capital") != VIRTUAL_CAPITAL_INR or not math.isfinite(float(account["cash"])) or account["cash"] < 0:
            raise ValueError("Invalid F&O research capital state")
    return data


def _read_state(db: Session) -> Optional[dict]:
    return _state(db.query(SettingKV).filter(SettingKV.key == STATE_KEY).first())


def _locked_state(db: Session) -> tuple[SettingKV, dict]:
    # Serialize creation as well as updates; a SELECT-only lock cannot protect
    # a missing row under concurrent workers. No new schema/migration needed.
    dialect = db.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
    if insert is None:
        raise RuntimeError("Unsupported F&O storage dialect")
    db.execute(insert(SettingKV).values(key=STATE_KEY, value_json=_json(_initial_state()), updated_at=dt.datetime.now(UTC))
               .on_conflict_do_nothing(index_elements=["key"]))
    row = db.query(SettingKV).filter(SettingKV.key == STATE_KEY).with_for_update().populate_existing().one()
    return row, _state(row)


def _recent_events(db: Session, limit: int = 50) -> list:
    rows = (db.query(SettingKV).filter(SettingKV.key.like(EVENT_PREFIX + "%"))
            .order_by(SettingKV.updated_at.desc()).limit(max(1, min(limit, 100))).all())
    return sorted((_decode(row) for row in rows), key=lambda event: event.get("observed_at", ""), reverse=True)


def _response(data: Optional[dict], events: list, now: dt.datetime, *, status: Optional[str] = None, reason: Optional[str] = None, storage_available: bool = True) -> dict:
    enabled = _enabled()
    accounts = list((data or {}).get("accounts", {}).values()) if data else [_account(sid, name, False) for sid, name in STRATEGIES.items()]
    for acc in accounts:
        acc.setdefault("enabled", True)
    # GET is read-only: derive stale/overnight display without mutating the ledger.
    day = now.astimezone(IST).date().isoformat()
    local_time = now.astimezone(IST).time()
    review = False
    for acc in accounts:
        pos = acc.get("open_position")
        if pos:
            mark = pos.get("last_mark_at")
            if (pos.get("session_date") != day or local_time >= MARKET_CLOSE or
                    pos.get("status") == "UNRESOLVED_EXIT"):
                acc["equity"] = None
                acc["last_status"] = "REVIEW_REQUIRED"
                acc["last_reason"] = "No observed same-session exit; virtual position unresolved, no overnight fill fabricated"
                review = True
            elif not mark or not 0 <= (now - aware_time(mark)).total_seconds() <= MAX_QUOTE_AGE_SECONDS:
                acc["equity"] = None
            if pos.get("status") == "EXIT_PENDING":
                review = True
                acc["equity"] = None
    observation = (data or {}).get("last_observation") or {}
    final_status = status or ("REVIEW_REQUIRED" if review else observation.get("status", "NOT_STARTED"))
    if not enabled and status is None and not review:
        final_status = "DISABLED"
    return {"version": VERSION, "initialized": bool(data), "status": final_status,
            "reason": reason or ("Virtual position unresolved; no new entry" if review else observation.get("reason", "No observation has been persisted")),
            "as_of": observation.get("as_of"), "last_run_at": observation.get("observed_at"),
            "market_open": observation.get("market_open"), "provider_market_open": observation.get("market_open"),
            "calendar_open": regular_market_open(now), "source": observation.get("source"),
            "candles_source": observation.get("candles_source"), "secondary": observation.get("secondary"),
            "storage_available": storage_available, "underlying": "NIFTY", "spot": observation.get("spot"),
            "candidates": (data or {}).get("candidates", []), "accounts": accounts, "strategy_accounts": accounts,
            "events": events, "recent_events": events, "settings": _config(), "paper_only": True}


def _snapshot_provenance(snapshot: dict) -> dict:
    """Only bounded, non-sensitive market-source status may enter the ledger."""
    candles_source = snapshot.get("candles_source") if isinstance(snapshot, dict) else None
    candles_source = candles_source if candles_source in ("upstox", "angelone") else None
    secondary = snapshot.get("secondary") if isinstance(snapshot, dict) else None
    clean = None
    allowed = {"DISABLED", "NOT_APPLICABLE", "PENDING", "UNAVAILABLE", "IDENTITY_MISMATCH",
               "STALE_DATA", "NOT_SIMULTANEOUS", "VERIFIED", "DIVERGENT_QUOTES"}
    if isinstance(secondary, dict) and secondary.get("source") == "angelone" and isinstance(secondary.get("status"), str) and secondary["status"] in allowed:
        reason = secondary.get("reason")
        # Fixed provider reason codes only, no arbitrary exception text or headers.
        if not isinstance(reason, str) or not re.fullmatch(r"[A-Z0-9_]{1,100}", reason):
            reason = "ANGELONE_DIAGNOSTIC_STATUS"
        clean = {"source": "angelone", "status": secondary["status"], "reason": reason}
        try:
            stamp = dt.datetime.fromisoformat(str(secondary.get("as_of")))
            if stamp.tzinfo is not None and stamp.utcoffset() is not None:
                clean["as_of"] = stamp.astimezone(UTC).isoformat()
        except (ValueError, TypeError):
            pass
        for field in ("identity_matches", "fresh_quotes", "compared_quotes"):
            v = secondary.get(field)
            clean[field] = v if type(v) is int and 0 <= v <= 22 else 0
        value = secondary.get("max_mid_difference_pct")
        clean["max_mid_difference_pct"] = value if type(value) in (int,float) and math.isfinite(value) and 0 <= value <= 10000 else None
        clean["historical_observation"] = secondary.get("historical_observation") is True
    return {"candles_source": candles_source, "secondary": clean}


def get_paper_status(db: Session, now: Any = None) -> dict:
    """Read-only, no account initialization, market-data call, or notification."""
    at = aware_time(now)
    try:
        return _response(_read_state(db), _recent_events(db), at)
    except Exception as e:
        db.rollback()
        logger.warning("F&O state unavailable (%s)", type(e).__name__)
        return _response(None, [], at, status="DATA_UNAVAILABLE", reason="Paper state storage not ready; no account or trade created", storage_available=False)


class LabConflict(ValueError):
    """A valid configuration action conflicts with current paper state."""


def _strategy_view(account: dict) -> dict:
    return {"strategy_id": account["strategy_id"], "name": account["strategy_name"],
            "template": account["template"], "enabled": account["enabled"],
            "parameters": dict(account["parameters"]), "revision": account["revision"],
            "initial_capital": VIRTUAL_CAPITAL_INR, "has_open_position": bool(account.get("open_position")),
            "has_pending_signal": bool(account.get("pending_signal"))}


def _definitions(state: Optional[dict]) -> list[dict]:
    accounts = state["accounts"] if state is not None else _initial_state()["accounts"]
    # Preserve the established default strategy ordering, then stable variant IDs.
    ids = [*STRATEGIES, *sorted(set(accounts) - set(STRATEGIES))]
    return [_strategy_view(accounts[sid]) for sid in ids]


def strategy_definitions(db: Session) -> list[dict]:
    """Read saved rules (including paused variants), without initializing storage."""
    return _definitions(_read_state(db))


def list_lab_strategies(db: Session) -> dict:
    return {"strategies": strategy_definitions(db), "templates": template_catalog(),
            "max_strategies": MAX_STRATEGIES, "paper_only": True}


def create_lab_strategy(db: Session, name: str, template: str, parameters: dict) -> dict:
    name = validate_name(name)
    params = validate_parameters(template, parameters)
    try:
        row, state = _locked_state(db)
        if len(state["accounts"]) >= MAX_STRATEGIES:
            raise LabConflict(f"Maximum {MAX_STRATEGIES} independent paper strategies.")
        sid = "NIFTY_CUSTOM_" + uuid.uuid4().hex
        account = _account(sid, name, True, template=template, parameters=params, enabled=False)
        account.update(last_status="PAUSED", last_reason="New template variant; activate to observe paper signals")
        state["accounts"][sid] = account
        row.value_json = _json(state)
        row.updated_at = aware_time()
        db.commit()
        return _strategy_view(account)
    except Exception:
        db.rollback()
        raise


def update_lab_strategy(db: Session, sid: str, *, name: Optional[str] = None,
                        parameters: Optional[dict] = None) -> dict:
    if name is None and parameters is None:
        raise ValueError("Supply a name and/or rule parameters.")
    try:
        row, state = _locked_state(db)
        account = state["accounts"].get(sid)
        if account is None:
            raise KeyError(sid)
        if account["enabled"] or account.get("open_position") or account.get("pending_signal"):
            raise LabConflict("Pause the strategy and resolve any open position or pending signal before editing.")
        new_name = account["strategy_name"] if name is None else validate_name(name)
        new_params = account["parameters"] if parameters is None else validate_parameters(account["template"], parameters)
        if new_name != account["strategy_name"] or new_params != account["parameters"]:
            account.update(strategy_name=new_name, parameters=new_params, revision=account["revision"] + 1,
                           last_status="PAUSED", last_reason="Configuration updated; activate to observe the new revision")
            # Previous events/positions remain in their recorded revision and one candidate per day remains enforced.
            state["candidates"] = [c for c in state["candidates"] if c.get("strategy_id") != sid]
            row.value_json = _json(state)
            row.updated_at = aware_time()
        db.commit()
        return _strategy_view(account)
    except Exception:
        db.rollback()
        raise


def configure_strategy(db: Session, sid: str, enabled: bool) -> dict:
    """Activate/pause a reviewed rule without resetting virtual balance or history."""
    try:
        row, state = _locked_state(db)
        account = state["accounts"].get(sid)
        if account is None:
            raise KeyError(sid)
        if not enabled and (account.get("open_position") or account.get("pending_signal")):
            raise LabConflict("Cannot pause a strategy while its simulated position or signal is open.")
        account["enabled"] = enabled
        if not enabled:
            account.update(last_status="PAUSED", last_reason="Paused by owner; no new signals")
            state["candidates"] = [c for c in state["candidates"] if c.get("strategy_id") != sid]
        elif account.get("last_status") == "PAUSED":
            account.update(last_status="NO_SIGNAL", last_reason="Enabled; awaiting next market observation")
        row.value_json = _json(state)
        row.updated_at = aware_time()
        db.commit()
        return {"strategy_id": sid, "enabled": enabled}
    except Exception:
        db.rollback()
        raise


def _event_id(strategy: str, kind: str, signal_key: str) -> str:
    return hashlib.sha256(f"{VERSION}|{strategy}|{kind}|{signal_key}".encode()).hexdigest()


def _event_body(event: dict) -> str:
    """Display the existing paper event, never promote a signal into a fill."""
    contract = event.get("contract") or {}
    kind = event["event_type"]
    label = f"NIFTY {contract.get('strike', '')} {contract.get('option_type', '')} {contract.get('expiry', '')}".strip()
    status = {
        "SIGNAL": "\U0001f7e1 WATCH ONLY | Awaiting paper entry quote",
        "ENTRY": "\U0001f7e2 PAPER BUY RECORDED",
        "EXIT": "\U0001f535 PAPER EXIT RECORDED",
        "REVIEW_REQUIRED": "\u26a0 REVIEW REQUIRED | No verified exit",
        "CANCEL": "\u26aa SETUP CANCELLED",
        "REJECTED": "\u26aa SETUP REJECTED",
    }.get(kind, kind)
    strategy = str(event.get("strategy_name") or event["strategy_id"])
    lines = ["<b>\U0001f4ca NitiArc | F&amp;O PAPER RESEARCH ONLY</b>",
             f"<b>{html.escape(status)}</b>",
             f"<b>{html.escape(label)}</b>",
             f"<i>{html.escape(strategy)} ({html.escape(str(event['strategy_id']))})</i>"]
    if event.get("observed_at"):
        lines.append("Observed: " + aware_time(event["observed_at"]).astimezone(IST).strftime("%d %b %Y %H:%M IST"))
    if event.get("quantity") and event.get("price") is not None:
        price_label = "Estimated premium (not filled)" if kind in ("SIGNAL", "REJECTED") else "Simulated fill"
        lines.append(f"{price_label}: \u20b9{float(event['price']):,.2f} | Qty {int(event['quantity'])} option units")
    if kind == "ENTRY" and event.get("stop_price") is not None:
        lines.append(f"Model stop: \u20b9{float(event['stop_price']):,.2f}")
    if kind == "ENTRY" and event.get("planned_exit_at"):
        lines.append("Planned time exit: " + aware_time(event["planned_exit_at"]).astimezone(IST).strftime("%H:%M IST"))
    if event.get("total_risk") is not None:
        lines.append(f"Full premium + fees at risk: \u20b9{float(event['total_risk']):,.2f} | Virtual capital \u20b920,000")
    if event.get("net_pnl") is not None:
        lines.append(f"Simulated net P&amp;L after fees: \u20b9{float(event['net_pnl']):,.2f}")
    lines.extend(["", html.escape(str(event.get("reason", ""))),
                  "<i>No real order placed. No instruction to place a broker order.</i>"])
    if settings.is_production:
        lines.append('<a href="https://algo-trading-xi-opal.vercel.app/fno-signals">Open F&amp;O paper signals</a>')
    return "\n".join(lines)


def _record_event(db: Session, event: dict) -> Optional[dict]:
    key = EVENT_PREFIX + event["event_id"]
    if db.query(SettingKV.key).filter(SettingKV.key == key).first() is not None:
        return None
    event = dict(event)
    event["telegram_status"] = "PENDING" if event["event_type"] in NOTIFY_KINDS and _telegram_enabled() and paper_alerts_enabled(db) else "DISABLED_OR_NOT_APPLICABLE"
    push_eligible = bool(event["event_type"] in NOTIFY_KINDS and push_ready() and paper_alerts_enabled(db))
    if event["telegram_status"] == "PENDING" or push_eligible:
        alert_payload = {**event, "push_eligible": True} if push_eligible else event
        alert = Alert(ts=aware_time(event["observed_at"]), type="FNO_PAPER_" + event["event_type"], symbol="NIFTY", market="IN",
                      title=f"F&O paper {event['event_type']} {event['event_id'][:12]}", body=_event_body(event),
                      payload_json=_json(alert_payload), delivered_telegram=False, acknowledged=True, retry_count=0)
        db.add(alert)
        db.flush()
        event["alert_id"] = alert.id
    db.add(SettingKV(key=key, value_json=_json(event), updated_at=aware_time(event["observed_at"])))
    db.flush()
    if push_eligible:
        db.info["fno_push_wake"] = True
    return event


def _wake_push_after_commit(db):
    if db.info.pop("fno_push_wake", False):
        request_awake_drain()


def _event(db: Session, account: dict, kind: str, key: str, now: dt.datetime, session: str, **details) -> Optional[dict]:
    event = {"event_id": _event_id(account["strategy_id"], kind, key), "event_type": kind,
             "strategy_id": account["strategy_id"], "strategy_name": account["strategy_name"],
             "strategy_revision": account.get("revision", 1), "strategy_template": account.get("template"),
             "strategy_parameters": dict(account.get("parameters", {})),
             "session_date": session, "observed_at": now.isoformat(), "signal_key": key, **details}
    return _record_event(db, event)


def _contract(snapshot: dict, instrument_key: str) -> Optional[dict]:
    matches = [c for c in (snapshot.get("contracts") or []) if isinstance(c, dict) and c.get("instrument_key") == instrument_key]
    return matches[0] if len(matches) == 1 else None


def _same_contract(a: dict, b: dict) -> bool:
    return all(a.get(field) == b.get(field) for field in ("instrument_key", "expiry", "strike", "option_type", "lot_size", "tick_size"))


def _cancel_pending(db: Session, account: dict, now: dt.datetime, reason: str):
    pending = account["pending_signal"]
    _event(db, account, "CANCEL", pending["signal_key"], now, pending["session_date"],
           reason=reason, contract=pending["contract"], quantity=pending["quantity"])
    account["pending_signal"] = None
    account["last_status"] = "CANCELLED"
    account["last_reason"] = reason


def _process_pending(db: Session, acc: dict, snapshot: dict, verdict: dict, now: dt.datetime):
    pending = acc["pending_signal"]
    session = now.astimezone(IST).date().isoformat()
    if pending["session_date"] != session or now >= aware_time(pending["expires_at"]) or now.astimezone(IST).time() >= ENTRY_CUTOFF:
        _cancel_pending(db, acc, now, "Signal expired / entry cutoff; no invented or overnight fill")
        return
    if verdict["status"] != "READY" or not snapshot_has_observed_market(snapshot, now):
        acc.update(last_status="WAITING_ENTRY_QUOTE", last_reason="No complete fresh market observation for entry")
        return
    raw = _contract(snapshot, pending["contract"]["instrument_key"])
    fresh, reason = validate_contract(raw, now, for_entry=True, quantity=pending["quantity"])
    if fresh is None:
        acc.update(last_status="WAITING_ENTRY_QUOTE", last_reason=reason)
        return
    if not _same_contract(fresh, pending["contract"]):
        _cancel_pending(db, acc, now, "Contract metadata changed; no substitution")
        return
    # Not even a later HTTP response containing the same bid/ask timestamp is a new executable observation.
    if now <= aware_time(pending["created_at"]) or aware_time(fresh["quote_timestamp"]) <= aware_time(pending["created_at"]):
        acc.update(last_status="WAITING_ENTRY_QUOTE", last_reason="Wait for a genuinely later quote than the signal observation")
        return
    sized = size_one_lot(fresh, acc["cash"])
    if sized["status"] != "SIGNAL" or sized["quantity"] != pending["quantity"]:
        _cancel_pending(db, acc, now, "Next observed ask no longer fits the whole-lot virtual risk cap")
        return
    qty, entry, fee = sized["quantity"], sized["estimated_entry"], sized["estimated_buy_fee"]
    entry_cost = round(entry * qty + fee, 2)
    planned = min(now + dt.timedelta(minutes=HOLD_MINUTES), dt.datetime.combine(now.astimezone(IST).date(), CLOSE_CUTOFF, IST).astimezone(UTC))
    position = {"signal_key": pending["signal_key"], "session_date": session, "contract": fresh, "quantity": qty,
                "entry_price": entry, "entry_fees": fee, "entry_cost": entry_cost, "total_risk": sized["total_risk"],
                "entered_at": now.isoformat(), "entry_quote_at": fresh["quote_timestamp"], "planned_exit_at": planned.isoformat(),
                "stop_price": entry * (1 - STOP_FRACTION), "target_price": None,
                "status": "OPEN", "last_mark_price": None, "last_mark_at": None}
    acc["cash"] = round(acc["cash"] - entry_cost, 2)
    acc.update(open_position=position, pending_signal=None, last_status="OPEN", last_reason="Virtual one-lot entry on later executable ask")
    _mark(acc, fresh)
    _event(db, acc, "ENTRY", pending["signal_key"], now, session, reason=acc["last_reason"], contract=fresh, quantity=qty,
           price=entry, fees=fee, total_risk=sized["total_risk"], quote_timestamp=fresh["quote_timestamp"],
           planned_exit_at=planned.isoformat(), stop_price=position["stop_price"], target_price=None)


def _mark(acc: dict, quote: dict):
    pos = acc["open_position"]
    price = executable_price(quote["bid"], quote["tick_size"], "SELL")
    fee = option_fees(price, pos["quantity"], "SELL")
    pos.update(last_mark_price=price, last_mark_at=quote["quote_timestamp"])
    acc["equity"] = round(acc["cash"] + price * pos["quantity"] - fee, 2)
    # Premium and buy fee were already deducted; reserve estimated sell fee in the lower-bound display.
    acc["worst_case_equity"] = round(acc["cash"] - fee, 2)


def _review(db: Session, acc: dict, now: dt.datetime, reason: str, unresolved: bool):
    pos = acc["open_position"]
    pos["status"] = "UNRESOLVED_EXIT" if unresolved else "EXIT_PENDING"
    acc.update(equity=None, last_status="REVIEW_REQUIRED", last_reason=reason)
    _event(db, acc, "REVIEW_REQUIRED", pos["signal_key"], now, pos["session_date"],
           reason=reason, contract=pos["contract"], quantity=pos["quantity"], total_risk=pos["total_risk"])


def _process_open(db: Session, acc: dict, snapshot: dict, now: dt.datetime):
    pos = acc["open_position"]
    session = now.astimezone(IST).date().isoformat()
    if pos["session_date"] != session or not regular_market_open(now):
        _review(db, acc, now, "Same-session exit unavailable; unresolved virtual position, never an overnight fill", True)
        return
    planned = aware_time(pos["planned_exit_at"])
    due = now >= planned or now.astimezone(IST).time() >= CLOSE_CUTOFF
    raw = _contract(snapshot, pos["contract"]["instrument_key"])
    quote, reason = validate_contract(raw, now, for_entry=False, quantity=pos["quantity"]) if snapshot_has_observed_market(snapshot, now) else (None, "NO_OBSERVED_OPEN_MARKET")
    if quote is None or not _same_contract(quote, pos["contract"]):
        acc["equity"] = None
        acc.update(last_status="EXIT_QUOTE_MISSING" if due else "MARK_UNAVAILABLE", last_reason=reason if quote is None else "Contract metadata changed")
        if due:
            _review(db, acc, now, "Exit due but no fresh executable bid; no fabricated fill. Full premium remains at risk.", False)
        return
    quote_time = aware_time(quote["quote_timestamp"])
    # A delayed or conflicting repeated book must not overwrite a newer mark
    # or create a retrospective stop after a more recent observation.
    last_mark_at = pos.get("last_mark_at")
    if last_mark_at and quote_time <= aware_time(last_mark_at):
        if due and quote_time < planned:
            _review(db, acc, now, "Time exit due; waiting for a genuinely newer executable bid", False)
        return
    price = executable_price(quote["bid"], quote["tick_size"], "SELL")
    _mark(acc, quote)
    acc.update(last_status="OPEN", last_reason="Fresh executable bid mark; virtual position open")
    # A bid quoted before the position existed cannot exit it. Time exits require a quote at/after the due time.
    if quote_time <= aware_time(pos["entered_at"]):
        if due:
            _review(db, acc, now, "Exit due; waiting for a genuinely later executable bid", False)
        return
    stop = price <= pos["entry_price"] * (1 - STOP_FRACTION)
    timed = due and quote_time >= planned
    if not stop and not timed:
        if due:
            _review(db, acc, now, "Time exit due; no qualifying bid observed after cutoff", False)
        return
    exit_reason = "OBSERVED_PREMIUM_STOP" if stop else "TIME_EXIT"
    qty, fee = pos["quantity"], option_fees(price, pos["quantity"], "SELL")
    proceeds = round(price * qty - fee, 2)
    net = round(proceeds - pos["entry_cost"], 2)
    acc["cash"] = round(acc["cash"] + proceeds, 2)
    acc["realized_pnl"] = round(acc["realized_pnl"] + net, 2)
    acc.update(equity=acc["cash"], worst_case_equity=acc["cash"], open_position=None,
               last_status="CLOSED", last_reason=f"Virtual exit on observed executable bid: {exit_reason}")
    _event(db, acc, "EXIT", pos["signal_key"], now, session, reason=exit_reason, contract=quote, quantity=qty,
           price=price, fees=fee, total_fees=round(pos["entry_fees"] + fee, 2), total_risk=pos["total_risk"], net_pnl=net,
           quote_timestamp=quote["quote_timestamp"], entry_price=pos["entry_price"], entered_at=pos["entered_at"],
           entry_quote_at=pos.get("entry_quote_at"), planned_exit_at=pos.get("planned_exit_at"),
           stop_price=pos.get("stop_price"), target_price=None)


def _new_candidate(db: Session, acc: dict, candidate: dict, now: dt.datetime):
    session = now.astimezone(IST).date().isoformat()
    if acc.get("candidate_session") == session:
        return
    if candidate.get("status") not in {"SIGNAL", "REJECTED"} or not candidate.get("signal_key"):
        acc.update(last_status=candidate.get("status", "NO_SIGNAL"), last_reason=candidate.get("reason"))
        return
    acc["candidate_session"] = session  # one technical candidate, even when the premium is unaffordable
    key, contract = candidate["signal_key"], candidate.get("contract")
    sized = size_one_lot(contract, acc["cash"]) if candidate["status"] == "SIGNAL" and contract else candidate
    if sized.get("status") != "SIGNAL":
        acc.update(last_status="REJECTED", last_reason=sized.get("reason"))
        _event(db, acc, "REJECTED", key, now, session, reason=sized.get("reason"), contract=contract,
               quantity=sized.get("quantity", 0), price=sized.get("estimated_entry"), fees=sized.get("estimated_cost"), total_risk=sized.get("total_risk"))
        return
    expires = min(now + dt.timedelta(minutes=PENDING_MINUTES), dt.datetime.combine(now.astimezone(IST).date(), ENTRY_CUTOFF, IST).astimezone(UTC))
    acc["pending_signal"] = {**candidate, **sized, "created_at": now.isoformat(), "expires_at": expires.isoformat(), "session_date": session}
    acc.update(last_status="PENDING_SIGNAL", last_reason="Research signal only; wait for a later observed ask before any virtual fill")
    _event(db, acc, "SIGNAL", key, now, session, reason=candidate.get("technical_reason", candidate.get("reason")), contract=contract,
           quantity=sized["quantity"], price=sized["estimated_entry"], fees=sized["estimated_cost"], total_risk=sized["total_risk"])


def _deliver_committed_events(db: Session, now: dt.datetime):
    """At-most-one outbound attempt after event commit; never resend ambiguous attempts."""
    # Only recent pending events are considered, so a restart won't spam historical signals.
    for old in _recent_events(db, limit=30):
        if old.get("telegram_status") != "PENDING":
            continue
        key = EVENT_PREFIX + old["event_id"]
        row = db.query(SettingKV).filter(SettingKV.key == key).with_for_update().populate_existing().first()
        if row is None:
            continue
        event = _decode(row)
        if event.get("telegram_status") != "PENDING":
            db.commit()
            continue
        age = (now - aware_time(event["observed_at"])).total_seconds()
        eligible = _telegram_enabled() and paper_alerts_enabled(db) and telegram_notifier.is_configured() and 0 <= age <= 300
        event["telegram_status"] = "ATTEMPTED" if eligible else "EXPIRED_OR_DISABLED"
        row.value_json = _json(event)
        row.updated_at = now
        db.commit()  # durable claim; if process dies after send, do not duplicate it
        if not eligible:
            continue
        try:
            ok = telegram_notifier.send_message(_event_body(event))
        except Exception:
            ok = False
        row = db.query(SettingKV).filter(SettingKV.key == key).with_for_update().populate_existing().one()
        event = _decode(row)
        event["telegram_status"] = "DELIVERED" if ok else "FAILED_OR_UNKNOWN"
        row.value_json = _json(event)
        row.updated_at = now
        if event.get("alert_id") is not None:
            alert = db.query(Alert).filter(Alert.id == event["alert_id"]).first()
            if alert:
                alert.delivered_telegram = bool(ok)
                alert.retry_count = 1
        db.commit()


def run_paper_signals(db: Session, snapshot: Optional[dict] = None, now: Any = None, *, scheduled_slot=None, followup_lineage=()) -> dict:
    """One read-only observation -> deterministic persisted paper events; no broker orders."""
    at = aware_time(now)
    if not _enabled():
        current = get_paper_status(db, at)
        current.update(status="DISABLED", reason="FNO_PAPER_ENABLED is false")
        return current
    if not _run_lock.acquire(blocking=False):
        current = get_paper_status(db, at)
        current.update(status="ALREADY_RUNNING", reason="Another F&O paper observation is running")
        return current
    try:
        existing = _read_state(db)
        followup = scheduled_slot is not None and scheduled_slot.phase == "followup"
        if scheduled_slot is not None:
            from app.fno.scheduler_claim import strategy_hash
            if snapshot is not None or not scheduled_slot.permitted(at) or strategy_hash(_definitions(existing)) != scheduled_slot.config_hash:
                db.rollback()
                return _response(existing, [], at, status="SLOT_REJECTED", reason="Signed slot expired or saved rules changed")
        if not regular_market_open(at):
            return _response(existing, _recent_events(db), at, status="MARKET_CLOSED", reason="No regular NSE market observation outside session")
        if followup:
            from app.fno.scheduler_claim import matching_pending
            if not any(matching_pending(acc, followup_lineage, at) for acc in (existing or {}).get("accounts", {}).values()):
                db.rollback()
                return _response(existing, [], at, status="FOLLOWUP_NO_PENDING", reason="No original timely pending signal")
            # Release read transaction during provider I/O; actual identity
            # and rules will be rechecked under the persisted account lock.
            db.commit()
        fetched = snapshot is None
        if fetched:
            from app.fno.provider import get_snapshot
            keys = set()
            for acc in (existing or {}).get("accounts", {}).values():
                for position in (acc.get("open_position"), acc.get("pending_signal")):
                    if position:
                        keys.add(position["contract"]["instrument_key"])
            if followup:
                keys = {a["pending_signal"]["contract"]["instrument_key"] for a in (existing or {}).get("accounts", {}).values()
                        if matching_pending(a, followup_lineage, at)}
            started = time.monotonic()
            snapshot = get_snapshot(now=at, open_contract_keys=keys)
            # Quote timestamps may be later than the request start. Use the post-fetch observation clock.
            at = at + dt.timedelta(seconds=time.monotonic() - started) if now is not None else aware_time()
        if scheduled_slot is not None and not scheduled_slot.permitted(at):
            db.rollback()
            return _response(existing, [], at, status="SLOT_REJECTED", reason="Signed slot expired during provider observation")
        row, state = _locked_state(db)
        if scheduled_slot is not None and (not scheduled_slot.permitted(aware_time())
                or strategy_hash(_definitions(state)) != scheduled_slot.config_hash):
            db.rollback()
            return _response(existing, [], at, status="SLOT_REJECTED", reason="Signed slot expired or locked rules changed")
        # Evaluate the configuration actually locked for this observation; no stale settings race.
        definitions = _definitions(state)
        verdict = evaluate_snapshot(snapshot, at, definitions=definitions)
        if followup:
            # Only exact original pending lineage under the lock. Never create
            # candidates, touch existing open risk or update the 15m archive.
            refreshed = aware_time()
            matching = [a for a in state["accounts"].values() if matching_pending(a, followup_lineage, refreshed)]
            if not matching:
                db.rollback()
                return _response(existing, [], at, status="FOLLOWUP_NO_PENDING", reason="Original pending signal changed")
            prior = _json(state)
            expiry_deadlines = [aware_time(a["pending_signal"]["expires_at"]) for a in matching]
            for acc in matching:
                _process_pending(db, acc, snapshot, verdict, at)
            if prior == _json(state):
                db.rollback()
                return _response(existing, [], at, status="FOLLOWUP_NO_CHANGE", reason="No later executable book resulted in a change")
            # All matching updates are committed atomically, or none if the
            # actual clock passes any original expiry or signed window.
            final_at = aware_time()
            if not scheduled_slot.permitted(final_at) or any(final_at >= expiry for expiry in expiry_deadlines):
                db.rollback()
                db.info.pop("fno_push_wake", None)
                return _response(existing, [], at, status="SLOT_REJECTED", reason="Follow-up expired before ledger commit")
            row.value_json = _json(state)
            row.updated_at = at
            db.commit()
            _wake_push_after_commit(db)
            try:
                _deliver_committed_events(db, at)
            except Exception:
                db.rollback()
                logger.warning("F&O committed follow-up retained; notification unavailable")
            return _response(state, _recent_events(db), at, status="FOLLOWUP_OBSERVED",
                             reason="Bounded original pending observation; no new candidate or archive")
        for acc in state["accounts"].values():
            already_candidate = acc.get("candidate_session") == verdict.get("session_date")
            candidate = next((c for c in verdict["candidates"] if c["strategy_id"] == acc["strategy_id"]), None)
            if acc.get("open_position"):
                _process_open(db, acc, snapshot, at)
            elif acc.get("pending_signal"):
                _process_pending(db, acc, snapshot, verdict, at)
            elif not acc.get("enabled", True):
                acc.update(last_status="PAUSED", last_reason="Paused by owner; no new signals")
                if candidate:
                    candidate.clear()
                    candidate.update(strategy_id=acc["strategy_id"], strategy_name=acc["strategy_name"], strategy_revision=acc["revision"], status="PAUSED", reason=acc["last_reason"])
            elif verdict["status"] == "READY":
                if candidate:
                    _new_candidate(db, acc, candidate, at)
            else:
                acc.update(last_status=verdict["status"], last_reason=verdict["reason"])
            if candidate:
                candidate["account_status"] = acc["last_status"]
                candidate["account_reason"] = acc["last_reason"]
                if already_candidate and candidate.get("signal_key"):
                    candidate["technical_status"] = candidate["status"]
                    candidate.update(status="ALREADY_RECORDED", reason="One candidate per strategy/session; inspect paper event ledger")
                elif acc["last_status"] == "REJECTED" and candidate["status"] == "SIGNAL":
                    candidate.update(status="REJECTED", reason=acc["last_reason"])
        state["last_observation"] = {k: verdict.get(k) for k in ("status", "reason", "as_of", "observed_at", "session_date", "spot", "source", "market_open")}
        state["last_observation"].update(_snapshot_provenance(snapshot))
        state["candidates"] = verdict["candidates"]
        row.value_json = _json(state)
        row.updated_at = at
        if scheduled_slot is not None and not scheduled_slot.permitted(aware_time()):
            db.rollback()
            db.info.pop("fno_push_wake", None)
            return _response(existing, [], at, status="SLOT_REJECTED", reason="Signed slot expired before ledger commit")
        db.commit()  # account/ledger/alerts atomically committed before any outbound delivery
        _wake_push_after_commit(db)
        if fetched and settings.fno_continuous_observation_enabled:
            try:
                from app.fno.continuous_observation import observer
                observer.capture_reference(snapshot, verdict, definitions, at)
            except Exception:
                logger.warning("F&O provisional range reference unavailable")
        try:
            from app.fno.archive import archive_observation
            archive_observation(db, snapshot, at)  # independent bounded sample; never affects paper fills
        except Exception:
            db.rollback()
            logger.warning("F&O sampled archive unavailable")
        try:
            _deliver_committed_events(db, at)
        except Exception as e:
            db.rollback()
            logger.warning("F&O committed ledger retained; notification attempt issue (%s)", type(e).__name__)
        return _response(state, _recent_events(db), at)
    except Exception as e:
        db.rollback()
        db.info.pop("fno_push_wake", None)
        logger.warning("F&O observation failed closed (%s)", type(e).__name__)
        return _response(None, [], at, status="DATA_UNAVAILABLE", reason="Paper observation/storage failed closed; inspect readiness before retrying", storage_available=False)
    finally:
        _run_lock.release()


def run_open_risk_observation(db: Session, *, now=None, fetch=None) -> dict:
    """Separate optional risk-only observation; never create or fill an entry.

    Uses a fresh dedicated session. Fetch outside the account row lock. The
    shared process lock and locked persisted position identity are rechecked
    before applying only the existing exit logic. No full-scan archive/candidate
    coverage is created from these observations. No broker orders are possible.
    """
    at = aware_time(now)
    if not (_enabled() and settings.fno_risk_monitor_enabled):
        return {"status": "DISABLED", "observed_positions": 0, "closed_positions": 0}
    if not regular_market_open(at):
        return {"status": "MARKET_CLOSED", "observed_positions": 0, "closed_positions": 0}
    def lineage(pos):
        return (pos["signal_key"], pos["session_date"], pos["entered_at"],
                pos["contract"]["instrument_key"])
    try:
        before = _read_state(db)
        expected = {sid: lineage(a["open_position"]) for sid, a in (before or {}).get("accounts", {}).items()
                    if a.get("open_position") and a["open_position"]["session_date"] == at.astimezone(IST).date().isoformat()}
        # Release the read snapshot before any I/O. Never initialize missing state.
        db.commit()
        if not expected:
            return {"status": "NO_OPEN_POSITIONS", "observed_positions": 0, "closed_positions": 0}
        if fetch is None:
            from app.fno.provider import risk_provider
            fetch = risk_provider.get_open_risk_snapshot
        started = time.monotonic()
        snapshot = fetch(sorted({x[-1] for x in expected.values()}), now=at)
        at = at + dt.timedelta(seconds=time.monotonic() - started) if now is not None else aware_time()
        if not regular_market_open(at):
            return {"status": "MARKET_CLOSED", "observed_positions": 0, "closed_positions": 0}
        if not isinstance(snapshot, dict) or snapshot.get("risk_only") is not True:
            return {"status": "RISK_BOOK_UNAVAILABLE", "observed_positions": 0, "closed_positions": 0}
        if not _run_lock.acquire(blocking=False):
            return {"status": "ENTRY_SCAN_BUSY", "observed_positions": 0, "closed_positions": 0}
        try:
            row = db.query(SettingKV).filter(SettingKV.key == STATE_KEY).with_for_update().populate_existing().first()
            state = _state(row)
            if state is None:
                db.commit()
                return {"status": "STATE_CHANGED", "observed_positions": 0, "closed_positions": 0}
            before_json = _json(state)
            observed = closed = attempted = 0
            for sid, identity in expected.items():
                acc = state["accounts"].get(sid)
                pos = acc.get("open_position") if acc else None
                if not pos or lineage(pos) != identity:
                    continue
                attempted += 1
                old_mark = pos.get("last_mark_at")
                _process_open(db, acc, snapshot, at)
                new_pos = acc.get("open_position")
                if new_pos is None:
                    closed += 1
                    observed += 1
                elif new_pos.get("last_mark_at") != old_mark:
                    observed += 1
            if before_json != _json(state):
                row.value_json = _json(state)
                row.updated_at = at
                db.commit()
                _wake_push_after_commit(db)
                try:
                    _deliver_committed_events(db, at)
                except Exception:
                    db.rollback()
                    logger.warning("Risk-only observation committed; Telegram delivery unavailable")
            else:
                db.commit()
            return {"status": "OBSERVED" if observed else "NO_NEW_EXECUTABLE_BOOK",
                    "attempted_positions": attempted, "observed_positions": observed,
                    "closed_positions": closed}
        finally:
            _run_lock.release()
    except Exception as exc:
        db.rollback()
        db.info.pop("fno_push_wake", None)
        logger.warning("Risk-only observation failed closed (%s)", type(exc).__name__)
        return {"status": "DATA_UNAVAILABLE", "observed_positions": 0, "closed_positions": 0}
