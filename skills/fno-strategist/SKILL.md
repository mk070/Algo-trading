---
name: fno-strategist
description: Audit Indian NIFTY F&O strategies using bounded read-only Upstox index studies or offline archives. Check full-lot affordability, compare frozen windows, reconcile quote-backed paper ledgers and reject insufficient evidence. Never activate strategies or execute orders.
---

# F&O Strategy Master — project-local operating skill

Read [the registered playbook](../../docs/FNO_STRATEGIST_PLAYBOOK.md) before
each study. This is a project runbook, not a trained model, privileged prompt,
autonomous trader, or promise of profitability.

## Non-negotiable boundaries

- The current week's active ₹20,000 virtual accounts and existing strategies
  remain frozen. No changes to active definitions, scheduler, capital, database,
  real money, broker orders, credentials, Telegram signals, or data subscription.
- Do not insert research outputs into production state. The offline commands
  only read supplied files. The separate window check uses read-only index history.
- Research IDs: ORB_RETEST_V1 (primary), EMA_RECLAIM_V1, FAILED_ORB_V1, TREND_ORB_V1
  and REGIME_ORB_V1 (exploratory). CONTROL_ORB and CONTROL_EMA50 are directional comparators
  using the same complete-session/100-bar-previous-history eligibility.
- A directional hit is **not** a profitable option trade. Only observed
  executable bid/ask and a matched paper entry/exit support paper P&L.
  Even these are simulated fills, not broker executions.
- A 70–80% win rate is aspirational only; never claim reproducibility or
  profitability without cost-aware forward evidence and independent review.

## Evaluate net returns before ranking strategies

Read the [Jan 1 evidence review](../../docs/FNO_WINDOW_REVIEW.md). Start with
the execution constraint. One otherwise valid lot exceeded the cap on both
sides in the observed snapshot. Recheck from actual quotes every study.
Never increase the cap or move away from ATM to get a trade into the sample.

### Optional read-only window check

When authorized to use the configured analytics feed, run from the root in
the backend Python environment. The following dates reproduce the reviewed
windows. A rerun on seen dates is never a new holdout.

    python -B scripts/fno_window_check.py --end 2026-10-02 --days 90
    python -B scripts/fno_window_check.py --end 2026-12-31 --days 90

Each window uses up to four Upstox historical index requests. Stop on provider
failure. Check hashes and report partial coverage, excluded dates and lost
warmup separately. Compare mean signed points, counts and hits in chronological
order. Mark changes in sign as unstable and tiny cohorts as inconclusive.
Never tune on the second period and call it unseen. Keep all variant failures.
Use only the offline workflow below when no provider access is authorized.

### Decision rules

- Inventory configured rules and research candidates separately. Compare every
  revision against both controls on the same sessions. Keep failed variants.
- For REGIME_ORB_V1 freeze the 12-change efficiency at 09:45 per playbook
  section 4E. Report trend and range evidence separately when available.
  No second chance after an invalid first breach or failed next-bar confirmation.
- Validate offline EMA timing from the first completed bar. V3 fixes a
  two-bar delay in the offline control. Avoid pooling older control results.
- For TREND_ORB_V1 use the first outside close after the opening 30 minutes
  through 11:30 IST. Require 0.15 to 0.80 prior ATR14 extension, prior EMA20/50
  alignment and four-bar EMA50 slope in the breakout direction, a directional
  candle closing in the outer quarter. Mirror down moves. Never retry.
- In Strategy Lab report closed sample count, mean net, total net with two
  extra adverse ticks per side, rejected signals by reason and unresolved exits.
  These are fixed-horizon diagnostics. Never count missing quotes as zero P&L.
  Check whether one ATM lot fits the full premium cap before tuning signals.
- For forward evidence require the playbook section 5 gates, including 150
  independent out-of-sample sessions with closed trades, positive lower 95%
  weekly bootstrap bound on net expectancy, profit factor >=1.3, drawdown
  <=20%, cost stress survival and no unresolved exposure. Otherwise report
  insufficient evidence or failed gates. Never auto-enable a winner.

## Run from the repository root

1. Verify the provider provenance and permission for private use, then put a
   small authorized export **outside** the repository. Do not put broker
   secrets, raw credentials, or market-data exports into Git.
2. Prepare a calendar file containing every verified regular NSE session date
   in the exact input window, one YYYY-MM-DD per line, sorted and unique.
   Source: exchange calendar including holiday/session exceptions. Do not infer
   open sessions merely from provider candles; a missing session must remain
   visible. Do not include special shortened/nonregular sessions.
3. Choose either provider historical **NIFTY index** 15m bars, or the actual
   existing archive records. Historical CSV columns:
   timestamp,open,high,low,close. Timestamp is the **bar start**, timezone-aware
   ISO 8601 (IST or UTC). Use 25 complete aligned slots per normal session
   (09:15 start through 15:15 start). No other instrument, fabricated candles,
   interpolated price, or LTP replacement. Source assertion isn't cryptographic
   proof; record retrieval timestamp/coverage and verify it independently.
4. Run one of the following commands; use your actual file paths, not placeholders:

       python scripts/fno_strategist.py replay --candles-csv PRIVATE/nifty-15m.csv --source upstox --sessions PRIVATE/sessions.txt --oos-start 2027-01-04
       python scripts/fno_strategist.py replay --archive-json PRIVATE/fno-samples.json --sessions PRIVATE/sessions.txt
       python scripts/fno_strategist.py ledger --events-json PRIVATE/fno-events.json

   Pass angelone as CSV source only for actual Angel One NIFTY index history.
   --oos-start is optional and indicates the **previously registered** evaluation
   start; earlier observations may contribute to indicator warmup but aren't
   scored. A date argument by itself doesn't establish that the hypothesis was
   frozen before data was seen. JSON stdout includes SHA-256 hashes of input
   bytes and version. Store outputs locally outside Git if permitted.

