"""Synthetic fixtures for F&O paper engine mechanics only; no broker, network or real data."""
import datetime as dt
import json
from unittest.mock import MagicMock

import pytest

from app.fno import engine, service
from app.models import Alert, SettingKV
from app.settings import settings


DAY = dt.date(2026, 12, 28)
BASE = dt.datetime.combine(DAY, dt.time(10, 0, 5), engine.IST)


def _contract(now, key="NSE_FO|fixture-call", strike=25100, bid=19.7, ask=20.0, **kw):
    data = dict(instrument_key=key, expiry="2027-01-05", strike=strike, option_type="CE",
                lot_size=65, tick_size=0.05, bid=bid, ask=ask, bid_size=650, ask_size=650,
                last_price=bid, quote_timestamp=(now-dt.timedelta(seconds=1)).isoformat(), volume=1000, oi=2000,
                selection_eligible=True)
    data.update(kw)
    return data


def _snapshot(now=BASE, contracts=None, **kwargs):
    now = now.astimezone(engine.IST)
    bars = []
    for day in (dt.date(2026, 12, 22), dt.date(2026, 12, 23), dt.date(2026, 12, 24), DAY):
        start = dt.datetime.combine(day, dt.time(9, 15), engine.IST)
        for i in range(25):
            stamp = start + dt.timedelta(minutes=15*i)
            if stamp + dt.timedelta(minutes=15) > now:
                break
            close = 25080.0 if day == DAY and i >= 2 else 25000.0
            bars.append(dict(timestamp=stamp.isoformat(), open=close, high=close+10, low=close-10, close=close))
    data = dict(status="READY", source="upstox", market_open=True, as_of=now.isoformat(), underlying="NIFTY",
                spot=25080.0, spot_timestamp=(now-dt.timedelta(seconds=1)).isoformat(), completed_candles=bars, contracts=contracts if contracts is not None else [_contract(now)])
    data.update(kwargs)
    return data


@pytest.fixture
def enable(monkeypatch):
    monkeypatch.setattr(settings, "fno_paper_enabled", True)
    monkeypatch.setattr(settings, "fno_telegram_enabled", False)
    monkeypatch.setattr(settings, "alerts_enabled", False)


def test_two_preregistered_choices_require_complete_bars_and_one_actual_lot():
    result = engine.evaluate_snapshot(_snapshot(), BASE)
    assert result["status"] == "READY"
    assert set(c["strategy_id"] for c in result["candidates"]) == set(engine.STRATEGIES)
    for c in result["candidates"]:
        assert c["status"] == "SIGNAL" and c["direction"] == "BULLISH" and c["quantity"] == 65
        assert c["contract"]["option_type"] == "CE"
        assert c["estimated_entry"] > c["contract"]["ask"]
        assert c["total_risk"] == pytest.approx(c["estimated_entry"] * 65 + c["estimated_cost"], abs=0.02)
        assert c["total_risk"] <= 2000
    future = _snapshot()
    future["completed_candles"].append(dict(timestamp=BASE.isoformat(), open=25000, high=25001, low=24999, close=25000))
    assert engine.evaluate_snapshot(future, BASE)["status"] == "STALE_DATA"


def test_closed_weekend_missing_observation_and_stale_or_future_quotes_fail_closed():
    sunday = dt.datetime(2026, 12, 27, 10, 0, tzinfo=engine.IST)
    assert engine.evaluate_snapshot(_snapshot(sunday), sunday)["status"] == "MARKET_CLOSED"
    assert engine.evaluate_snapshot(_snapshot(as_of=None), BASE)["status"] == "STALE_DATA"
    assert engine.evaluate_snapshot(_snapshot(spot_timestamp=None), BASE)["status"] == "STALE_DATA"
    assert engine.evaluate_snapshot(_snapshot(status="MARKET_CLOSED", market_open=False), BASE)["status"] == "MARKET_CLOSED"
    assert engine.evaluate_snapshot(_snapshot(status="DATA_UNAVAILABLE"), BASE)["status"] == "DATA_UNAVAILABLE"
    for timestamp in (None, (BASE-dt.timedelta(minutes=2)).isoformat(), (BASE+dt.timedelta(seconds=1)).isoformat()):
        c = engine.evaluate_snapshot(_snapshot(contracts=[_contract(BASE, quote_timestamp=timestamp)]), BASE)["candidates"][0]
        assert c["status"] == "REJECTED"


