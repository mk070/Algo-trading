"""Paper-only Telegram delivery regressions. No real Telegram/broker calls."""
import datetime as dt
import json
import logging
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.lab.models_lab import LabEvaluation, LabPaperDaily, LabPaperTrade, LabStudy, LabStudyStrategy, LabTomorrowOrder, LabStrategy
from app.main import app
from app.models import Alert
from app.notify import lab_signals
from app.settings import settings

NOW = dt.datetime(2026, 12, 28, 11, 30, tzinfo=dt.timezone.utc)  # 17:00 IST, completed NSE session
SESSION = NOW.date()
STUDY = "paper-fixture"
EVAL = "paper-fixture-evaluation"


@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setattr(settings, "alerts_enabled", True)
    monkeypatch.setattr(settings, "lab_paper_enabled", True)
    monkeypatch.setattr(settings, "lab_telegram_signals_enabled", True)
    monkeypatch.setattr(settings, "forward_paper_trading_enabled", False)
    monkeypatch.setattr(lab_signals, "_now_utc", lambda: NOW)
    notifier = MagicMock()
    notifier.is_configured.return_value = True
    notifier.send_message.return_value = True
    monkeypatch.setattr(lab_signals, "telegram_notifier", notifier)
    return notifier


def _study(db, **overrides):
    db.add(LabStudy(**{"id": STUDY, "name": "Fixture <Study>", "start_date": SESSION - dt.timedelta(days=10),
                       "strategies_json": '[{"strategy_id":"S01","holding_days":7}]', **overrides}))
    db.add(LabStudyStrategy(study_id=STUDY, strategy_id="S01", holding_days=7, config_hash="fixture", parameters_json="{}"))
    db.commit()


def _eval(db, id=EVAL, status="DONE", date=SESSION, finished=NOW, equity_rows=1):
    db.add(LabEvaluation(id=id, study_id=STUDY, status=status, started_at=finished, completed_at=finished,
                         data_through_date=date, equity_row_count=equity_rows))


def _order(**kwargs):
    return LabTomorrowOrder(**{"study_id": STUDY, "strategy_id": "S01", "config_hash": "fixture", "order_key": "fixture-order",
        "symbol": "FIXTURE", "signal_date": SESSION, "data_through_date": SESSION, "status": "PENDING",
        "planned_entry": 100, "stop_price": 90, "research_qty": 10, "signal_reason": "test <signal>", **kwargs})


def _daily(db, date=SESSION):
    db.add(LabPaperDaily(study_id=STUDY, strategy_id="S01", session_date=date, cash=100_000,
                         invested_value=0, total_equity=100_000, peak_equity=100_000))


def _seed(db, **overrides):
    _study(db, **overrides)
    _eval(db)
    _daily(db)
    db.add(_order())
    db.commit()


def _deliver(db, **kwargs):
    return lab_signals.deliver_persisted_lab_signals(db, STUDY, EVAL, **kwargs)


def test_default_gate_is_off_and_no_database_access(monkeypatch):
    assert settings.lab_telegram_signals_enabled is False
    assert settings.lab_telegram_only is False
    db = MagicMock()
    notifier = MagicMock()
    monkeypatch.setattr(lab_signals, "telegram_notifier", notifier)
    assert _deliver(db)["status"] == "SUPPRESSED"
    db.query.assert_not_called()
    notifier.send_message.assert_not_called()


