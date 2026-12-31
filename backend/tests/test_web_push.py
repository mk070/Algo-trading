"""Synthetic signed callback + durable mocked transport. Never send a push."""
import base64
import datetime as dt
import hashlib
import json
from importlib import util
from pathlib import Path
from unittest.mock import Mock

import jwt
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from app.api import routes_web_push
from app.main import app
from app.models import Alert, PushDelivery, PushDevice
from app.notify import web_push as push
from app.notify.signal_delivery import set_paper_alerts
from app.settings import settings

NOW = dt.datetime(2026, 12, 30, 11, 30, tzinfo=dt.timezone.utc)
ENDPOINT = "https://web.push.apple.com/synthetic-fixture"
OWNER = {"Authorization": "Bearer fixture-push-owner"}
KEY = "synthetic-current-signing-key-1234567890"
NEXT = "synthetic-next-signing-key-0987654321"


def b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def public(key):
    return b64(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


@pytest.fixture
def configured(monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr(settings, "web_push_enabled", True)
    monkeypatch.setattr(settings, "web_push_vapid_public_key", public(key))
    monkeypatch.setattr(settings, "web_push_vapid_private_key", b64(key.private_numbers().private_value.to_bytes(32, "big")))
    monkeypatch.setattr(settings, "web_push_vapid_subject", "mailto:synthetic@example.com")
    monkeypatch.setattr(settings, "alerts_enabled", True)
    monkeypatch.setattr(settings, "app_token", "fixture-push-owner")
    monkeypatch.setattr(push, "now_utc", lambda: NOW)
    return {"endpoint": ENDPOINT, "p256dh": public(ec.generate_private_key(ec.SECP256R1())), "auth": b64(b"0"*16)}


def make_alert(db, *, when=NOW, typ="LAB_PAPER_SIGNAL", payload=None):
    if payload is None:
        payload = {"paper_only": True, "kind": "ENTRY", "push_eligible": True} if typ == "LAB_PAPER_SIGNAL" else {
            "event_type": typ.removeprefix("FNO_PAPER_"), "push_eligible": True}
    row = Alert(ts=when, type=typ, market="IN", symbol="FIXTURE", title="fixture",
                body="<b>Watch only</b> paper setup", payload_json=json.dumps(payload), delivered_telegram=False)
    db.add(row)
    db.commit()
    return row.id


def device(db, config, when=None, endpoint=None):
    return push.register(db, **{**config, "endpoint": endpoint or config["endpoint"]}, now=when or NOW-dt.timedelta(seconds=5))


def test_default_disabled_before_db_or_transport(monkeypatch):
    monkeypatch.setattr(settings, "web_push_enabled", False)
    db, transport = Mock(), Mock()
    assert push.drain(db, transport=transport)["enabled"] is False
    assert not db.mock_calls and not transport.mock_calls


def test_config_key_pair_required(configured, monkeypatch):
    assert push.configured()
    monkeypatch.setattr(settings, "web_push_vapid_private_key", b64(b"\x01"*32))
    assert not push.configured()


@pytest.mark.parametrize("bad", [
    "http://web.push.apple.com/fixture", "https://127.0.0.1/secret",
    "https://web.push.apple.com.evil.example/fixture", "https://web.push.apple.com:443/fixture",
    "https://user@web.push.apple.com/fixture", "https://web.push.apple.com/fixture#data",
    "https://web.push.apple.com/\\evil", "https://web.push.apple.com/",
])
def test_ssrf_rejected(bad):
    with pytest.raises(ValueError):
        push.validate_endpoint(bad)


def test_owner_route_and_per_device_optin(mem_db, configured):
    client = TestClient(app)
    assert client.get("/api/push/status").status_code == 401
    status = client.get("/api/push/status", headers=OWNER)
    assert status.status_code == 200 and status.json()["configured"]
    assert "private" in status.headers["cache-control"]
    assert "private_key" not in status.text
    assert client.put("/api/push/subscription", headers=OWNER, json={**configured, "endpoint": "https://evil.example/a"}).status_code == 422
    assert client.put("/api/push/subscription", headers=OWNER, json=configured).json() == {"registered": True}
    assert client.put("/api/push/subscription", headers=OWNER, json=configured).json() == {"registered": True}
    assert mem_db.query(PushDevice).count() == 1
    assert client.post("/api/push/subscription/status", headers=OWNER, json={"endpoint": ENDPOINT}).json()["registered"]
    assert client.post("/api/push/unsubscribe", headers=OWNER, json={"endpoint": ENDPOINT}).json() == {"registered": False}
    row = mem_db.query(PushDevice).one()
    assert not row.active and not row.endpoint and not row.auth and not row.p256dh


def test_new_source_only_and_exact_inbox(mem_db, configured):
    device(mem_db, configured)
    desired = make_alert(mem_db)
    make_alert(mem_db, when=NOW-dt.timedelta(minutes=1))  # before device opt-in
    make_alert(mem_db, payload={"paper_only": True, "kind": "ENTRY"})  # no source gate
    make_alert(mem_db, payload={"paper_only": False, "kind": "ENTRY", "push_eligible": True})
    make_alert(mem_db, typ="BUY", payload={"push_eligible": True})
    make_alert(mem_db, payload={"paper_only": True, "kind": "ENTRY", "push_eligible": True, "delivery_status": "SUPPRESSED_BY_OWNER"})
    sender = Mock(return_value=201)
    result = push.drain(mem_db, clock=lambda: NOW, transport=sender)
    assert result == {"enabled": True, "enqueued": 1, "processed": {"ACCEPTED": 1}}
    assert sender.call_count == 1
    body = json.loads(sender.call_args.args[1])
    assert set(body) == {"version", "id", "paper_only", "expires_at"}
    assert body["id"] == desired and body["paper_only"] is True
    assert push.drain(mem_db, clock=lambda: NOW, transport=sender)["enqueued"] == 0
    assert sender.call_count == 1
    found = push.inbox(mem_db, notice=desired, now=NOW)
    exact = next(i for i in found if i["id"] == desired)
    assert exact["paper_only"] and exact["body"] == "Watch only paper setup"
    assert exact["path"] == "/paper-trading"


def test_mute_and_reenable_no_old_notification(mem_db, configured):
    device(mem_db, configured)
    make_alert(mem_db)
    assert push.enqueue(mem_db, NOW) == 1
    set_paper_alerts(mem_db, False)
    sender = Mock(return_value=201)
    assert push.drain(mem_db, clock=lambda: NOW, transport=sender)["processed"] == {"SUPPRESSED": 1}
    assert sender.call_count == 0
    set_paper_alerts(mem_db, True)
    assert push.drain(mem_db, clock=lambda: NOW, transport=sender)["enqueued"] == 0


def test_per_device_and_retry(mem_db, configured):
    device(mem_db, configured)
    device(mem_db, configured, endpoint="https://fcm.googleapis.com/fixture")
    make_alert(mem_db, typ="FNO_PAPER_SIGNAL")
    sender = Mock(side_effect=[503, 201, 201])
    assert push.drain(mem_db, clock=lambda: NOW, transport=sender)["processed"] == {"RETRY": 1, "ACCEPTED": 1}
    assert push.drain(mem_db, clock=lambda: NOW, transport=sender)["processed"] == {}
    later = NOW + dt.timedelta(seconds=31)
    assert push.drain(mem_db, clock=lambda: later, transport=sender)["processed"] == {"ACCEPTED": 1}
    assert mem_db.query(PushDelivery).count() == 2


def test_recovery_expiry_and_gone(mem_db, configured):
    device(mem_db, configured)
    make_alert(mem_db, typ="FNO_PAPER_ENTRY")
    assert push.enqueue(mem_db, NOW) == 1
    first = push._claim(mem_db, NOW)
    assert first is not None and push._claim(mem_db, NOW) is None
    sender = Mock(return_value=410)
    later = NOW + dt.timedelta(seconds=61)
    assert push.drain(mem_db, clock=lambda: later, transport=sender)["processed"] == {"GONE": 1}
    assert not mem_db.query(PushDevice).one().active
    assert mem_db.query(PushDelivery).one().attempts == 2
    device(mem_db, configured, when=later)
    make_alert(mem_db, when=later, typ="FNO_PAPER_ENTRY")
    assert push.enqueue(mem_db, later) == 1
    sender.reset_mock()
    assert push.drain(mem_db, clock=lambda: later+dt.timedelta(minutes=6), transport=sender)["processed"] == {}
    assert sender.call_count == 0
    assert {row.status for row in mem_db.query(PushDelivery)} == {"GONE", "EXPIRED"}


def sign(raw, key=KEY, url=None, expiry=None):
    now = dt.datetime.now(dt.timezone.utc)
    return jwt.encode({"iss": "Upstash", "sub": url or settings.web_push_qstash_url,
                       "nbf": now-dt.timedelta(seconds=1),
                       "exp": expiry or now+dt.timedelta(seconds=60),
                       "body": b64(hashlib.sha256(raw.encode()).digest())}, key, algorithm="HS256")


def test_queue_signed_exact_body_url_and_rotation(mem_db, configured, monkeypatch):
    monkeypatch.setattr(settings, "web_push_qstash_enabled", True)
    monkeypatch.setattr(settings, "web_push_qstash_current_key", KEY)
    monkeypatch.setattr(settings, "web_push_qstash_next_key", NEXT)
    monkeypatch.setattr(settings, "web_push_qstash_url", "https://fixture.example/api/internal/push-dispatch")
    sender = Mock(return_value={"processed": {}})
    monkeypatch.setattr(push, "drain", sender)
    raw = routes_web_push.QUEUE_BODY
    client = TestClient(app)
    path = routes_web_push.QUEUE_PATH
    assert client.post(path, content=raw).status_code == 401
    assert client.post(path, content=raw, headers={"Upstash-Signature": sign(raw+" ")}).status_code == 401
    assert client.post(path, content=raw, headers={"Upstash-Signature": sign(raw, url="https://evil.example/")} ).status_code == 401
    assert client.post(path, content=raw+" ", headers={"Upstash-Signature": sign(raw+" ")}).status_code == 422
    assert client.post(path, content=raw, headers={"Upstash-Signature": sign(raw, expiry=dt.datetime.now(dt.timezone.utc)-dt.timedelta(seconds=3))}).status_code == 401
    assert sender.call_count == 0
    for key in (KEY, NEXT):
        assert client.post(path, content=raw, headers={"Upstash-Signature": sign(raw, key=key)}).status_code == 200
    assert sender.call_count == 2
    assert client.post(path, content="x"*513, headers={"Upstash-Signature": sign("x"*513)}).status_code == 413


def test_additive_migration_preserves_data():
    # Only the new revision is applied against a disposable minimal legacy schema.
    path = Path(__file__).resolve().parents[1] / "alembic/versions/012_web_push.py"
    spec = util.spec_from_file_location("push_migration", path)
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE alerts (id INTEGER PRIMARY KEY, title TEXT, type TEXT, ts DATETIME)"))
        conn.execute(sa.text("INSERT INTO alerts (id,title) VALUES (1,'preserve')"))
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
            assert {"alerts", "push_devices", "push_deliveries"} == set(sa.inspect(conn).get_table_names())
            module.downgrade()
            assert conn.execute(sa.text("SELECT title FROM alerts")).scalar_one() == "preserve"


def test_connection_test_is_not_a_signal_and_cooldown(mem_db, configured):
    device(mem_db, configured)
    sender = Mock(return_value=201)
    result = push.send_connection_test(mem_db, ENDPOINT, now=NOW, transport=sender)
    assert result == {"accepted": True, "test_only": True}
    data = json.loads(sender.call_args.args[1])
    assert data["test"] and "paper_only" not in data and "id" not in data
    assert mem_db.query(Alert).count() == 0 and mem_db.query(PushDelivery).count() == 0
    with pytest.raises(push.ConnectionTestCooldown) as exc:
        push.send_connection_test(mem_db, ENDPOINT, now=NOW+dt.timedelta(seconds=15), transport=sender)
    assert exc.value.retry_after == 285
    assert sender.call_count == 1


def test_real_pywebpush_encrypts_and_disables_redirects(configured, monkeypatch):
    """Exercise real pywebpush/VAPID crypto but no network or real device."""
    import requests
    seen = {}
    def fake_request(self, method, url, **kwargs):
        seen.update(method=method, url=url, **kwargs)
        reply = requests.Response()
        reply.status_code = 201
        return reply
    monkeypatch.setattr(requests.Session, "request", fake_request)
    sub = {"endpoint": configured["endpoint"], "keys": {"p256dh": configured["p256dh"], "auth": configured["auth"]}}
    assert push._transport(sub, '{"synthetic":"private"}', 30) == 201
    assert seen["url"] == ENDPOINT and seen["allow_redirects"] is False
    assert seen["timeout"] == 8
    assert b"synthetic" not in seen["data"]
    headers = {k.lower(): v for k, v in seen["headers"].items()}
    assert headers["authorization"].startswith("vapid ")
    assert str(headers["ttl"]) == "30"


def test_disabled_staged_unsubscribe_does_not_query_absent_table(configured, monkeypatch):
    monkeypatch.setattr(settings, "web_push_enabled", False)
    catalog = Mock()
    catalog.has_table.return_value = False
    monkeypatch.setattr(routes_web_push, "inspect", lambda _: catalog)
    revoke = Mock(side_effect=AssertionError("must not query missing table"))
    monkeypatch.setattr(push, "revoke", revoke)
    client = TestClient(app)
    assert client.get("/api/push/status", headers=OWNER).json()["configured"] is False
    assert client.post("/api/push/unsubscribe", headers=OWNER, json={"endpoint": ENDPOINT}).json() == {"registered": False}
    assert client.post("/api/push/unsubscribe", headers=OWNER, json={"endpoint": "https://evil.example/a"}).status_code == 422
    revoke.assert_not_called()


def test_disabled_after_migration_still_allows_device_opt_out(mem_db, configured, monkeypatch):
    device(mem_db, configured)
    monkeypatch.setattr(settings, "web_push_enabled", False)
    client = TestClient(app)
    assert client.post("/api/push/unsubscribe", headers=OWNER, json={"endpoint": ENDPOINT}).json() == {"registered": False}
    mem_db.expire_all()
    assert mem_db.query(PushDevice).one().active is False


def test_early_push_wake_only_schedules_existing_awake_worker(configured, monkeypatch):
    from app.scheduler import jobs
    scheduler=Mock()
    scheduler.running=True
    job=Mock()
    scheduler.get_job.return_value=job
    monkeypatch.setattr(jobs,'scheduler',scheduler)
    monkeypatch.setattr(settings,'web_push_qstash_enabled',False)
    assert push.request_awake_drain() is True
    scheduler.get_job.assert_called_once_with('web_push_outbox')
    job.modify.assert_called_once_with(next_run_time=NOW)
    monkeypatch.setattr(settings,'web_push_qstash_enabled',True)
    assert push.request_awake_drain() is False
    assert job.modify.call_count==1
    monkeypatch.setattr(settings,'web_push_enabled',False)
    assert push.request_awake_drain() is False


def test_explicit_api_cooldown_has_retry_after_not_delivery_unavailable(mem_db, configured):
    device(mem_db,configured)
    row=mem_db.query(PushDevice).one()
    row.last_test_at=NOW-dt.timedelta(seconds=125)
    mem_db.commit()
    r=TestClient(app).post('/api/push/subscription/test',headers=OWNER,json={'endpoint':ENDPOINT})
    assert r.status_code==429 and r.headers['Retry-After']=='175'
    assert r.json()['detail']=='TEST_COOLDOWN:175'
