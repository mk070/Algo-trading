"""Generate a display-only chart calendar from the existing reviewed exchange policy.

No providers, database or runtime API calls. Update when the official calendar is
reviewed; never extend beyond the checked-in calendar horizon.
"""
from __future__ import annotations
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.engine.calendars import (get_session_hours, is_exchange_holiday,
                                  NSE_MUHURAT_HOURS_PENDING)

START, END = dt.date(2020, 1, 1), dt.date(2027, 12, 31)

def minutes(t: dt.time) -> int:
    return t.hour * 60 + t.minute

def market_calendar(market: str, normal: list[int]) -> dict:
    closed, special, unknown = [], {}, []
    day = START
    while day <= END:
        date = day.isoformat()
        if is_exchange_holiday(market, day):
            if day.weekday() < 5:
                closed.append(date)
        elif market == "IN" and day in NSE_MUHURAT_HOURS_PENDING:
            # Announced special date; hours not yet published. No intraday guess.
            unknown.append(date)
        else:
            start, end, _ = get_session_hours(market, day)
            session = [minutes(start), minutes(end)]
            if day.weekday() >= 5 or session != normal:
                special[date] = session
        day += dt.timedelta(days=1)
    return {"normal": normal, "closed": closed, "special": special, "unknown": unknown}

def main() -> None:
    calendar = {"version": 1, "from": START.isoformat(), "through": END.isoformat(),
                "IN": market_calendar("IN", [555, 930]), "US": market_calendar("US", [570, 960])}
    target = ROOT / "frontend/src/components/chartCalendar.generated.ts"
    target.write_text("// Generated from scripts/generate_chart_calendar.py. Do not edit.\nexport default " + json.dumps(calendar, separators=(",", ":")) + ";\n", encoding="utf-8")
    print(target.relative_to(ROOT))

if __name__ == "__main__":
    main()
