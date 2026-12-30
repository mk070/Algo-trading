"""Offline reconciliation: read-only export of QStash and isolated receiver logs."""
from __future__ import annotations

import argparse
import base64
import json
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

# Standalone report does not need signing keys or SDK imports.
GATE_MS = 180_000
SLOT_MS = 900_000


def report(session: str, url: str, schedule_id: str, logs: list[dict],
           receipts: list[dict], now_ms: int) -> dict:
    start = int(datetime.fromisoformat(session + "T04:02:00+00:00").timestamp() * 1000)
    slots = [start + SLOT_MS*i for i in range(24)]
    expected_id = "nitiarc-qstash-timing-v1-" + session
    body = json.dumps({"kind": "scheduled", "test_id": expected_id}, separators=(",", ":"), sort_keys=True)
    expected_body = base64.b64encode(body.encode()).decode()
    events, actual = defaultdict(list), defaultdict(list)
    malformed = 0
    for e in logs:
        if e.get("scheduleId") != schedule_id or e.get("url") != url:
            continue
        mid = e.get("messageId")
        if not isinstance(mid, str) or not mid or type(e.get("time")) is not int:
            malformed += 1
            continue
        events[mid].append(e)
    for r in receipts:
        if (r.get("event") != "nitiarc_qstash_timing_receipt_v1"
                or r.get("test_id") != expected_id or r.get("kind") != "scheduled"
                or r.get("schedule_id") != schedule_id):
            continue
        mid = r.get("message_id")
        if not isinstance(mid, str) or not mid or type(r.get("received_ms")) is not int:
            malformed += 1
            continue
        actual[mid].append(r)

    per_slot, unattributed = defaultdict(list), []
    for mid, es in events.items():
        created = [e for e in es if e.get("state") == "CREATED"]
        delivered = [e for e in es if e.get("state") == "DELIVERED"]
        rs = actual.get(mid, [])
        # Body present on CREATED is required. No guessing the original intended
        # slot from receipt time. Missing/ambiguous creation invalidates evidence.
        if len(created) != 1 or created[0].get("body") != expected_body:
            unattributed.append(mid)
            continue
        c = created[0]["time"]
        candidates = [s for s in slots if s <= c < s+GATE_MS]
        if len(candidates) != 1:
            unattributed.append(mid)
            continue
        slot = candidates[0]
        first = min((r["received_ms"] for r in rs), default=None)
        retry_or_error = any(e.get("state") in {"RETRY", "ERROR", "FAILED", "CANCELLED", "CANCEL_REQUESTED"}
                             for e in es)
        good_receipt = (len(rs) == 1 and rs[0].get("status") == "RECEIVED_ONLY"
                        and type(rs[0].get("retried")) is int and rs[0]["retried"] == 0
                        and first is not None and c <= first < slot + GATE_MS)
        good_delivery = len(delivered) == 1 and first is not None and delivered[0]["time"] >= first
        per_slot[slot].append({
            "message_id": mid, "created_delay_ms": c-slot,
            "receipt_delay_ms": None if first is None else first-slot,
            "receipt_count": len(rs), "delivered": good_delivery,
            "retry_or_error": retry_or_error,
            "verified_on_time": good_receipt and good_delivery and not retry_or_error,
        })
    unattributed.extend(mid for mid in actual if mid not in events)
    output = []
    for slot in slots:
        observed = per_slot[slot]
        if len(observed) > 1:
            status = "AMBIGUOUS_DUPLICATE"
        elif len(observed) == 1:
            status = "VERIFIED_ON_TIME" if observed[0]["verified_on_time"] else "UNVERIFIED_OR_LATE"
        else:
            status = "NOT_DUE" if now_ms < slot+GATE_MS else "MISSING"
        output.append({"scheduled_utc": datetime.fromtimestamp(slot/1000, timezone.utc).isoformat(),
                       "status": status, "evidence": observed})
    verified = sum(r["status"] == "VERIFIED_ON_TIME" for r in output)
    return {
        "test_id": expected_id, "planned": 24, "verified_on_time": verified,
        "unattributed_message_ids": sorted(set(unattributed)), "malformed": malformed,
        "session_timing_pass": verified == 24 and not unattributed and malformed == 0,
        "scope": "TIMING_ONLY_NOT_PAPER_EXECUTION", "slots": output,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("session", type=date.fromisoformat)
    parser.add_argument("url")
    parser.add_argument("schedule_id")
    parser.add_argument("qstash_logs", type=Path)
    parser.add_argument("receiver_receipts", type=Path)
    args = parser.parse_args()
    # Export complete QStash page arrays; verify pagination before running.
    logs = json.loads(args.qstash_logs.read_text())
    receipts = json.loads(args.receiver_receipts.read_text())
    if not isinstance(logs, list) or not isinstance(receipts, list):
        parser.error("Provide complete JSON arrays of matching logs and receipts")
    result = report(args.session.isoformat(), args.url, args.schedule_id,
                    logs, receipts, int(datetime.now(timezone.utc).timestamp()*1000))
    print(json.dumps(result, indent=2))
    return 0 if result["session_timing_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
