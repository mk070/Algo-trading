"""Offline security contract: no provider, hosted DB, or scheduler calls."""
import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import SettingKV
from app.settings import settings
from app import owner_session as auth


TOKEN = "fixture-owner-primary-test-123456789"
ORIGIN = "https://algo-trading-xi-opal.vercel.app"
HEADERS = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
PRIMARY = {"Authorization": "Bearer " + TOKEN}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "app_token", TOKEN)
    monkeypatch.setattr(settings, "owner_session_origin", ORIGIN)
    return TestClient(app, base_url=ORIGIN)


def login(client, remembered=True):
    r = client.post("/api/auth/session", headers={**HEADERS, **PRIMARY}, json={"remember": remembered})
    assert r.status_code == 200, r.text
    return r


def bearer(response):
    value = response.json()["access_token"]
    assert value.startswith("niti1.")
    assert value != TOKEN
    return {"Authorization": "Bearer " + value}


def test_secure_first_party_cookie_survives_new_client_and_does_not_store_raw_credential(client, mem_db):
    response = login(client)
    cookie = client.cookies.get(auth.COOKIE)
    assert cookie
    header = response.headers["set-cookie"].lower()
    for attr in ("secure", "httponly", "samesite=strict", "max-age=604800", "path=/"):
        assert attr in header
    assert "domain=" not in header
    assert response.headers["cache-control"] == "private, no-store"
    rows = mem_db.query(SettingKV).filter(SettingKV.key.startswith(auth.KEY_PREFIX, autoescape=True)).all()
    assert len(rows) == 1
    assert cookie not in rows[0].key + rows[0].value_json
    assert TOKEN not in rows[0].key + rows[0].value_json + response.text
    assert response.json()["expires_in"] <= auth.ACCESS_TTL
    # New browser process/tab receives the persisted cookie, not raw APP_TOKEN.
    reopened = TestClient(app, base_url=ORIGIN)
    reopened.cookies.set(auth.COOKIE, cookie)
    restored = reopened.post("/api/auth/session/restore", headers=HEADERS)
    assert restored.status_code == 200
    assert reopened.get("/api/positions", headers=bearer(restored)).status_code != 401
    assert reopened.get("/api/positions").status_code == 401  # cookie alone is not API authorization
    # Strict owner guard continues to accept the access grant.
    assert reopened.get("/api/fno/status", headers=bearer(restored)).status_code != 401
    assert reopened.get("/api/settings/signal-delivery", headers=bearer(restored)).status_code != 401
    assert reopened.get("/api/fno/status", headers=PRIMARY).status_code != 401


def test_no_remember_is_session_cookie(client):
    assert "max-age" not in login(client, False).headers["set-cookie"].lower()


@pytest.mark.parametrize("headers", [
    {"Origin": "https://evil.vercel.app", "Sec-Fetch-Site": "cross-site"},
    {"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"},
    {"Origin": "null"},
    {},
])
def test_cross_site_or_missing_origin_cannot_issue_restore_or_lock(client, headers):
    assert client.post("/api/auth/session", headers={**headers, **PRIMARY}, json={"remember": True}).status_code == 403
    login(client)
    assert client.post("/api/auth/session/restore",headers=headers).status_code == 403
    assert client.post("/api/auth/session/lock", headers=headers).status_code == 403
    assert client.post("/api/auth/session/restore",headers=HEADERS).status_code == 200


def test_invalid_primary_access_cannot_create_device(client):
    assert client.post("/api/auth/session",headers=HEADERS,json={"remember":True}).status_code == 401
    response = login(client)
    assert client.post("/api/auth/session",headers={**HEADERS, **bearer(response)},json={"remember":True}).status_code == 401
    assert client.post("/api/auth/session",headers={**HEADERS, "Authorization":"Bearer wrong"},json={"remember":True}).status_code == 401
    assert client.post("/api/auth/session",headers={**HEADERS, **PRIMARY},json={"remember":"true"}).status_code == 422


def test_lock_revokes_grant_across_tabs_even_if_original_cookie_replayed(client, mem_db):
    response = login(client)
    cookie=client.cookies.get(auth.COOKIE)
    another=TestClient(app,base_url=ORIGIN)
    another.cookies.set(auth.COOKIE,cookie)
    locked=client.post("/api/auth/session/lock",headers=HEADERS)
    assert locked.status_code == 200 and locked.json()["status"] == "LOCKED"
    assert "max-age=0" in locked.headers["set-cookie"].lower()
    assert mem_db.query(SettingKV).filter(SettingKV.key.startswith(auth.KEY_PREFIX,autoescape=True)).count()==0
    assert another.post("/api/auth/session/restore",headers=HEADERS).status_code == 401
    assert another.get("/api/positions",headers=bearer(response)).status_code == 401
    assert another.get("/api/fno/status",headers=bearer(response)).status_code == 401
    assert another.get("/api/positions",headers=PRIMARY).status_code != 401


def test_lock_with_valid_access_grant_when_proxy_cookie_missing(client):
    response=login(client)
    client.cookies.clear()
    assert client.post("/api/auth/session/lock",headers={**HEADERS,**bearer(response)}).status_code==200
    assert client.get("/api/positions",headers=bearer(response)).status_code==401


