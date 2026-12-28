"""Manual source-mapped issuer-filing validation; produces private dry-run candidates.

Public issuer files are reviewed manually. Nothing here fetches a URL or writes
a live DB, promotes a strategy, infers a sector median, or imports a raw PDF.
The source registry is deliberately limited to the three reviewed Q2 FY27
documents; adding a filing requires a new reviewed source mapping.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path


@dataclass(frozen=True)
class FilingSource:
    symbol: str
    isin: str
    filing_date: dt.date
    url: str
    statement_page: int
    unit: str
    revenue_kind: str
    revenue_row: str
    profit_row: str


PERIOD = dt.date(2026, 9, 30)
COMPARISON = dt.date(2025, 9, 30)
# Each link is an official, signed issuer submission; the date is the date on
# the cover letter, not a guessed exchange receipt timestamp. Page is 1-based.
SOURCES = {
    "BKT_Q2FY27": FilingSource("BALKRISIND", "INE787D01026", dt.date(2026, 11, 4),
        "https://www.bkt-tires.com/wp-content/uploads/2026/11/Outcome-of-Board-meeting-dated-4.11.2026.pdf",
        2, "INR_CRORE", "REVENUE_FROM_OPERATIONS", "I. Revenue from Operations", "IX. Profit for the period"),
    "RIL_Q2FY27": FilingSource("RELIANCE", "INE002A01018", dt.date(2026, 10, 30),
        "https://www.ril.com/sites/default/files/2026-11/SE_IFF.pdf",
        10, "INR_CRORE", "REVENUE_FROM_OPERATIONS", "Revenue from Operations",
        "Profit After Tax and Share of Profit / (Loss) of Associates and Joint Ventures"),
    "IDFC_Q2FY27": FilingSource("IDFCFIRSTB", "INE092T01019", dt.date(2026, 10, 24),
        "https://www.idfcfirst.bank.in/content/dam/idfcfirstbank/pdf/financial-results/IDFC-FIRST-Bank-Integrated-filling-financials-26-27-Q2.pdf",
        13, "INR_LAKH", "BANK_TOTAL_INCOME", "3 TOTAL INCOME", "16 Consolidated Net Profit / (Loss) for the period"),
}
NULL_METRICS = ("op_margin", "roce", "roe", "debt_equity", "interest_coverage", "pe", "sector_median_pe",
                "promoter_holding", "pledge_pct")
INPUT_FIELDS = frozenset(("source_key", "symbol", "isin", "filing_date", "period_end", "comparison_period_end",
    "statement_scope", "frequency", "unit", "revenue_kind", "revenue_current", "revenue_prior",
    "profit_current", "profit_prior", "source_url", "statement_page", "reviewed_on"))


def parse_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Date must be exact YYYY-MM-DD")
    return dt.date.fromisoformat(value)


def parse_amount(value):
    # Transcribe only normalized numeric cells; reject OCR artefacts, currency
    # separators, percent strings, scientific notation, NaN and booleans.
    if not isinstance(value, str) or not re.fullmatch(r"-?\d{1,18}(?:\.\d{1,6})?", value):
        raise ValueError("Expected a manually verified decimal amount")
    return Decimal(value)


def percent_yoy(current, prior):
    # Do not turn a prior loss or zero into a misleading positive growth rate.
    if prior <= 0:
        return None
    return float(((current - prior) / prior * 100).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))


def validate_filing(row, observed_as_of):
    if not isinstance(row, dict) or frozenset(row) != INPUT_FIELDS:
        raise ValueError("Filing record fields must exactly match the reviewed input schema")
    key = row["source_key"]
    if not isinstance(key, str) or key not in SOURCES:
        raise ValueError("Unreviewed issuer source")
    source = SOURCES[key]
    filing, period, comparison, reviewed = [parse_day(row[k]) for k in
        ("filing_date", "period_end", "comparison_period_end", "reviewed_on")]
    if (row["symbol"], row["isin"], filing, row["source_url"], row["statement_page"],
        row["unit"], row["revenue_kind"]) != (
        source.symbol, source.isin, source.filing_date, source.url, source.statement_page, source.unit, source.revenue_kind):
        raise ValueError("Input identity, filing, source, page, units or metric definition do not match reviewed registry")
    if row["statement_scope"] != "CONSOLIDATED" or row["frequency"] != "QUARTER":
        raise ValueError("Standalone, year-to-date and annual figures are not quarterly consolidated comparisons")
    if period != PERIOD or comparison != COMPARISON or not period < filing <= reviewed <= observed_as_of:
        raise ValueError("Wrong comparative period, filing date or future review")
    rev = percent_yoy(parse_amount(row["revenue_current"]),parse_amount(row["revenue_prior"]))
    profit = percent_yoy(parse_amount(row["profit_current"]),parse_amount(row["profit_prior"]))
    # Statutory bank total income includes interest and other income; retain
    # distinct descriptive evidence until the revenue mapping is adjudicated.
    regular_revenue = rev if source.revenue_kind == "REVENUE_FROM_OPERATIONS" else None
    bank_total_income = rev if source.revenue_kind == "BANK_TOTAL_INCOME" else None
    snapshot_data = {"period_end":period.isoformat(), "revenue_yoy":regular_revenue,
                     "profit_yoy":profit, **dict.fromkeys(NULL_METRICS)}
    coverage = "PARTIAL" if regular_revenue is not None or profit is not None else "NONE"
    return {
        "symbol": source.symbol, "isin": source.isin, "market": "IN",
        "source":"issuer_official_manual", "status":"PARTIAL_DRY_RUN" if coverage=="PARTIAL" else "INSUFFICIENT_DRY_RUN",
        "snapshot_candidate":{"symbol":source.symbol,"market":"IN","as_of":filing.isoformat(),
                              "source":"issuer_official_manual","data":snapshot_data,
                              "expected_completeness":coverage},
        "bank_total_income_yoy_pct":bank_total_income,
        "valuation_status":"UNKNOWN","quality_status":"UNKNOWN",
        "full_valuation_eligible":False,"trade_ready":False,"database_imported":False,
        "provenance":{"filing_date":filing.isoformat(),"filing_date_kind":"SIGNED_ISSUER_SUBMISSION_DATE",
                      "exchange_receipt_timestamp_verified":False,"reviewed_on":reviewed.isoformat(),
                      "source_url":source.url,"cover_page":1,"statement_page":source.statement_page,
                      "statement_scope":"CONSOLIDATED","frequency":"QUARTER","unit":source.unit,
                      "period_end":period.isoformat(),"comparison_period_end":comparison.isoformat(),
                      "revenue_kind":source.revenue_kind,"revenue_row":source.revenue_row,
                      "profit_row":source.profit_row,"manual_transcription":True,
                      "point_in_time_backtest_ready":False},
    }


def prepare_batch(rows, observed_as_of):
    if not isinstance(rows,list) or not 1 <= len(rows) <= len(SOURCES):
        raise ValueError("Only the bounded three-issuer pilot is permitted")
    candidates=[validate_filing(r,observed_as_of) for r in rows]
    if len({r["isin"] for r in candidates})!=len(candidates):
        raise ValueError("Duplicate exact issuer identity")
    return {"scope":"PRIVATE_MANUAL_ISSUER_FILING_VALIDATION", "as_of":observed_as_of.isoformat(),
            "partial_candidates":sum(r["status"]=="PARTIAL_DRY_RUN" for r in candidates),
            "full_valuation_candidates":0,"database_imported":False,"paper_study_unchanged":True,
            "valuation_benchmark":"UNKNOWN: certified comparable sector peer median unavailable",
            "candidates":candidates}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reviewed-input",type=Path,required=True)
    p.add_argument("--report",type=Path,required=True)
    p.add_argument("--as-of",type=dt.date.fromisoformat,required=True)
    p.add_argument("--private-use",action="store_true",required=True)
    x=p.parse_args()
    # Validate privately from the existing ignored data folder, not an HTTP
    # endpoint, scheduler, database loader or public source distribution.
    from app.settings import settings
    source=x.reviewed_input.resolve()
    report=x.report.resolve()
    if (settings.is_production or not x.private_use or source==report or source.parent!=report.parent
        or source.parent.name!="nse_discovery" or source.parent.parent.name!="data"
        or not source.name.startswith("issuer_filing_review_") or not report.name.startswith("issuer_filing_validation_")
        or source.suffix!=".json" or report.suffix!=".json"):
        raise SystemExit("Use owner-private local ignored data/nse_discovery files only")
    if x.as_of>dt.date.today():
        raise SystemExit("Future review date not allowed")
    if source.stat().st_size>16000:
        raise SystemExit("Bounded manually reviewed input exceeds limit")
    rows=json.loads(source.read_text(encoding="utf-8"))
    validated=prepare_batch(rows,x.as_of)
    with report.open("x",encoding="utf-8") as stream:
        json.dump(validated,stream,indent=2,allow_nan=False)
    print(json.dumps({k:validated[k] for k in ("scope","as_of","partial_candidates","full_valuation_candidates","database_imported")}))


if __name__=="__main__":
    main()
