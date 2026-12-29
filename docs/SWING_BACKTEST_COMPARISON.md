# Private Swing Backtest comparison

This feature is deliberately **local-only**, India cash/Swing, with no
production-provider calls, database writes, raw data publication, new
strategy registration or automatic paper/live activation. The existing
Strategy Master registry/legacy run results and F&O replay remain separate.
A read-only historical comparison is not a proof of profitability.

## Evidence and workflow

The existing reviewed private derived cohort has 533 complete five-year
histories among 737 current-qualified research identities. This is a
retrospective current-qualified survivor subset, not historical point-in-time
membership or a complete exchange universe. The three calendar years ending
on its actual archived 2026-12-24 completed NSE session are replayed on one
exact common calendar, with 252 distinct earlier sessions for indicator
warmup. The already-consumed historical period is displayed as an explicitly
retrospective diagnostic, never as independent validation.

Select one to ten different enabled canonical IDs (including sets of five or
ten), one fixed common 7-session holding rule, ₹20,000 independent capital,
0.5% initial risk, five max positions. No parameter edits or different
holding windows within this comparable batch. Use the existing audited
strategy functions/engine, unchanged fee and actual sizing/stop model, base
10 bps adverse slippage each side, and a full separate stress replay (1.25× all
fees/20 bps each side). Existing strict readiness gate checks apply on both
cases, including >=100 **natural** closes, positive portfolio/natural P&L and
net R, finite PF>=1.30 base / >=1.10 stress, marked drawdown<=10%/15%, and zero
date, actual-day liquidity, order-size/risk/fee, slot, ledger/reconciliation
violations. The existing regime coverage gate is retained as retrospective
regime diagnostics, not independent validation.

Win % is wins among natural closed trades, after modeled fees/slippage.
Terminal marks are not sample trades or wins. Overall net P&L, portfolio
profit factor and daily marked drawdown include terminal marks, explicitly
separated from natural P&L/PF. No trades => missing win percentage, not
fabricated zero or profitable score. Historical win rank does not establish paper eligibility. Complete, base-
reconciled rows with nonmissing metrics and natural closes get descriptive
ranks: natural after-cost win% descending, natural expectancy (net
P&L/natural close) descending tie-break, then strategy ID. Negative net P&L,
sample/drawdown/liquidity/stress failures can still be descriptively ranked,
but are blocked from the paper shortlist. Missing/zero-close/unreconciled
rows have no rank. At most three all-gate eligible IDs, in descriptive order,
are returned separately for paper-study *review*, not activation. An
incomplete batch never publishes any rank or eligible shortlist.

A later one-week paper study is a separate owner-reviewed proposition; do not
change the existing fixed Dec28–Jan1 cohort or create a duplicate. Even a
passing historical comparison does not validate real-money trading; require
independent genuine prospective execution and risk/fee/scheduler evidence,
as specified by the existing readiness protocol. The earlier research-only
SM04 hypothesis is not registered or automatically selected.

## Owner-local API

- GET /api/lab/compare/availability — explicit availability, coverage
  metadata, fixed settings and canonical strategy IDs. Actual private
  content and common-calendar hashes are verified again by the worker.
- POST /api/lab/compare — only {"strategy_ids":["S01","S02",...]} (202);
  duplicate/unknown/override fields rejected. At most one batch; legacy
  runner shares the same serial execution lock. Busy or unavailable 409.
- GET /api/lab/compare/{comparison_id} — PENDING/RUNNING/COMPLETE/FAILED,
  progress, common coverage and fingerprint, per-strategy status and
  aggregate base/stress metrics/reasons/rank. Missing results explicitly
  null. Incomplete comparison has no shortlist. Memory-only aggregate
  results retain at most four and expire on restart. No raw bar/trade rows
  returned or saved, no in-memory study mutations.

Production/non-loopback access cannot read/run the comparison; authenticated
availability says why private data is unavailable. Explicit owner bearer
token required even on local development. No new external dataset,
scheduler, or paid-service speculation; no fallback to 400-session/latest
or unverified sources.