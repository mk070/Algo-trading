"""
Strictly Separate AI Research Assistant
Informational & Explanatory Layer — Zero Control Over Trading Execution

Capabilities:
1. Summarize company quarterly filings & news sentiment.
2. Present structured Bullish vs Bearish theses with citations.
3. Post-Trade Post-Mortems (explaining why a closed trade won or lost).
4. Identify risks, contradictory evidence, and corporate disclosures.

STRICT FIREWALL:
- NEVER generates or modifies deterministic trading signals.
- NEVER alters entry, stop-loss, target, or position sizing.
- NEVER overrides strategy rankings, filters, or PASS/BLOCK decisions.
- NEVER places or executes orders.
- If AI engine or LLM API is unavailable, the deterministic paper-trading system
  functions 100% normally without interruption.
- All outputs are explicitly marked: "AI Informational Research Only — Not a Trading Directive".
"""

import datetime
import json
import logging
import math
from zoneinfo import ZoneInfo
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class AiResearchAssistant:
    """
    Isolated AI Research Assistant for informational analysis and trade explanations.
    """

    def __init__(self, model_name: str = "gemini-1.5-pro"):
        self.model_name = model_name

    def analyze_candidate_thesis(
        self,
        symbol: str,
        sector: str,
        current_price: float,
        momentum_score: float,
        regime_status: str,
        catalysts: Optional[List[Dict[str, Any]]] = None,
        fundamental_lights: Optional[Dict[str, Any]] = None,
        setup_details: Optional[Dict[str, Any]] = None,
        sector_trend: Optional[str] = None,
        issuer_filing: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Generates balanced Bullish vs Bearish theses with dynamic primary evidence citations,
        fundamental factor checks, news catalysts, and explicit invalidation thresholds.
        STRICT FIREWALL: Informational analysis only — zero control over deterministic execution.
        """
        now_str = datetime.datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()

        bull_points: List[str] = []
        bear_points: List[str] = []
        citations: List[str] = []
        if isinstance(current_price, (int, float)) and math.isfinite(current_price) and current_price > 0:
            citations.append(f"Stored price snapshot ({symbol}: {current_price:.2f}; not a live quote)")
        if sector and sector.upper() not in {"UNKNOWN", "GENERAL"}:
            citations.append(f"Stored sector group ({sector})")
        if regime_status and regime_status.upper() != "UNKNOWN":
            citations.append(f"Stored market regime ({regime_status})")

        # 1. Technical & Momentum Structural Evidence
        has_valid_setup = bool(
            setup_details
            and setup_details.get("pattern") in ("VCP", "BREAKOUT", "PULLBACK")
            and all(isinstance(setup_details.get(k), (int, float)) and math.isfinite(setup_details[k]) for k in ("trigger", "stop"))
            and 0 < setup_details["stop"] < setup_details["trigger"]
        )
        if has_valid_setup:
            pat = setup_details["pattern"]
            trig = setup_details["trigger"]
            st = setup_details["stop"]
            risk_pct = (trig - st) / trig * 100.0
            bull_points.append(
                f"Recorded {pat} setup has a planned trigger at {trig:.2f} and trigger-to-stop distance of {risk_pct:.1f}%; not an executed trade."
            )
        else:
            pat = setup_details.get("pattern", "NO_SETUP") if setup_details else "NO_SETUP"
            if pat in ("MONITORING", "NO_SETUP", "UNAVAILABLE"):
                bear_points.append(
                    f"No confirmed technical breakout trigger (pattern: {pat}). Monitoring for constructive base formation."
                )
            if isinstance(momentum_score, (int, float)) and math.isfinite(momentum_score):
                if momentum_score >= 0.65:
                    bull_points.append(f"Recorded relative-strength rank {momentum_score:.2f} is above the leading threshold.")
                elif momentum_score <= 0.35:
                    bear_points.append(f"Recorded relative-strength rank {momentum_score:.2f} is below the lagging threshold.")

        # 2. Sector Momentum & Group Relative Strength (Phase 3.3)
        trend_label = sector_trend or "UNKNOWN"
        if trend_label == "LEADING":
            bull_points.append(
                f"Sector leadership tailwind: {sector} is a top-tier leading industry group outperforming broader benchmark indices."
            )
        elif trend_label == "LAGGING":
            bear_points.append(
                f"Sector group drag: {sector} is a lagging industry group, increasing vulnerability to overhead supply on breakouts."
            )
        elif trend_label in ("INSUFFICIENT_COVERAGE", "UNKNOWN"):
            bear_points.append(
                f"Sector cohort limitation: {sector} peer sample size is insufficient for reliable relative strength classification."
            )
        # A neutral classification is not affirmative bullish evidence.

        # 3. Fundamental Factor Checklist
        if fundamental_lights:
            green_cnt = fundamental_lights.get("green_count", 0)
            red_cnt = fundamental_lights.get("red_count", 0)
            unknown_cnt = fundamental_lights.get("unknown_count", 0)
            lights = fundamental_lights.get("lights", [])

            green_names = [l.get("metric", "") for l in lights if l.get("status") == "GREEN"]
            red_names = [l.get("metric", "") for l in lights if l.get("status") == "RED"]

            if green_cnt > 0:
                bull_points.append(
                    f"Fundamental backing: {green_cnt} verified green checks ({', '.join(green_names[:2]) or 'Quality metrics pass'})."
                )
            if red_cnt > 0:
                bear_points.append(
                    f"Financial quality headwind: {red_cnt} red traffic lights ({', '.join(red_names[:2]) or 'High leverage/pledge'})."
                )
            elif unknown_cnt > 4:
                bear_points.append(
                    "Disclosure gap: multiple fundamental quality metrics remain unverified."
                )

            citations.append(f"Fundamental Snapshot (as of {fundamental_lights.get('as_of', 'Latest')})")
        else:
            bear_points.append("Fundamental checklist unavailable: no verified ratio snapshot stored."
                               if issuer_filing else "Fundamental coverage unavailable: no verified fundamental snapshot stored.")
        # Historical issuer facts are separate context, never substitute for
        # current ratios, qualitative classifications or score inputs.
        if issuer_filing:
            citations.append(f"Issuer filing (period {issuer_filing['period_end']}; published {issuer_filing['published_on']})")

        # 4. News Catalysts & Disclosures (Phase 3.1 & 3.4 & 3.5)
        # RED: adverse evidence in bear points (NEVER positive).
        # AMBER: cautionary evidence in bear points.
        # Unverified: marked explicitly as rumor/unverified.
        # GREEN: routine disclosures added to citations; HIGH/MEDIUM materiality added to bull points.
        if catalysts and len(catalysts) > 0:
            material_review_count = 0
            for cat in catalysts[:5]:
                c_title = cat.get("title", "")
                c_src = cat.get("source", "Exchange Disclosure")
                c_sev = (cat.get("severity") or "CLEAR").upper()
                c_unverified = bool(cat.get("is_unverified", False))
                c_mat = (cat.get("materiality") or "LOW").upper()

                is_material_pos = (
                    c_mat in ("HIGH", "MEDIUM")
                    or cat.get("category") == "MATERIAL_EVENT"
                    or any(kw in c_title.lower() for kw in ("acquisition", "bonus issue", "dividend", "eir", "approval", "order win", "contract"))
                )

                if c_unverified:
                    bear_points.append(f"Unverified report/rumor (unconfirmed): '{c_title}' (Source: {c_src}).")
                elif c_sev in ("RED", "NEWS_RED"):
                    bear_points.append(f"Adverse corporate disclosure: '{c_title}' (Source: {c_src}).")
                elif c_sev in ("AMBER", "REVIEW"):
                    bear_points.append(f"Cautionary news disclosure: '{c_title}' (Source: {c_src}).")
                elif is_material_pos:
                    bear_points.append(f"Material disclosure to review (direction not established): '{c_title}' (Source: {c_src}).")
                    material_review_count += 1
                else:
                    # Routine disclosure with low materiality - valid context, not claimed as major bull driver
                    pass

                if cat.get("source_url"):
                    citations.append(f"{c_src}: {c_title}")

            if material_review_count == 0:
                bear_points.append(
                    "No verified positive material catalyst is established by the available news."
                )
        else:
            bear_points.append(
                "No verified positive material catalyst is established by the available news."
            )

        # Fallback defaults if empty
        if not bull_points:
            bull_points.append("No affirmative bullish evidence is recorded in the supplied data.")
        if not bear_points:
            bear_points.append("Momentum tail-risk: sharp sector rotation or mean-reversion drawdowns if broader market corrects.")

        risks = [
            f"Broader index drawdown risk: market regime transition ({regime_status}) would invalidate setup.",
            "Quarterly earnings or other material disclosures may increase uncertainty; review current evidence.",
            "Execution friction: statutory transaction fees and whole-share cash drag at realistic account size.",
        ]
        if has_valid_setup and setup_details.get("stop"):
            risks.append(f"Explicit Invalidation: Intraday break or close below {setup_details['stop']:.2f}.")
        else:
            risks.append("Explicit Invalidation: No active hard stop (no confirmed entry setup).")

        return {
            "symbol": symbol,
            "analysis_source": "RULE_BASED_EVIDENCE",
            "sector": sector,
            "sector_trend": trend_label,
            "as_of": now_str,
            "current_price": current_price,
            "disclaimer": "AI Informational Research Only — Not a Trading Directive. Deterministic signals govern all trade recommendations for manual execution. Setup V (VCP) and Setup P (Pullback) are unvalidated heuristics under Phase 2 pre-registration governance and do not constitute a statistically proven edge.",
            "bull_case": {
                "title": f"Structural Bull Factors for {symbol}",
                "evidence": bull_points,
                "confidence_level": "NOT_STATISTICALLY_VALIDATED",
            },
            "bear_case": {
                "title": f"Key Headwinds & Opposing Evidence for {symbol}",
                "evidence": bear_points,
                "confidence_level": "RECORDED_RISK_FACTORS",
            },
            "key_risks": risks,
            "data_sources": citations,
            "issuer_filing": issuer_filing,
        }

    def post_trade_evaluation(
        self,
        trade_record: Dict[str, Any],
        market_regime: str,
    ) -> Dict[str, Any]:
        """
        Performs post-trade evaluation explaining execution, fee impact, and outcome.
        """
        sym = trade_record.get("symbol", "UNKNOWN")
        pnl = trade_record.get("realized_pnl")
        costs = trade_record.get("total_costs")
        action = trade_record.get("action") or "UNKNOWN"
        exec_date = trade_record.get("exec_date") or "UNKNOWN"
        valid_pnl = isinstance(pnl, (int, float)) and math.isfinite(pnl)
        valid_costs = isinstance(costs, (int, float)) and math.isfinite(costs) and costs >= 0
        outcome_label = ("PROFITABLE_EXIT" if pnl > 0 else "LOSING_EXIT" if pnl < 0 else "BREAKEVEN_EXIT") if valid_pnl else "OUTCOME_UNAVAILABLE"
        parts = [f"Recorded action {action} on {exec_date}.",
                 f"Recorded realized P&L: INR {pnl:+.2f}." if valid_pnl else "Realized P&L is unavailable.",
                 f"Recorded costs: INR {costs:.2f}." if valid_costs else "Recorded costs are unavailable.",
                 f"Market regime: {market_regime or 'UNKNOWN'}."]
        if trade_record.get("exit_reason"):
            parts.append(f"Recorded exit reason: {trade_record['exit_reason']}.")
        else:
            parts.append("Exit reason unavailable; causation cannot be inferred from P&L.")
        explanation = " ".join(parts)
        pnl = pnl if valid_pnl else None
        costs = costs if valid_costs else None

        return {
            "symbol": sym,
            "exec_date": exec_date,
            "outcome": outcome_label,
            "net_pnl": pnl,
            "costs_paid": costs,
            "explanation": explanation,
            "disclaimer": "Post-Trade Research Review — Retrospective Diagnostic Only.",
        }


ai_research_assistant = AiResearchAssistant()

