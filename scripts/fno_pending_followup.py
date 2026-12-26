"""One bounded paper-only next-quote observation after a successful scheduled run.

This runner does not generate signals, set server time, change risk limits, or
invent fills. The backend still validates a genuinely later fresh quote and
the original signal expiry. No retries of a POST are permitted.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

WAIT_SECONDS = 60
STATUS_TIMEOUT = 25
EVALUATION_TIMEOUT = 90
MARGIN_SECONDS = 5
IST = ZoneInfo("Asia/Kolkata")
UTC = dt.timezone.utc
VALID_RESULTS = {
    "READY", "NO_ELIGIBLE_CONTRACT", "NO_SIGNAL", "MARKET_CLOSED",
    "DISABLED", "OK", "ALREADY_CURRENT", "ALREADY_RUNNING",
    "ENTRY_CUTOFF", "WAITING_BARS",
}


def aware(value) -> dt.datetime:
    if not isinstance(value, str):
        raise ValueError("Missing observation time")
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Observation time must include offset")
    return parsed.astimezone(UTC)


def pending_keys(payload: dict, now: dt.datetime, remaining_seconds: int) -> set:
    """Only original, enabled, same-session, unexpired paper signals qualify."""
    if not isinstance(payload, dict) or any(payload.get(key) is not True for key in (
        "paper_only", "calendar_open", "run_allowed", "provider_market_open"
    )) or payload.get("status") != "READY":
        return set()
    if payload.get("storage_available") is not True:
        return set()
    try:
        effective_now = max(now, aware(payload.get("server_time")))
    except (ValueError, TypeError, OverflowError):
        return set()
    day = effective_now.astimezone(IST).date().isoformat()
    if payload.get("session_date") != day:
        return set()
    accounts = payload.get("accounts")
    if not isinstance(accounts, list):
        return set()
    keys = set()
    for account in accounts:
        if not isinstance(account, dict) or account.get("enabled") is not True or account.get("open_position"):
            continue
        sid = account.get("strategy_id")
        pending = account.get("pending_signal")
        if not isinstance(sid, str) or not isinstance(pending, dict) or pending.get("session_date") != day:
            continue
        key = pending.get("signal_key")
        if not isinstance(key, str) or not key:
            continue
        try:
            created, expiry = aware(pending.get("created_at")), aware(pending.get("expires_at"))
        except (ValueError, TypeError, OverflowError):
            continue
        if created > effective_now or expiry <= created:
            continue
        if (expiry - effective_now).total_seconds() <= remaining_seconds:
            continue
        keys.add((sid, key, created, expiry))
    return keys


def follow_up(primary, request_json, *, sleep=time.sleep, now=lambda: dt.datetime.now(UTC)) -> bool:
    original = pending_keys(primary, now(),
                            WAIT_SECONDS + STATUS_TIMEOUT + EVALUATION_TIMEOUT + MARGIN_SECONDS)
    if not original:
        print("No timely pending paper signal; no additional evaluation.")
        return False
    sleep(WAIT_SECONDS)
    current = request_json("GET", "/api/fno/status", STATUS_TIMEOUT)
    still_pending = pending_keys(current, now(), EVALUATION_TIMEOUT + MARGIN_SECONDS)
    if not (original & still_pending):
        print("Original pending signals resolved, expired, or not safely observable; no additional evaluation.")
        return False
    # Never retry a failed/ambiguous POST. A later scheduled slot can safely read
    # the persisted state; the backend, not this runner, determines any fill.
    result = request_json("POST", "/api/fno/run", EVALUATION_TIMEOUT)
    status = result.get("status") if isinstance(result, dict) else None
    if not isinstance(result, dict) or result.get("paper_only") is not True or not isinstance(status, str) or status not in VALID_RESULTS:
        raise RuntimeError("Follow-up did not return a valid paper evaluation")
    print("Bounded paper follow-up status:", status)
    return True


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    primary = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    base = os.environ["BACKEND_URL"].rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise SystemExit("Invalid HTTPS backend base URL.")
    token = os.environ["API_TOKEN"]
    if not token:
        raise SystemExit("Missing API token.")
    opener = build_opener(NoRedirect())

    def request_json(method, path, timeout):
        request = Request(base + path, method=method,
                          headers={"Authorization": "Bearer " + token})
        try:
            with opener.open(request, timeout=timeout) as response:
                raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise ValueError("Response is too large")
                return json.loads(raw)
        except Exception:
            # Avoid exception text, URLs, headers or bodies in Actions logs.
            raise RuntimeError("Private paper follow-up request was not confirmed; no retry.") from None

    try:
        follow_up(primary, request_json)
    except RuntimeError as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
