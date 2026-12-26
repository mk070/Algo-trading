import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

# Collection imports the app before fixtures run. Import with a clean, test-only
# environment, so cached provider clients and the singleton DB engine never see
# the repository .env or inherited production credentials.
_TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()
_DUMMY_DATABASE_URL = "postgresql://placeholder:placeholder@127.0.0.1:1/placeholder"
_SYSTEM_ENV_KEYS = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TZ", "COMSPEC"}
_test_env = {key: value for key, value in os.environ.items() if key.upper() in _SYSTEM_ENV_KEYS}
_test_env.update(ENV="test", DATABASE_URL=_DUMMY_DATABASE_URL,
                 ALERTS_ENABLED="false", FORWARD_PAPER_TRADING_ENABLED="false",
                 LAB_PAPER_ENABLED="false", AI_AGENTS_ENABLED="false")
with patch.dict(os.environ, _test_env, clear=True):
    from app import db as app_db
    from app.db import Base, get_db
    from app.main import app
    from app.settings import settings


@pytest.fixture
def db_engine():
    """Every test gets an ephemeral DB. PostgreSQL integration tests may use only
    an explicit, disposable local database, never the application's Neon URL.
    """
    if _TEST_DATABASE_URL and _TEST_DATABASE_URL not in ("sqlite:///:memory:", "sqlite+pysqlite:///:memory:"):
        url = make_url(_TEST_DATABASE_URL)
        if url.get_backend_name() not in ("postgresql", "postgres") or url.host not in ("localhost", "127.0.0.1", "::1"):
            pytest.fail("TEST_DATABASE_URL must refer to a disposable local PostgreSQL test database or in-memory SQLite")
        db_name = (url.database or "").lower()
        if not (db_name == "test" or db_name.startswith("test_") or db_name.endswith("_test")):
            pytest.fail("TEST_DATABASE_URL database name must identify a test database")
        engine = create_engine(url.set(drivername="postgresql+psycopg2"))
    else:
        engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def isolated_db_session(db_engine):
    """Use an outer transaction and bind direct SessionLocal calls to it too."""
    connection = db_engine.connect()
    transaction = connection.begin()
    session = sessionmaker(bind=connection)()
    try:
        yield session
    finally:
        session.close()
        if transaction.is_active:
            transaction.rollback()
        connection.close()


@pytest.fixture
def mem_db(isolated_db_session):
    yield isolated_db_session


@pytest.fixture(autouse=True)
def override_app_db(isolated_db_session, db_engine, monkeypatch):
    """Protect both FastAPI dependency injection and direct singleton sessions."""
    # Any provider reading credentials dynamically sees neither inherited live
    # values nor the local .env; individual tests can still monkeypatch settings.
    for name, field in type(settings).model_fields.items():
        alias = field.alias or name.upper()
        monkeypatch.delenv(alias, raising=False)
    # Alembic prioritizes MIGRATION_DATABASE_URL above even an explicit
    # sqlite test config. Never let a test inherit an integration/deploy target.
    for key in ("MIGRATION_DATABASE_URL", "RENDER", "RENDER_SERVICE_ID", "RENDER_INSTANCE_ID", "VERCEL"):
        monkeypatch.delenv(key, raising=False)
    for key, value in _test_env.items():
        if key not in _SYSTEM_ENV_KEYS:
            monkeypatch.setenv(key, value)
    previous_bind = app_db.SessionLocal.kw.get("bind")
    app_db.SessionLocal.configure(bind=isolated_db_session.bind)
    monkeypatch.setattr(app_db, "engine", db_engine)
    previous_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = lambda: isolated_db_session
    try:
        yield isolated_db_session
    finally:
        app_db.SessionLocal.configure(bind=previous_bind)
        if previous_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_override