def test_no_cheapest_otm_substitution_or_fractional_contract():
    expensive_atm = _contract(BASE, bid=99.5, ask=100.0)
    cheap_other = _contract(BASE, key="NSE_FO|cheap", strike=25050, bid=9.9, ask=10.0)
    result = engine.evaluate_snapshot(_snapshot(contracts=[cheap_other, expensive_atm]), BASE)
    for c in result["candidates"]:
        assert c["status"] == "REJECTED"
        assert c["contract"]["instrument_key"] == expensive_atm["instrument_key"]
        assert c["quantity"] == 65 and c["total_risk"] > 2000
        assert c["reason"] == "ONE_ATM_LOT_EXCEEDS_FULL_PREMIUM_RISK_OR_CASH_CAP"


@pytest.mark.parametrize("kw", [{"ask_size": 1}, {"bid_size": 1}, {"bid": 4}, {"oi": 0}, {"volume": 0}, {"lot_size": 65.5}, {"expiry": "2026-12-29"}])
def test_bad_quote_contract_or_depth_rejected(kw):
    candidate = engine.evaluate_snapshot(_snapshot(contracts=[_contract(BASE, **kw)]), BASE)["candidates"][0]
    assert candidate["status"] == "REJECTED"


def test_charge_model_and_adverse_tick_rounding():
    assert engine.option_fees(20, 65, "BUY") > 23.6
    assert engine.option_fees(20, 65, "SELL") > engine.option_fees(20, 65, "BUY")
    assert engine.executable_price(20.0, 0.05, "BUY") == 20.05
    assert engine.executable_price(20.0, 0.05, "SELL") == 19.95
    assert engine.executable_price(0.05, 0.05, "SELL") is None


def test_get_is_read_only_and_disabled_never_creates_state(mem_db, monkeypatch):
    monkeypatch.setattr(settings, "fno_paper_enabled", False)
    initial = service.get_paper_status(mem_db, BASE)
    assert initial["initialized"] is False and all(a["cash"] is None for a in initial["accounts"])
    result = service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert result["status"] == "DISABLED"
    assert mem_db.query(SettingKV).filter(SettingKV.key == service.STATE_KEY).count() == 0
    assert mem_db.query(Alert).count() == 0


def test_independent_virtual_accounts_next_quote_fill_exit_and_dedupe(mem_db, enable):
    signal = service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert signal["status"] == "READY" and signal["initialized"]
    assert len(signal["accounts"]) == 2 and len(signal["events"]) == 2
    for acc in signal["accounts"]:
        assert acc["cash"] == 20000 and acc["open_position"] is None and acc["pending_signal"]
    duplicate = service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert len(duplicate["events"]) == 2 and all(a["open_position"] is None for a in duplicate["accounts"])
    at = BASE + dt.timedelta(minutes=5)
    entered = service.run_paper_signals(mem_db, _snapshot(at), at)
    assert len(entered["events"]) == 4
    for a in entered["accounts"]:
        p = a["open_position"]
        assert p and p["quantity"] == 65 and p["entry_price"] == 20.05
        assert p["total_risk"] <= 2000 and a["cash"] == pytest.approx(20000 - p["entry_cost"], abs=.01)
    # A fresh bid after the simulated 30-minute time exit; prices are from this later fixture only.
    exit_at = at + dt.timedelta(minutes=30, seconds=3)
    exited = service.run_paper_signals(mem_db, _snapshot(exit_at, contracts=[_contract(exit_at, bid=24.8, ask=25.0)]), exit_at)
    assert len(exited["events"]) == 6
    for a in exited["accounts"]:
        assert a["open_position"] is None and a["cash"] == pytest.approx(20000 + a["realized_pnl"], abs=.01)
    assert sum(e["event_type"] == "EXIT" for e in exited["events"]) == 2
    repeated = service.run_paper_signals(mem_db, _snapshot(exit_at), exit_at)
    assert len(repeated["events"]) == 6  # one candidate per account per session
    assert mem_db.query(Alert).count() == 0