def test_paper_signal_and_exit_delivered_once_after_persistent_claim(bot, mem_db):
    _seed(mem_db)
    mem_db.add(LabStrategy(id='S01', name='Trend Pullback <20 EMA>', parameters_json='{}', config_hash='fixture'))
    mem_db.add(LabPaperTrade(study_id=STUDY, strategy_id="S01", symbol="CLOSED", side="SELL", qty=5,
                           exec_date=SESSION, fill_price=99, gross_turnover=495, net_cash_delta=10,
                           signal_date=SESSION - dt.timedelta(days=7), data_through_date=SESSION,
                           exit_reason="TIME_EXIT", trade_key="fixture-closed"))
    # Historical signal from an earlier session must not produce a message today.
    mem_db.add(_order(symbol="HISTORICAL", order_key="older", signal_date=SESSION-dt.timedelta(days=1)))
    mem_db.commit()
    def confirm(message):
        # All signal claims must exist before the mocked transport is invoked.
        claimed = mem_db.query(Alert).filter_by(type="LAB_PAPER_SIGNAL").all()
        assert len(claimed) == 2
        assert all(json.loads(r.payload_json)["delivery_status"] == "CLAIMED" for r in claimed)
        assert "Nokku | PAPER ONLY" in message and "No live broker order" in message
        assert "WATCH ONLY (1)" in message and "PAPER EXIT RECORDED (1)" in message
        assert message.index("PAPER EXIT RECORDED") < message.index("WATCH ONLY")
        assert "No buy yet. Await next EOD check." in message
        assert message.count("not model exit; no fixed target") == 1
        assert "Ref ₹100.00" in message and "SL ₹90.00" in message and "Qty 10" in message
        assert "Est. stop risk ₹100.00 before fees/gaps" in message
        assert "2R reference target ₹120.00" in message
        assert "Model exit: stop or time exit" in message
        assert "HISTORICAL" not in message
        assert "Fixture &lt;Study&gt;" in message and "test &lt;signal&gt;" in message
        assert "Trend Pullback &lt;20 EMA&gt;" in message
        return True
    bot.send_message.side_effect = confirm
    result = _deliver(mem_db)
    assert result["status"] == "DELIVERED" and result["delivered"] == 2
    bot.send_message.assert_called_once()
    assert all(r.delivered_telegram for r in mem_db.query(Alert).filter_by(type="LAB_PAPER_SIGNAL").all())
    # A new successful evaluation ID for the same signal/session does not duplicate messages.
    _eval(mem_db, id="rerun", finished=NOW + dt.timedelta(minutes=1))
    mem_db.commit()
    result = lab_signals.deliver_persisted_lab_signals(mem_db, STUDY, "rerun", now=NOW)
    assert result["status"] == "DEDUPLICATED" and result["duplicates"] == 2
    bot.send_message.assert_called_once()


@pytest.mark.parametrize("overrides", [{"is_test": True}, {"status": "PAUSED"}, {"kill_switch_triggered": True}])
def test_ineligible_study_never_messages(bot, mem_db, overrides):
    _seed(mem_db, **overrides)
    assert _deliver(mem_db)["reason"] == "STUDY_NOT_ELIGIBLE"
    bot.send_message.assert_not_called()
    assert mem_db.query(Alert).count() == 0


@pytest.mark.parametrize("status,date,rows", [("PARTIAL_STALE", SESSION, 0), ("STALE_DATA", SESSION, 0),
                                                ("DONE", SESSION-dt.timedelta(days=1), 5), ("DONE", SESSION, 0)])
def test_incomplete_and_old_evaluation_never_messages(bot, mem_db, status, date, rows):
    _study(mem_db)
    _eval(mem_db, status=status, date=date, equity_rows=rows)
    _daily(mem_db)
    mem_db.add(_order())
    mem_db.commit()
    assert _deliver(mem_db)["reason"] == "NO_FRESH_SUCCESSFUL_EVALUATION"
    bot.send_message.assert_not_called()


def test_latest_audit_stale_blocks_older_done_evaluation(bot, mem_db):
    _seed(mem_db)
    _eval(mem_db, id="later-stale", status="PARTIAL_STALE", finished=NOW + dt.timedelta(minutes=1), equity_rows=0)
    mem_db.commit()
    assert _deliver(mem_db)["reason"] == "NO_FRESH_SUCCESSFUL_EVALUATION"
    bot.send_message.assert_not_called()


def test_no_current_equity_suppresses_signals(bot, mem_db):
    _study(mem_db)
    _eval(mem_db)
    mem_db.add(_order())
    mem_db.commit()
    assert _deliver(mem_db)["reason"] == "NO_COMPLETE_SESSION_EQUITY"
    bot.send_message.assert_not_called()


