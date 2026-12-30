import base64
import hashlib
import time
import unittest
from datetime import date, datetime, timezone

import jwt
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes_qstash_timing import ProbeConfig, create_router, expected_slots, PATH
import importlib.util
from pathlib import Path
_report_path = Path(__file__).resolve().parents[2] / "ops/qstash_timing/report.py"
_spec = importlib.util.spec_from_file_location("qstash_timing_report", _report_path)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
report = _module.report

URL = "https://isolated.example.test" + PATH
CURRENT = "test-current-only-" + "a" * 48
NEXT = "test-next-only-" + "b" * 48
SESSION = date(2026, 12, 31)
CONFIG = ProbeConfig(URL, CURRENT, NEXT, SESSION)
MID = "msg_test_only"
SID = "scd_test_only"
SLOT = expected_slots(SESSION)[0]


def create_app(config=None, **kwargs):
    app = FastAPI(redirect_slashes=False)
    app.include_router(create_router(config_loader=lambda: config, **kwargs))
    return app


def signed(body, key=CURRENT, **override):
    now = int(time.time())
    claims = {
        "iss": "Upstash", "sub": URL, "nbf": now-10, "exp": now+100,
        "body": base64.urlsafe_b64encode(hashlib.sha256(body.encode()).digest()).decode().rstrip("="),
    }
    claims.update(override)
    return jwt.encode(claims, key, algorithm="HS256")


def headers(body, *, key=CURRENT, kind="scheduled", **claims):
    result = {
        "Upstash-Signature": signed(body, key, **claims),
        "Upstash-Message-Id": MID,
        "Upstash-Retried": "0",
    }
    if kind == "scheduled":
        result["Upstash-Schedule-Id"] = SID
    return result


