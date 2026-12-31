"""Read-only readiness and test isolation regressions."""
from unittest.mock import MagicMock

from sqlalchemy import create_engine, inspect, text

from app import db
from app.db import Base, SessionLocal
from app.settings import settings


def test_startup_detects_missing_schema_without_ddl(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE positions (id INTEGER PRIMARY KEY)"))
    monkeypatch.setattr(db, "engine", engine)
    before = set(inspect(engine).get_table_names())
    report = db.init_db()
    assert report["status"] == "DEGRADED"
    assert report["connection_status"] == "CONNECTED"
    assert report["schema"]["status"] == "MIGRATIONS_REQUIRED"
    assert "fills" in report["schema"]["missing_tables"]
    assert "initial_qty" in report["schema"]["missing_columns"]["positions"]
    assert set(inspect(engine).get_table_names()) == before == {"positions"}
    assert {column["name"] for column in inspect(engine).get_columns("positions")} == {"id"}
    engine.dispose()


def test_complete_test_schema_is_ready():
    report = db.check_db_health(force_schema_refresh=True)
    assert report["connection_status"] == "CONNECTED"
    assert report["status"] == "HEALTHY"
    assert report["schema"]["status"] == "READY"
    assert report["schema"]["missing_columns"] == {}


def test_postgres_revision_drift_detected_even_with_existing_tables(monkeypatch):
    connection = MagicMock()
    connection.dialect.name = "postgresql"
    connection.execute.return_value.scalars.return_value = ["004_historical_ingestion"]
    inspector = MagicMock()
    inspector.get_table_names.return_value = [*Base.metadata.tables, "alembic_version"]
    inspector.get_multi_columns.return_value = {
        (None, name): [{"name": c.name} for c in table.columns]
        for name, table in Base.metadata.tables.items()
    }
    monkeypatch.setattr(db, "inspect", lambda _: inspector)
    monkeypatch.setattr(db, "_expected_migration_heads", lambda: frozenset({"011_ai_research_agents"}))
    report = db.inspect_db_schema(connection)
    assert report["status"] == "MIGRATIONS_REQUIRED"
    assert report["migration_pending"] is True
    assert report["migration_revisions"] == ["004_historical_ingestion"]
    assert report["missing_columns"] == {}


def test_db_health_error_does_not_leak_credential_text(monkeypatch):
    engine = MagicMock()
    engine.connect.side_effect = RuntimeError("secret-db-password")
    monkeypatch.setattr(db, "engine", engine)
    report = db.check_db_health()
    assert report["status"] == "DOWN"
    assert "secret-db-password" not in str(report)


def test_direct_sessions_and_settings_are_isolated(isolated_db_session):
    with SessionLocal() as direct_session:
        assert direct_session.bind is isolated_db_session.bind
        assert direct_session.execute(text("SELECT 1")).scalar_one() == 1
    assert settings.env == "test"
    assert settings.database_url == "postgresql://placeholder:placeholder@127.0.0.1:1/placeholder"
    assert not settings.forward_paper_trading_enabled
    assert not settings.lab_paper_enabled
    assert not settings.alerts_enabled


def _staged_push_schema(monkeypatch, *, revision="011_ai_research_agents", missing_tables=(), missing_columns=None, enabled=False, queue=False):
    monkeypatch.setattr(settings, "web_push_enabled", enabled)
    monkeypatch.setattr(settings, "web_push_qstash_enabled", queue)
    connection = MagicMock()
    connection.dialect.name = "postgresql"
    connection.execute.return_value.scalars.return_value = [revision]
    inspector = MagicMock()
    inspector.get_table_names.return_value = [*[n for n in Base.metadata.tables if n not in missing_tables], "alembic_version"]
    inspector.get_multi_columns.return_value = {
        (None, name): [{"name": c.name} for c in table.columns if c.name not in (missing_columns or {}).get(name, ())]
        for name, table in Base.metadata.tables.items() if name not in missing_tables
    }
    monkeypatch.setattr(db, "inspect", lambda _: inspector)
    monkeypatch.setattr(db, "_expected_migration_heads", lambda: frozenset({"012_web_push"}))
    return db.inspect_db_schema(connection)


def test_exact_staged_push_predecessor_leaves_paper_ready(monkeypatch):
    result = _staged_push_schema(monkeypatch, missing_tables=("push_devices", "push_deliveries"))
    assert result["status"] == "READY"
    assert result["migration_pending"] and result["web_push_migration_deferred"]
    assert result["missing_tables"] == ["push_deliveries", "push_devices"]


def test_staged_push_never_permits_other_drift_or_enabled_push(monkeypatch):
    missing = ("push_devices", "push_deliveries")
    variants = [
        {"missing_tables": missing, "enabled": True},
        {"missing_tables": missing, "queue": True},
        {"missing_tables": (*missing, "alerts")},
        {"missing_tables": missing, "missing_columns": {"positions": ("initial_qty",)}},
        {"missing_tables": ("push_devices",)},
        {"missing_tables": ()},
        {"missing_tables": missing, "revision": "010_lab_paper_connect"},
        {"missing_tables": missing, "revision": "012_web_push"},
    ]
    for variant in variants:
        result = _staged_push_schema(monkeypatch, **variant)
        assert result["status"] == "MIGRATIONS_REQUIRED", variant
        assert not result["web_push_migration_deferred"], variant
    final = _staged_push_schema(monkeypatch, revision="012_web_push", enabled=True)
    assert final["status"] == "READY" and not final["migration_pending"]