## Authorized read-only export guidance

Use an already authorized database read-only connection or the DBA's private
export; do not add credentials, change privileges, open a write transaction,
or invoke the paper evaluation endpoint. For PostgreSQL, run this only on the
confirmed correct database through a read-only session after setting the actual
date window in your selection. Example read-only SQL:

    BEGIN READ ONLY;
    SELECT key, value_json FROM settings_kv
    WHERE key LIKE 'fno_paper:v1:sample:2027-01-%'
    ORDER BY key;
    ROLLBACK;

Confirm table name from app/models.py and actual date prefixes before executing.
Save the selected rows as a JSON array of objects containing value_json (decoded
object or serialized JSON). The importer also accepts a JSON array of decoded
sample objects, matching app/fno/archive.py. One immutable sample per completed
slot records actual paired options top-of-book and underlying candle; no full
chain, held-only quotes, or historical ticks. Require all 24 expected archived
slots; absence invalidates that session and resets indicator warmup. The archive
stops before the final candle, so archive-based replay is a distinct
24-slot dataset and cannot be mixed with 25-slot historical CSV.

For the ledger, export all authorized F&O paper event records for the registered
cohort/window, including SIGNAL, ENTRY, EXIT, rejected/canceled and review events.
Use the event prefix from app/fno/service.py (EVENT_PREFIX), restrict the selection
to the approved study cohort, and export as a JSON array of objects with value_json,
or decoded event objects. The application's recent-events GET response is bounded
and is **not** a complete study export. A missing SIGNAL/ENTRY/EXIT is flagged
unresolved; duplicates or inconsistent timestamps/prices/fees are rejected.
Do not omit losing, pending, canceled, or unresolved records to improve metrics.
This tool can audit the supplied rows but cannot authenticate their provenance,
prove all records were supplied, reconstruct missed fills, validate actual
capital deposits, or certify full mark-to-market equity.

## Interpret research output faithfully

- Calendar omissions/partial sessions and warmup skips are reported explicitly;
  no gap interpolation. Warmup requires >=100 bars from prior complete sessions,
  with a fixed trailing previous-session window up to 125 bars; current-session
  features advance only on each complete bar. This version uses first provisional
  ORB/failed-ORB breach, expiring the pattern on failure instead of retrying.
- Candidate count, no-candidate sessions, directional hit or false/flat at the
  second subsequent completed close (in underlying index points) are separate.
  Entry cutoff is strictly before 14:30 IST. These are directional outcomes
  only; option P&L and option win rate remain null.
- The ledger command reconciles existing actual quote-backed paper events in
  each strategy and revision independently against the checked Dec 26, 2026
  fee model, later observed quotes, same contract, one lot and ₹2,000 estimated
  risk cap. It cannot invent counterfactual option trades for the new drafts,
  calculate intratrade drawdown from incomplete events, or validate regime and
  stress results from truncated history. Closed-pair metrics are not full
  account performance.
- Do not treat 150 closed pairs by itself as sufficient. Follow the playbook's
  pre-registered OOS/chronological cohort, complete account equity,
  regime-specific and realistic cost stress, uncertainty and independent
  review gates. This harness deliberately **never promotes** a strategy.
- Current free-plan expired-option limitations and occasional missing active
  contract candles make prospective data collection essential. Separately
  propose future shadow observations for exact candidate contract on later
  actual executable bid/ask, times, depth, fees and exit path under approved
  capacity/access constraints. The existing once-per-slot archive cannot
  supply those observations by inference. No fabricated historical option fills.

## Validate the tool

    python -B -m pytest -q -p no:cacheprovider backend/tests/test_fno_strategist_research.py

Fixtures are test-only and may not be exported or represented as market data.
Keep the research harness and tests independent of active execution code.
Report commit/version, verified input sources, date coverage, hash, quality
rejections, separately directional vs paper findings, gaps, and next evidence
needed. Do not publish trade instructions or recalibrate the current study.

## Actual input smoke-test record (2026-12-26)

Authorized read-only Upstox V3 history for the real NIFTY index, Dec 14–24,
returned HTTP 200 and 234 15m candles. Nine 15:30-start candles were outside
our conservative 09:15–15:30 regular research window, so 225 in-window bars
formed nine complete sessions without gaps. Four sessions supplied the
100-bar warmup; Dec 18, 21, 22, 23, 24 were eligible for the smoke replay.
The private inputs were stored in Git-ignored data/cache/upstox only and the
input SHA-256 was 5e15c474958087a1852558653ecbd260626a6684f0170478b49b541ba0555571.
No raw market prices, access tokens or secrets are included here.

| Hypothesis | Candidates | Two-bar underlying directional hits | False/flat |
|---|---:|---:|---:|
| ORB retest | 0 | 0 | 0 |
| EMA reclaim | 2 | 1 | 1 |
| Failed ORB | 0 | 0 | 0 |
| ORB control | 5 | 3 | 2 |
| EMA50 control | 4 | 3 | 1 |

This is an implementation smoke test on a tiny existing history, NOT
preregistered holdout evidence; no option win rate, option P&L, strategy
ranking, or profitability conclusion follows. Result:
INSUFFICIENT_OPTION_EVIDENCE. The frozen paper study was not changed.
