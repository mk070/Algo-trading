import datetime
from typing import Optional
from sqlalchemy import (
    Column,
    Integer,
    BigInteger,
    String,
    Float,
    Boolean,
    DateTime,
    Date,
    Text,
    PrimaryKeyConstraint,
    ForeignKey,
    Index,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship
from app.db import Base


def utc_now() -> datetime.datetime:
    """Helper returning timezone-aware current UTC datetime."""
    return datetime.datetime.now(datetime.timezone.utc)


class Instrument(Base):
    __tablename__ = "instruments"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    symbol = Column(String(50), nullable=False, index=True)
    market = Column(String(10), nullable=False, default="IN")  # IN or US
    name = Column(String(200), nullable=True)
    sector = Column(String(100), nullable=True)
    industry = Column(String(100), nullable=True)
    provider_token = Column(String(50), nullable=True)  # Angel One token, etc.
    active = Column(Boolean, default=True)
    series = Column(String(10), default="EQ", nullable=True)
    universe_tier = Column(String(20), default="Small", nullable=True)  # Large, Mid, Small
    is_higher_risk = Column(Boolean, default=False, nullable=True)
    status = Column(String(50), default="SCANNED", nullable=True)  # SCANNED | NO_DATA | INSUFFICIENT_HISTORY (<252 bars) | ILLIQUID | PRICE_FLOOR | VOLATILITY_CAP | SERIES_EXCLUDED | DATA_ERROR
    status_reason = Column(String(255), nullable=True)
    last_scanned_at = Column(DateTime(timezone=True), nullable=True)
    avg_turnover_20d = Column(Float, nullable=True)
    last_price = Column(Float, nullable=True)
    atr_pct = Column(Float, nullable=True)
    added_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class FundamentalSnapshot(Base):
    __tablename__ = "fundamental_snapshots"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    symbol = Column(String(50), nullable=False, index=True)
    market = Column(String(10), nullable=False, default="IN")
    as_of = Column(Date, nullable=False, default=datetime.date.today)
    period_end = Column(String(50), nullable=True)
    source = Column(String(50), nullable=False, default="yfinance")  # yfinance, owner_csv, screener, manual
    revenue_yoy = Column(Float, nullable=True)
    profit_yoy = Column(Float, nullable=True)
    op_margin = Column(Float, nullable=True)
    roce = Column(Float, nullable=True)
    roe = Column(Float, nullable=True)
    debt_equity = Column(Float, nullable=True)
    interest_coverage = Column(Float, nullable=True)
    pe = Column(Float, nullable=True)
    sector_median_pe = Column(Float, nullable=True)
    promoter_holding = Column(Float, nullable=True)
    pledge_pct = Column(Float, nullable=True)
    completeness = Column(String(20), nullable=False, default="NONE")  # COMPLETE | PARTIAL | NONE
    lights_json = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class DailyBar(Base):
    __tablename__ = "bars_daily"

    symbol = Column(String(50), primary_key=True)
    date = Column(Date, primary_key=True)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    adj_close = Column(Float, nullable=False)
    volume = Column(Float, nullable=False)
    source = Column(String(50), nullable=False)  # angelone, yfinance, alpaca_iex
    split_adj_open = Column(Float, nullable=True)
    split_adj_high = Column(Float, nullable=True)
    split_adj_low = Column(Float, nullable=True)
    split_adj_close = Column(Float, nullable=True)
    dividend_factor = Column(Float, default=1.0, nullable=True)
    is_split_adjusted = Column(Boolean, default=False, nullable=False)
    ingested_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("symbol", "date"),
        Index("idx_bars_symbol_date", "symbol", "date"),
    )


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id = Column(String(64), primary_key=True)
    market = Column(String(10), nullable=False)  # IN, US, ALL
    target_sessions = Column(Integer, default=1250, nullable=False)
    status = Column(String(20), default="RUNNING", nullable=False)  # RUNNING, COMPLETED, FAILED, CANCELLED
    total_symbols = Column(Integer, default=0, nullable=False)
    completed_symbols = Column(Integer, default=0, nullable=False)
    failed_symbols = Column(Integer, default=0, nullable=False)
    started_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    notes = Column(Text, nullable=True)


