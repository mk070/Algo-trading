"""Archive visibility uses genuine saved per-window metadata, not a provider or run."""
import datetime as dt
from app.fno.coverage import slot_coverage
from app.paper_monitor import IST, UTC

DAY = dt.date(2026, 12, 29)
def at(h, m, s=0):
    return dt.datetime.combine(DAY, dt.time(h,m,s), IST).astimezone(UTC)

def archived(index, *, lag=3):
    start=at(9,15)+dt.timedelta(minutes=index*15)
    end=start+dt.timedelta(minutes=15)
    return {"session_date":DAY.isoformat(), "slot_index":index, "source":"upstox",
            "slot_start":start.isoformat(), "slot_end":end.isoformat(),
            "observed_at":(end+dt.timedelta(minutes=lag)).isoformat()}

def test_current_1119_has_8_due_7_closed_one_waiting():
    data=slot_coverage(DAY,at(11,19),[])
    assert data["status"]=="AVAILABLE"
    assert [data[k] for k in ("expected","intended_due","verified","unobserved","awaiting","upcoming")]==[24,8,0,7,1,16]
    assert data["slots"][0]["intended_run_at"]==at(9,32).isoformat()
    assert data["slots"][7]["status"]=="AWAITING"
    assert data["slots"][-1]["intended_run_at"]==at(15,17).isoformat()
    assert data["slots"][-1]["window_end"]==at(15,30).isoformat()

def test_observed_slots_are_verified_independent_of_no_signal_or_scheduler():
    data=slot_coverage(DAY,at(15,30),[archived(2),archived(13),archived(14)])
    assert data["expected"]==24 and data["verified"]==3 and data["unobserved"]==21
    assert data["slots"][2]["status"]=="VERIFIED"
    assert data["slots"][0]["status"]=="UNOBSERVED"
    assert data["awaiting"]==0 and data["upcoming"]==0

def test_pre_scheduled_window_can_already_have_real_archived_quote():
    data=slot_coverage(DAY,at(9,31),[archived(0,lag=1)])
    assert data["verified"]==1 and data["intended_due"]==0
    assert data["slots"][0]["status"]=="VERIFIED"

def test_unobserved_only_after_window_closes():
    before=slot_coverage(DAY,at(9,44,59),[])
    assert before["unobserved"]==0 and before["awaiting"]==1
    after=slot_coverage(DAY,at(9,45),[])
    assert after["unobserved"]==1 and after["awaiting"]==1

def test_invalid_duplicate_naive_cross_date_future_or_late_records_fail_closed():
    sample=archived(0)
    bad=[{**sample,"slot_index":1}, {**sample,"slot_index":True}, {**sample,"source":"synthetic"},
         {**sample,"observed_at":at(9,45).isoformat()},
         {**sample,"observed_at":"2026-12-29T09:33:00"},
         {**sample,"slot_start":at(9,16).isoformat()},
         {**sample,"observed_at":at(9,29).isoformat()}]
    for row in bad:
        result=slot_coverage(DAY,at(10,0),[row])
        assert result["status"]=="UNAVAILABLE" and result["unobserved"] is None
    assert slot_coverage(DAY,at(10,0),[sample,sample])["status"]=="UNAVAILABLE"
    assert slot_coverage(DAY,at(9,31),[sample])["status"]=="UNAVAILABLE"
    assert slot_coverage(DAY,at(10,0),[],archive_available=False)["expected"] is None

def test_nonregular_unknown_and_future_are_distinct():
    assert slot_coverage(dt.date(2026,12,25),at(10,0),[])["status"]=="NONREGULAR_SESSION"
    assert slot_coverage(dt.date(2026,12,27),at(10,0),[])["expected"]==0
    assert slot_coverage(dt.date(2028,1,3),at(10,0),[])["status"]=="CALENDAR_UNVERIFIED"
    assert slot_coverage(DAY+dt.timedelta(days=1),at(10,0),[])["upcoming"]==24

def test_monitor_exposes_coverage_without_initializing_accounts_or_attempt_rows(mem_db):
    from app.fno.monitor import monitor_summary
    from app.models import SettingKV
    readiness={"status":"READY","calendar_open":True,"calendar_verified":True,"enabled":True}
    assert mem_db.query(SettingKV).count()==0
    result=monitor_summary(mem_db,DAY,at(11,19),readiness)
    assert result["slot_coverage"]["verified"]==0
    assert result["slot_coverage"]["unobserved"]==7
    assert result["counts"]["recorded_attempts"] is None
    assert mem_db.query(SettingKV).count()==0