def test_rejected_atm_consumes_candidate_and_no_later_cheap_retry(mem_db, enable):
    rejected = service.run_paper_signals(mem_db, _snapshot(contracts=[_contract(BASE, bid=99.5, ask=100)]), BASE)
    assert len(rejected["events"]) == 2 and all(e["event_type"] == "REJECTED" for e in rejected["events"])
    later = BASE + dt.timedelta(minutes=3)
    current = service.run_paper_signals(mem_db, _snapshot(later), later)
    assert all(a["pending_signal"] is None and a["cash"] == 20000 for a in current["accounts"])
    assert len(current["events"]) == 2


def test_pending_signal_expires_and_no_retroactive_fill(mem_db, enable):
    service.run_paper_signals(mem_db, _snapshot(), BASE)
    at = BASE + dt.timedelta(minutes=11)
    result = service.run_paper_signals(mem_db, _snapshot(at), at)
    assert all(a["open_position"] is None and a["pending_signal"] is None for a in result["accounts"])
    assert sum(e["event_type"] == "CANCEL" for e in result["events"]) == 2


def test_missing_exit_bid_never_fabricates_fill_and_overnight_remains_unresolved(mem_db, enable):
    service.run_paper_signals(mem_db, _snapshot(), BASE)
    at = BASE + dt.timedelta(minutes=5)
    service.run_paper_signals(mem_db, _snapshot(at), at)
    due = at + dt.timedelta(minutes=31)
    blocked = service.run_paper_signals(mem_db, _snapshot(due, contracts=[], status="DATA_UNAVAILABLE"), due)
    assert not any(e["event_type"] == "EXIT" for e in blocked["events"])
    assert all(a["equity"] is None and a["open_position"]["status"] == "EXIT_PENDING" for a in blocked["accounts"])
    next_day = BASE + dt.timedelta(days=1)
    unresolved = service.run_paper_signals(mem_db, _snapshot(next_day), next_day)
    assert unresolved["status"] == "REVIEW_REQUIRED"
    assert all(a["open_position"]["status"] == "UNRESOLVED_EXIT" and a["equity"] is None for a in unresolved["accounts"])
    assert not any(e["event_type"] == "EXIT" for e in unresolved["events"])


def test_telegram_claim_after_commit_and_dedup_across_repeated_run(mem_db, enable, monkeypatch):
    monkeypatch.setattr(settings, "fno_telegram_enabled", True)
    monkeypatch.setattr(settings, "alerts_enabled", True)
    monkeypatch.setattr(service.telegram_notifier, "is_configured", lambda: True)
    sent = []
    def fake_send(text):
        # The durable claim exists before this mocked outbound action.
        attempts = [json.loads(r.value_json) for r in mem_db.query(SettingKV).filter(SettingKV.key.like(service.EVENT_PREFIX+"%")).all()]
        assert any(e["telegram_status"] == "ATTEMPTED" for e in attempts)
        assert "Nokku | F&amp;O PAPER RESEARCH ONLY" in text and "No real order placed" in text
        assert "WATCH ONLY" in text and "Estimated premium (not filled)" in text
        assert "Simulated fill" not in text
        sent.append(text)
        return True
    monkeypatch.setattr(service.telegram_notifier, "send_message", fake_send)
    result = service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert len(sent) == 2 and all(e["telegram_status"] == "DELIVERED" for e in result["events"])
    assert mem_db.query(Alert).filter(Alert.delivered_telegram == True).count() == 2
    service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert len(sent) == 2