def test_empty_current_session_signals_do_not_ping_telegram(bot, mem_db):
    _study(mem_db)
    _eval(mem_db)
    _daily(mem_db)
    mem_db.commit()
    assert _deliver(mem_db)["status"] == "NO_SIGNALS"
    bot.send_message.assert_not_called()


def test_late_catchup_cannot_send_prior_session_setup_after_next_open(bot, mem_db):
    _seed(mem_db)
    late = dt.datetime(2026, 12, 29, 4, 0, tzinfo=dt.timezone.utc)  # 09:30 IST
    assert _deliver(mem_db, now=late)["reason"] == "NEXT_SESSION_ALREADY_OPEN"
    bot.send_message.assert_not_called()


def test_unconfirmed_delivery_is_audited_and_never_auto_retried(bot, mem_db):
    _seed(mem_db)
    bot.send_message.return_value = False
    assert _deliver(mem_db)["status"] == "UNCONFIRMED"
    row = mem_db.query(Alert).filter_by(type="LAB_PAPER_SIGNAL").one()
    assert not row.delivered_telegram
    assert json.loads(row.payload_json)["delivery_status"] == "UNCONFIRMED"
    assert _deliver(mem_db)["status"] == "DEDUPLICATED"
    bot.send_message.assert_called_once()


def test_claim_commit_failure_never_sends(bot, mem_db, monkeypatch):
    _seed(mem_db)
    monkeypatch.setattr(mem_db, "commit", MagicMock(side_effect=RuntimeError("fixture")))
    assert _deliver(mem_db)["status"] == "ERROR"
    bot.send_message.assert_not_called()


def test_manual_evaluation_api_delivers_only_after_persistence(bot, mem_db, monkeypatch):
    _study(mem_db)
    daily = {"session_date": SESSION, "cash": 100_000, "invested_value": 0, "total_equity": 100_000,
             "peak_equity": 100_000, "drawdown_pct": 0, "cumulative_return_pct": 0,
             "realized_pnl": 0, "unrealized_pnl": 0, "open_positions": 0, "trades_today": 0, "cumulative_costs": 0}
    order = {"order_key": "fixture-order", "symbol": "FIXTURE", "config_hash": "fixture", "signal_date": SESSION,
             "planned_entry": 100, "stop_price": 90, "research_qty": 10}
    payload = {"status": "OK", "data_through_date": str(SESSION), "expected_session_date": str(SESSION),
               "closed_trades": [], "open_positions": [], "daily_equity": {"S01": [daily]}, "tomorrow_orders": {"S01": [order]}}
    monkeypatch.setattr("app.lab.evaluator.evaluate_study", lambda **kwargs: payload)
    def confirm(_):
        assert mem_db.query(LabEvaluation).filter_by(status="DONE").count() == 1
        assert mem_db.query(LabTomorrowOrder).count() == 1
        assert mem_db.query(Alert).filter_by(type="LAB_PAPER_SIGNAL").count() == 1
        return True
    bot.send_message.side_effect = confirm
    response = TestClient(app).post(f"/api/lab/study/{STUDY}/evaluate")
    assert response.status_code == 200, response.text
    assert response.json()["telegram_signals"]["status"] == "DELIVERED"
    bot.send_message.assert_called_once()


def test_nightly_already_current_delivers_unsent_signals_once_without_ingestion(bot, mem_db, monkeypatch):
    _seed(mem_db)
    monkeypatch.setattr("app.engine.calendars.get_last_completed_trading_session", lambda *args: SESSION)
    monkeypatch.setattr("app.lab.ingest_paper.refresh_indian_paper_bars", MagicMock(side_effect=AssertionError("must not ingest")))
    client = TestClient(app)
    first = client.post("/api/lab/jobs/nightly").json()
    second = client.post("/api/lab/jobs/nightly").json()
    assert first["results"][0]["already_current"] and first["results"][0]["telegram_signals"]["status"] == "DELIVERED"
    assert second["results"][0]["telegram_signals"]["status"] == "DEDUPLICATED"
    bot.send_message.assert_called_once()


