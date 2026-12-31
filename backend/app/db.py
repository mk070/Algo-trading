import logging
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Any, Dict, Generator, Optional

import psycopg2
from psycopg2.extensions import register_adapter, AsIs
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DatabaseError, OperationalError
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from sqlalchemy.pool import QueuePool
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.settings import settings

logger = logging.getLogger(__name__)

# Register numpy scalar adapters for psycopg2 globally to prevent schema "np" does not exist errors
try:
    import numpy as np

    register_adapter(np.int64, lambda v: AsIs(int(v)))
    register_adapter(np.int32, lambda v: AsIs(int(v)))
    register_adapter(np.integer, lambda v: AsIs(int(v)))
    register_adapter(np.float64, lambda v: AsIs(float(v)))
    register_adapter(np.float32, lambda v: AsIs(float(v)))
    register_adapter(np.floating, lambda v: AsIs(float(v)))
    register_adapter(np.bool_, lambda v: AsIs("TRUE" if v else "FALSE"))
except Exception as _np_err:
    logger.debug(f"NumPy psycopg2 adapter registration skipped: {_np_err}")

# Base declarative class for all SQLAlchemy ORM models
Base = declarative_base()


def get_neon_engine():
    """Builds and returns a resilient SQLAlchemy Engine configured specifically for
    Neon Serverless PostgreSQL behind PgBouncer.
    Key configurations:
    - pool_pre_ping=True: transparently reconnects after Neon autosuspend/idle timeouts.
    - pool_recycle=180: recycles sockets every 3 minutes to handle serverless timeouts.
    - QueuePool sized to actual Render single-worker concurrency (pool_size=3, max_overflow=2).
    """
    database_url = settings.normalized_database_url

    engine_kwargs = {
        "poolclass": QueuePool,
        "pool_size": 3,
        "max_overflow": 2,
        "pool_timeout": 20.0,
        "pool_recycle": 180,  # 3 minutes for serverless compute idle windows
        "pool_pre_ping": True,  # Ping SELECT 1 before borrowing from pool
        "echo": False,
    }

    # Pool wait timeout and network connection timeout address different failures.
    # A bounded connection attempt keeps startup/readiness probes responsive.
    if not database_url.startswith("sqlite"):
        engine_kwargs["connect_args"] = {"connect_timeout": 8}
        if "sslmode" not in database_url:
            engine_kwargs["connect_args"]["sslmode"] = "require"

    eng = create_engine(database_url, **engine_kwargs)

    # Attach egress and row telemetry hooks
    try:
        from app.telemetry import setup_sqlalchemy_telemetry
        setup_sqlalchemy_telemetry(eng)
    except Exception as e:
        logger.warning(f"Could not initialize telemetry hooks: {e}")

    return eng


# Initialize singleton engine and sessionmaker
engine = get_neon_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


# Transient connection error retry decorator
retry_db_operation = retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=3.0),
    retry=retry_if_exception_type((OperationalError, DatabaseError, psycopg2.OperationalError)),
    reraise=True,
)


@contextmanager
def transaction_context(session: Optional[Session] = None) -> Generator[Session, None, None]:
    """Context manager providing clean transaction management with automatic
    commit on success and rollback on any exception.
    """
    sess = session or SessionLocal()
    try:
        yield sess
        sess.commit()
    except Exception as e:
        sess.rollback()
        logger.error(f"Transaction failed and was rolled back: {e}")
        raise
    finally:
        if session is None:
            sess.close()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency for database session lifecycle management with transactional safety."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# Schema inspection is intentionally read-only. Cache the introspection result to
# avoid repeatedly transferring the catalog on frequent Neon health probes.
_SCHEMA_TTL_SECONDS = 300.0
_schema_lock = Lock()
_schema_cache = None


@lru_cache(maxsize=1)
def _expected_migration_heads() -> frozenset[str]:
    from alembic.script import ScriptDirectory

    migration_dir = Path(__file__).resolve().parents[1] / "alembic"
    if not migration_dir.is_dir():
        return frozenset()
    return frozenset(ScriptDirectory(str(migration_dir)).get_heads())