def test_template_pause_preserves_account_and_prevents_new_signal(mem_db, enable):
    sid = next(iter(engine.STRATEGIES))
    assert service.configure_strategy(mem_db, sid, False)["enabled"] is False
    result = service.run_paper_signals(mem_db, _snapshot(), BASE)
    account = next(a for a in result["accounts"] if a["strategy_id"] == sid)
    assert account["enabled"] is False and account["cash"] == 20000
    assert account["pending_signal"] is None
    assert all(e["strategy_id"] != sid for e in result["events"])
    assert service.configure_strategy(mem_db, sid, True)["enabled"] is True
    with pytest.raises(KeyError):
        service.configure_strategy(mem_db, "unreviewed", True)


def test_pause_with_unresolved_pending_signal_is_rejected(mem_db, enable):
    sid = next(iter(engine.STRATEGIES))
    service.run_paper_signals(mem_db, _snapshot(), BASE)
    with pytest.raises(ValueError):
        service.configure_strategy(mem_db, sid, False)


def test_lab_variant_uses_updated_rule_and_independent_capital(mem_db, enable):
    registry = service.list_lab_strategies(mem_db)
    assert len(registry["strategies"]) == 2 and len(registry["templates"]) == 2
    assert mem_db.query(SettingKV).filter(SettingKV.key == service.STATE_KEY).count() == 0
    variant = service.create_lab_strategy(mem_db, "My opening range", "OPENING_RANGE", {"opening_bars": 4})
    sid = variant["strategy_id"]
    assert not variant["enabled"] and variant["revision"] == 1 and variant["initial_capital"] == 20000
    paused = service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert next(c for c in paused["candidates"] if c["strategy_id"] == sid)["status"] == "PAUSED"
    assert not any(e["strategy_id"] == sid for e in paused["events"])
    service.configure_strategy(mem_db, sid, True)
    waiting = service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert next(c for c in waiting["candidates"] if c["strategy_id"] == sid)["reason"] == "WAITING_FOR_COMPLETED_POST_OPENING_RANGE_BAR"
    service.configure_strategy(mem_db, sid, False)
    saved = service.update_lab_strategy(mem_db, sid, name="New opening rule", parameters={"opening_bars": 2})
    assert saved["revision"] == 2 and saved["parameters"] == {"opening_bars": 2}
    service.configure_strategy(mem_db, sid, True)
    triggered = service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert next(c for c in triggered["candidates"] if c["strategy_id"] == sid)["status"] == "SIGNAL"
    event = next(e for e in triggered["events"] if e["strategy_id"] == sid)
    assert event["strategy_revision"] == 2 and event["strategy_parameters"] == {"opening_bars": 2}
    account = next(a for a in triggered["accounts"] if a["strategy_id"] == sid)
    assert account["cash"] == 20000 and account["pending_signal"] and account["revision"] == 2
    assert len(triggered["accounts"]) == 3
    with pytest.raises(service.LabConflict):
        service.update_lab_strategy(mem_db, sid, parameters={"opening_bars": 3})


def test_old_state_hydrates_defaults_without_rewriting_balance_or_reading_future_data(mem_db, enable):
    state = service._initial_state()
    sid = next(iter(engine.STRATEGIES))
    account = state["accounts"][sid]
    account["cash"] = 19876.54
    account["equity"] = 19876.54
    account["realized_pnl"] = -123.46
    account["candidate_session"] = "2026-12-24"
    for a in state["accounts"].values():
        for key in ("template", "parameters", "revision"):
            del a[key]
    raw = json.dumps(state)
    mem_db.add(SettingKV(key=service.STATE_KEY, value_json=raw, updated_at=BASE))
    mem_db.commit()
    definitions = service.list_lab_strategies(mem_db)["strategies"]
    original = next(d for d in definitions if d["strategy_id"] == sid)
    assert original["parameters"] == {"lookback_bars": 20, "ema_period": 50} and original["revision"] == 1
    assert mem_db.query(SettingKV).filter_by(key=service.STATE_KEY).one().value_json == raw
    service.configure_strategy(mem_db, sid, False)
    service.update_lab_strategy(mem_db, sid, parameters={"lookback_bars": 15, "ema_period": 40})
    account = service._read_state(mem_db)["accounts"][sid]
    assert account["cash"] == 19876.54 and account["realized_pnl"] == -123.46
    assert account["candidate_session"] == "2026-12-24"
    assert account["revision"] == 2


