"""Actual-observation archive contract tested with synthetic offline fixtures only."""
import datetime as dt
import json
from unittest.mock import MagicMock

import pytest

from app.fno import archive
from app.fno.engine import IST
from app.models import SettingKV

DAY = dt.date(2026, 12, 28)
OPEN = dt.datetime.combine(DAY, dt.time(9, 15), IST)
BASE = OPEN + dt.timedelta(minutes=45, seconds=3)


def pair(now, **kwargs):
    items = []
    for key, option_type in (("NSE_FO|12345", "CE"), ("NSE_FO|12346", "PE")):
        # Expensive, wide, small visible depth and no OI: valid observed data,
        # but it deliberately would not pass paper entry filters.
        quote = {"instrument_key": key, "expiry": "2027-01-05", "strike": 25100, "option_type": option_type,
                 "lot_size": 65, "tick_size": .05, "bid": 90.0, "ask": 110.0,
                 "bid_size": 1, "ask_size": 2, "volume": 0, "oi": 0,
                 "quote_timestamp": (now - dt.timedelta(seconds=1)).isoformat(), "selection_eligible": True,
                 "raw_response": "must not persist", "authorization": "must not persist"}
        quote.update(kwargs)
        items.append(quote)
    return items


def snapshot(now=BASE, **kw):
    count = int((now - OPEN).total_seconds() // 900)
    bars = [{"timestamp": (OPEN + dt.timedelta(minutes=15*i)).isoformat(), "open": 25000, "high": 25010,
             "low": 24990, "close": 25001, "volume": 0, "unexpected": "must not persist"} for i in range(count)]
    data = {"status": "READY", "source": "upstox", "market_open": True, "as_of": now.isoformat(),
            "underlying": "NIFTY", "spot": 25080.0, "spot_timestamp": (now - dt.timedelta(seconds=1)).isoformat(),
            "completed_candles": bars, "contracts": pair(now), "credentials": "must not persist"}
    data.update(kw)
    return data


def rows(db):
    return db.query(SettingKV).filter(SettingKV.key.like(archive.ARCHIVE_PREFIX + "%")).all()


def test_expensive_and_ineligible_for_fill_actual_quotes_still_archived(mem_db):
    snap = snapshot(candles_source="angelone")
    # Held-only contract ignored even if market observation contains it.
    snap["contracts"].append({**pair(BASE)[0], "instrument_key": "NSE_FO|99999", "selection_eligible": False})
    result = archive.archive_observation(mem_db, snap, BASE)
    assert result["status"] == "STORED" and result["slot_index"] == 2
    record = json.loads(rows(mem_db)[0].value_json)
    assert record["kind"] == "prospective_sampled_top_of_book" and record["not_historical_tick_or_full_chain"] is True
    assert record["underlying_candle_source"] == "angelone" and record["spot_and_option_quote_source"] == "upstox"
    assert record["completed_underlying_candle"]["close"] == 25001
    assert record["completed_underlying_candle"]["volume"] == 0
    assert len(record["contracts"]) == 2
    assert {q["option_type"] for q in record["contracts"]} == {"CE", "PE"}
    assert record["contracts"][0]["ask"] == 110.0 and record["contracts"][0]["bid_size"] == 1
    assert "must not persist" not in rows(mem_db)[0].value_json


def test_first_valid_sample_is_immutable_for_same_completed_slot(mem_db):
    first = archive.archive_observation(mem_db, snapshot(), BASE)
    previous = rows(mem_db)[0].value_json
    later = BASE + dt.timedelta(minutes=5)
    next_sample = archive.archive_observation(mem_db, snapshot(later, contracts=pair(later, ask=120.0)), later)
    assert first["status"] == "STORED" and next_sample["status"] == "DUPLICATE"
    assert next_sample["key"] == first["key"] and len(rows(mem_db)) == 1
    assert rows(mem_db)[0].value_json == previous
    new_slot = BASE + dt.timedelta(minutes=15)
    assert archive.archive_observation(mem_db, snapshot(new_slot), new_slot)["status"] == "STORED"
    assert len(rows(mem_db)) == 2


@pytest.mark.parametrize("bad", ["closed", "stale", "missing_spot", "missing_quote", "unpaired", "held_only", "duplicate", "future_candle", "unknown_source", "raw_key"])
def test_no_fake_missing_or_non_open_session_sample(mem_db, bad):
    now = BASE
    snap = snapshot(now)
    if bad == "closed":
        snap["status"], snap["market_open"] = "MARKET_CLOSED", False
    elif bad == "stale":
        snap["status"] = "STALE_DATA"
    elif bad == "missing_spot":
        snap["spot_timestamp"] = None
    elif bad == "missing_quote":
        snap["contracts"][0]["quote_timestamp"] = None
    elif bad == "unpaired":
        snap["contracts"] = snap["contracts"][:1]
    elif bad == "held_only":
        snap["contracts"][0]["selection_eligible"] = False
    elif bad == "duplicate":
        snap["contracts"].append(snap["contracts"][0])
    elif bad == "future_candle":
        snap["completed_candles"].append({**snap["completed_candles"][-1], "timestamp": now.isoformat()})
    elif bad == "unknown_source":
        snap["candles_source"] = "unverified"
    elif bad == "raw_key":
        snap["contracts"][0]["instrument_key"] = "NSE_FO|fake-instrument-credential"
    assert archive.archive_observation(mem_db, snap, now)["status"] == "SKIPPED"
    assert not rows(mem_db)


def test_bound_is_one_per_completed_open_slot_maximum_24_per_day(mem_db):
    for i in range(archive.MAX_SAMPLES_PER_SESSION):
        observed = OPEN + dt.timedelta(minutes=15 * (i + 1), seconds=2)
        assert archive.archive_observation(mem_db, snapshot(observed), observed)["status"] == "STORED"
        assert archive.archive_observation(mem_db, snapshot(observed), observed)["status"] == "DUPLICATE"
    at_close = OPEN + dt.timedelta(minutes=375, seconds=1)
    assert archive.archive_observation(mem_db, snapshot(at_close), at_close)["status"] == "SKIPPED"
    assert len(rows(mem_db)) == 24 and {json.loads(r.value_json)["slot_index"] for r in rows(mem_db)} == set(range(24))


def test_archive_storage_failure_isolated_from_paper_ledger():
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "sqlite"
    db.execute.side_effect = RuntimeError("database error")
    result = archive.archive_observation(db, snapshot(), BASE)
    assert result["status"] == "UNAVAILABLE"
    db.rollback.assert_called_once()
    db.commit.assert_not_called()
