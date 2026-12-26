"""Regression coverage of the bounded runner with no network or clock sleeps."""
import datetime as dt
from pathlib import Path

import pytest
import yaml

from scripts.fno_pending_followup import follow_up, WAIT_SECONDS, UTC


AT = dt.datetime(2026, 12, 28, 4, 32, tzinfo=UTC)
DAY = "2026-12-28"


def ready(at=AT):
    return {
        "status": "READY", "paper_only": True, "run_allowed": True,
        "calendar_open": True, "provider_market_open": True, "storage_available": True,
        "session_date": DAY, "server_time": at.isoformat(), "accounts": [{
            "strategy_id": "fixture", "enabled": True, "open_position": None,
            "pending_signal": {"signal_key": "original", "session_date": DAY,
                               "created_at": AT.isoformat(),
                               "expires_at": (AT + dt.timedelta(minutes=10)).isoformat()},
        }]
    }


@pytest.mark.parametrize("field,value", [
    ("paper_only", False), ("run_allowed", False), ("calendar_open", False),
    ("storage_available", False), ("provider_market_open", False), ("status", "DATA_UNAVAILABLE"),
    ("session_date", "2026-12-24"), ("accounts", []), ("server_time", "invalid"),
])
def test_followup_does_not_contact_backend_when_primary_not_eligible(field, value):
    result = ready()
    result[field] = value
    def unexpected(*args):
        pytest.fail("No sleep or request expected")
    assert not follow_up(result, unexpected, sleep=unexpected, now=lambda: AT)


@pytest.mark.parametrize("reason", ["resolved", "changed", "expired", "closed", "too_late"])
def test_followup_rechecks_exact_original_pending_and_remaining_expiry(reason):
    primary = ready()
    clock = [AT]
    calls = []

    def sleep(seconds):
        assert seconds == WAIT_SECONDS
        clock[0] += dt.timedelta(seconds=seconds)

    def read(method, path, timeout):
        calls.append((method, path))
        assert method == "GET"
        current = ready(clock[0])
        account = current["accounts"][0]
        if reason == "resolved":
            account["pending_signal"] = None
        elif reason == "changed":
            account["pending_signal"]["signal_key"] = "different"
        elif reason == "closed":
            current["calendar_open"] = False
        else:
            clock[0] = AT + dt.timedelta(minutes=10 if reason == "expired" else 9)
            current["server_time"] = clock[0].isoformat()
        return current

    assert not follow_up(primary, read, sleep=sleep, now=lambda: clock[0])
    assert calls == [("GET", "/api/fno/status")]


def test_followup_post_failure_not_retried():
    primary = ready()
    clock = [AT]
    calls = []

    def sleep(seconds):
        clock[0] += dt.timedelta(seconds=seconds)

    def request(method, path, timeout):
        calls.append((method, path))
        if method == "POST":
            raise RuntimeError("Ambiguous response")
        return ready(clock[0])

    with pytest.raises(RuntimeError, match="Ambiguous"):
        follow_up(primary, request, sleep=sleep, now=lambda: clock[0])
    assert calls == [("GET", "/api/fno/status"), ("POST", "/api/fno/run")]


def test_workflow_invokes_followup_only_after_primary_success():
    workflow = yaml.load((Path(__file__).resolve().parents[2] / ".github/workflows/fno_signals.yml").read_text(),
                         Loader=yaml.BaseLoader)
    steps = workflow["jobs"]["paper-signals"]["steps"]
    [step] = [s for s in steps if "scripts/fno_pending_followup.py" in s.get("run", "")]
    assert step["if"] == "steps.readiness.outputs.run_allowed == 'true'"
    assert step["run"].index("curl") < step["run"].index("Unknown F&O paper evaluation status") < step["run"].index("scripts/fno_pending_followup.py")
    assert "preflight_only" in workflow["on"]["workflow_dispatch"]["inputs"]