def test_lab_rule_edit_does_not_rewrite_immutable_old_event_parameters(mem_db, enable):
    variant = service.create_lab_strategy(mem_db, "Original ORB", "OPENING_RANGE", {"opening_bars": 2})
    sid = variant["strategy_id"]
    service.configure_strategy(mem_db, sid, True)
    initial = service.run_paper_signals(mem_db, _snapshot(), BASE)
    original = next(e for e in initial["events"] if e["strategy_id"] == sid)
    at = BASE + dt.timedelta(minutes=11)
    service.run_paper_signals(mem_db, _snapshot(at), at)
    service.configure_strategy(mem_db, sid, False)
    service.update_lab_strategy(mem_db, sid, name="Updated ORB", parameters={"opening_bars": 4})
    current = service.get_paper_status(mem_db, at)
    saved = next(e for e in current["events"] if e["event_id"] == original["event_id"])
    assert saved == original
    assert saved["strategy_name"] == "Original ORB"
    assert saved["strategy_revision"] == 1 and saved["strategy_parameters"] == {"opening_bars": 2}
    account = next(a for a in current["accounts"] if a["strategy_id"] == sid)
    assert account["revision"] == 2 and account["parameters"] == {"opening_bars": 4}
    assert account["cash"] == 20000
    assert not account["enabled"] and account["candidate_session"] == DAY.isoformat()


def test_regular_fifteen_minute_cadence_expires_pending_signal(mem_db, enable):
    """A punctual cron-only sequence cannot fill a ten-minute pending signal."""
    at = BASE.replace(minute=2, second=0)
    signal = service.run_paper_signals(mem_db, _snapshot(at), at)
    assert all(a["pending_signal"] and not a["open_position"] for a in signal["accounts"])
    later = at + dt.timedelta(minutes=15)
    result = service.run_paper_signals(mem_db, _snapshot(later), later)
    assert all(not a["open_position"] and not a["pending_signal"] and a["cash"] == 20000
               for a in result["accounts"])
    assert sum(e["event_type"] == "CANCEL" for e in result["events"]) == 2
    assert not any(e["event_type"] == "ENTRY" for e in result["events"])


@pytest.mark.parametrize("fresh_later_quote", [True, False])
def test_bounded_workflow_followup_observes_once_without_invented_fills(mem_db, enable, monkeypatch, fresh_later_quote):
    from app.api.routes_fno import _augment
    from scripts.fno_pending_followup import follow_up, WAIT_SECONDS

    monkeypatch.setattr(settings, "upstox_analytics_token", "fixture-analytics-token")
    at = BASE.replace(minute=2, second=0)
    clock = [at]
    primary = _augment(service.run_paper_signals(mem_db, _snapshot(at), at), at)
    calls = []

    def sleep(seconds):
        assert seconds == WAIT_SECONDS
        clock[0] += dt.timedelta(seconds=seconds)

    def request(method, path, timeout):
        calls.append((method, path))
        now = clock[0]
        if method == "GET":
            return _augment(service.get_paper_status(mem_db, now), now, observed_only=True)
        assert method == "POST"
        observed = _snapshot(now) if fresh_later_quote else _snapshot(now, contracts=[_contract(at)])
        return _augment(service.run_paper_signals(mem_db, observed, now), now)

    assert follow_up(primary, request, sleep=sleep, now=lambda: clock[0])
    assert calls == [("GET", "/api/fno/status"), ("POST", "/api/fno/run")]
    after = service.get_paper_status(mem_db, clock[0])
    assert sum(e["event_type"] == "ENTRY" for e in after["events"]) == (2 if fresh_later_quote else 0)
    if fresh_later_quote:
        assert all(a["open_position"] and a["open_position"]["quantity"] == 65 for a in after["accounts"])
    else:
        assert all(a["cash"] == 20000 and not a["open_position"] for a in after["accounts"])
    # A later invocation of the same workflow cannot fill that original signal twice.
    later = at + dt.timedelta(minutes=15)
    result = service.run_paper_signals(mem_db, _snapshot(later), later)
    assert sum(e["event_type"] == "ENTRY" for e in result["events"]) == (2 if fresh_later_quote else 0)



