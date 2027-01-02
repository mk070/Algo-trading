"""Read-only Upstox index study. No order endpoints, ledger access or raw exports."""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.engine.calendars import (NSE_TRADING_HOLIDAYS, get_expected_trading_days,
                                  get_last_completed_continuous_session)
from app.fno.backtest import MAX_RESEARCH_DAYS, compare_candles, load_index_window
from app.fno.engine import IST
from app.fno.research import VERSION
from app.fno.strategy_rules import default_definitions


def check_window(end, days, now):
    if not 5 <= days <= MAX_RESEARCH_DAYS or end > get_last_completed_continuous_session("IN", now):
        raise ValueError("Use 5 to 90 calendar days ending no later than the last completed session")
    first = end - dt.timedelta(days=days-1)
    warm = first - dt.timedelta(days=10)
    if not set(range(warm.year, end.year+1)) <= {d.year for d in NSE_TRADING_HOLIDAYS}:
        raise ValueError("Unverified calendar year")
    sessions = get_expected_trading_days("IN", warm, end)
    rows, calls, unavailable = load_index_window(warm, end)
    study = compare_candles(rows, sessions, first, default_definitions(), {})
    fields = ("strategy_id", "revision", "parameters", "trigger_count", "directional_hits",
              "mean_signed_points", "directional_halves")
    digest = hashlib.sha256(json.dumps([rows[k] for k in sorted(rows)], sort_keys=True).encode())
    return {
        "version": VERSION, "as_of": now.isoformat(), "source": "Upstox V3 NIFTY 50 15m",
        "start": first.isoformat(), "end": end.isoformat(), "warmup_from": warm.isoformat(),
        "status": "DATA_UNAVAILABLE" if not study["evaluated_sessions"] else
                  "PARTIAL_HISTORY" if unavailable or study["missing_sessions"] or study["warmup_sessions"]
                  else "DIRECTIONAL_ONLY",
        "history_requests": calls, "unavailable_from": unavailable, "normalized_bars": len(rows),
        "normalized_sha256": digest.hexdigest(), "option_pnl": None, "option_profit_validated": False,
        "eligible_sessions": len(study["evaluated_sessions"]), "excluded_sessions": study["missing_sessions"],
        "warmup_skips": study["warmup_sessions"],
        "strategies": [{k: s[k] for k in fields} for s in study["strategies"]],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", required=True, type=dt.date.fromisoformat)
    parser.add_argument("--days", type=int, default=90)
    args = parser.parse_args()
    try:
        report = check_window(args.end, args.days, dt.datetime.now(IST))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    if report["status"] == "DATA_UNAVAILABLE":
        sys.exit(1)