def test_optional_lab_only_mode_suppresses_legacy_telegram_without_disabling_audit(monkeypatch, mem_db):
    from app.notify.dispatcher import NotificationDispatcher
    monkeypatch.setattr(settings, "alerts_enabled", True)
    dispatcher = NotificationDispatcher()
    send = MagicMock(return_value=(True, 0))
    monkeypatch.setattr(dispatcher, "_deliver_telegram_with_retry", send)
    assert dispatcher.dispatch("BUY", "Legacy normal", "Fixture", db=mem_db).delivered_telegram
    monkeypatch.setattr(settings, "lab_telegram_only", True)
    result = dispatcher.dispatch("BUY", "Legacy Lab-only", "Fixture", db=mem_db)
    assert result.accepted and result.persisted_db and not result.delivered_telegram
    assert dispatcher.repeat_unacknowledged_critical_alerts(mem_db) == []
    send.assert_called_once()


def test_telegram_url_logging_redacts_fixture_token():
    from app.notify.telegram import _TelegramURLRedactor
    record = logging.LogRecord("httpx", logging.INFO, "fixture", 1, "POST %s", ("https://api.telegram.org/botfixture-token/sendMessage",), None)
    _TelegramURLRedactor().filter(record)
    assert "fixture-token" not in record.getMessage() and "[redacted]" in record.getMessage()


@pytest.mark.parametrize("flag,value", [("alerts_enabled", False), ("lab_paper_enabled", False),
                                         ("lab_telegram_signals_enabled", False), ("forward_paper_trading_enabled", True)])
def test_any_disabled_or_conflicting_gate_blocks_before_database(bot, monkeypatch, flag, value):
    monkeypatch.setattr(settings, flag, value)
    db = MagicMock()
    assert _deliver(db)["status"] == "SUPPRESSED"
    db.query.assert_not_called()
    bot.send_message.assert_not_called()


def test_final_study_session_does_not_send_next_session_entries(bot, mem_db):
    _seed(mem_db, planned_end_date=SESSION)
    assert _deliver(mem_db)["status"] == "NO_SIGNALS"
    bot.send_message.assert_not_called()


def test_expired_study_never_sends_signals(bot, mem_db):
    _seed(mem_db, planned_end_date=SESSION-dt.timedelta(days=1))
    assert _deliver(mem_db)["reason"] == "STUDY_WINDOW_ENDED"
    bot.send_message.assert_not_called()


def test_confirmed_published_setup_lifecycle_alerts_only_at_eod_and_deduped(bot, mem_db):
    _study(mem_db)
    _eval(mem_db)
    _daily(mem_db)
    previous = SESSION - dt.timedelta(days=4)
    mem_db.add(_order(symbol="FILLED_FIXTURE", order_key="published-buy", signal_date=previous, status="FILLED",
        signal_context_json=json.dumps({"paper_setup_lifecycle":{"fill":{"entry_date":SESSION.isoformat(),
            "data_through_date":SESSION.isoformat(),"entry_price":101.25,"qty":3,"stop_price":95.0,
            "trade_key":"genuine-paper-fixture-key","evaluation_id":EVAL,"recorded_at":NOW.isoformat()}}})))
    mem_db.add(_order(symbol="SKIP_FIXTURE", order_key="published-skipped", signal_date=previous,status="SKIPPED",
        signal_context_json=json.dumps({"paper_setup_lifecycle":{"outcome":{"status":"SKIPPED",
            "session_date":SESSION.isoformat(),"data_through_date":SESSION.isoformat(),
            "reason":"ROUND_TRIP_COST_EXCEEDS_25PCT_RISK","evaluation_id":EVAL,"recorded_at":NOW.isoformat()}}})))
    mem_db.add(_order(symbol="UNKNOWN_FIXTURE", order_key="published-unknown", signal_date=previous,
                     status="UNRESOLVED"))
    mem_db.add(_order(symbol="NOTVERIFIED_FIXTURE", order_key="published-unresolved", signal_date=previous,
        status="UNRESOLVED", signal_context_json=json.dumps({"paper_setup_lifecycle":{"outcome":{
            "status":"UNRESOLVED","session_date":SESSION.isoformat(),"data_through_date":SESSION.isoformat(),
            "reason":"NO_ACTUAL_ENTRY_BAR","evaluation_id":EVAL,"recorded_at":NOW.isoformat()}}})))
    mem_db.add(_order(symbol="OLD_FILL_FIXTURE", order_key="published-old", signal_date=previous,status="FILLED",
        signal_context_json=json.dumps({"paper_setup_lifecycle":{"fill":{"entry_date":previous.isoformat(),
            "data_through_date":SESSION.isoformat(),"entry_price":100,"qty":3,"trade_key":"historical-fixture"}}})))
    mem_db.commit()
    result=_deliver(mem_db)
    assert result["delivered"]==3
    message=bot.send_message.call_args.args[0]
    assert "PAPER BUY RECORDED" in message and "confirmed in EOD evaluation" in message
    assert "Model fill ₹101.25 | Qty 3 | SL ₹95.00" in message
    assert "2R reference target ₹113.75" in message
    assert "2R reference target ₹120.00" not in message
    assert "PAPER SETUP SKIPPED" in message and "Modeled round-trip costs exceed 25% of risk" in message
    assert "PAPER SETUP NOT VERIFIED" in message and "No actual entry-session bar" in message
    assert "UNKNOWN_FIXTURE" not in message and "OLD_FILL_FIXTURE" not in message
    payloads=[json.loads(a.payload_json) for a in mem_db.query(Alert).all()]
    assert {p["kind"] for p in payloads}=={"BUY","SKIPPED","UNRESOLVED"}
    assert {p["order_key"] for p in payloads}=={"published-buy","published-skipped","published-unresolved"}
    assert _deliver(mem_db)["status"]=="DEDUPLICATED"
    bot.send_message.assert_called_once()


