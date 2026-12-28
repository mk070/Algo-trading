"""Validate an external paper-workflow clock without importing app/provider code.

Native schedule/manual calls with no intended_at stay on their existing path.
External dispatches carry an immutable intended UTC minute checked before
readiness and again before the single evaluation POST. No market data calls.
"""
from __future__ import annotations
import ast
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
CALENDAR_PATH = ROOT / "backend/app/engine/calendars.py"
UTC = dt.timezone.utc
FNO_HOURS = set(range(4, 10))
FNO_MINUTES = {2, 17, 32, 47}
SWING_HOURS = {11, 13}
SWING_MINUTES = {45}
MAX_START_LAG_SECONDS = {"fno": 10 * 60, "swing": 30 * 60}


def calendar_snapshot(path=CALENDAR_PATH):
    raw = path.read_text(encoding="utf-8").encode("utf-8")
    tree = ast.parse(raw.decode("utf-8"))
    def dates(name):
        value = next((node.value for node in tree.body
                      if isinstance(node, ast.AnnAssign)
                      and isinstance(node.target, ast.Name)
                      and node.target.id == name), None)
        if not isinstance(value, ast.Set):
            raise ValueError("Missing literal exchange calendar")
        result = []
        for elt in value.elts:
            if not (isinstance(elt, ast.Call) and len(elt.args) == 3 and not elt.keywords
                    and isinstance(elt.func, ast.Attribute) and elt.func.attr == "date"
                    and isinstance(elt.func.value, ast.Name) and elt.func.value.id == "datetime"):
                raise ValueError("Unexpected calendar expression")
            result.append(dt.date(*(ast.literal_eval(part) for part in elt.args)).isoformat())
        return sorted(set(result))
    holidays = dates("NSE_TRADING_HOLIDAYS")
    return {"source_sha256": hashlib.sha256(raw).hexdigest(),
            "known_years": sorted({int(d[:4]) for d in holidays}),
            "closures": holidays, "special": dates("NSE_MUHURAT_SESSIONS")}


def gate(kind, intended, now, calendar=None):
    if kind not in MAX_START_LAG_SECONDS:
        return False, "INVALID_WORKFLOW"
    if intended is None or intended == "":
        return True, "NATIVE_OR_OWNER_MANUAL"
    if not isinstance(intended, str) or not isinstance(now, dt.datetime):
        return False, "INVALID_INTENDED_TIME_OR_CALENDAR"
    try:
        stamp = dt.datetime.fromisoformat(intended.replace("Z", "+00:00"))
        if stamp.utcoffset() != dt.timedelta(0) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Timezone-aware UTC required")
        if stamp.second or stamp.microsecond:
            raise ValueError("Scheduled minute required")
        now = now.astimezone(UTC)
        calendar = calendar if calendar is not None else calendar_snapshot()
        day = stamp.date().isoformat()
        if (stamp.year not in calendar["known_years"] or stamp.weekday() >= 5
                or day in calendar["closures"] or day in calendar["special"]):
            return False, "UNVERIFIED_OR_NONREGULAR_NSE_SESSION"
        hours, minutes = (FNO_HOURS, FNO_MINUTES) if kind == "fno" else (SWING_HOURS, SWING_MINUTES)
        if stamp.hour not in hours or stamp.minute not in minutes:
            return False, "NOT_CONFIGURED_SLOT"
        lag = (now - stamp).total_seconds()
        if lag < 0 or lag >= MAX_START_LAG_SECONDS[kind] or now.date() != stamp.date():
            return False, "STALE_OR_FUTURE_INTENDED_SLOT"
        return True, "CURRENT_INTENDED_SLOT"
    except (ValueError, TypeError, KeyError, OSError, SyntaxError, OverflowError):
        return False, "INVALID_INTENDED_TIME_OR_CALENDAR"


def main():
    if sys.argv[1:] == ["--generate-calendar"]:
        snapshot = calendar_snapshot()
        path = ROOT / "ops/paper_scheduler/calendar.mjs"
        path.write_text("// Generated from repository NSE calendar by scripts/paper_schedule_gate.py.\n"
                        + "export default " + json.dumps(snapshot, indent=2) + ";\n", encoding="utf-8")
        return
    if len(sys.argv) != 2:
        raise SystemExit("Expected fno or swing")
    allowed, reason = gate(sys.argv[1], os.environ.get("INTENDED_AT"), dt.datetime.now(UTC))
    print("Paper workflow intended-slot gate:", reason)
    if not allowed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