def test_expired_access_and_expired_refresh_cookie_are_rejected(client, monkeypatch):
    now=1_800_000_000
    monkeypatch.setattr(auth.time,"time",lambda:now)
    response=login(client)
    cookie=client.cookies.get(auth.COOKIE)
    now+=auth.ACCESS_TTL+1
    assert client.get("/api/positions",headers=bearer(response)).status_code == 401
    restored=client.post("/api/auth/session/restore",headers=HEADERS)
    assert restored.status_code == 200 and client.get("/api/positions",headers=bearer(restored)).status_code != 401
    now+=auth.REMEMBER_TTL
    client.cookies.set(auth.COOKIE,cookie,domain=ORIGIN.split("://")[1],path="/")
    assert client.post("/api/auth/session/restore",headers=HEADERS).status_code==401


def test_primary_rotation_revokes_existing_browser_and_tampering_fails(client, monkeypatch):
    response=login(client)
    value=response.json()["access_token"]
    assert client.get("/api/positions",headers={"Authorization":"Bearer "+value[:-1]+("0" if value[-1]!="0" else "1")}).status_code==401
    monkeypatch.setattr(settings,"app_token",TOKEN+"-rotated")
    assert client.post("/api/auth/session/restore",headers=HEADERS).status_code==401
    assert client.get("/api/positions",headers=bearer(response)).status_code==401
    assert client.get("/api/positions",headers={"Authorization":"Bearer "+TOKEN+"-rotated"}).status_code!=401


def test_new_login_revokes_prior_cookie_and_preserves_other_settings(client, mem_db):
    mem_db.add(SettingKV(key="existing_fixture_setting",value_json='{"keep":true}'))
    mem_db.commit()
    old=login(client)
    login(client)
    assert client.get("/api/positions",headers=bearer(old)).status_code==401
    assert mem_db.get(SettingKV,"existing_fixture_setting").value_json=='{"keep":true}'
    assert mem_db.query(SettingKV).filter(SettingKV.key.startswith(auth.KEY_PREFIX,autoescape=True)).count()==1


def test_backup_does_not_export_or_reimport_session_rows(client, mem_db, tmp_path):
    from pathlib import Path
    from app.db_backup import create_database_backup, restore_database_backup
    login(client)
    rows=mem_db.query(SettingKV).filter(SettingKV.key.startswith(auth.KEY_PREFIX,autoescape=True)).all()
    assert len(rows)==1
    saved={"key":rows[0].key,"value_json":rows[0].value_json}
    result=create_database_backup(backup_dir=tmp_path, db=mem_db)
    payload=json.loads(Path(result["file"]).read_text())
    assert not any(row["key"].startswith(auth.KEY_PREFIX) for row in payload["tables"]["settings_kv"]["rows"])
    client.post("/api/auth/session/lock",headers=HEADERS)
    # An old portable backup containing a session row cannot resurrect it.
    file=tmp_path / "old.json"
    file.write_text(json.dumps({"tables":{"settings_kv":{"rows":[saved]}}}))
    restore_database_backup(file,db=mem_db)
    assert mem_db.get(SettingKV,saved["key"]) is None


def test_browser_stream_revocation_is_bounded_and_uses_no_provider(client):
    import asyncio
    from fastapi import Request
    from fastapi.security import HTTPAuthorizationCredentials

    response=login(client)
    credentials=HTTPAuthorizationCredentials(scheme="Bearer",credentials=response.json()["access_token"])
    request=Request({"type":"http","headers":[]})
    assert auth.valid_owner_bearer(request,credentials)
    assert asyncio.run(auth.browser_stream_authorized(request))
    assert request.state.owner_stream_next_check > 0
    client.post("/api/auth/session/lock",headers=HEADERS)
    # Force end of throttling window. A stale connected browser stream cannot
    # keep streaming indefinitely after the device credential is revoked.
    request.state.owner_stream_next_check=0
    assert not asyncio.run(auth.browser_stream_authorized(request))
    assert asyncio.run(auth.browser_stream_authorized(Request({"type":"http","headers":[]})))  # legacy owner stream


def test_device_bound_prunes_expired_without_touching_other_settings(client, mem_db, monkeypatch):
    monkeypatch.setattr(auth,"MAX_SESSIONS",2)
    login(client)
    second=TestClient(app,base_url=ORIGIN)
    login(second)
    third=TestClient(app,base_url=ORIGIN)
    denied=third.post("/api/auth/session",headers={**HEADERS,**PRIMARY},json={"remember":True})
    assert denied.status_code==409
    digest=auth._cookie_digest(client.cookies.get(auth.COOKIE))
    row=mem_db.get(SettingKV,auth.KEY_PREFIX+digest)
    payload=json.loads(row.value_json)
    payload["expires"]=1
    row.value_json=json.dumps(payload)
    mem_db.add(SettingKV(key="sibling_setting_fixture",value_json="{}"))
    mem_db.commit()
    assert login(third).status_code==200
    assert mem_db.get(SettingKV,auth.KEY_PREFIX+digest) is None
    assert mem_db.get(SettingKV,"sibling_setting_fixture") is not None
    assert mem_db.query(SettingKV).filter(SettingKV.key.startswith(auth.KEY_PREFIX,autoescape=True)).count()==2