def test_fno_telegram_card_distinguishes_estimate_fill_exit_review():
    base = {"strategy_id": "S-fixture", "strategy_name": "Rule <test>", "reason": "Untrusted <text>",
            "contract": {"strike": 25000, "option_type": "CE", "expiry": "2026-12-29"},
            "observed_at": BASE.isoformat(), "quantity": 65, "price": 20, "total_risk": 1320}
    signal = service._event_body({**base, "event_type": "SIGNAL"})
    assert "Estimated premium (not filled)" in signal and "Simulated fill" not in signal
    entry = service._event_body({**base, "event_type": "ENTRY", "stop_price": 15, "planned_exit_at": BASE.isoformat()})
    assert "PAPER BUY RECORDED" in entry and "Simulated fill" in entry and "Model stop" in entry
    exit = service._event_body({**base, "event_type": "EXIT", "net_pnl": -25})
    assert "PAPER EXIT RECORDED" in exit and "Simulated net P&amp;L after fees" in exit
    review = service._event_body({**base, "event_type": "REVIEW_REQUIRED", "price": None})
    assert "No verified exit" in review and "Simulated fill" not in review
    assert "Rule &lt;test&gt;" in entry and "Untrusted &lt;text&gt;" in entry
    assert "No real order placed" in signal and "No real order placed" in entry



def test_muted_fno_alerts_do_not_pause_observation_or_replay(mem_db, enable, monkeypatch):
    from app.notify.signal_delivery import set_paper_alerts
    from unittest.mock import MagicMock
    monkeypatch.setattr(settings, "alerts_enabled", True)
    monkeypatch.setattr(settings, "fno_telegram_enabled", True)
    send = MagicMock(return_value=True)
    monkeypatch.setattr(service.telegram_notifier, "send_message", send)
    monkeypatch.setattr(service.telegram_notifier, "is_configured", lambda: True)
    set_paper_alerts(mem_db, False)
    result = service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert len(result["events"]) == 2
    assert all(event["telegram_status"] == "DISABLED_OR_NOT_APPLICABLE" for event in result["events"])
    assert all(account["pending_signal"] for account in result["accounts"])
    set_paper_alerts(mem_db, True)
    service.run_paper_signals(mem_db, _snapshot(), BASE)
    send.assert_not_called()


def test_web_push_source_without_telegram_preserves_paper_account(mem_db, enable, monkeypatch):
    monkeypatch.setattr(service, "push_ready", lambda: True)
    wakes = []
    monkeypatch.setattr(service, "request_awake_drain", lambda: wakes.append(mem_db.query(Alert).count()))
    sent = MagicMock()
    monkeypatch.setattr(service.telegram_notifier, "send_message", sent)
    result = service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert len(result["events"]) == 2
    assert all(a["cash"] == 20000 and a["open_position"] is None for a in result["accounts"])
    rows = mem_db.query(Alert).all()
    assert len(rows) == 2 and all(r.type == "FNO_PAPER_SIGNAL" for r in rows)
    assert all(json.loads(r.payload_json)["push_eligible"] is True for r in rows)
    assert sent.call_count == 0
    assert wakes == [2]
    service.run_paper_signals(mem_db, _snapshot(), BASE)
    assert wakes == [2]


