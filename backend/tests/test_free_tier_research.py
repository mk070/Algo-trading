"""Count the work removed without touching broker APIs or production Postgres."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.api import routes_system
from app.main import app
from app.models import Instrument, LatestQuote
from app.scheduler import jobs
from app.settings import settings


def _scheduled_kite_callback(monkeypatch, kite, market_open):
    scheduler = MagicMock(running=False)
    monkeypatch.setattr(jobs, "scheduler", scheduler)
    monkeypatch.setattr(jobs.provider_manager, "kite", kite)
    monkeypatch.setattr(jobs, "is_market_open", lambda market: market_open)
    jobs.start_scheduler()
    registrations = {c.kwargs["id"]: c for c in scheduler.add_job.call_args_list}
    assert registrations["kite_sync"].args[1].interval.total_seconds() == 300
    return registrations["kite_sync"].args[0]


@pytest.mark.parametrize("market_open,api_key,authenticated,auth_checks", [
    (False, "fixture", True, 0), (True, None, False, 0),
    (True, "fixture", False, 1),
])
def test_noop_kite_sync_does_not_create_jobrun(monkeypatch, market_open, api_key,
                                             authenticated, auth_checks):
    kite = MagicMock(api_key=api_key)
    kite.is_authenticated.return_value = authenticated
    db_factory = MagicMock()
    monkeypatch.setattr(jobs, "SessionLocal", db_factory)
    callback = _scheduled_kite_callback(monkeypatch, kite, market_open)
    callback()
    assert kite.is_authenticated.call_count == auth_checks
    db_factory.assert_not_called()
    kite.holdings.assert_not_called()
    kite.positions.assert_not_called()


def test_configured_kite_can_restore_and_keeps_real_sync_and_jobrun(monkeypatch):
    kite = MagicMock(api_key="fixture", access_token=None)
    def restore():
        kite.access_token = "fixture-only"
        return True
    kite.is_authenticated.side_effect = restore
    db_factory = MagicMock()
    monkeypatch.setattr(jobs, "SessionLocal", db_factory)
    callback = _scheduled_kite_callback(monkeypatch, kite, True)
    callback()
    db_factory.assert_called_once()
    db = db_factory.return_value
    db.add.assert_called_once()
    assert db.commit.call_count == 2
    db.close.assert_called_once()
    kite.holdings.assert_called_once()
    kite.positions.assert_called_once()


def test_search_metadata_skips_only_quote_query_and_preserves_catalog(monkeypatch, mem_db, db_engine):
    monkeypatch.setattr(settings, "app_token", "fixture-owner")
    monkeypatch.setattr(routes_system.universe_manager, "load_universe", lambda market: [
        SimpleNamespace(symbol="TCS", name="Tata Consultancy", sector="IT"),
    ])
    now = datetime.now(timezone.utc)
    mem_db.add(Instrument(symbol="TCSTEST", market="IN", name="Other catalog entry", sector="IT"))
    mem_db.add(LatestQuote(symbol="TCS", market="IN", price=123.45, provider="fixture",
                           exchange_ts=now, received_ts=now, freshness="STALE", realtime=False))
    mem_db.flush()
    statements = []
    def observe(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())
    event.listen(db_engine, "before_cursor_execute", observe)
    try:
        client = TestClient(app)
        headers = {"Authorization": "Bearer fixture-owner"}
        url = "/api/search?q=TCS&market=IN"
        legacy = client.get(url, headers=headers)
        assert legacy.status_code == 200
        legacy_sql = list(statements)
        statements.clear()
        metadata = client.get(url + "&include_quotes=false", headers=headers)
        assert metadata.status_code == 200
        metadata_sql = list(statements)
    finally:
        event.remove(db_engine, "before_cursor_execute", observe)
    assert [r["symbol"] for r in metadata.json()] == [r["symbol"] for r in legacy.json()] == ["TCS", "TCSTEST"]
    assert legacy.json()[0]["price"] == 123.45
    assert "price" not in metadata.json()[0]
    assert sum("latest_quotes" in sql for sql in legacy_sql) == 1
    assert not any("latest_quotes" in sql for sql in metadata_sql)
    assert sum("instruments" in sql for sql in legacy_sql) == sum("instruments" in sql for sql in metadata_sql) == 1
