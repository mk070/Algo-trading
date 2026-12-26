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