def test_risk_only_monitor_exits_between_candle_scans_without_overwriting_entry_evidence(mem_db, enable, monkeypatch):
    monkeypatch.setattr(settings, "fno_risk_monitor_enabled", True)
    service.run_paper_signals(mem_db, _snapshot(), BASE)
    entry_at = BASE + dt.timedelta(minutes=5)
    service.run_paper_signals(mem_db, _snapshot(entry_at), entry_at)
    before = service._read_state(mem_db)
    at = entry_at + dt.timedelta(seconds=11)
    fetch_calls = []
    def fetch(keys, now):
        fetch_calls.append(keys)
        return _snapshot(now, contracts=[_contract(now, bid=12., ask=12.2)],
                         risk_only=True, status="RISK_ONLY", completed_candles=[], spot=None)
    out = service.run_open_risk_observation(mem_db, now=at, fetch=fetch)
    assert len(fetch_calls)==1 and len(fetch_calls[0])==1
    assert out["closed_positions"]==2 and out["observed_positions"]==2
    after = service._read_state(mem_db)
    assert before["last_observation"]==after["last_observation"]
    assert before["candidates"]==after["candidates"]
    assert all(a["open_position"] is None for a in after["accounts"].values())
    exits=[e for e in service._recent_events(mem_db) if e["event_type"]=="EXIT"]
    assert len(exits)==2 and all(e["reason"]=="OBSERVED_PREMIUM_STOP" and e["target_price"] is None for e in exits)
    assert service.run_open_risk_observation(mem_db, now=at, fetch=fetch)["status"]=="NO_OPEN_POSITIONS"
    assert len(fetch_calls)==1


def test_risk_only_monitor_cannot_fill_pending_or_fabricate_quote(mem_db, enable, monkeypatch):
    monkeypatch.setattr(settings,"fno_risk_monitor_enabled",True)
    service.run_paper_signals(mem_db,_snapshot(),BASE)
    before=service._read_state(mem_db)
    def no_fetch(*a,**k): raise AssertionError("pending must not trigger a risk provider request")
    assert service.run_open_risk_observation(mem_db,now=BASE+dt.timedelta(seconds=10),fetch=no_fetch)["status"]=="NO_OPEN_POSITIONS"
    assert service._read_state(mem_db)==before
    entry_at=BASE+dt.timedelta(minutes=5)
    service.run_paper_signals(mem_db,_snapshot(entry_at),entry_at)
    at=entry_at+dt.timedelta(seconds=10)
    def stale(keys,now):
        return _snapshot(now,contracts=[_contract(now,bid=10,ask=10.2,quote_timestamp=(now-dt.timedelta(minutes=1)).isoformat())],risk_only=True,status="RISK_ONLY")
    out=service.run_open_risk_observation(mem_db,now=at,fetch=stale)
    assert out["closed_positions"]==0
    assert all(a["open_position"] for a in service._read_state(mem_db)["accounts"].values())


def test_risk_monitor_does_not_replay_older_or_duplicate_mark_as_exit(mem_db, enable, monkeypatch):
    monkeypatch.setattr(settings,"fno_risk_monitor_enabled",True)
    service.run_paper_signals(mem_db,_snapshot(),BASE)
    entry_at=BASE+dt.timedelta(minutes=5)
    service.run_paper_signals(mem_db,_snapshot(entry_at),entry_at)
    mark_at=entry_at+dt.timedelta(seconds=10)
    def fresh(keys,now):
        return _snapshot(now,contracts=[_contract(now,bid=20,ask=20.2)],risk_only=True,status="RISK_ONLY")
    assert service.run_open_risk_observation(mem_db,now=mark_at,fetch=fresh)["observed_positions"]==2
    def old(keys,now):
        return _snapshot(now,contracts=[_contract(now,bid=10,ask=10.2,quote_timestamp=(mark_at-dt.timedelta(seconds=2)).isoformat())],risk_only=True,status="RISK_ONLY")
    out=service.run_open_risk_observation(mem_db,now=mark_at+dt.timedelta(seconds=2),fetch=old)
    assert out["closed_positions"]==0 and out["observed_positions"]==0
    assert all(a["open_position"] for a in service._read_state(mem_db)["accounts"].values())


def test_risk_monitor_disabled_and_closed_do_not_call_or_initialize(mem_db, enable, monkeypatch):
    def fail(*a,**kw): raise AssertionError("unexpected network")
    monkeypatch.setattr(settings,"fno_risk_monitor_enabled",False)
    assert service.run_open_risk_observation(mem_db,now=BASE,fetch=fail)["status"]=="DISABLED"
    monkeypatch.setattr(settings,"fno_risk_monitor_enabled",True)
    assert service.run_open_risk_observation(mem_db,now=BASE.replace(hour=0),fetch=fail)["status"]=="MARKET_CLOSED"
    assert service._read_state(mem_db) is None
