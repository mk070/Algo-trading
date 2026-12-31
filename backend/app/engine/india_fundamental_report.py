"""Read-only India fundamentals display; separate from signals and trading.

The issuer-filing comparison set below is manually reviewed, bounded and dated.
It is NOT a current provider feed, an automated filing importer, or a valuation
calculator. Never merge it into FundamentalSnapshot or paper rule inputs.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import math
import re

from sqlalchemy.orm import Session

from app.models import FundamentalSnapshot, Instrument

_PER = "2026-09-30"
_REVIEWED = "2026-12-30"


def _metric(label, value, unit, previous=None):
    # Previous, if supplied, is SAME PERIOD one year earlier, not last quarter.
    return {"label": label, "value": value, "unit": unit, "previous": previous}


def _filing(name, basis, published, url, location, metrics, note=None, *, reviewed_on=_REVIEWED):
    return {
        "company": name, "basis": basis, "period_end": _PER,
        "comparison_period_end": "2025-09-30",
        "published_on": published, "reviewed_on": reviewed_on,
        "source_url": url, "source_location": location,
        "source": "Issuer filing / earnings release",
        "metrics": metrics, "note": note,
    }


# Source facts, not whole documents. Distinct accounting definitions (bank NII,
# reported PAT vs adjusted PBT, USD millions vs INR crores) remain separate.
_FILINGS = {
    "BALKRISIND": _filing(
        "Balkrishna Industries Limited", "Consolidated, unaudited", "2026-11-04",
        "https://www.bkt-tires.com/wp-content/uploads/2026/11/Financial-Data_2026-27_Quarter-2.pdf",
        "PDF pp. 1–2 (quarter results, balance sheet); p. 4 (board approval)",
        [
            _metric("Revenue from operations", 3471.74, "INR crore", 2393.45),
            _metric("Profit for the period", 292.62, "INR crore", 273.19),
            _metric("Profit before tax", 389.36, "INR crore", 357.30),
            _metric("Basic/diluted EPS (quarter)", 15.13, "INR per share", 14.13),
            _metric("Total equity (period end)", 11664.17, "INR crore"),
        ],
    ),
    "RELIANCE": _filing(
        "Reliance Industries Limited", "Consolidated, unaudited", "2026-10-30",
        "https://www.ril.com/sites/default/files/2026-10/SE_30102026_Results.pdf",
        "PDF pp. 10–11 (consolidated statement and ratios)",
        [
            _metric("Revenue from operations (excludes GST)", 332861, "INR crore", 258898),
            _metric("PAT including associates / JVs", 29550, "INR crore", 22092),
            _metric("Profit attributable to owners", 25548, "INR crore", 18165),
            _metric("Operating margin", 11.4, "%", 11.1),
            _metric("Debt/equity ratio", 0.41, "x", 0.40),
            _metric("Interest service coverage ratio", 5.55, "x", 5.27),
            _metric("Basic EPS (quarter, not annualised)", 18.88, "INR per share", 13.42),
        ],
    ),
    "INDUSINDBK": _filing(
        "IndusInd Bank Limited", "Consolidated, unaudited", "2026-10-23",
        "https://bank.indusind.bank.in/content/dam/indusind-corporate/investors/QuarterFinancialResults/FY2026-2027/Quarter2/Press-Release-Q2-FY27.pdf",
        "Issuer earnings release, consolidated highlights",
        [
            _metric("Net interest income", 4569, "INR crore", 4409),
            _metric("Net profit / (loss)", 1242, "INR crore", -437),
            _metric("Net interest margin", 3.23, "%", 3.32),
            _metric("Gross NPA ratio", 2.73, "%", 3.60),
            _metric("Net NPA ratio", 0.83, "%", 1.04),
            _metric("Capital adequacy ratio", 16.59, "%", 17.10),
        ],
    ),
    "IDFCFIRSTB": _filing(
        "IDFC FIRST Bank Limited", "Bank-reported highlights; consolidation basis not explicit in highlighted figures",
        "2026-10-24",
        "https://nsearchives.nseindia.in/corporate/IDFCFIRSTB_24102026170906_BM_Press_Release_Q2FY27.pdf",
        "PDF p. 2 (bank results press release)",
        [
            _metric("Profit after tax", 1045, "INR crore"),
            _metric("PAT year-on-year growth (issuer reported)", 196.5, "%"),
            _metric("Core operating profit (excludes trading gains)", 2527, "INR crore"),
            _metric("Gross NPA ratio", 1.32, "%"),
            _metric("Net NPA ratio", 0.40, "%"),
            _metric("Return on assets (quarter)", 0.93, "%"),
        ],
    ),
    "HDFCBANK": _filing(
        "HDFC Bank Limited", "Standalone Indian GAAP, unaudited", "2026-10-17",
        "https://nsearchives.nseindia.in/corporate/HDFCBANK_17102026135520_OutcomeofBMResults_17oct2026.pdf",
        "Issuer news release, standalone quarterly results and capital adequacy",
        [
            _metric("Net revenue (NII + other income)", 48450, "INR crore", 45900),
            _metric("Net interest income", 34620, "INR crore", 31550),
            _metric("Profit after tax", 19510, "INR crore"),
            _metric("PAT year-on-year growth (issuer reported)", 4.7, "%"),
            _metric("Net interest margin (on total assets)", 3.16, "%"),
            _metric("Capital adequacy ratio", 18.9, "%", 20.0),
        ], "Money values converted from issuer's ₹ billion to ₹ crore (×100).",
    ),
    "ICICIBANK": _filing(
        "ICICI Bank Limited", "Standalone Indian GAAP, unaudited", "2026-10-17",
        "https://nsearchives.nseindia.in/corporate/ICICI2022_17102026152039_NSEBSE17102026.pdf",
        "Issuer release, standalone quarterly results and asset quality",
        [
            _metric("Net interest income", 25339, "INR crore", 21529),
            _metric("Profit after tax", 14843, "INR crore", 12359),
            _metric("Net interest margin", 4.18, "%", 4.30),
            _metric("Gross NPA ratio", 1.20, "%", 1.58),
            _metric("Net NPA ratio", 0.30, "%", 0.39),
            _metric("Capital adequacy ratio", 16.68, "%"),
        ],
    ),
    "INFY": _filing(
        "Infosys Limited", "Consolidated IFRS INR", "2026-10-23",
        "https://www.infosys.com/investors/reports-filings/quarterly-results/2026-2027/q2/documents/q2-2027.pdf",
        "Financial performance indicators and condensed statement",
        [
            _metric("Revenue", 49244, "INR crore", 44490),
            _metric("Net profit (before non-controlling interests)", 7838, "INR crore", 7375),
            _metric("Operating margin", 21.0, "%", 21.0),
            _metric("Basic EPS (quarter)", 19.32, "INR per share", 17.76),
            _metric("P/E (as of period end, NOT current)", 13.1, "x", 21.2),
            _metric("Book value per share (period end)", 245, "INR per share", 249),
        ],
    ),
    "TCS": _filing(
        "Tata Consultancy Services Limited", "Consolidated IFRS, USD figures as released", "2026-10-08",
        "https://www.tcs.com/who-we-are/newsroom/press-release/tcs-financial-results-q2-fy-2027",
        "Issuer financial results, highlights and condensed income statement",
        [
            _metric("Revenue", 7642, "USD million", 7466),
            _metric("Net income", 1450, "USD million", 1464),
            _metric("Operating margin", 24.0, "%"),
            _metric("Net margin", 19.0, "%"),
            _metric("Cash from operations", 1480, "USD million"),
        ], "No currency conversion made; source reports USD.",
    ),
    "TATACONSUM": _filing(
        "Tata Consumer Products Limited", "Consolidated, issuer-reported highlights", "2026-10-26",
        "https://www.tataconsumer.com/news/results-quarter-ended-30th-september-2026",
        "Issuer consolidated results, financial highlights",
        [
            _metric("Revenue from operations", 5661, "INR crore"),
            _metric("Revenue year-on-year growth (issuer reported)", 14, "%"),
            _metric("EBITDA", 794, "INR crore"),
            _metric("Group net profit", 470, "INR crore"),
            _metric("Net profit year-on-year growth (issuer reported)", 16, "%"),
        ],
    ),
    "BAJFINANCE": _filing(
        "Bajaj Finance Limited", "Consolidated Ind AS, unaudited", "2026-10-19",
        "https://nsearchives.nseindia.com/corporate/BAJFINANCE_19102026172017_BMOutcome_19102026.pdf#page=14",
        "Issuer filing p. 14, quarterly consolidated P&L",
        [
            _metric("Operating revenue", 24546.37, "INR crore", 19990.42),
            _metric("Interest income", 21936.39, "INR crore", 17795.97),
            _metric("Profit before tax", 8537.20, "INR crore", 6608.13),
            _metric("Profit after tax", 6366.57, "INR crore", 4947.76),
            _metric("Net profit attributable to owners", 6266.20, "INR crore", 4875.36),
            _metric("Basic EPS (quarter)", 10.07, "INR per share", 7.85),
        ], reviewed_on="2026-12-31",
    ),
    "FEDERALBNK": _filing(
        "The Federal Bank Limited", "Consolidated Indian GAAP, unaudited", "2026-10-16",
        "https://www.federal.bank.in/documents/10180/0/FBL_BM%20Outcome_Q2_S.pdf#page=11",
        "Issuer filing p. 11, consolidated quarterly results",
        [
            _metric("Total income", 9903.41, "INR crore", 8321.46),
            _metric("Interest income", 8382.84, "INR crore", 7216.18),
            _metric("Operating profit before provisions", 2475.00, "INR crore", 1769.99),
            _metric("Profit before tax", 2122.00, "INR crore", 1372.55),
            _metric("Group net profit", 1498.65, "INR crore", 991.94),
            _metric("Basic EPS (quarter)", 6.07, "INR per share", 4.04),
        ], "Money values converted from INR lakh to crore (÷100); EPS unchanged.",
        reviewed_on="2026-12-31",
    ),
    "SUNPHARMA": _filing(
        "Sun Pharmaceutical Industries Limited", "Consolidated issuer-reported results", "2026-10-30",
        "https://sunpharma.com/wp-content/uploads/2026/10/Press-Release-Sun-Pharma-Q2FY27-Financial-Result.pdf",
        "Issuer press release pp. 1, 3 (quarterly results and sales/R&D table)",
        [
            _metric("Total sales", 16100.01, "INR crore", 14405.22),
            _metric("EBITDA", 4743.9, "INR crore"),
            _metric("EBITDA margin", 29.3, "%"),
            _metric("Reported net profit", 1988.5, "INR crore"),
            _metric("Adjusted net profit (issuer reported)", 3162.0, "INR crore"),
            _metric("R&D expenditure", 778.42, "INR crore", 782.65),
        ], "INR million converted to crore (÷10). Reported and adjusted profit shown separately.",
        reviewed_on="2026-12-31",
    ),
    "TMPV": _filing(
        "Tata Motors Passenger Vehicles Limited", "Consolidated Ind AS, unaudited", "2026-11-13",
        "https://nsearchives.nseindia.com/corporate/TATAMOTORSSJS_13112026161123_NSEBSEOutcome.pdf",
        "PDF p. 2, consolidated group results; NSE symbol TMPV confirmed in exchange circular NSE/CML/70875",
        [
            _metric("Revenue from operations", 96920, "INR crore", 72349),
            _metric("EBITDA margin", 6.2, "%"),
            _metric("EBIT margin", 1.1, "%"),
            _metric("PBT before exceptional items (not net profit)", 403, "INR crore"),
            _metric("Net debt (period end, rounded issuer highlight)", 50800, "INR crore"),
        ], "New ticker TMPV only; not commercial-vehicle company. Prior period reflects cyber-incident disruption.",
    ),
}

# Fields and units as defined by the existing snapshot engine. As-of is a
# snapshot record date, not a verified issuer filing date. Never assign it a
# filing source it does not contain.
_SNAPSHOT_FIELDS = (
    ("revenue_yoy", "Revenue growth YoY", "%"),
    ("profit_yoy", "Profit growth YoY", "%"),
    ("op_margin", "Operating margin", "%"),
    ("roce", "ROCE", "%"),
    ("roe", "ROE", "%"),
    ("debt_equity", "Debt/equity", "x"),
    ("interest_coverage", "Interest coverage", "x"),
    ("pe", "Reported snapshot P/E", "x"),
    ("sector_median_pe", "Reported sector median P/E", "x"),
    ("promoter_holding", "Promoter holding", "%"),
    ("pledge_pct", "Promoter pledged shares", "%"),
)


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def get_reviewed_issuer_filing(symbol: str, *, today: date | None = None) -> dict | None:
    """Exact, dated local evidence for display only. No provider, DB or scoring."""
    today = today or date.today()
    filing = _FILINGS.get(symbol.strip().upper())
    if filing is None or date.fromisoformat(filing["published_on"]) > today or date.fromisoformat(filing["reviewed_on"]) > today:
        return None
    record = deepcopy(filing)
    record["freshness"] = "HISTORICAL" if (today - date.fromisoformat(record["period_end"])).days > 120 else "DATED"
    return record


def get_india_fundamental_report(symbol: str, db: Session, *, today: date | None = None) -> dict:
    """Read exactly the requested instrument and latest stored snapshot.

    A known published filing may be displayed independently. No network,
    refresh side effects, inferred valuations, scoring, or DB writes.
    """
    symbol = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z0-9.&\-]{1,50}", symbol):
        raise ValueError("Invalid equity symbol")
    today = today or date.today()
    instrument = (
        db.query(Instrument)
        .filter(Instrument.market == "IN", Instrument.symbol == symbol, Instrument.active.is_(True))
        .order_by(Instrument.id.desc())
        .first()
    )
    snap = (
        db.query(FundamentalSnapshot)
        .filter(FundamentalSnapshot.market == "IN", FundamentalSnapshot.symbol == symbol,
                FundamentalSnapshot.as_of <= today)
        .order_by(FundamentalSnapshot.as_of.desc(), FundamentalSnapshot.id.desc())
        .first()
    )
    record = None
    if snap:
        metrics = [
            _metric(label, getattr(snap, key) if _finite(getattr(snap, key)) else None, unit)
            for key, label, unit in _SNAPSHOT_FIELDS
        ]
        record = {
            "snapshot_as_of": snap.as_of.isoformat(),
            "period_end": snap.period_end,
            "source": snap.source,
            "metrics": metrics,
            "recorded_fields": sum(m["value"] is not None for m in metrics),
            "total_fields": len(metrics),
        }

    filing = get_reviewed_issuer_filing(symbol, today=today)
    has_evidence = bool(filing or (record and record["recorded_fields"] > 0))
    return {
        "symbol": symbol, "market": "IN", "report_kind": "INDIA_FUNDAMENTAL_EVIDENCE_V1",
        "company": filing["company"] if filing else (instrument.name if instrument and instrument.name else symbol),
        "status": "PARTIAL" if has_evidence else "NOT_AVAILABLE",
        "filing": filing, "stored_snapshot": record,
        "source_policy": "Read-only. Manually reviewed issuer filings and stored snapshots; coverage is partial. No automatic external fetch or recommendation.",
        "unavailable": ["Current P/E / P/B", "Current market cap", "Comparable sector median", "Verified current promoter ownership and pledge", "Current ROE / ROCE"],
    }
