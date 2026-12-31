from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.api.routes_system import get_fundamentals
from app.engine.india_fundamental_report import get_india_fundamental_report
from app.main import app
from app.models import Instrument, FundamentalSnapshot


TODAY = date(2026, 12, 30)


def test_real_source_rows_read_only_no_provider(mem_db):
    report = get_india_fundamental_report("BALKRISIND", mem_db, today=TODAY)
    filing = report["filing"]
    assert report["status"] == "PARTIAL"
    assert report["stored_snapshot"] is None
    assert filing["published_on"] == "2026-11-04"
    assert filing["period_end"] == "2026-09-30"
    assert filing["source_url"].startswith("https://www.bkt-tires.com/")
    revenue = next(m for m in filing["metrics"] if m["label"] == "Revenue from operations")
    assert revenue == {"label": "Revenue from operations", "value": 3471.74, "previous": 2393.45, "unit": "INR crore"}
    assert "overall_score" not in report and "verdict" not in report
    assert mem_db.query(FundamentalSnapshot).count() == 0


def test_exact_default_and_paper_watch_symbols(mem_db):
    for symbol in ["INDUSINDBK", "TMPV", "HDFCBANK", "RELIANCE", "ICICIBANK", "INFY", "TCS",
                   "IDFCFIRSTB", "BALKRISIND", "TATACONSUM"]:
        r = get_india_fundamental_report(symbol, mem_db, today=TODAY)
        assert r["filing"]["source_url"].startswith("https://")
        assert len(r["filing"]["metrics"]) >= 5
        assert r["status"] == "PARTIAL"
        assert all(metric["value"] is not None for metric in r["filing"]["metrics"])
    indus = get_india_fundamental_report("INDUSINDBK", mem_db, today=TODAY)
    assert indus["filing"]["metrics"][1]["previous"] == -437
    assert get_india_fundamental_report("TATAMOTORS", mem_db, today=TODAY)["filing"] is None
    assert get_india_fundamental_report("TMPV", mem_db, today=TODAY)["filing"]["company"] == "Tata Motors Passenger Vehicles Limited"
    assert get_india_fundamental_report("BALKRISIND", mem_db, today=date(2026, 11, 3))["filing"] is None
    assert get_india_fundamental_report("BALKRISIND", mem_db, today=date(2027, 3, 1))["filing"]["freshness"] == "HISTORICAL"


def test_snapshot_latest_exact_market_null_and_real_zero(mem_db):
    mem_db.add(Instrument(symbol="SAMPLE", market="IN", name="Example Co"))
    mem_db.add_all([
        FundamentalSnapshot(symbol="SAMPLE", market="IN", as_of=date(2026, 9, 1), source="Owner CSV", pe=15),
        FundamentalSnapshot(symbol="SAMPLE", market="US", as_of=TODAY, source="Wrong market", pe=99),
        FundamentalSnapshot(symbol="SAMPLE", market="IN", as_of=TODAY, source="Owner CSV", period_end="2026-09-30", pledge_pct=0, pe=None),
        FundamentalSnapshot(symbol="SAMPLE", market="IN", as_of=date(2027, 1, 1), source="Future", pe=22),
    ])
    mem_db.flush()
    with patch.object(mem_db, "commit", side_effect=AssertionError("GET must not write")):
        r = get_india_fundamental_report("sample", mem_db, today=TODAY)
    assert r["company"] == "Example Co"
    assert r["filing"] is None
    assert r["status"] == "PARTIAL"
    snap = r["stored_snapshot"]
    assert snap["source"] == "Owner CSV"
    assert snap["recorded_fields"] == 1
    assert next(m for m in snap["metrics"] if m["label"] == "Promoter pledged shares")["value"] == 0
    assert next(m for m in snap["metrics"] if m["label"] == "Reported snapshot P/E")["value"] is None


def test_missing_symbol_has_no_guessed_values(mem_db):
    r = get_india_fundamental_report("UNKNOWN", mem_db, today=TODAY)
    assert r["status"] == "NOT_AVAILABLE"
    assert r["stored_snapshot"] is None and r["filing"] is None


def test_india_api_bypasses_yfinance(mem_db):
    with patch("yfinance.Ticker", side_effect=AssertionError("Must not request yfinance")):
        r = get_fundamentals("RELIANCE", "IN", mem_db)
    assert r["report_kind"] == "INDIA_FUNDAMENTAL_EVIDENCE_V1"


def test_http_route_contract():
    with patch("app.engine.india_fundamental_report.date", wraps=date) as mocked:
        mocked.today.return_value = TODAY
        response = TestClient(app).get("/api/fundamentals/RELIANCE?market=IN")
    assert response.status_code == 200
    r = response.json()
    assert r["symbol"] == "RELIANCE" and r["filing"]["metrics"][0]["value"] == 332861
    assert TestClient(app).get("/api/fundamentals/RELIANCE%20OTHER?market=IN").status_code == 422


def test_dec31_new_holdings_exact_dated_issuer_evidence(mem_db):
    expected = {
        "BAJFINANCE": ("2026-10-19", "Operating revenue", 24546.37, 19990.42),
        "FEDERALBNK": ("2026-10-16", "Total income", 9903.41, 8321.46),
        "SUNPHARMA": ("2026-10-30", "Total sales", 16100.01, 14405.22),
    }
    with patch("yfinance.Ticker", side_effect=AssertionError("No provider fetch")):
        for symbol, (published, label, latest, prior) in expected.items():
            assert get_india_fundamental_report(symbol, mem_db, today=TODAY)["filing"] is None
            report = get_india_fundamental_report(symbol, mem_db, today=date(2026, 12, 31))
            filing = report["filing"]
            assert filing["reviewed_on"] == "2026-12-31"
            assert filing["period_end"] == "2026-09-30"
            assert filing["published_on"] == published
            assert report["status"] == "PARTIAL" and report["stored_snapshot"] is None
            assert filing["metrics"][0] == {"label": label, "value": latest, "previous": prior, "unit": "INR crore"}
            assert "overall_score" not in report and "verdict" not in report
        sun = get_india_fundamental_report("SUNPHARMA", mem_db, today=date(2026, 12, 31))
        profits = {m["label"]: m["value"] for m in sun["filing"]["metrics"]}
        assert profits["Reported net profit"] == 1988.5
        assert profits["Adjusted net profit (issuer reported)"] == 3162.0
    assert mem_db.query(FundamentalSnapshot).count() == 0