class IngestionCheckpoint(Base):
    __tablename__ = "ingestion_checkpoints"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(64), nullable=False, index=True)
    symbol = Column(String(50), nullable=False, index=True)
    market = Column(String(10), nullable=False)
    provider = Column(String(50), nullable=False)
    status = Column(String(20), default="PENDING", nullable=False)  # PENDING, IN_PROGRESS, COMPLETED, PARTIAL, FAILED
    expected_sessions = Column(Integer, default=1250, nullable=False)
    available_sessions = Column(Integer, default=0, nullable=False)
    missing_sessions_count = Column(Integer, default=0, nullable=False)
    earliest_date = Column(Date, nullable=True)
    latest_date = Column(Date, nullable=True)
    meets_300 = Column(Boolean, default=False, nullable=False)
    meets_750 = Column(Boolean, default=False, nullable=False)
    meets_1250 = Column(Boolean, default=False, nullable=False)
    split_adjusted = Column(Boolean, default=False, nullable=False)
    error_message = Column(Text, nullable=True)
    provenance_json = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    __table_args__ = (
        Index("idx_ingest_sym_mkt", "symbol", "market"),
        Index("idx_ingest_run_id", "run_id"),
    )


class Scan(Base):
    __tablename__ = "scans"

    id = Column(Integer, primary_key=True, autoincrement=True)
    market = Column(String(10), nullable=False)  # IN, US
    run_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    session_date = Column(Date, nullable=False)
    regime = Column(String(20), nullable=False)  # Bullish, Caution, Weak
    regime_detail_json = Column(Text, nullable=True)
    universe_size = Column(Integer, default=0)
    passed_filters = Column(Integer, default=0)
    data_warnings_json = Column(Text, nullable=True)


