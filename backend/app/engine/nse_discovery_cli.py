"""Manual local NSE discovery worker. No automatic schedule or trading activation."""
import argparse
import csv
import json
from pathlib import Path

from app.engine.nse_discovery import UpstoxDiscoveryClient, clean_symbol
from app.engine.nse_discovery_store import DiscoveryStore, RequestBudget
from app.settings import DATA_DIR


def tiers() -> dict[str, str]:
    result = {}
    for name, tier in (("nifty100.csv", "Large"), ("niftymidcap150.csv", "Mid")):
        path = DATA_DIR / "universe" / name
        if path.exists():
            with path.open(encoding="utf-8") as stream:
                for row in csv.DictReader(stream):
                    symbol = clean_symbol(row.get("symbol"))
                    if symbol:
                        result.setdefault(symbol, tier)
    return result


def main() -> int:
    from app.engine.nse_discovery_store import run_batch
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, help="Private local cache path (never commit or publish)")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("refresh-master", help="One public BOD master download; no historical requests")
    sub.add_parser("status", help="Read cached aggregate coverage, no external service")
    batch = sub.add_parser("run-batch", help="Run one bounded manual discovery batch")
    batch.add_argument("--requests", type=int, default=60, help="Maximum provider requests this invocation, not a universe cap")
    batch.add_argument("--sample-symbols", help="Explicit small diagnostic only (up to five comma-separated NSE symbols)")
    args = parser.parse_args()
    store = DiscoveryStore(args.db)
    if args.action == "status":
        result = store.report(limit=0)
    elif args.action == "refresh-master":
        result = store.refresh_master(UpstoxDiscoveryClient(), tiers())
    else:
        sample = [clean_symbol(s) for s in args.sample_symbols.split(",") if s.strip()] if args.sample_symbols else None
        if sample and (len(sample) > 5 or args.requests > 5):
            parser.error("Diagnostic sample must explicitly use --requests <= 5 and up to five symbols")
        try:
            result = run_batch(store, UpstoxDiscoveryClient(), budget=RequestBudget(per_batch=args.requests), symbols=sample)
        except ValueError as exc:
            parser.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("status") not in {"AUTH_REQUIRED", "MASTER_NOT_READY", "MASTER_STALE", "MASTER_FETCH_ERROR", "BUSY"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