def inspect_db_schema(connection) -> Dict[str, Any]:
    """Detect missing model tables/columns and migration drift without changing data."""
    from app import models  # noqa: F401 -- register ORM metadata

    inspector = inspect(connection)
    existing = set(inspector.get_table_names())
    required = set(Base.metadata.tables)
    missing_tables = sorted(required - existing)
    missing_columns = {}
    tables = sorted(required & existing)
    if tables:
        columns_by_table = inspector.get_multi_columns(filter_names=tables)
        actual_by_name = {name: {column["name"] for column in columns} for (_, name), columns in columns_by_table.items()}
        for name in tables:
            missing = sorted(set(Base.metadata.tables[name].columns.keys()) - actual_by_name.get(name, set()))
            if missing:
                missing_columns[name] = missing
    current_heads = frozenset()
    expected_heads = frozenset()
    if connection.dialect.name == "postgresql":
        expected_heads = _expected_migration_heads()
        if "alembic_version" in existing:
            current_heads = frozenset(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())
    migration_pending = bool(expected_heads and current_heads != expected_heads)
    # Web Push 012 is additive and deliberately disabled for the first hosted
    # rollout. Allow ONLY its exact verified predecessor, missing precisely
    # the two new notification tables, with no missing existing columns.
    # Unknown revisions, partial migrations and any other schema drift still
    # fail closed. The optional migration remains explicitly pending.
    push_migration_deferred = (
        connection.dialect.name == "postgresql"
        and not settings.web_push_enabled
        and not settings.web_push_qstash_enabled
        and expected_heads == frozenset({"012_web_push"})
        and current_heads == frozenset({"011_ai_research_agents"})
        and set(missing_tables) == {"push_devices", "push_deliveries"}
        and not missing_columns
    )
    ready = push_migration_deferred or not (missing_tables or missing_columns or migration_pending)
    return {
        "status": "READY" if ready else "MIGRATIONS_REQUIRED",
        "web_push_migration_deferred": push_migration_deferred,
        "missing_tables": missing_tables,
        "missing_columns": missing_columns,
        "migration_revisions": sorted(current_heads),
        "expected_revisions": sorted(expected_heads),
        "migration_pending": migration_pending,
    }


def _schema_readiness(connection, force_refresh: bool = False) -> Dict[str, Any]:
    global _schema_cache
    now = time.monotonic()
    with _schema_lock:
        if not force_refresh and _schema_cache:
            cached_engine, checked_at, result = _schema_cache
            if cached_engine is connection.engine and result.get("status") != "UNKNOWN" and now - checked_at < _SCHEMA_TTL_SECONDS:
                return result
        try:
            result = inspect_db_schema(connection)
        except Exception as exc:
            # Do not expose connection strings or SQL exception text on public probes.
            logger.warning("Schema readiness inspection failed (%s)", type(exc).__name__)
            result = {"status": "UNKNOWN", "error": "Could not inspect database schema"}
        _schema_cache = (connection.engine, time.monotonic(), result)
        return result


def check_db_health(force_schema_refresh: bool = False) -> Dict[str, Any]:
    """Check connectivity and distinguish a reachable DB from an out-of-date schema."""
    t0 = time.time()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1;"))
            latency_ms = round((time.time() - t0) * 1000.0, 2)
            is_postgres = conn.dialect.name == "postgresql"
            version_str = conn.execute(text("SELECT version();")).scalar() if is_postgres else conn.dialect.name
            schema = _schema_readiness(conn, force_refresh=force_schema_refresh)

        pool = engine.pool
        return {
            "status": "HEALTHY" if schema["status"] == "READY" else "DEGRADED",
            "connection_status": "CONNECTED",
            "schema": schema,
            "latency_ms": latency_ms,
            "database": "Neon PostgreSQL" if is_postgres else conn.dialect.name,
            "version": version_str.split(",")[0] if version_str else "PostgreSQL",
            "pool": {
                "size": pool.size() if hasattr(pool, "size") and callable(pool.size) else 0,
                "checkedin": pool.checkedin() if hasattr(pool, "checkedin") else 0,
                "checkedout": pool.checkedout() if hasattr(pool, "checkedout") else 0,
                "overflow": pool.overflow() if hasattr(pool, "overflow") else 0,
            },
            "pre_ping": True,
            "recycle_sec": 180,
        }
    except Exception as e:
        logger.warning("Database health check failed (%s)", type(e).__name__)
        return {
            "status": "DOWN",
            "connection_status": "UNREACHABLE",
            "latency_ms": round((time.time() - t0) * 1000.0, 2),
            "database": "Neon PostgreSQL",
            "error": "Database connection failed; inspect connection configuration and server logs.",
        }


def init_db() -> Dict[str, Any]:
    """Verify schema at startup; only reviewed Alembic migrations may perform DDL."""
    result = check_db_health(force_schema_refresh=True)
    if result["status"] == "HEALTHY":
        logger.info("Database connection and schema readiness verified.")
    else:
        logger.warning(
            "Database is not ready (%s). Schema: %s. Review Alembic revisions and schema drift before migrations.",
            result["status"], result.get("schema", {}).get("status", "UNKNOWN"),
        )
        schema = result.get("schema", {})
        if schema.get("missing_tables") or schema.get("missing_columns"):
            logger.warning("Missing tables: %s; missing columns: %s", schema.get("missing_tables"), schema.get("missing_columns"))
    return result