class AppTests(unittest.TestCase):
    def setUp(self):
        self.body = CONFIG.body("scheduled")
        self.rows = []
        self.client = TestClient(create_app(CONFIG, clock=lambda: SLOT+1000, emit=self.rows.append), base_url="https://isolated.example.test")

    def post(self, body=None, h=None, path=PATH):
        return self.client.post(path, content=self.body if body is None else body,
                                headers=headers(self.body) if h is None else h)

    def test_current_and_next_signing_keys(self):
        for key in (CURRENT, NEXT):
            r = self.post(h=headers(self.body, key=key))
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["status"], "RECEIVED_ONLY")
            self.assertEqual(r.json()["received_ms"], SLOT+1000)
        self.assertEqual(len(self.rows), 2)  # duplicate receipt evidence, not execution
        self.assertNotIn("signature", self.rows[0])
        self.assertNotIn("body", self.rows[0])

    def test_unsigned(self):
        self.assertEqual(self.post(h={}).status_code, 401)

    def test_wrong_key(self):
        self.assertEqual(self.post(h=headers(self.body, key="c"*64)).status_code, 401)

    def test_tampered_body_raw_bytes(self):
        self.assertEqual(self.post(body=self.body+" ").status_code, 401)

    def test_wrong_canonical_subject(self):
        self.assertEqual(self.post(h=headers(self.body, sub=URL+"/")).status_code, 401)

    def test_wrong_issuer(self):
        self.assertEqual(self.post(h=headers(self.body, iss="Nobody")).status_code, 401)

    def test_invalid_expiry_or_not_before(self):
        for claim in ({"exp": int(time.time())-30}, {"nbf": int(time.time())+30}):
            self.assertEqual(self.post(h=headers(self.body, **claim)).status_code, 401)

    def test_other_valid_signed_message(self):
        body = self.body.replace("scheduled", "unrelated")
        self.assertEqual(self.post(body, headers(body)).status_code, 400)

    def test_wrong_path_and_query(self):
        self.assertEqual(self.post(path=PATH+"/").status_code, 404)
        self.assertEqual(self.post(path=PATH+"?x=1").status_code, 400)
        self.assertEqual(self.post(path=PATH.replace("qstash", "%71stash")).status_code,400)
        self.assertEqual(self.post(h={**headers(self.body),"Host":"wrong.example.test"}).status_code,400)

    def test_oversize(self):
        body = "z"*1025
        self.assertEqual(self.post(body, headers(body)).status_code, 413)

    def test_invalid_metadata(self):
        h=headers(self.body)
        for name,value in (("Upstash-Retried","-1"), ("Upstash-Message-Id","bad id"), ("Upstash-Schedule-Id","")):
            self.assertEqual(self.post(h={**h,name:value}).status_code,400)

    def test_duplicate_signature(self):
        h=list(headers(self.body).items())
        h.append(("Upstash-Signature",h[0][1]))
        self.assertEqual(self.post(h=h).status_code,401)

    def test_smoke_before_session(self):
        body=CONFIG.body("smoke")
        c=TestClient(create_app(CONFIG,clock=lambda:SLOT-86400000,emit=self.rows.append), base_url="https://isolated.example.test")
        r=c.post(PATH,content=body,headers=headers(body,kind="smoke"))
        self.assertEqual(r.json()["kind"],"smoke")
        self.assertEqual(r.json()["status"],"RECEIVED_ONLY")
        self.assertIsNone(r.json()["schedule_id"])

    def test_late_and_wrong_date_remain_noop(self):
        for offset in (4*60_000, 86400000):
            c=TestClient(create_app(CONFIG,clock=lambda:SLOT+offset,emit=self.rows.append), base_url="https://isolated.example.test")
            r=c.post(PATH,content=self.body,headers=headers(self.body))
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.json()["status"],"OUTSIDE_TRIAL_DATE_NOOP" if offset==86400000 else "RECEIVED_ONLY")
        self.assertEqual(len(self.rows),2)

    def test_disabled(self):
        c=TestClient(create_app())
        self.assertEqual(c.post(PATH,content=self.body,headers=headers(self.body)).status_code,404)

    def test_invalid_config(self):
        for invalid in ("http://example.com"+PATH,URL+"?x=1",URL+"/"):
            with self.assertRaises(ValueError):
                ProbeConfig(invalid,CURRENT,NEXT,SESSION)

    def test_cron(self):
        self.assertEqual(CONFIG.cron,"2,17,32,47 4-9 31 12 *")
        self.assertEqual(len(expected_slots(SESSION)),24)
        self.assertEqual(datetime.fromtimestamp(expected_slots(SESSION)[-1]/1000,timezone.utc).strftime("%H:%M"),"09:47")


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.logs=[]
        self.receipts=[]
        for i,slot in enumerate(expected_slots(SESSION)):
            mid=f"msg_{i}"
            self.logs += [
                {"scheduleId":SID,"url":URL,"messageId":mid,"state":"CREATED","time":slot+100,
                 "body":base64.b64encode(CONFIG.body("scheduled").encode()).decode()},
                {"scheduleId":SID,"url":URL,"messageId":mid,"state":"DELIVERED","time":slot+2000},
            ]
            self.receipts.append({"event":"nitiarc_qstash_timing_receipt_v1","status":"RECEIVED_ONLY",
                                  "test_id":CONFIG.test_id,"kind":"scheduled","message_id":mid,
                                  "schedule_id":SID,"retried":0,"received_ms":slot+1000})
    def result(self):
        return report(SESSION.isoformat(),URL,SID,self.logs,self.receipts,SLOT+86400000)
    def test_complete(self):
        r=self.result()
        self.assertEqual(r["verified_on_time"],24)
        self.assertTrue(r["session_timing_pass"])
    def test_missing_slot(self):
        self.logs=self.logs[2:]
        self.receipts=self.receipts[1:]
        self.assertEqual(self.result()["verified_on_time"],23)
        self.assertFalse(self.result()["session_timing_pass"])
    def test_green_without_receipt_fails(self):
        self.receipts.pop()
        self.assertEqual(self.result()["verified_on_time"],23)
        self.assertFalse(self.result()["session_timing_pass"])
    def test_retry_late_cross_slot_fails(self):
        self.receipts[0]["received_ms"]=SLOT+900000
        self.receipts[0]["retried"]=1
        self.logs[1]["time"]=SLOT+901000
        r=self.result()
        self.assertEqual(r["verified_on_time"],23)
        self.assertFalse(r["session_timing_pass"])
    def test_duplicate_receipt_fails(self):
        self.receipts.append(dict(self.receipts[0]))
        self.assertFalse(self.result()["session_timing_pass"])
    def test_duplicate_created_fails(self):
        self.logs.append(dict(self.logs[0]))
        self.assertFalse(self.result()["session_timing_pass"])
    def test_body_mismatch(self):
        self.logs[0]["body"]="x"
        self.assertFalse(self.result()["session_timing_pass"])
    def test_unmatched_receipt_fails(self):
        self.receipts.append(dict(self.receipts[0],message_id="extra"))
        self.assertFalse(self.result()["session_timing_pass"])
    def test_retry_even_if_on_time_fails(self):
        self.logs.append(dict(self.logs[0],state="RETRY"))
        self.assertFalse(self.result()["session_timing_pass"])

