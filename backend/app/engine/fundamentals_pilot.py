"""Explicit private-only Upstox fundamentals availability pilot.

Not a scanner, valuation model, paper input, dashboard poll or database importer.
Never stores metric values, raw response payloads or credentials. The only write
to discovery SQLite is its existing shared lease/request/cooldown bookkeeping.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from app.engine.nse_discovery import MasterInstrument
from app.engine.nse_discovery_store import DiscoveryStore, RequestBudget

IST = ZoneInfo("Asia/Kolkata")
BASE = "https://api.upstox.com/v2/fundamentals"
ENDPOINTS = (
    ("KEY_RATIOS", "key-ratios", {}),
    ("QUARTERLY_CONSOLIDATED", "income-statement", {"type": "consolidated", "time_period": "quarterly", "fs": "false"}),
    ("ANNUAL_CONSOLIDATED", "income-statement", {"type": "consolidated", "time_period": "yearly", "fs": "false"}),
)
RATIOS = ("P/E", "P/B", "ROA", "ROE", "ROCE", "EV/EBITDA")
MONTHS = {name: i for i, name in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), start=1)}
REPORT_PREFIX = "fundamentals_pilot_"
MAX_SYMBOLS = 10
MAX_REQUESTS = 30


def finite(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip().removesuffix("%").replace(",", "")
    try:
        val = float(value)
        return val if math.isfinite(val) else None
    except (ValueError, TypeError, OverflowError):
        return None


def ratio_flags(payload):
    if not isinstance(payload, list):
        raise ValueError("Unexpected key-ratio shape")
    flags = {name: {"company_available": False, "sector_benchmark_available": False} for name in RATIOS}
    seen = set()
    for row in payload:
        if not isinstance(row, dict):
            raise ValueError("Unexpected ratio row")
        name = row.get("name")
        if not isinstance(name, str) or name not in flags:
            continue
        if name in seen:
            raise ValueError("Duplicate ratio")
        seen.add(name)
        flags[name] = {"company_available": finite(row.get("company_value")) is not None,
                       "sector_benchmark_available": finite(row.get("sector_value")) is not None}
    return {"ratios": flags, "sector_median_verified": False, "valuation_as_of_verified": False}


def period_key(value):
    if not isinstance(value, str):
        raise ValueError("Missing period label")
    match = re.fullmatch(r"([A-Z][a-z]{2}) (\d{4})", value.strip())
    if not match or match.group(1) not in MONTHS:
        raise ValueError("Ambiguous period label")
    year = int(match.group(2))
    if not 1900 <= year <= 2100:
        raise ValueError("Invalid year")
    return year, MONTHS[match.group(1)]


def statement_flags(payload, frequency, observed_date):
    if not isinstance(payload, dict) or payload.get("type") != "consolidated" or payload.get("time_period") != frequency or payload.get("units_in") != "crore":
        raise ValueError("Non-comparable statement type, frequency or units")
    rows = payload.get("income_statement")
    if not isinstance(rows, list):
        raise ValueError("Missing income statement")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Unexpected statement row")
        category = row.get("category")
        if category not in ("revenue", "net_profit"):
            continue
        if category in result or not isinstance(row.get("history"), list):
            raise ValueError("Duplicate or malformed statement category")
        values = {}
        for item in row["history"]:
            if not isinstance(item, dict):
                raise ValueError("Unexpected statement history")
            period = period_key(item.get("period"))
            if period in values or period > (observed_date.year, observed_date.month):
                raise ValueError("Duplicate or future period")
            values[period] = finite(item.get("value"))
        result[category] = values
    out = {}
    latest_periods = []
    for category in ("revenue", "net_profit"):
        vals = result.get(category, {})
        latest = max(vals, default=None)
        if latest:
            latest_periods.append(latest)
        prior = (latest[0]-1, latest[1]) if latest else None
        paired = bool(latest and vals[latest] is not None and prior in vals and vals[prior] is not None)
        valid_denom = paired and vals[prior] > 0
        out[category] = {
            "periods": [f"{y:04d}-{m:02d}" for y, m in sorted(vals, reverse=True)],
            "latest_available": bool(latest and vals[latest] is not None),
            "exact_year_ago_pair_available": paired,
            "positive_year_ago_denominator": bool(valid_denom),
        }
    same = len(latest_periods) == 2 and latest_periods[0] == latest_periods[1]
    return {"frequency": frequency, "categories": out, "latest_period_consistent": same,
            "both_exact_year_ago_pairs": same and all(v["exact_year_ago_pair_available"] for v in out.values()),
            "both_growth_inputs_usable": same and all(v["positive_year_ago_denominator"] for v in out.values()),
            "filing_dates_verified": False, "supplied_change_used": False}


class PilotFailure(Exception):
    def __init__(self, reason, http_status=None, cooldown=None):
        super().__init__(reason)
        self.reason, self.http_status, self.cooldown = reason, http_status, cooldown


class UpstoxPilotClient:
    def __init__(self, token, session=None):
        if not isinstance(token, str) or not token.strip():
            raise PilotFailure("AUTH_REQUIRED")
        self._headers = {"Accept": "application/json", "Authorization": "Bearer " + token.strip()}
        self._session = session or requests.Session()
        self._session.trust_env = False

    def fetch(self, instrument, endpoint, observed_date):
        name, path, params = endpoint
        if not re.fullmatch(r"INE[A-Z0-9]{9}", instrument.isin) or endpoint not in ENDPOINTS:
            raise PilotFailure("INVALID_REQUEST_IDENTITY")
        try:
            response = self._session.get(f"{BASE}/{instrument.isin}/{path}", headers=self._headers,
                                         params=params, timeout=(5, 25), allow_redirects=False)
        except requests.RequestException:
            raise PilotFailure("NETWORK_ERROR") from None
        code = response.status_code
        if code == 429:
            # Always respect at least 5 minutes and any longer provided delay.
            try:
                cooldown = max(300.0, float(response.headers.get("Retry-After", "300")))
                if not math.isfinite(cooldown):
                    cooldown = 3600.0
            except (ValueError, TypeError, OverflowError):
                cooldown = 3600.0
            raise PilotFailure("RATE_LIMITED", code, cooldown)
        if code in (401, 403):
            raise PilotFailure("AUTH_REQUIRED", code)
        if code != 200:
            raise PilotFailure("UNSUPPORTED_OR_HTTP_ERROR", code)
        try:
            body = response.json()
            if not isinstance(body, dict) or body.get("status") != "success":
                raise ValueError("Response not certified as successful")
            if name == "KEY_RATIOS":
                return ratio_flags(body.get("data"))
            return statement_flags(body.get("data"), params["time_period"], observed_date)
        except (TypeError, ValueError, KeyError, OverflowError):
            raise PilotFailure("UNRECOGNIZED_RESPONSE", code) from None

    def close(self):
        self._session.close()


def qualified_instruments(origin, target, symbols):
    if not 5 <= len(symbols) <= MAX_SYMBOLS or len(set(symbols)) != len(symbols):
        raise ValueError("Choose 5–10 unique exact qualified NSE symbols")
    if not origin.path.is_file():
        raise ValueError("Existing discovery cache required")
    placeholders = ",".join("?" for _ in symbols)
    with origin.connect() as db:
        rows = db.execute(f"""SELECT m.payload,m.signature FROM instruments m JOIN results r ON m.identity=r.identity
              WHERE m.active=1 AND m.eligible=1 AND r.status='QUALIFIED' AND r.qualified=1
              AND r.fresh=1 AND r.has_data=1 AND r.enough_history=1 AND r.signature=m.signature
              AND r.target_session=? AND m.symbol IN ({placeholders})""", (target.isoformat(), *symbols)).fetchall()
    result = {}
    for row in rows:
        payload = json.loads(row["payload"])
        instrument = MasterInstrument(**{**payload, "aliases": tuple(payload["aliases"])})
        if (instrument.symbol in result or instrument.signature != row["signature"] or not instrument.eligible
                or instrument.series != "EQ" or instrument.security_type != "NORMAL"
                or instrument.identity != "NSE_EQ|" + instrument.isin or instrument.provider_key != instrument.identity
                or not re.fullmatch(r"INE[A-Z0-9]{9}", instrument.isin)):
            raise ValueError("Ambiguous or non-equity source identity")
        result[instrument.symbol] = instrument
    if set(result) != set(symbols) or len({x.isin for x in result.values()}) != len(symbols):
        raise ValueError("All requested symbols must be distinct exact qualified ISINs in the frozen target")
    return [result[s] for s in symbols]


def _finish(origin, owner, request_id, endpoint, outcome, cooldown=None):
    with origin.connect(write=True) as db:
        db.execute("BEGIN IMMEDIATE")
        origin._renew_lease(db, owner)
        db.execute("UPDATE request_ledger SET outcome=? WHERE id=?",
                   ("FUNDAMENTALS_" + endpoint + "_" + outcome, request_id))
        if cooldown is not None:
            origin._set_meta(db, "cooldown_until", origin.clock()+max(60.0, cooldown))


def _write(path, report):
    # Replace a single owned report atomically; a crash leaves its last confirmed
    # reservation recorded. Never automatically re-request an ambiguous observation.
    tmp = path.with_suffix(".tmp")
    with tmp.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
    os.replace(tmp, path)


def run_pilot(origin, target, symbols, client, report_path, now=None):
    now = now or (lambda: dt.datetime.now(dt.timezone.utc))
    stamp = now()
    local = stamp.astimezone(IST)
    if local.time() < dt.time(16, 0) or target > local.date():
        raise ValueError("Fundamentals pilot is allowed only after 16:00 IST for a verified past/completed target")
    report_path = Path(report_path).resolve()
    if report_path.parent != origin.path.resolve().parent or not report_path.name.startswith(REPORT_PREFIX) or report_path.suffix != ".json":
        raise ValueError("Report must be named fundamentals_pilot_*.json beside the private discovery cache")
    symbols = [str(x).strip().upper() for x in symbols]
    instruments = qualified_instruments(origin, target, symbols)
    report = {"scope":"PRIVATE_AVAILABILITY_ONLY", "source":"UPSTOX_ANALYTICS", "status":"STARTING",
              "qualification_target":target.isoformat(), "started_at":stamp.isoformat(), "requests_reserved":0,
              "max_requests":len(instruments)*len(ENDPOINTS), "symbols":symbols, "observations":[],
              "snapshot_imported":False, "trade_ready":False, "paper_study_unchanged":True}
    # Exclusive creation prevents silent duplicate/automatic retries of a report.
    with report_path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    owner = origin.acquire_lease()
    if owner is None:
        report["status"] = "DISCOVERY_BUSY"
        _write(report_path, report)
        return report
    try:
        budget = RequestBudget(per_batch=MAX_REQUESTS)
        for instrument in instruments:
            for endpoint in ENDPOINTS:
                name = endpoint[0]
                if report["requests_reserved"] >= MAX_REQUESTS:
                    report["status"] = "PILOT_BUDGET"
                    _write(report_path, report)
                    return report
                request_id, blocked = origin.reserve_request(instrument, target, budget, owner)
                if blocked:
                    report["status"] = blocked
                    _write(report_path, report)
                    return report
                report["requests_reserved"] += 1
                record = {"symbol":instrument.symbol,"isin":instrument.isin,"endpoint":name,
                          "request_id":request_id,"started_at":now().isoformat(),"status":"RESERVED"}
                report["observations"].append(record)
                _write(report_path, report)
                try:
                    observed = now()
                    flags = client.fetch(instrument, endpoint, observed.astimezone(IST).date())
                    record.update(status="OK", http_status=200, observed_at=now().isoformat(), availability=flags)
                    _finish(origin, owner, request_id, name, "OK")
                except PilotFailure as exc:
                    record.update(status=exc.reason, http_status=exc.http_status, observed_at=now().isoformat())
                    _finish(origin, owner, request_id, name, exc.reason, exc.cooldown)
                    report["status"] = exc.reason
                    _write(report_path, report)
                    return report
                _write(report_path, report)
        report["status"] = "PILOT_COMPLETE"
        report["completed_at"] = now().isoformat()
        _write(report_path, report)
        return report
    finally:
        origin.release_lease(owner)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Existing private discovery SQLite")
    parser.add_argument("--target", type=dt.date.fromisoformat, required=True)
    parser.add_argument("--symbols", nargs="+", required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--private-use", action="store_true", required=True)
    args=parser.parse_args()
    # No hosted or production execution; no fallback to an order-capable token.
    from app.settings import settings
    from dotenv import dotenv_values
    if settings.is_production or not args.private_use:
        raise SystemExit("Private local development only")
    token=dotenv_values(args.env_file).get("UPSTOX_ANALYTICS_TOKEN")
    try:
        client=UpstoxPilotClient(token)
    except PilotFailure:
        raise SystemExit("Read-only Analytics token unavailable") from None
    try:
        report=run_pilot(DiscoveryStore(args.source),args.target,args.symbols,client,args.report)
        # Stdout is aggregate only. No financial values, provider payloads or credentials.
        print(json.dumps({"status":report["status"],"requests_reserved":report["requests_reserved"],
                          "successful":sum(r["status"]=="OK" for r in report["observations"]),
                          "snapshot_imported":False,"trade_ready":False}))
    finally:
        client.close()


if __name__ == "__main__":
    main()
