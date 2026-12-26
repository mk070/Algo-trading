"""Read-only preflight and reviewed SQL for the known revision-006 schema drift.

Run from backend: python -m app.reconcile_schema [--emit-sql]
This tool NEVER executes DDL, mutates records, modifies the Alembic version,
or prints credentials. Its SQL must be reviewed and tested on an isolated
PostgreSQL branch before an independently authorized application.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, Integer, String, create_engine, inspect, text

from app.db import inspect_db_schema
from app.settings import settings


SOURCE_REVISION = "004_historical_ingestion"
EXPECTED_HEAD = "011_ai_research_agents"
# Literal identifiers and definitions mirror the reviewed migration 006. Only
# absent columns are emitted. No database-supplied identifier becomes SQL.
REPAIR_COLUMNS = {
    "positions": {
        "initial_qty": ("INTEGER", Integer, True, None),
        "highest_price_since_entry": ("DOUBLE PRECISION", Float, True, None),
        "target_partial_completed": ("BOOLEAN NOT NULL DEFAULT FALSE", Boolean, False, None),
        "target_partial_qty": ("INTEGER NOT NULL DEFAULT 0", Integer, False, None),
        "total_reduced_qty": ("INTEGER NOT NULL DEFAULT 0", Integer, False, None),
        "partial_exit_alerted_at": ("TIMESTAMPTZ", DateTime, True, None),
    },
    "fills": {
        "fill_reason": ("VARCHAR(50) DEFAULT 'MANUAL'", String, True, 50),
        "idempotency_key": ("VARCHAR(100)", String, True, 100),
    },
}
INDEX_NAME = "ix_fills_idempotency_key"


class PreflightRefused(ValueError):
    """The database does not match the narrowly reviewed repair case."""


def validate_missing_schema(schema: dict[str, Any]) -> dict[str, list[str]]:
    if schema.get("migration_revisions") != [SOURCE_REVISION]:
        raise PreflightRefused("Expected exactly the recorded revision 004; do not infer migration history")
    if schema.get("expected_revisions") != [EXPECTED_HEAD]:
        raise PreflightRefused("Repository migration head does not match the reviewed repair")
    if schema.get("missing_tables"):
        raise PreflightRefused("Missing tables require separate migration review")
    missing = schema.get("missing_columns", {})
    for table, columns in missing.items():
        if table not in REPAIR_COLUMNS or not set(columns).issubset(REPAIR_COLUMNS[table]):
            raise PreflightRefused("Unexpected missing columns: plan a separate repair")
    return {name: sorted(missing.get(name, [])) for name in REPAIR_COLUMNS}


def _validate_present_columns(inspector, missing: dict[str, list[str]]) -> None:
    for table, definitions in REPAIR_COLUMNS.items():
        columns = {column["name"]: column for column in inspector.get_columns(table)}
        for name, (_, expected_type, nullable, length) in definitions.items():
            if name in missing[table]:
                if name in columns:
                    raise PreflightRefused("Schema changed while inspecting it; re-run preflight")
                continue
            existing = columns.get(name)
            if (existing is None or not isinstance(existing["type"], expected_type)
                    or existing["nullable"] != nullable
                    or (length is not None and existing["type"].length != length)
                    or (expected_type is DateTime and not existing["type"].timezone)):
                raise PreflightRefused(f"Existing {table}.{name} differs from migration 006; review rather than overwrite")


def build_repair_plan(connection) -> dict[str, Any]:
    if connection.dialect.name != "postgresql":
        raise PreflightRefused("This reconciliation SQL is PostgreSQL-specific")
    if connection.execute(text("SELECT current_schema()")).scalar_one() != "public":
        raise PreflightRefused("Expected the public schema for this reviewed repair")
    schema = inspect_db_schema(connection)
    missing = validate_missing_schema(schema)
    inspector = inspect(connection)
    _validate_present_columns(inspector, missing)
    indexes = inspector.get_indexes("fills")
    unique_constraints = inspector.get_unique_constraints("fills")
    equivalent_index = any(
        idx.get("unique") and idx.get("column_names") == ["idempotency_key"]
        and idx.get("dialect_options", {}).get("postgresql_where") is None
        for idx in indexes
    ) or any(c.get("column_names") == ["idempotency_key"] for c in unique_constraints)
    named_index = next((idx for idx in indexes if idx.get("name") == INDEX_NAME), None)
    if named_index and not (named_index.get("unique") and named_index.get("column_names") == ["idempotency_key"]
                            and named_index.get("dialect_options", {}).get("postgresql_where") is None):
        raise PreflightRefused("Existing fill idempotency index definition differs; no automatic replacement")
    if not equivalent_index and connection.execute(text("SELECT to_regclass('public.ix_fills_idempotency_key') IS NOT NULL")).scalar_one():
        raise PreflightRefused("Planned index name already exists in the active schema")
    if not equivalent_index and "idempotency_key" not in missing["fills"]:
        duplicates = connection.execute(text("""
            SELECT COUNT(*) FROM (
                SELECT idempotency_key FROM fills WHERE idempotency_key IS NOT NULL
                GROUP BY idempotency_key HAVING COUNT(*) > 1
            ) AS duplicate_keys
        """)).scalar_one()
        if duplicates:
            raise PreflightRefused("Duplicate fill idempotency keys need manual investigation")
    if equivalent_index and "idempotency_key" in missing["fills"]:
        raise PreflightRefused("Inconsistent idempotency index/column metadata; re-run preflight")
    name = connection.execute(text("SELECT current_database()")).scalar_one()
    url = connection.engine.url
    host_label = (url.host or "").replace("-pooler", "")
    fingerprint = hashlib.sha256(f"{host_label}:{url.port or 5432}/{name}".encode()).hexdigest()[:12]
    counts = {table: connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one() for table in REPAIR_COLUMNS}
    return {
        "target_fingerprint": fingerprint,
        "database_name": name,
        "current_revision": SOURCE_REVISION,
        "expected_head": EXPECTED_HEAD,
        "missing_columns": missing,
        "create_unique_fill_index": not equivalent_index,
        "row_counts": counts,
        "status": "REPAIR_PLAN_ONLY",
        "stamp_allowed": False,
    }


def _quoted(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render_repair_sql(plan: dict[str, Any]) -> str:
    # Revalidate plan data before emitting literal SQL. No executable SQL is
    # submitted by this module, even when --emit-sql is supplied.
    if plan.get("current_revision") != SOURCE_REVISION or plan.get("expected_head") != EXPECTED_HEAD:
        raise PreflightRefused("Plan revision mismatch")
    missing = plan["missing_columns"]
    if set(missing) != set(REPAIR_COLUMNS) or any(not set(missing[t]).issubset(REPAIR_COLUMNS[t]) for t in missing):
        raise PreflightRefused("Plan contains an unknown schema change")
    if set(plan.get("row_counts", {})) != set(REPAIR_COLUMNS):
        raise PreflightRefused("Plan must include both table row counts")
    create_index = plan.get("create_unique_fill_index") is True
    if not any(missing.values()) and not create_index:
        return "-- Model columns/index already present. Alembic history still requires separate review."
    lines = [
        "-- REVIEW ONLY. Test against isolated PostgreSQL first. No Alembic stamp or data deletion.",
        f"-- Target fingerprint: {plan['target_fingerprint']}",
        "BEGIN;", "SET LOCAL lock_timeout = '5s';", "SET LOCAL statement_timeout = '60s';",
        "LOCK TABLE public.alembic_version IN SHARE MODE;",
        "LOCK TABLE public.positions, public.fills IN ACCESS EXCLUSIVE MODE;",
        "DO $$ BEGIN",
        f"  IF current_database() IS DISTINCT FROM {_quoted(plan['database_name'])} THEN RAISE EXCEPTION 'Unexpected database name'; END IF;",
        f"  IF (SELECT array_agg(version_num::text ORDER BY version_num) FROM public.alembic_version) IS DISTINCT FROM ARRAY['{SOURCE_REVISION}']::text[] THEN RAISE EXCEPTION 'Unexpected migration revision'; END IF;",
    ]
    for table, definitions in REPAIR_COLUMNS.items():
        for name in definitions:
            exists = "EXISTS" if name in missing[table] else "NOT EXISTS"
            lines.append(f"  IF {exists} (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='{table}' AND column_name='{name}') THEN RAISE EXCEPTION 'Schema changed; re-run preflight'; END IF;")
    for table, count in plan["row_counts"].items():
        if table not in REPAIR_COLUMNS or not isinstance(count, int) or count < 0:
            raise PreflightRefused("Invalid row count in plan")
        lines.append(f"  IF (SELECT COUNT(*) FROM public.{table}) <> {count} THEN RAISE EXCEPTION 'Row count changed; re-run preflight'; END IF;")
    lines.append("END; $$;")
    for table, definitions in REPAIR_COLUMNS.items():
        for name, (definition, *_) in definitions.items():
            if name in missing[table]:
                lines.append(f"ALTER TABLE public.{table} ADD COLUMN {name} {definition};")
    # Reproduce the legacy-fill backfill only for newly added columns. Never
    # overwrite existing values, reset paper history, or fabricate fills.
    if "initial_qty" in missing["positions"]:
        lines.append("""UPDATE public.positions p SET initial_qty = COALESCE(
    (SELECT f.qty FROM public.fills f WHERE f.position_id=p.id AND f.side='BUY' ORDER BY f.id LIMIT 1),
    p.qty + COALESCE((SELECT SUM(f.qty) FROM public.fills f WHERE f.position_id=p.id AND f.side='SELL'), 0))
    WHERE p.initial_qty IS NULL;""")
    if "total_reduced_qty" in missing["positions"]:
        lines.append("""UPDATE public.positions p SET total_reduced_qty = COALESCE(
    (SELECT SUM(f.qty) FROM public.fills f WHERE f.position_id=p.id AND f.side='SELL'), 0)
    WHERE p.total_reduced_qty = 0;""")
    if "highest_price_since_entry" in missing["positions"]:
        lines.append("UPDATE public.positions SET highest_price_since_entry=entry_price WHERE highest_price_since_entry IS NULL;")
    if create_index:
        lines.append(f"CREATE UNIQUE INDEX {INDEX_NAME} ON public.fills (idempotency_key);")
    lines.extend(["DO $$ BEGIN"])
    for table, count in plan["row_counts"].items():
        lines.append(f"  IF (SELECT COUNT(*) FROM public.{table}) <> {count} THEN RAISE EXCEPTION 'Row count changed during repair'; END IF;")
    if "initial_qty" in missing["positions"]:
        lines.append("  IF EXISTS (SELECT 1 FROM public.positions WHERE initial_qty IS NULL) THEN RAISE EXCEPTION 'initial_qty backfill incomplete'; END IF;")
    if "highest_price_since_entry" in missing["positions"]:
        lines.append("  IF EXISTS (SELECT 1 FROM public.positions WHERE highest_price_since_entry IS NULL) THEN RAISE EXCEPTION 'high-water backfill incomplete'; END IF;")
    lines.extend(["END; $$;", "COMMIT;", "-- Migration revision intentionally unchanged. No stamp permitted from this plan."])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--emit-sql", action="store_true", help="Print review-only SQL; never execute it")
    args = parser.parse_args()
    engine = None
    try:
        engine = create_engine(settings.normalized_database_url, connect_args={"connect_timeout": 8})
        with engine.connect() as connection, connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            plan = build_repair_plan(connection)
        if args.emit_sql:
            print(render_repair_sql(plan))
        else:
            print(json.dumps(plan, indent=2))
        return 0
    except PreflightRefused as exc:
        print(f"PREFLIGHT REFUSED: {exc}")
        return 2
    except Exception as exc:
        print(f"PREFLIGHT FAILED ({type(exc).__name__}); no changes made.")
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
