"""Owner-scoped alert delivery preference. Never changes paper evaluation or execution."""
import datetime as dt
import json

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models import SettingKV
from app.settings import settings
from app.notify.telegram import telegram_notifier

KEY = "signal_delivery:v1:paper_alerts"


def paper_alerts_enabled(db):
    row = db.query(SettingKV.value_json).filter(SettingKV.key == KEY).one_or_none()
    if row is None:
        return True  # preserve existing production configuration
    try:
        value = json.loads(row[0])
        return value is True
    except (ValueError, TypeError):
        return False  # invalid stored preference fails closed


def set_paper_alerts(db, enabled):
    if type(enabled) is not bool:
        raise ValueError("Expected boolean")
    dialect = db.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
    if insert is None:
        raise RuntimeError("Unsupported preference storage")
    encoded = json.dumps(enabled)
    now = dt.datetime.now(dt.timezone.utc)
    stmt = insert(SettingKV).values(key=KEY, value_json=encoded, updated_at=now)
    db.execute(stmt.on_conflict_do_update(index_elements=[SettingKV.key],
                                         set_={"value_json": encoded, "updated_at": now}))
    db.commit()


def delivery_status(db):
    enabled = paper_alerts_enabled(db)
    configured = telegram_notifier.is_configured()
    global_enabled = bool(settings.alerts_enabled and configured)
    return {
        "paper_alerts": enabled,
        "swing_effective": bool(enabled and global_enabled and settings.lab_paper_enabled
                                and settings.lab_telegram_signals_enabled and not settings.forward_paper_trading_enabled),
        "fno_effective": bool(enabled and global_enabled and settings.fno_paper_enabled and settings.fno_telegram_enabled),
        "swing_monitoring_enabled": bool(settings.lab_paper_enabled),
        "fno_monitoring_enabled": bool(settings.fno_paper_enabled),
        "live_signals": False,
        "live_locked": True,
        "live_reason": "Live signal eligibility is not verified. Paper alerts are never live signals.",
    }
