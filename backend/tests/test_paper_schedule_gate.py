"""Offline strict intended-slot and public workflow log privacy tests."""
import datetime as dt
import importlib.util
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("paper_schedule_gate", ROOT / "scripts/paper_schedule_gate.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
UTC = dt.timezone.utc
START = dt.datetime(2026, 12, 28, 4, 2, tzinfo=UTC)


@pytest.mark.parametrize("kind,when,lag,allowed", [
    ("fno", START, 0, True), ("fno", START, 9*60+59, True),
    ("fno", START, 10*60, False), ("fno", START, -1, False),
    ("fno", START + dt.timedelta(minutes=1), 0, False),
    ("fno", START + dt.timedelta(seconds=1), 0, False),
    ("fno", dt.datetime(2026, 12, 25, 4, 2, tzinfo=UTC), 0, False),
    ("fno", dt.datetime(2027, 10, 29, 4, 2, tzinfo=UTC), 0, False),
    ("fno", dt.datetime(2026, 12, 27, 4, 2, tzinfo=UTC), 0, False),
    ("fno", dt.datetime(2099, 1, 5, 4, 2, tzinfo=UTC), 0, False),
    ("swing", dt.datetime(2026, 12, 28, 11, 45, tzinfo=UTC), 29*60+59, True),
    ("swing", dt.datetime(2026, 12, 28, 13, 45, tzinfo=UTC), 0, True),
    ("swing", dt.datetime(2026, 12, 28, 11, 45, tzinfo=UTC), 30*60, False),
    ("swing", dt.datetime(2026, 12, 28, 13, 46, tzinfo=UTC), 0, False),
])
def test_intended_slots_fail_closed(kind, when, lag, allowed):
    value, _ = mod.gate(kind, when.isoformat(), when + dt.timedelta(seconds=lag))
    assert value is allowed


def test_native_or_owner_manual_is_unchanged_and_malformed_external_fails():
    assert mod.gate("fno", "", START) == (True, "NATIVE_OR_OWNER_MANUAL")
    assert mod.gate("swing", None, START) == (True, "NATIVE_OR_OWNER_MANUAL")
    for bad in ("yesterday", "2026-12-28T09:32:00+05:30", "2026-12-28T04:02:00", "2026-12-28T04:02:00.001Z"):
        assert not mod.gate("fno", bad, START)[0]
    assert not mod.gate("fno", START.isoformat(), START, {"known_years":[]})[0]


def test_generated_calendar_matches_actual_repository():
    generated = (ROOT / "ops/paper_scheduler/calendar.mjs").read_text(encoding="utf-8")
    assert json.loads(generated.split("export default ",1)[1].rstrip().removesuffix(";")) == mod.calendar_snapshot()


def _workflow(name):
    return yaml.load((ROOT / ".github/workflows" / name).read_text(encoding="utf8"), Loader=yaml.BaseLoader)


@pytest.mark.parametrize("file,job,kind,cron", [
    ("fno_signals.yml","paper-signals","fno","2,17,32,47 4-9 * * 1-5"),
    ("lab_nightly.yml","evaluate","swing","45 11,13 * * 1-5"),
])
def test_optional_stale_guard_precedes_read_and_post_without_cron_change(file,job,kind,cron):
    workflow = _workflow(file)
    assert workflow["on"]["schedule"] == [{"cron":cron}]
    assert workflow["on"]["workflow_dispatch"]["inputs"]["intended_at"]["default"] == ""
    steps = workflow["jobs"][job]["steps"]
    first = next(i for i,s in enumerate(steps) if s["name"].startswith("Reject stale external"))
    readiness = next(i for i,s in enumerate(steps) if "Read-only" in s["name"])
    post = next(i for i,s in enumerate(steps) if "-X POST" in s.get("run",""))
    assert first < readiness < post
    assert steps[first]["if"] == "env.INTENDED_AT != ''"
    assert steps[post]["run"].index("scripts/paper_schedule_gate.py "+kind) < steps[post]["run"].index("-X POST")
    assert "--retry" not in steps[post]["run"]


def test_public_swing_result_validation_never_logs_private_payload(capsys):
    workflow = _workflow("lab_nightly.yml")
    [step] = [s for s in workflow["jobs"]["evaluate"]["steps"] if "-X POST" in s.get("run","")]
    assert "cat /tmp/eval_result.json" not in step["run"]
    script = step["run"].split("python3 - <<'PY'\n",1)[1].rsplit("\nPY",1)[0]
    fixture = {"status":"OK","evaluated":1,"successful":1,"data_through_date":"2026-12-28",
               "results":[{"status":"OK","study_name":"PRIVATE_NAME","study_id":"PRIVATE_ID","stale_symbols":["PRIVATE_SYMBOL"]}],
               "ingest_summary":{"error":"PRIVATE_PROVIDER_ERROR"}}
    with patch.object(Path, "read_text", return_value=json.dumps(fixture)):
        exec(compile(script,"fixture", "exec"),{})
    out=capsys.readouterr().out
    assert "Completed studies: 1 / 1" in out and "PRIVATE" not in out
    fixture["results"][0]["status"]="ERROR"
    with patch.object(Path, "read_text", return_value=json.dumps(fixture)), pytest.raises(SystemExit, match="incomplete"):
        exec(compile(script,"fixture", "exec"),{})
    assert "PRIVATE" not in capsys.readouterr().out


def test_only_atomic_slot_claim_consumes_dispatch_identity():
    with sqlite3.connect(":memory:") as db:
        db.executescript((ROOT/"ops/paper_scheduler/schema.sql").read_text())
        claim = "INSERT INTO dispatch_claim (slot_key,intended_at,claimed_at,outcome) VALUES (?,?,?,'CLAIMED') ON CONFLICT(slot_key) DO NOTHING"
        params=("fno:fixture-slot","fixture-time","fixture-claim")
        assert db.execute(claim, params).rowcount == 1
        assert db.execute(claim, params).rowcount == 0
        db.execute("UPDATE dispatch_claim SET outcome='DISPATCH_UNKNOWN' WHERE slot_key=?",(params[0],))
        assert db.execute(claim, params).rowcount == 0


def test_monitor_display_matches_actual_workflow_cron():
    from app.paper_monitor import next_intended
    after_first = dt.datetime(2026, 12, 28, 11, 46, tzinfo=UTC)
    assert next_intended(after_first, intraday=False) == "2026-12-28T13:45:00+00:00"
    after_second = dt.datetime(2026, 12, 28, 13, 46, tzinfo=UTC)
    assert next_intended(after_second, intraday=False) == "2026-12-29T11:45:00+00:00"
