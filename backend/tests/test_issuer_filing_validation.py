import copy
import datetime as dt
import pytest

from app.engine.issuer_filing_validation import SOURCES, validate_filing, prepare_batch


AS_OF=dt.date(2026,12,28)


def make_row(key="BKT_Q2FY27"):
    spec=SOURCES[key]
    return {"source_key":key,"symbol":spec.symbol,"isin":spec.isin,"filing_date":spec.filing_date.isoformat(),
            "period_end":"2026-09-30","comparison_period_end":"2025-09-30","statement_scope":"CONSOLIDATED",
            "frequency":"QUARTER","unit":spec.unit,"revenue_kind":spec.revenue_kind,
            # Synthetic fixtures only: do not commit even manually copied issuer financial values.
            "revenue_current":"120","revenue_prior":"100",
            "profit_current":"12","profit_prior":"10","source_url":spec.url,
            "statement_page":spec.statement_page,"reviewed_on":AS_OF.isoformat()}


def test_partial_for_all_not_value_eligible():
    result=prepare_batch([make_row(k) for k in SOURCES],AS_OF)
    assert result["partial_candidates"]==3 and result["full_valuation_candidates"]==0
    assert not result["database_imported"] and result["paper_study_unchanged"]
    for row in result["candidates"]:
        d=row["snapshot_candidate"]["data"]
        assert row["status"]=="PARTIAL_DRY_RUN" and d["profit_yoy"]==20
        assert d["sector_median_pe"] is None and d["pe"] is None and d["roce"] is None and d["roe"] is None
        assert not row["full_valuation_eligible"] and not row["trade_ready"]
        assert not row["provenance"]["point_in_time_backtest_ready"]
    bank=next(r for r in result["candidates"] if r["symbol"]=="IDFCFIRSTB")
    assert bank["bank_total_income_yoy_pct"]==20
    assert bank["snapshot_candidate"]["data"]["revenue_yoy"] is None


@pytest.mark.parametrize("key,value",[
    ("comparison_period_end","2026-06-30"),("period_end","2026-06-30"),
    ("filing_date","2026-09-30"),("reviewed_on","2027-01-01"),("unit","INR_LAKH"),
    ("source_url","https://example.org/not-a-filing"),("isin","INE000000000"),
    ("symbol","WRONG"),("statement_page",1),("statement_scope","STANDALONE"),
    ("frequency","HALF_YEAR"),("revenue_kind","GROSS_REVENUE"),
    ("revenue_current","10%"),("profit_current","NaN"),("profit_prior",True)
])
def test_reject_unverified_mapping_or_ambiguous_amount(key,value):
    row=make_row()
    row[key]=value
    with pytest.raises(ValueError):
        validate_filing(row,AS_OF)


def test_missing_or_bad_prior_stays_unknown_without_misleading_yoy():
    row=make_row()
    row["profit_prior"]="-1"
    row["revenue_prior"]="0"
    candidate=validate_filing(row,AS_OF)
    d=candidate["snapshot_candidate"]["data"]
    assert d["profit_yoy"] is None and d["revenue_yoy"] is None
    assert candidate["status"]=="INSUFFICIENT_DRY_RUN"


def test_duplicate_and_unknown_fields_rejected():
    row=make_row()
    with pytest.raises(ValueError):
        prepare_batch([row,copy.deepcopy(row)],AS_OF)
    row["sector_median_pe"]=10
    with pytest.raises(ValueError):
        validate_filing(row,AS_OF)


def test_payload_compatible_with_existing_completeness_and_lights():
    from app.engine.fundamentals_engine import fundamentals_engine
    d=validate_filing(make_row(),AS_OF)["snapshot_candidate"]["data"]
    assert fundamentals_engine.calculate_completeness(d)=="PARTIAL"
    lights=fundamentals_engine.evaluate_traffic_lights("BALKRISIND",{**d,"source":"issuer_official_manual"},sector="Tyres")
    valuation=next(x for x in lights["lights"] if x["metric"].startswith("Valuation:"))
    assert valuation["status"]=="UNKNOWN"
