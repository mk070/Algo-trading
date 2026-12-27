"""Shared pure F&O directional research; no network or execution."""
from __future__ import annotations
import datetime as dt
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from statistics import mean

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
MIN15 = dt.timedelta(minutes=15)
OPEN = dt.time(9, 15)
ENTRY_CUTOFF = dt.time(14, 30)
VERSION = "fno-strategist-research-v1"
NAMES = ("ORB_RETEST_V1", "EMA_RECLAIM_V1", "FAILED_ORB_V1", "CONTROL_ORB", "CONTROL_EMA50")
CAPITAL = 20000.0
MIN_TRADES = 150


def stamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp requires explicit timezone")
    out = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if out.tzinfo is None or out.utcoffset() is None:
        raise ValueError("timestamp requires explicit timezone")
    return out.astimezone(IST)


def num(value):
    if isinstance(value, bool):
        raise ValueError("boolean is not a number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite numeric input")
    return result


@dataclass(frozen=True)
class Bar:
    start: dt.datetime
    open: float
    high: float
    low: float
    close: float

    @property
    def end(self):
        return self.start + MIN15


def make_bar(row):
    t = stamp(row["timestamp"])
    op, hi, lo, cl = (num(row[k]) for k in ("open", "high", "low", "close"))
    if not (OPEN <= t.time() < dt.time(15, 30)) or t.minute % 15 or t.second or t.microsecond:
        raise ValueError("candle is not an aligned regular-session 15-minute start")
    if min(op, hi, lo, cl) <= 0 or lo > min(op, cl) or hi < max(op, cl):
        raise ValueError("invalid OHLC")
    return Bar(t, op, hi, lo, cl)


def unwrap(row):
    if not isinstance(row, dict):
        raise ValueError("expected JSON object")
    if "value_json" in row:
        row = row["value_json"]
        row = json.loads(row) if isinstance(row, str) else row
    if not isinstance(row, dict):
        raise ValueError("invalid row")
    return row


def parse_archive(rows):
    result = []
    for raw in rows:
        row = unwrap(raw)
        if (row.get("version") != "upstox-nifty-atm-15m-slot-v1"
                or row.get("kind") != "prospective_sampled_top_of_book"
                or row.get("source") != "upstox" or row.get("underlying") != "NIFTY"
                or row.get("underlying_candle_source") not in {"upstox", "angelone"}):
            raise ValueError("unsupported archive provenance")
        bar = make_bar(row["completed_underlying_candle"])
        slot = int((bar.start - dt.datetime.combine(bar.start.date(), OPEN, IST)) / MIN15)
        if (slot != row.get("slot_index") or not 0 <= slot < 24
                or row.get("session_date") != bar.start.date().isoformat()
                or stamp(row["slot_start"]) != bar.start or stamp(row["slot_end"]) != bar.end
                or stamp(row["observed_at"]) < bar.end):
            raise ValueError("archive slot mismatch or incomplete candle")
        result.append(bar)
    return result


def parse_sessions(raw):
    dates = [dt.date.fromisoformat(s.strip()) for s in raw.splitlines() if s.strip()]
    if not dates or dates != sorted(set(dates)):
        raise ValueError("verified session calendar must be sorted, unique and nonempty")
    return dates


def indicators(bars):
    e20, e50, atr = [], [], []
    tr = []
    for i, b in enumerate(bars):
        tr.append(max(b.high - b.low, abs(b.high - bars[i-1].close), abs(b.low - bars[i-1].close)) if i else b.high - b.low)
        for period, series in ((20, e20), (50, e50)):
            if i + 1 < period:
                series.append(None)
            elif i + 1 == period:
                series.append(mean(c.close for c in bars[:period]))
            else:
                series.append(series[-1] + 2 * (b.close - series[-1]) / (period + 1))
        atr.append(mean(tr[-14:]) if i >= 13 else None)
    return e20, e50, atr