class Signal(Base):
    __tablename__ = "signals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    scan_id = Column(Integer, ForeignKey("scans.id"), nullable=True)
    symbol = Column(String(50), nullable=False, index=True)
    market = Column(String(10), nullable=False)
    setup = Column(String(20), nullable=False)  # VCP, PULLBACK
    trigger = Column(Float, nullable=False)
    entry_zone_high = Column(Float, nullable=False)
    stop = Column(Float, nullable=False)
    target1 = Column(Float, nullable=False)
    qty = Column(Integer, nullable=False)
    risk_amount = Column(Float, nullable=False)
    cost_estimate = Column(Float, nullable=False)
    cost_in_r = Column(Float, nullable=False)
    rs_rank = Column(Float, nullable=False)
    score = Column(Float, nullable=False)
    atr = Column(Float, nullable=False)
    gap95 = Column(Float, nullable=True)
    reasons_json = Column(Text, nullable=True)
    news_flags_json = Column(Text, nullable=True)
    fundamentals_json = Column(Text, nullable=True)  # latest informational light snapshot
    sources_json = Column(Text, default='["AUTO"]')  # ["AUTO", "WATCHLIST:MyFocus", ...]
    state = Column(
        String(30),
        default="WATCHLIST",
    )  # WATCHLIST, APPROACHING, TRIGGERED_PROVISIONAL, TRIGGERED_CONFIRMED, INVALIDATED, EXTENDED, EXPIRED, SKIPPED
    valid_until = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class Position(Base):
    __tablename__ = "positions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(50), nullable=False, index=True)
    market = Column(String(10), nullable=False, default="IN")
    source = Column(String(20), default="MANUAL")  # MANUAL, KITE
    tracked_as_swing = Column(Boolean, default=True)
    signal_id = Column(Integer, ForeignKey("signals.id"), nullable=True)
    mode = Column(String(20), default="LIVE")  # LIVE, PAPER
    entry_date = Column(Date, nullable=False)
    entry_price = Column(Float, nullable=False)
    qty = Column(Integer, nullable=False)
    initial_qty = Column(Integer, nullable=True)
    initial_stop = Column(Float, nullable=False)
    active_stop = Column(Float, nullable=False)
    target1 = Column(Float, nullable=False)
    status = Column(String(20), default="OPEN")  # OPEN, CLOSED
    highest_price_since_entry = Column(Float, nullable=True)
    target_partial_completed = Column(Boolean, default=False, server_default='false', nullable=False)
    target_partial_qty = Column(Integer, default=0, nullable=False)
    total_reduced_qty = Column(Integer, default=0, nullable=False)
    partial_exit_alerted_at = Column(DateTime(timezone=True), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class Fill(Base):
    __tablename__ = "fills"

    id = Column(Integer, primary_key=True, autoincrement=True)
    position_id = Column(Integer, ForeignKey("positions.id"), nullable=False)
    side = Column(String(10), nullable=False)  # BUY, SELL
    date = Column(Date, nullable=False)
    price = Column(Float, nullable=False)
    qty = Column(Integer, nullable=False)
    fees_total = Column(Float, default=0.0)
    fees_json = Column(Text, nullable=True)
    fill_reason = Column(String(50), nullable=True, default="MANUAL")
    idempotency_key = Column(String(100), unique=True, nullable=True, index=True)


class Journal(Base):
    __tablename__ = "journal"

    id = Column(Integer, primary_key=True, autoincrement=True)
    position_id = Column(Integer, ForeignKey("positions.id"), nullable=True)
    symbol = Column(String(50), nullable=False)
    market = Column(String(10), default="IN")
    entry_date = Column(Date, nullable=True)
    entry_price = Column(Float, nullable=True)
    exit_date = Column(Date, nullable=False)
    exit_price = Column(Float, nullable=False)
    qty = Column(Integer, nullable=False)
    exit_reason = Column(String(100), nullable=False)
    pnl_amount = Column(Float, nullable=False)
    pnl_pct = Column(Float, nullable=False)
    r_multiple = Column(Float, nullable=False)
    holding_days = Column(Integer, default=0)
    fees_total = Column(Float, default=0.0)
    mae = Column(Float, nullable=True)
    mfe = Column(Float, nullable=True)
    tags = Column(String(200), nullable=True)
    note = Column(Text, nullable=True)


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    type = Column(
        String(30), nullable=False
    )  # BUY, SELL, SELL_HALF, CANCEL, SKIP, NEWS, DATA, SYSTEM
    symbol = Column(String(50), nullable=True)
    market = Column(String(10), default="IN")
    title = Column(String(200), nullable=False)
    body = Column(Text, nullable=False)
    payload_json = Column(Text, nullable=True)
    delivered_telegram = Column(Boolean, default=False)
    acknowledged = Column(Boolean, default=False)
    retry_count = Column(Integer, default=0)
    last_reminder_ts = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (Index("idx_alert_type_ts", "type", "ts"),)


class PushDevice(Base):
    """Owner-only opt-in device. Never expose endpoint/key material via reads."""
    __tablename__ = "push_devices"

    id = Column(String(64), primary_key=True)
    endpoint = Column(Text, nullable=False)
    p256dh = Column(String(100), nullable=False)
    auth = Column(String(32), nullable=False)
    vapid_key_id = Column(String(64), nullable=False)
    active = Column(Boolean, nullable=False, default=True)
    registered_at = Column(DateTime(timezone=True), nullable=False)
    last_changed_at = Column(DateTime(timezone=True), nullable=False)
    last_test_at = Column(DateTime(timezone=True), nullable=True)


class PushDelivery(Base):
    """Durable per-source-event/device delivery claim. A push acceptance is
    not proof the OS presented a notification."""
    __tablename__ = "push_deliveries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    alert_id = Column(Integer, ForeignKey("alerts.id", ondelete="CASCADE"), nullable=False)
    device_id = Column(String(64), ForeignKey("push_devices.id", ondelete="CASCADE"), nullable=False)
    status = Column(String(24), nullable=False, default="PENDING")
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    lease_until = Column(DateTime(timezone=True), nullable=True)
    claim_token = Column(String(36), nullable=True)
    last_error = Column(String(32), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        UniqueConstraint("alert_id", "device_id", name="uq_push_alert_device"),
        Index("idx_push_delivery_due", "status", "next_attempt_at"),
        Index("idx_push_delivery_device", "device_id"),
    )


class NewsEvent(Base):
    __tablename__ = "news_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(50), nullable=False, index=True)
    source = Column(String(50), nullable=False)  # nse_rss, sec_edgar, gdelt_doc, finnhub, rbi_rss, fed_rss
    source_id = Column(Text, nullable=True)
    title = Column(Text, nullable=False)
    url = Column(Text, nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=False)
    ingested_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    severity = Column(String(20), default="GREEN")  # RED, AMBER, GREEN
    category = Column(String(50), nullable=True)
    dedupe_key = Column(String(100), nullable=False, index=True)
    canonical_event_id = Column(String(100), nullable=True)
    ai_summary = Column(Text, nullable=True)
    raw_json = Column(Text, nullable=True)

    # v2 enhancements
    match_confidence = Column(String(20), default="EXACT_NAME")  # EXACT_NAME, ALIAS, TICKER_ONLY
    is_unverified = Column(Boolean, default=False)  # True if rumour/hedged language
    syndication_cluster_id = Column(String(100), nullable=True, index=True)  # Wire cluster dedupe
    materiality = Column(String(20), default="LOW")  # HIGH, MEDIUM, LOW
    summary = Column(Text, nullable=True)  # Deterministic extractive summary
    price_change_day_pct = Column(Float, nullable=True)  # Day's price move %
    price_atr_multiple = Column(Float, nullable=True)  # Move in ATR multiples
    analyst_action_json = Column(Text, nullable=True)  # Extracted brokerage action details


class NewsSourceState(Base):
    __tablename__ = "news_source_state"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source = Column(String(50), nullable=False, unique=True, index=True)
    latency_class = Column(String(30), nullable=False, default="near-real-time")  # near-real-time, delayed, periodic/batch, unavailable
    last_attempt_at = Column(DateTime(timezone=True), nullable=True)
    last_success_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    etag = Column(String(100), nullable=True)
    last_modified = Column(String(100), nullable=True)
    backoff_until = Column(DateTime(timezone=True), nullable=True)
    items_last_poll = Column(Integer, default=0)
    median_latency_sec = Column(Float, default=0.0)
    status = Column(String(20), default="HEALTHY")  # HEALTHY, DEGRADED, DOWN, UNAVAILABLE


class CompanyRelationship(Base):
    __tablename__ = "company_relationships"

    id = Column(Integer, primary_key=True, autoincrement=True)
    watched_symbol = Column(String(50), nullable=False, index=True)
    related_entity = Column(String(100), nullable=False, index=True)
    relationship_type = Column(String(30), nullable=False)  # SUBSIDIARY, PARENT, KEY_CUSTOMER, SUPPLIER, COMPETITOR
    evidence_url = Column(String(500), nullable=True)
    evidence_note = Column(Text, nullable=True)
    last_reviewed = Column(Date, nullable=False)
    confidence = Column(Float, default=1.0)
    status = Column(String(20), default="ACTIVE")  # ACTIVE, INACTIVE


class NewsCoverageGap(Base):
    __tablename__ = "news_coverage_gaps"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source = Column(String(50), nullable=False, index=True)
    gap_start = Column(DateTime(timezone=True), nullable=False)
    gap_end = Column(DateTime(timezone=True), nullable=True)
    duration_sec = Column(Float, default=0.0)
    status = Column(String(20), default="RECORDED")  # RECORDED, RESOLVED
    notes = Column(Text, nullable=True)


class EarningsFiling(Base):
    __tablename__ = "earnings_filings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(50), nullable=False, index=True)
    market = Column(String(10), nullable=False, default="IN")
    period_type = Column(String(20), nullable=False)
    period_ended = Column(Date, nullable=False)
    filing_date = Column(Date, nullable=False)
    revenue = Column(Float, nullable=False)
    operating_profit = Column(Float, nullable=True)
    net_profit = Column(Float, nullable=False)
    eps = Column(Float, nullable=False)
    currency = Column(String(10), default="INR")
    source_name = Column(String(50), nullable=False)
    source_url = Column(String(500), nullable=False)
    consensus_eps = Column(Float, nullable=True)
    consensus_source = Column(String(50), nullable=True)
    severity = Column(String(20), default="CLEAR")
    flags_json = Column(Text, nullable=True)
    ai_summary = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class NewsCoverage(Base):
    __tablename__ = "news_coverage"

    id = Column(Integer, primary_key=True, autoincrement=True)
    scan_id = Column(Integer, ForeignKey("scans.id"), nullable=True)
    symbol = Column(String(50), nullable=False, index=True)
    status = Column(String(20), default="UNKNOWN")  # CLEAR, REVIEW, BLOCKED, UNKNOWN
    sources_checked_json = Column(Text, nullable=True)
    checked_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class MacroEvent(Base):
    __tablename__ = "macro_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(DateTime(timezone=True), nullable=False)
    region = Column(String(10), nullable=False)  # IN, US
    title = Column(String(200), nullable=False)
    importance = Column(String(20), default="HIGH")  # HIGH, MEDIUM, LOW
    source = Column(String(50), nullable=True)


class ImportedReport(Base):
    __tablename__ = "imported_reports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(String(50), nullable=False)  # TRADEBOOK, PNL, CHARGES
    file_hash = Column(String(100), unique=True, nullable=False)
    imported_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    row_count = Column(Integer, default=0)


class ReportTrade(Base):
    __tablename__ = "report_trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    report_id = Column(Integer, ForeignKey("imported_reports.id"), nullable=False)
    symbol = Column(String(50), nullable=False)
    side = Column(String(10), nullable=False)
    qty = Column(Integer, nullable=False)
    price = Column(Float, nullable=False)
    trade_date = Column(Date, nullable=False)
    charges_json = Column(Text, nullable=True)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    config_json = Column(Text, nullable=True)
    universe = Column(String(100), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    metrics_json = Column(Text, nullable=True)
    status = Column(String(20), default="PENDING")  # PENDING, RUNNING, COMPLETED, FAILED


class BacktestTrade(Base):
    __tablename__ = "backtest_trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(Integer, ForeignKey("backtest_runs.id"), nullable=False)
    symbol = Column(String(50), nullable=False)
    setup = Column(String(20), nullable=False)
    entry_date = Column(Date, nullable=False)
    entry_price = Column(Float, nullable=False)
    exit_date = Column(Date, nullable=False)
    exit_price = Column(Float, nullable=False)
    exit_reason = Column(String(50), nullable=False)
    qty = Column(Integer, nullable=False)
    pnl = Column(Float, nullable=False)
    r_multiple = Column(Float, nullable=False)
    costs = Column(Float, default=0.0)


class BrokerSnapshot(Base):
    __tablename__ = "broker_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    broker = Column(String(50), nullable=False)  # ZERODHA_KITE, ANGEL_ONE
    kind = Column(String(50), nullable=False)  # HOLDINGS, POSITIONS, MARGINS, TRADES, ORDERS
    payload_json = Column(Text, nullable=False)


class SettingKV(Base):
    __tablename__ = "settings_kv"

    key = Column(String(100), primary_key=True)
    value_json = Column(Text, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class JobRun(Base):
    __tablename__ = "job_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job = Column(String(100), nullable=False)
    started_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    finished_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(20), default="RUNNING")  # RUNNING, SUCCESS, FAILED
    detail = Column(Text, nullable=True)


class DecisionAudit(Base):
    __tablename__ = "decision_audits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(50), nullable=False, index=True)
    market = Column(String(10), nullable=False, default="IN")
    asof_date = Column(Date, nullable=False)
    mode = Column(String(20), nullable=False, default="LIVE")  # LIVE, PAPER, BACKTEST
    final_decision = Column(String(20), nullable=False)  # PASS, BLOCK, WAIT
    setup = Column(String(30), nullable=True)
    trigger = Column(Float, nullable=True)
    stop = Column(Float, nullable=True)
    target1 = Column(Float, nullable=True)
    qty = Column(Integer, nullable=True)
    risk_amount = Column(Float, nullable=True)
    cost_in_r = Column(Float, nullable=True)
    config_hash = Column(String(64), nullable=True)
    code_version = Column(String(20), default="2.3")
    data_source = Column(String(50), default="ANGEL_ONE")
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class DecisionStageResult(Base):
    __tablename__ = "decision_stage_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    audit_id = Column(Integer, ForeignKey("decision_audits.id"), nullable=False, index=True)
    stage_name = Column(String(50), nullable=False)
    status = Column(String(20), nullable=False)  # PASS, BLOCK, WAIT
    checks_json = Column(Text, nullable=False)
    rejection_reasons_json = Column(Text, nullable=True)


class LatestQuote(Base):
    """Shared latest-quote table for multi-worker state synchronization."""
    __tablename__ = "latest_quotes"

    symbol = Column(String(50), primary_key=True)
    market = Column(String(10), primary_key=True, default="IN")
    price = Column(Float, nullable=False)
    provider = Column(String(50), nullable=False)
    exchange_ts = Column(DateTime(timezone=True), nullable=False)
    received_ts = Column(DateTime(timezone=True), nullable=False)
    freshness = Column(String(20), nullable=False, default="FRESH")  # FRESH, STALE, DELAYED, UNAVAILABLE
    realtime = Column(Boolean, nullable=False, default=True)
    day_volume = Column(Float, default=0.0)
    open = Column(Float, nullable=True)
    high = Column(Float, nullable=True)
    low = Column(Float, nullable=True)
    close = Column(Float, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now(), onupdate=utc_now)


class CustomPriceAlert(Base):
    """User-defined price level alerts evaluated in the monitoring loop."""
    __tablename__ = "custom_price_alerts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(50), nullable=False, index=True)
    market = Column(String(10), nullable=False, default="IN")
    target_price = Column(Float, nullable=False)
    condition = Column(String(10), nullable=False)  # ABOVE, BELOW
    notes = Column(String(200), nullable=True)
    triggered = Column(Boolean, default=False)
    triggered_at = Column(DateTime(timezone=True), nullable=True)
    triggered_price = Column(Float, nullable=True)
    active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class Watchlist(Base):
    """Named user watchlists (Spec 3.6, Manual Watchlist Import enhancement)."""
    __tablename__ = "watchlists"

    id = Column(Integer, primary_key=True, autoincrement=True)
    market = Column(String(10), nullable=False, default="IN")
    name = Column(String(100), nullable=False)
    source = Column(String(50), default="APP_MANUAL")  # APP_MANUAL, ZERODHA_MANUAL_IMPORT
    is_default = Column(Boolean, default=False)
    imported_at = Column(DateTime(timezone=True), nullable=True)
    last_reimported_at = Column(DateTime(timezone=True), nullable=True)
    is_deleted = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class WatchlistItem(Base):
    """Individual stock symbol on a named watchlist."""
    __tablename__ = "watchlist_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    watchlist_id = Column(Integer, ForeignKey("watchlists.id"), nullable=False, index=True)
    symbol = Column(String(50), nullable=False, index=True)
    raw_input = Column(String(100), nullable=True)
    status = Column(String(20), default="RESOLVED")  # RESOLVED, AMBIGUOUS, UNRESOLVED, UNSUPPORTED
    exchange = Column(String(20), default="NSE")
    notes = Column(String(250), nullable=True)
    source = Column(String(50), default="APP_MANUAL")  # APP_MANUAL, ZERODHA_MANUAL_IMPORT, CSV_IMPORT
    is_deleted = Column(Boolean, default=False)
    added_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    removed_at = Column(DateTime(timezone=True), nullable=True)


# ===========================================================================
# Cycle 4 Prospective Paper-Trading Persistence Models
# Strictly Paper / Offline Observation — No Live Broker Execution
# ===========================================================================


class PaperAccount(Base):
    """Account state and valuation for prospective paper portfolios."""
    __tablename__ = "paper_accounts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(String(50), nullable=False, unique=True, index=True)
    initial_capital = Column(Float, nullable=False, default=17500.0)
    cash = Column(Float, nullable=False, default=17500.0)
    total_equity = Column(Float, nullable=False, default=17500.0)
    peak_equity = Column(Float, nullable=False, default=17500.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    unrealized_pnl = Column(Float, nullable=False, default=0.0)
    cumulative_costs_paid = Column(Float, nullable=False, default=0.0)
    last_processed_date = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class PaperDailyHistory(Base):
    """Daily mark-to-market ledger for paper portfolios.
    Enforces idempotency via unique constraint on (strategy_id, session_date).
    """
    __tablename__ = "paper_daily_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(String(50), nullable=False, index=True)
    run_type = Column(String(20), nullable=False, default="FORWARD", server_default="FORWARD", index=True)
    session_date = Column(Date, nullable=False, index=True)
    cash = Column(Float, nullable=False)
    invested_value = Column(Float, nullable=False)
    total_equity = Column(Float, nullable=False)
    peak_equity = Column(Float, nullable=False)
    drawdown_pct = Column(Float, nullable=False)
    cumulative_return_pct = Column(Float, nullable=False)
    cumulative_costs = Column(Float, nullable=False)
    cost_pct_of_capital = Column(Float, nullable=False)
    realized_pnl = Column(Float, nullable=False)
    unrealized_pnl = Column(Float, nullable=False)
    holdings_count = Column(Integer, nullable=False)
    benchmark_close = Column(Float, nullable=True)
    benchmark_daily_return = Column(Float, nullable=True)
    regime_status = Column(String(100), nullable=True)
    valuation_status = Column(String(100), nullable=True)
    is_complete_valuation = Column(Boolean, nullable=False, default=True)
    missing_price_symbols = Column(Text, nullable=True)
    stale_price_carry_forwards = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("strategy_id", "session_date", name="uq_paper_daily_strategy_date"),
        Index("idx_paper_daily_strat_date", "strategy_id", "session_date"),
    )


class PaperOrder(Base):
    """Audit journal of generated paper rebalance orders and rejections."""
    __tablename__ = "paper_orders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(String(100), nullable=False, unique=True, index=True)
    strategy_id = Column(String(50), nullable=False, index=True)
    run_type = Column(String(20), nullable=False, default="FORWARD", server_default="FORWARD", index=True)
    symbol = Column(String(50), nullable=False, index=True)
    side = Column(String(10), nullable=False)
    order_type = Column(String(20), nullable=False, default="MARKET")
    requested_shares = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False)  # PENDING, FILLED, REJECTED, CANCELLED
    rejection_reason = Column(String(255), nullable=True)
    signal_date = Column(Date, nullable=False)
    exec_date = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class PaperTrade(Base):
    """Execution fills and statutory delivery costs for paper portfolios."""
    __tablename__ = "paper_trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_id = Column(String(100), nullable=False, unique=True, index=True)
    order_id = Column(String(100), nullable=True, index=True)
    strategy_id = Column(String(50), nullable=False, index=True)
    run_type = Column(String(20), nullable=False, default="FORWARD", server_default="FORWARD", index=True)
    symbol = Column(String(50), nullable=False, index=True)
    side = Column(String(10), nullable=False)
    action = Column(String(50), nullable=False)  # LIQUIDATE_EXIT, ENTER_NEW, ADD_SLOT, TRIM_SLOT
    exec_date = Column(Date, nullable=False, index=True)
    shares = Column(Integer, nullable=False)
    ref_open = Column(Float, nullable=False)
    fill_price = Column(Float, nullable=False)
    gross_turnover = Column(Float, nullable=False)
    costs_json = Column(Text, nullable=False)
    total_cost = Column(Float, nullable=False)
    net_cash_delta = Column(Float, nullable=False)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    regime_pass = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


class PaperHolding(Base):
    """Current open whole-share positions per paper strategy."""
    __tablename__ = "paper_holdings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(String(50), nullable=False, index=True)
    run_type = Column(String(20), nullable=False, default="FORWARD", server_default="FORWARD", index=True)
    symbol = Column(String(50), nullable=False, index=True)
    shares = Column(Integer, nullable=False)
    avg_cost = Column(Float, nullable=False)
    invested_cost = Column(Float, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now(), onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("strategy_id", "symbol", name="uq_paper_holding_strat_symbol"),
    )


class PaperRebalanceAudit(Base):
    """Audit log of rebalance signals, market regime status, and ranked candidate snapshots."""
    __tablename__ = "paper_rebalance_audits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    signal_date = Column(Date, nullable=False, index=True)
    is_bull_regime = Column(Boolean, nullable=False)
    nsei_close = Column(Float, nullable=False)
    nsei_sma200 = Column(Float, nullable=False)
    candidate_targets_json = Column(Text, nullable=False)
    control_targets_json = Column(Text, nullable=False)
    candidate_top5_json = Column(Text, nullable=True)
    control_top5_json = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, server_default=func.now())


# AI Research Agent models — imported here so Alembic discovers them.
from app.ai.models import AiAgentExecution, AiResearchAssessment, AiProviderUsage  # noqa: F401

# Lab models are defined in app/lab/models_lab.py and imported here
# so Alembic and Base.metadata can discover them.
from app.lab.models_lab import (  # noqa: F401
    LabStrategy,
    LabRun,
    LabResult,
    LabTrade,
    LabStudy,
    LabStudyStrategy,
    LabPaperHolding,
    LabPaperTrade,
    LabPaperDaily,
    LabPlanItem,
    LabTomorrowOrder,
    LabEvaluation,
    LabPaperBenchmark,
)
