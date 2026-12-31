"""Offline only: print the signed-body one-session publish plan, never send."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


def build_plan(day, config_hash):
    from app.fno.scheduler_claim import SlotIntent
    out = []
    for i in range(24):
        intents = [SlotIntent(day, i, config_hash)]
        try:
            intents.append(SlotIntent(day, i, config_hash, "followup"))
        except ValueError:
            pass  # no possible new pending entry after the fixed entry cutoff
        for intent in intents:
            body = intent.body()
            out.append({"slot_index": i, "phase": intent.phase, "intended_at": intent.intended.isoformat(), "body": body,
                    "headers": {"Content-Type": "application/json",
                                "Upstash-Not-Before": str(int(intent.intended.timestamp())),
                                "Upstash-Retries": "0",
                                "Upstash-Deduplication-Id": hashlib.sha256(body.encode()).hexdigest()}})
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print an offline F&O paper-slot plan; no network.")
    parser.add_argument("session", type=dt.date.fromisoformat)
    parser.add_argument("config_hash")
    args = parser.parse_args()
    print(json.dumps(build_plan(args.session, args.config_hash), indent=2))