def replay_session(history, day):
    """First qualifying directional event per strategy, prior closed bars only.

    Multi-stage patterns consider only the first provisional breach per session,
    even on failure. Returns trigger indices/directions, no execution assumption.
    """
    bars = history + day
    e20, e50, atr = indicators(bars)
    result, offset = {}, len(history)
    high, low = max(b.high for b in day[:2]), min(b.low for b in day[:2])
    retest, failed = None, None
    for j, b in enumerate(day):
        i = offset + j
        if j < 2 or i < 99 or b.end.time() >= ENTRY_CUTOFF:
            continue
        a = atr[i-1]
        if not a or a <= 0:
            continue
        prior = bars[i-1]

        def emit(name, direction):
            if name not in result:
                result[name] = (j, direction)

        # Comparator reproduces current plain ORB / EMA breakout mechanics,
        # constrained to the same >=100-bar research eligibility.
        if prior.close <= high < b.close:
            emit("CONTROL_ORB", 1)
        elif prior.close >= low > b.close:
            emit("CONTROL_ORB", -1)
        exact = indicators(bars[i-99:i+1])[1][-1]
        if b.close > max(c.high for c in bars[i-20:i]) and b.close > exact:
            emit("CONTROL_EMA50", 1)
        elif b.close < min(c.low for c in bars[i-20:i]) and b.close < exact:
            emit("CONTROL_EMA50", -1)

        if retest is None:
            if b.close > high + .10*a or b.close < low - .10*a:
                d = 1 if b.close > high + .10*a else -1
                retest = (d, j, a, None)
        elif retest is not False:
            d, first, frozen, r = retest
            level = high if d == 1 else low
            if r is not None:
                if j == r + 1 and (b.close > day[r].high if d == 1 else b.close < day[r].low):
                    emit("ORB_RETEST_V1", d)
                retest = False
            elif j > first + 2 or d * (b.close - level) < 0:
                retest = False
            elif abs((b.low if d == 1 else b.high) - level) <= .15*frozen and d*(b.close-level) > 0:
                retest = (d, first, frozen, j)

        # Each of the prior bars references its own completed EMA; the
        # tolerance uses ATR as of i-1, never confirmation-bar range.
        for d in (1, -1):
            separated = d * (e20[i-1] - e50[i-1]) > 0 and d * (e50[i-1] - e50[i-5]) > 0
            trend = all(d * (bars[k].close - e50[k]) > 0 for k in range(i-3, i))
            touched = any(abs((bars[k].low if d == 1 else bars[k].high) - e20[k]) <= .15*a for k in range(i-3, i))
            confirm = (d*(b.close - (prior.high if d == 1 else prior.low)) > 0
                       and d*(b.close-e20[i]) > 0 and d*(e20[i]-e50[i]) > 0)
            if separated and trend and touched and confirm:
                emit("EMA_RECLAIM_V1", d)

        if failed is None and abs(e20[i-1]-e50[i-1]) <= .5*a and high-low <= 1.5*a:
            upper, lower = b.high > high + .10*a, b.low < low - .10*a
            if upper and lower:
                failed = False
            elif upper or lower:
                failed = ((-1 if upper else 1), j) if low < b.close < high else False
        elif failed is not None and failed is not False:
            d, first = failed
            if j == first+1 and low < b.close < high and d*(b.close-day[first].close)>0:
                emit("FAILED_ORB_V1", d)
            failed = False
    return result


def directional_report(bars, sessions, *, archive=False, oos_start=None):
    """Calendar is an explicit external input; never infer holidays from gaps."""
    grouped = defaultdict(list)
    allowed = set(sessions)
    seen = set()
    for b in bars:
        if b.start.date() not in allowed:
            raise ValueError("candle outside supplied verified session calendar")
        if b.start in seen:
            raise ValueError("duplicate candle timestamp")
        seen.add(b.start)
        grouped[b.start.date()].append(b)
    expected_count = 24 if archive else 25
    missing, warmup, evaluated, history = [], [], [], []
    results = {name: [] for name in NAMES}
    for session in sessions:
        day = sorted(grouped[session], key=lambda b: b.start)
        expected = [dt.datetime.combine(session, OPEN, IST) + i*MIN15 for i in range(expected_count)]
        if [b.start for b in day] != expected:
            missing.append(session.isoformat())
            history = []
            continue
        # All candidates and comparisons share full 100-bar warmup BEFORE
        # this day. Prior incomplete session invalidates subsequent warmup.
        if len(history) < 100:
            warmup.append(session.isoformat())
            history += day
            continue
        if oos_start is None or session >= oos_start:
            evaluated.append(session.isoformat())
            for name, (j, direction) in replay_session(history, day).items():
                later = day[j+2] if j+2 < len(day) else None
                delta = None if later is None else direction * (later.close-day[j].close)
                results[name].append({"session": session.isoformat(), "trigger_bar_end": day[j].end.isoformat(),
                                      "direction": "BULLISH" if direction == 1 else "BEARISH",
                                      "underlying_points_after_two_bars": delta})
        # Fixed window of last 125 bars gives deterministic EMA seeding;
        # no recursive future leakage. Documented versioned convention.
        history = (history + day)[-125:]
    summaries = {}
    for name, events in results.items():
        observed = [e["underlying_points_after_two_bars"] for e in events if e["underlying_points_after_two_bars"] is not None]
        summaries[name] = {"candidate_count": len(events), "no_candidate_sessions": len(evaluated)-len(events),
                           "directional_hits": sum(x>0 for x in observed),
                           "directional_false_or_flat": sum(x<=0 for x in observed),
                           "missing_directional_outcome": len(events)-len(observed), "events": events}
    return {"kind": "UNDERLYING_DIRECTIONAL_REPLAY_ONLY", "version": VERSION,
            "qualified_for_option_profit_evidence": False, "option_pnl": None,
            "option_win_rate": None, "status": "INSUFFICIENT_OPTION_EVIDENCE",
            "calendar_sessions": len(sessions), "session_slots_required": expected_count,
            "missing_or_partial_sessions": missing, "warmup_sessions": warmup,
            "evaluated_sessions": evaluated, "strategies": summaries,
            "oos_start_declared": oos_start.isoformat() if oos_start else None,
            "limitations": ["The two-bar outcome is underlying movement, NOT an option fill or win.",
                            "Archive contains a 24-slot prefix, not the final bar or held-contract quotes.",
                            "A declared OOS date is not proof of preregistration."]}
