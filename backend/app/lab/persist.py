"""Strategy Lab — Paper Evaluation Persistence Layer.

Takes the result dict produced by evaluate_study() and idempotently
upserts all data into Neon PostgreSQL. All writes happen here so that
evaluate_study() remains a pure, testable function.

Idempotency guarantees:
- lab_paper_trades: insert ON CONFLICT (trade_key) DO NOTHING
- lab_paper_holdings: reconcile current open positions by strategy and symbol
- lab_paper_daily: INSERT ON CONFLICT (study_id, strategy_id, session_date) DO UPDATE SET ...
- lab_tomorrow_orders: DELETE current PENDING rows for study, then INSERT new ones
- lab_evaluations: append-only audit record

After persisting:
- Update study.kill_switch_triggered if evaluator raised it.
- Update study.updated_at.
"""

import datetime
import json
import logging
import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert

logger = logging.getLogger(__name__)

STALE_DATA_SESSION_LIMIT = 3  # sessions; block evaluation if data is older than this


def persist_evaluation_result(
    study_id: str,
    result: Dict[str, Any],
    db,
) -> str:
    """Persist evaluate_study() result to Neon DB. Returns evaluation_id (UUID).

    Incomplete data is audited without changing prior positions, trades, orders or equity.
    """
    from app.lab.models_lab import (
        LabStudy, LabPaperTrade, LabPaperHolding, LabPaperDaily,
        LabTomorrowOrder, LabEvaluation,
    )
    from app.lab.evaluator import ClosedTrade, OpenPosition

    if result.get("status") not in ("OK", "PARTIAL_STALE", "STALE_DATA"):
        raise ValueError(f"Cannot persist non-OK result: {result}")

    evaluation_id = str(uuid.uuid4())
    now = datetime.datetime.now(datetime.timezone.utc)
    data_through = result.get("data_through_date")
    if isinstance(data_through, str):
        try:
            data_through = datetime.date.fromisoformat(data_through)
        except ValueError:
            data_through = None

    closed_trades: List[ClosedTrade] = result.get("closed_trades", [])
    open_positions: List[OpenPosition] = result.get("open_positions", [])
    tomorrow_orders: Dict[str, List[Dict]] = result.get("tomorrow_orders", {})
    daily_equity: Dict[str, List[Dict]] = result.get("daily_equity", {})

    # Serialize same-study persistence: scheduler, startup and manual evaluation
    # can overlap, and reruns must not duplicate rows.
    study = db.query(LabStudy).filter(LabStudy.id == study_id).with_for_update().first()
    if result.get("status") in ("PARTIAL_STALE", "STALE_DATA"):
        db.add(LabEvaluation(
            id=evaluation_id, study_id=study_id, status=result["status"],
            started_at=now, completed_at=now, data_through_date=data_through,
            registry_hash=result.get("registry_hash"), engine_version=result.get("engine_version"),
            trade_count=0, open_count=len(open_positions), equity_row_count=0,
            error_detail=json.dumps({"reason": result.get("reason"),
                                     "stale_symbols": result.get("stale_symbols", []),
                                     "expected_session_date": result.get("expected_session_date")}),
        ))
        db.flush()
        return evaluation_id

    # Validate complete positions before reconciling persisted holdings.
    desired = {}
    for op in open_positions:
        key = (op.strategy_id, op.symbol)
        if not op.strategy_id or key in desired or op.qty <= 0:
            raise ValueError("Invalid or duplicate open position in evaluation result")
        desired[key] = op

    # ── 1. Upsert closed trades (trade_key idempotency) ───────────────────────
    for trade in closed_trades:
        trade_key = trade.trade_key
        # Check if already exists
        existing = (
            db.query(LabPaperTrade)
            .filter(LabPaperTrade.trade_key == trade_key)
            .first()
        ) if trade_key else None

        if existing is not None:
            # Already recorded — idempotent: skip
            continue

        # Preserve the exact entry that the evaluator used; a SELL row alone
        # cannot reconstruct the original entry date or full-precision price.
        audit = {
            "entry_date": str(trade.entry_date),
            "entry_price": trade.entry_price,
            "target_price": None,  # current Swing Lab strategies use a time exit
        }
        signal_ctx = json.dumps({**(trade.signal_context or {}), "paper_execution_audit": audit})
        rec = LabPaperTrade(
            study_id=study_id,
            strategy_id=trade.strategy_id,
            symbol=trade.symbol,
            side="SELL",
            qty=trade.qty,
            exec_date=trade.exit_date,
            fill_price=trade.exit_price,
            gross_turnover=trade.exit_price * trade.qty,
            costs_json=json.dumps({"total": trade.costs}),
            net_cash_delta=trade.net_pnl,
            realized_pnl=trade.net_pnl,
            r_multiple=trade.r_multiple,
            exit_reason=trade.exit_reason,
            trade_key=trade_key,
            config_hash=trade.config_hash,
            signal_date=trade.signal_date,
            stop_price=trade.stop_price,
            planned_exit_date=trade.planned_exit_date,
            gross_pnl=trade.gross_pnl,
            net_pnl=trade.net_pnl,
            reason_text=trade.reason_text,
            signal_context_json=signal_ctx,
            data_through_date=data_through,
            holding_days_target=trade.holding_days_target,
        )
        db.add(rec)

    # ── 2. Refresh open holdings (delete+replace per strategy) ───────────────
    existing_holdings = db.query(LabPaperHolding).filter(LabPaperHolding.study_id == study_id).all()
    for holding in existing_holdings:
        key = (holding.strategy_id, holding.symbol)
        position = desired.pop(key, None)
        if position is None:
            db.delete(holding)
            continue
        holding.qty = position.qty
        holding.entry_date = position.entry_date
        holding.entry_price = position.entry_price
        holding.stop_price = position.stop_price
        holding.avg_cost = position.entry_price
        holding.invested_cost = position.entry_price * position.qty
        holding.unrealized_pnl = position.unrealized_pnl
    for position in desired.values():
        db.add(LabPaperHolding(
            study_id=study_id, strategy_id=position.strategy_id, symbol=position.symbol,
            qty=position.qty, entry_date=position.entry_date, entry_price=position.entry_price,
            stop_price=position.stop_price, avg_cost=position.entry_price,
            invested_cost=position.entry_price * position.qty, unrealized_pnl=position.unrealized_pnl,
        ))

    # ── 3. Upsert daily equity rows ───────────────────────────────────────────
    for strategy_id, daily_rows in daily_equity.items():
        for row in daily_rows:
            session_date = row.get("session_date")
            if not session_date:
                continue
            # Check for existing row
            existing = (
                db.query(LabPaperDaily)
                .filter(
                    LabPaperDaily.study_id == study_id,
                    LabPaperDaily.strategy_id == strategy_id,
                    LabPaperDaily.session_date == session_date,
                )
                .first()
            )
            if existing:
                # Update in place
                existing.cash = row["cash"]
                existing.invested_value = row["invested_value"]
                existing.total_equity = row["total_equity"]
                existing.peak_equity = row["peak_equity"]
                existing.drawdown_pct = row["drawdown_pct"]
                existing.cumulative_return_pct = row["cumulative_return_pct"]
                existing.realized_pnl = row["realized_pnl"]
                existing.unrealized_pnl = row["unrealized_pnl"]
                existing.open_positions = row["open_positions"]
                existing.trades_today = row["trades_today"]
                existing.cumulative_costs = row["cumulative_costs"]
            else:
                db.add(LabPaperDaily(
                    study_id=study_id,
                    strategy_id=strategy_id,
                    session_date=session_date,
                    cash=row["cash"],
                    invested_value=row["invested_value"],
                    total_equity=row["total_equity"],
                    peak_equity=row["peak_equity"],
                    drawdown_pct=row["drawdown_pct"],
                    cumulative_return_pct=row["cumulative_return_pct"],
                    realized_pnl=row["realized_pnl"],
                    unrealized_pnl=row["unrealized_pnl"],
                    open_positions=row["open_positions"],
                    trades_today=row["trades_today"],
                    cumulative_costs=row["cumulative_costs"],
                ))

    # ── 4. Replace tomorrow orders (delete PENDING, insert new) ──────────────
    db.query(LabTomorrowOrder).filter(
        LabTomorrowOrder.study_id == study_id,
        LabTomorrowOrder.status == "PENDING",
    ).delete()

    for strategy_id, orders in tomorrow_orders.items():
        for order in orders:
            order_key = order.get("order_key", str(uuid.uuid4()))
            db.add(LabTomorrowOrder(
                order_key=order_key,
                study_id=study_id,
                strategy_id=strategy_id,
                config_hash=order.get("config_hash", ""),
                symbol=order.get("symbol", ""),
                signal_date=order.get("signal_date"),
                signal_reason=order.get("signal_reason"),
                signal_context_json=order.get("signal_context_json"),
                planned_entry=order.get("planned_entry", 0.0),
                stop_price=order.get("stop_price"),
                research_qty=order.get("research_qty"),
                practical_qty=order.get("practical_qty"),
                planned_exit_date=order.get("planned_exit_date"),
                holding_days_target=order.get("holding_days_target"),
                data_through_date=data_through,
                status="PENDING",
            ))

    # ── 5. Update study metadata ──────────────────────────────────────────────
    if study:
        study.updated_at = now
        if result.get("kill_switch_triggered"):
            study.kill_switch_triggered = True

    # ── 6. Append audit evaluation record ────────────────────────────────────
    total_closed = len(closed_trades)
    total_open = len(open_positions)
    total_daily = sum(len(rows) for rows in daily_equity.values())

    stale_syms = result.get("stale_symbols", [])
    error_detail = json.dumps({"stale_symbols": stale_syms}) if stale_syms else None

    eval_rec = LabEvaluation(
        id=evaluation_id,
        study_id=study_id,
        status="PARTIAL_STALE" if result.get("status") == "PARTIAL_STALE" else "DONE",
        started_at=now,
        completed_at=now,
        data_through_date=data_through,
        registry_hash=result.get("registry_hash"),
        engine_version=result.get("engine_version"),
        trade_count=total_closed,
        open_count=total_open,
        equity_row_count=total_daily,
        error_detail=error_detail,
        notes=json.dumps({"paper_open_execution_audit": [{
            "strategy_id": pos.strategy_id,
            "symbol": pos.symbol,
            "entry_date": str(pos.entry_date),
            "entry_price": pos.entry_price,
            "signal_date": str(pos.signal_date) if pos.signal_date else None,
            "planned_exit_date": str(pos.planned_exit_date) if pos.planned_exit_date else None,
            "reason_text": pos.reason_text,
            "target_price": None,
        } for pos in open_positions]}),
    )
    db.add(eval_rec)

    db.flush()
    logger.info(
        f"[persist] Study {study_id}: {total_closed} closed trades, "
        f"{total_open} open, {total_daily} daily rows. eval_id={evaluation_id}"
    )
    return evaluation_id