if __name__ == "__main__":
    unittest.main()

# Actual existing production-style FastAPI entry point (no lifespan startup,
# no provider/DB network). Verify this precise route does not open other APIs.
def test_existing_app_mount_and_auth_isolation(monkeypatch, capsys):
    from app.main import app
    from app.settings import settings
    from app import db
    from app.telemetry import tracker
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "app_token", "synthetic-owner-token")
    monkeypatch.delenv("NITIARC_QSTASH_TIMING_ONLY", raising=False)
    client = TestClient(app, base_url="https://isolated.example.test")
    body = CONFIG.body("smoke")
    signed_headers = headers(body,kind="smoke")
    # Default disabled even to signed requests and owner bearer token.
    assert client.post(PATH,content=body,headers=signed_headers).status_code == 404
    assert client.post(PATH,content=body,headers={"Authorization":"Bearer synthetic-owner-token"}).status_code == 404
    monkeypatch.setenv("NITIARC_QSTASH_TIMING_ONLY","true")
    monkeypatch.setenv("NITIARC_QSTASH_TIMING_URL",URL)
    monkeypatch.setenv("NITIARC_QSTASH_TIMING_DATE",SESSION.isoformat())
    monkeypatch.setenv("QSTASH_CURRENT_SIGNING_KEY",CURRENT)
    monkeypatch.setenv("QSTASH_NEXT_SIGNING_KEY",NEXT)
    # Missing/wrong signature and APP_TOKEN remain unauthorized.
    assert client.post(PATH,content=body).status_code == 401
    assert client.post(PATH,content=body,headers={"Authorization":"Bearer synthetic-owner-token"}).status_code == 401
    assert client.get("/api/settings").status_code == 401
    assert PATH not in client.get("/openapi.json").json()["paths"]

    def no_db(*args, **kwargs):
        raise AssertionError("timing-only route must never invoke DB transaction")
    monkeypatch.setattr(db,"transaction_context", no_db)
    before = tracker.total_sql_queries
    response = client.post(PATH,content=body,headers=signed_headers)
    assert response.status_code == 200
    assert response.json()["kind"] == "smoke"
    assert tracker.total_sql_queries == before
    emitted = capsys.readouterr().out
    assert '"event":"nitiarc_qstash_timing_receipt_v1"' in emitted
    assert CURRENT not in emitted and NEXT not in emitted
    assert signed_headers["Upstash-Signature"] not in emitted
    # Probe env malformed fails closed; other auth not changed.
    monkeypatch.setenv("NITIARC_QSTASH_TIMING_URL",URL+"?bad=1")
    assert client.post(PATH,content=body,headers=signed_headers).status_code == 404
    assert client.get("/api/settings").status_code == 401