def test_format_update_preserves_preexisting_legacy_entry_claim_identity(bot, mem_db):
    _seed(mem_db)
    old_signal = lab_signals._signal(STUDY,"S01","FIXTURE",SESSION,SESSION,"ENTRY","previous format",EVAL)
    mem_db.add(Alert(type="LAB_PAPER_SIGNAL",symbol="FIXTURE",market="IN",title=old_signal["title"],
                    body="previous format",payload_json=json.dumps(old_signal["payload"]),delivered_telegram=True))
    mem_db.commit()
    assert _deliver(mem_db)["status"]=="DEDUPLICATED"
    bot.send_message.assert_not_called()


def test_two_asof_reference_prices_and_no_stop_unavailable(bot, mem_db):
    _study(mem_db)
    _eval(mem_db)
    _daily(mem_db)
    mem_db.add(_order(symbol="IDFCFIRSTB",order_key="fixture-idfc",planned_entry=81.05,
                      stop_price=77.54,research_qty=28,holding_days_target=7))
    mem_db.add(_order(symbol="BALKRISIND",order_key="fixture-balk",planned_entry=2258.96,
                      stop_price=2161.62,research_qty=1,holding_days_target=7))
    mem_db.add(_order(symbol="NO_STOP_FIXTURE",order_key="fixture-no-stop",stop_price=None,
                      holding_days_target=7))
    mem_db.commit()
    assert _deliver(mem_db)["delivered"]==3
    message=bot.send_message.call_args.args[0]
    assert "2R reference target ₹88.07" in message
    assert "2R reference target ₹2,453.64" in message
    assert "Reference target unavailable; no fixed target" in message
    assert "Model exit: stop or time exit (7 sessions)" in message
    assert "Model exit: time exit (7 sessions)" in message
    assert _deliver(mem_db)["status"]=="DEDUPLICATED"
    bot.send_message.assert_called_once()


