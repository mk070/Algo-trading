from copy import deepcopy

import pytest

from app.reconcile_schema import (
    EXPECTED_HEAD,
    REPAIR_COLUMNS,
    SOURCE_REVISION,
    PreflightRefused,
    render_repair_sql,
    validate_missing_schema,
)


def _schema(missing):
    return {
        "migration_revisions": [SOURCE_REVISION],
        "expected_revisions": [EXPECTED_HEAD],
        "missing_tables": [],
        "missing_columns": missing,
    }


def _plan(missing):
    return {
        "target_fingerprint": "fixture000001",
        "database_name": "test_schema",
        "current_revision": SOURCE_REVISION,
        "expected_head": EXPECTED_HEAD,
        "missing_columns": validate_missing_schema(_schema(missing)),
        "create_unique_fill_index": "idempotency_key" in missing.get("fills", []),
        "row_counts": {"positions": 3, "fills": 9},
    }


def test_known_drift_emits_only_reviewed_columns_and_backfills():
    sql = render_repair_sql(_plan({table: list(columns) for table, columns in REPAIR_COLUMNS.items()}))
    assert sql.count(" ADD COLUMN ") == 8
    assert "ADD COLUMN initial_qty INTEGER" in sql
    assert "WHERE p.initial_qty IS NULL" in sql
    assert "WHERE p.total_reduced_qty = 0" in sql
    assert "CREATE UNIQUE INDEX ix_fills_idempotency_key" in sql
    assert "BEGIN;" in sql and "COMMIT;" in sql
    assert "LOCK TABLE public.positions, public.fills" in sql
    assert "Unexpected migration revision" in sql
    assert "Row count changed" in sql
    assert "UPDATE public.alembic_version" not in sql
    assert "DROP TABLE" not in sql and "DELETE FROM" not in sql
    assert "paper_daily_history" not in sql and "run_type" not in sql


def test_partial_plan_skips_present_columns_and_existing_data():
    sql = render_repair_sql(_plan({"positions": ["partial_exit_alerted_at"], "fills": ["fill_reason"]}))
    assert sql.count(" ADD COLUMN ") == 2
    assert "ADD COLUMN partial_exit_alerted_at" in sql
    assert "ADD COLUMN fill_reason" in sql
    assert "UPDATE public.positions" not in sql
    assert "CREATE UNIQUE INDEX" not in sql


def test_unexpected_drift_refused():
    with pytest.raises(PreflightRefused):
        validate_missing_schema(_schema({"signals": ["unknown"]}))
    bad = _schema({}); bad["missing_tables"] = ["lab_studies"]
    with pytest.raises(PreflightRefused):
        validate_missing_schema(bad)
    bad = _schema({}); bad["migration_revisions"] = ["007_cycle4_paper_trading"]
    with pytest.raises(PreflightRefused):
        validate_missing_schema(bad)
    bad = _plan({"positions": []}); bad["missing_columns"]["positions"] = ["drop_me"]
    with pytest.raises(PreflightRefused):
        render_repair_sql(bad)


def test_noop_does_not_stamp_revision():
    sql = render_repair_sql(_plan({}))
    assert "Alembic history still requires separate review" in sql
    assert "ALTER TABLE" not in sql and "UPDATE" not in sql


def test_database_name_literal_is_escaped():
    plan = _plan({"positions": ["initial_qty"]})
    plan["database_name"] = "test'wrong"
    assert "current_database() IS DISTINCT FROM 'test''wrong'" in render_repair_sql(plan)
