"""Strategy Lab — Ranking Engine.

Top-5 auto-pick logic based on median net expectancy across eligible holding horizons.
Strategies must have >= 100 historical sample trades to be eligible.
This is a screening gate, not an independent out-of-sample validation.
Tie-break: half-1 vs half-2 consistency.
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MIN_TRADES_FOR_RANKING = 100
MAX_STRATEGIES_SELECTED = 5


def rank_strategies(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rank the latest result of each strategy/horizon; select one best horizon per strategy.

    The 100-trade sample gate remains unchanged. Rank by median net expectancy
    (then half consistency); do not award ranks in database/input order or
    select several horizons of the same strategy for one paper study.
    """
    # Repeated research runs can create many results for the same horizon. Use
    # current evidence rather than picking the most flattering historical run.
    latest: Dict[tuple, Dict[str, Any]] = {}
    for r in results:
        key = (r["strategy_id"], r["holding_days"])
        order = (str(r.get("created_at") or ""), int(r.get("id") or 0))
        previous = latest.get(key)
        previous_order = (str(previous.get("created_at") or ""), int(previous.get("id") or 0)) if previous else None
        if previous_order is None or order >= previous_order:
            latest[key] = r

    def eligible(r: Dict[str, Any]) -> bool:
        return bool(r.get("sample_ok", False)) and (r.get("total_trades") or 0) >= MIN_TRADES_FOR_RANKING

    def score(r: Dict[str, Any]) -> tuple:
        # A zero median is real evidence, not a missing value. Preserve it.
        exp = r.get("median_net_expectancy")
        if exp is None:
            exp = r.get("expectancy_r")
        return (-(exp if exp is not None else 0.0), -(r.get("half_consistency") or 0.0), r["strategy_id"], r["holding_days"])

    best_by_strategy: Dict[str, Dict[str, Any]] = {}
    for r in latest.values():
        sid = r["strategy_id"]
        if eligible(r) and (sid not in best_by_strategy or score(r) < score(best_by_strategy[sid])):
            best_by_strategy[sid] = r
    best = sorted(best_by_strategy.values(), key=score)
    ranks = {(r["strategy_id"], r["holding_days"]): i for i, r in enumerate(best, start=1)}

    ranked_results = []
    for key, r in latest.items():
        r2 = dict(r)
        rank = ranks.get(key)
        r2["sample_ok"] = eligible(r)
        r2["rank"] = rank
        r2["auto_selected"] = rank is not None and rank <= MAX_STRATEGIES_SELECTED
        if not r2["sample_ok"]:
            r2["ranking_note"] = f"INSUFFICIENT_SAMPLE ({r.get('total_trades', 0)} trades < {MIN_TRADES_FOR_RANKING} required)"
        elif rank is None:
            r2["ranking_note"] = "Alternate holding-day variant"
        elif r2["auto_selected"]:
            r2["ranking_note"] = f"Rank #{rank} - auto-selected"
        else:
            r2["ranking_note"] = f"Rank #{rank} - eligible but not auto-selected"
        ranked_results.append(r2)
    return ranked_results


def build_promotion_checklist(
    result: Dict[str, Any],
    paper_trades: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Returns a promotion checklist for a strategy:
    - gate_15_trades: has 15+ forward paper trades
    - gate_nonneg_expectancy: median R >= 0
    - gate_beats_random: beats random control (placeholder until random control added)
    - gate_slippage_ok: costs within assumptions
    - overall: GREEN / AMBER / RED
    - owner_can_override: always True
    """
    n = len(paper_trades)
    r_mults = [t.get("r_multiple", 0) or 0 for t in paper_trades]
    import statistics
    median_r = statistics.median(r_mults) if r_mults else 0.0
    total_costs = sum(t.get("costs", 0) or 0 for t in paper_trades)
    total_pnl = sum(t.get("net_pnl", 0) or 0 for t in paper_trades)

    gates = {
        "gate_15_trades": {
            "passed": n >= 15,
            "value": n,
            "label": f"{n} forward trades (need >= 15)",
        },
        "gate_nonneg_expectancy": {
            "passed": median_r >= 0,
            "value": round(median_r, 4),
            "label": f"Median R = {median_r:.3f} (need >= 0)",
        },
        "gate_beats_random": {
            "passed": None,  # requires random control — PENDING
            "value": None,
            "label": "Random control comparison — pending (need 15+ paper trades for each)",
        },
        "gate_slippage_ok": {
            "passed": total_pnl + total_costs > 0 if total_pnl != 0 else None,
            "value": round(total_costs, 2),
            "label": f"Total costs: ₹{total_costs:.2f} — gross PnL positive: {total_pnl + total_costs:.2f}",
        },
    }

    passed_gates = [g for g in gates.values() if g["passed"] is True]
    failed_gates = [g for g in gates.values() if g["passed"] is False]
    pending_gates = [g for g in gates.values() if g["passed"] is None]

    if failed_gates:
        overall = "RED"
    elif pending_gates:
        overall = "AMBER"
    elif len(passed_gates) == len(gates):
        overall = "GREEN"
    else:
        overall = "AMBER"

    return {
        "gates": gates,
        "overall": overall,
        "owner_can_override": True,
        "note": "Owner may override any gate. Promotion is advisory, not mandatory.",
    }