def test_digest_layout_and_chunking_preserve_all_claims():
    claims = []
    for i in range(40):
        kind = "ENTRY" if i % 2 else "BUY"
        title = "WATCH ONLY" if kind == "ENTRY" else "PAPER BUY RECORDED"
        body = (f"{title} | SYMBOL{i} (S01)\n"
                "2R reference target 120 (not model exit; no fixed target)\n"
                "Model exit: stop or time exit (7 sessions)\n"
                "Reason: <untrusted & text>")
        claims.append((i, body, {"kind": kind, "strategy_id": "S01"}))
    batches = list(lab_signals._digest_batches(
        claims, "Fixture <Study>", SESSION, SESSION + dt.timedelta(days=1),
        {"S01": "Trend pullback <test>"}, dashboard=True))
    assert len(batches) > 1
    assert sorted(c[0] for batch, _ in batches for c in batch) == list(range(40))
    for batch, message in batches:
        assert len(message.encode("utf-16-le")) // 2 <= lab_signals._MAX_MESSAGE
        assert message.count("not model exit; no fixed target") == 1
        assert "Fixture &lt;Study&gt;" in message
        assert "Trend pullback &lt;test&gt;" in message
        assert "Reason: &lt;untrusted &amp; text&gt;" in message
        assert '<a href="https://algo-trading-xi-opal.vercel.app/paper-trading">' in message
        assert "PAPER ONLY" in message
    assert "PAPER BUY RECORDED" in batches[0][1]
    assert "WATCH ONLY" in batches[-1][1]



def test_owner_mute_keeps_claim_and_does_not_replay_after_unmute(bot, mem_db):
    from app.notify.signal_delivery import set_paper_alerts
    _seed(mem_db)
    set_paper_alerts(mem_db, False)
    result = _deliver(mem_db)
    assert result["status"] == "SUPPRESSED" and result["reason"] == "PAPER_ALERTS_MUTED"
    row = mem_db.query(Alert).one()
    assert json.loads(row.payload_json)["delivery_status"] == "SUPPRESSED_BY_OWNER"
    assert not row.delivered_telegram
    set_paper_alerts(mem_db, True)
    assert _deliver(mem_db)["status"] == "DEDUPLICATED"
    bot.send_message.assert_not_called()


def test_signal_delivery_preferences_are_owner_only_and_live_locked(mem_db, monkeypatch):
    from app.notify.signal_delivery import KEY, paper_alerts_enabled
    from app.models import SettingKV
    monkeypatch.setattr(settings, "app_token", "test-owner-private-signal-delivery-token")
    client = TestClient(app)
    endpoint = "/api/settings/signal-delivery"
    headers = {"Authorization": "Bearer test-owner-private-signal-delivery-token"}
    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint, headers=headers).json()["paper_alerts"] is True
    assert mem_db.query(SettingKV).filter_by(key=KEY).count() == 0
    assert client.put(endpoint, headers=headers, json={"live_signals": True, "paper_alerts": True}).status_code == 422
    assert client.put(endpoint, headers=headers, json={"paper_alerts": "false"}).status_code == 422
    res = client.put(endpoint, headers=headers, json={"paper_alerts": False})
    assert res.status_code == 200 and res.json()["paper_alerts"] is False
    assert res.json()["live_locked"] is True and res.json()["live_signals"] is False
    assert paper_alerts_enabled(mem_db) is False
    assert client.put(endpoint, headers=headers, json={"paper_alerts": True}).json()["paper_alerts"] is True
    assert paper_alerts_enabled(mem_db) is True


def test_web_push_source_claim_when_telegram_disabled(bot, mem_db, monkeypatch):
    """Qualified source existing semantics remain, even without Telegram config."""
    monkeypatch.setattr(settings, "lab_telegram_signals_enabled", False)
    monkeypatch.setattr(lab_signals, "push_ready", lambda: True)
    wakes = []
    monkeypatch.setattr(lab_signals, "request_awake_drain", lambda: wakes.append(mem_db.query(Alert).count()))
    _seed(mem_db)
    result = _deliver(mem_db)
    assert result["claimed"] == 1 and result["delivered"] == 0
    bot.send_message.assert_not_called()
    row = mem_db.query(Alert).filter_by(type="LAB_PAPER_SIGNAL").one()
    data = json.loads(row.payload_json)
    assert data["push_eligible"] is True and data["paper_only"] is True and data["kind"] == "ENTRY"
    assert "WATCH ONLY" in row.body
    assert wakes == [1]
    _deliver(mem_db)
    assert wakes == [1]
