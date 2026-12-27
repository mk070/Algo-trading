"""Explain deterministic setup records locally; no model call or invented levels."""
from __future__ import annotations

import datetime as dt
import math
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo
from app.ai.schemas import AgentName, TechnicalResearchOutput

ACTIVE = {"VALID_SETUP", "APPROACHING", "TRIGGERED_PROVISIONAL", "TRIGGERED_CONFIRMED"}
PATTERNS = {"VCP", "PULLBACK", "BREAKOUT"}


def run_technical_research(symbol: str, provider=None, signal_data: Optional[Dict[str, Any]]=None, market: str="IN") -> TechnicalResearchOutput:
    """A local evidence explanation. Provider argument retained for compatibility.

    Raw strategy prices remain in the private UI, not a Gemini prompt. The plain
    explanation deliberately contains no prices because downstream AI reviewers
    may receive that text. No prediction, change to a signal, or order.
    """
    data = signal_data or {}
    setup = data.get("setup")
    state = data.get("state")
    expiry = data.get("valid_until")
    try:
        current = not expiry or dt.date.fromisoformat(str(expiry)) >= dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    except ValueError:
        current = False
    vals = [data.get(k) for k in ("stop", "trigger", "target1")]
    valid = (setup in PATTERNS and state in ACTIVE and current
             and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in vals)
             and 0 < vals[0] < vals[1] < vals[2])
    if valid:
        currency = "INR" if market == "IN" else "USD"
        levels = [f"Recorded trigger: {currency} {vals[1]:.2f}", f"Recorded stop: {currency} {vals[0]:.2f}",
                  f"Recorded target: {currency} {vals[2]:.2f}"]
        explanation = "The rules-based scanner recorded a setup with ordered trigger, stop and target. These are planned levels, not evidence of execution or expected profit."
    else:
        levels = []
        explanation = ("The platform has not generated a signal for this stock." if not data else
                       "The stored record is monitoring, expired, incomplete or invalid. No actionable levels are claimed.")
    return TechnicalResearchOutput(agent_name=AgentName.TECHNICAL_RESEARCH,symbol=symbol,market=market,
        model_id="deterministic-evidence-v2",provider="local_rules",latency_sec=0.0,is_valid=True,
        setup_pattern=setup if setup in PATTERNS else None,signal_state=state if isinstance(state,str) else None,
        plain_english_explanation=explanation,key_levels_explained=levels,source_is_deterministic_engine=True)
