# Hosted Swing exact-target observation pilot

**Read-only experimental increment, disabled by default.** No actual market proof, order, paper evaluator, entry/exit simulation, alert, trade/strategy/risk mutation, database write, or scheduler activation. Frozen Swing EOD studies and existing F&O NIFTY pilot remain separate.

## What is monitored

Explicit authenticated owner sample only, current active frozen study, INR 20,000 capital, exact prior finalized EOD evaluation and matching daily cohort holdings. Saved next-session pending entries require same strategy/config hash, fresh prior-session date, exact saved order lineage, verified expected next exchange session and positive planned prices/quantity. Existing holdings use recorded entry/stop/quantity and matching cohort; pending entries are skipped after kill switch, existing holdings may still be observed. S04 has no price stop; no fabricated target. Caps of 24 targets/8 distinct exact NSE cash equity symbols. Reuses cached exact instrument identity only (no master lookup, REST fallback or trading token fallback).

The shared ChartStreamHub has **one socket per process**, visible browser charts/quote rows first, existing fixed NIFTY tap second, this bounded lower-priority LTPC sample last. Shares a key already visible, never upgrades to full feed for observation; only uses remaining capacity, yields to new visible demand, and unsubscribes on timeout/cancellation (independent monotonic 20-second hub expiry if caller cleanup fails). Maximum 20-second elapsed observation window, 24 distinct sample timestamps per symbol, one process-local lease and minimum 60-second start cooldown. Plan read timeout 5 seconds for explicit sample; status never opens a feed. No hidden all-universe scan, second socket or provider search. The hosted service is one process today; enforce a shared lock before scaling to multiple workers.

## Evidence only

Records contain first and last actual post-start fresh LTPC quotes with exact instrument key/source, exchange/provider/receipt timestamps and stale/future/date/sequence checks. Also retained: first observed pending setup entry-reference touch and held stop-reference touch, plus observed gap/capacity/disconnect transitions. A touch is not an executable fill, exit, signal, risk confirmation or recommendation. The signal is still the frozen strategy's completed daily candle decision, not a crossing of prior reference. Ask/bid and quantity/depth evidence are missing. Latest-value coalescing, network gaps, sampling windows and process restart mean no every-tick/continuous-coverage guarantee or durable history. Even ALL_TARGETS_SAMPLED means at least one valid observation per target in this finite lease, not complete observation. All returned quotes are historical sample records, not fresh trading instructions.

## Gating and verification

SWING_HOSTED_OBSERVATION_ENABLED defaults false; only production + LAB_PAPER_ENABLED + legacy paper disabled can admit this explicit pilot. Existing SWING_SHADOW_OBSERVER_ENABLED remains development/loopback only. All endpoints are owner-authenticated and private/no-store; no startup activation.

- GET /api/lab/swing-observation/scope?study_id=... reads exact saved-study scope, no provider demand.
- POST /api/lab/swing-observation/sample?study_id=... explicit bounded read-only market sample; no strategy evaluation.
- GET /api/lab/swing-observation/status?study_id=... previous memory-only evidence.

Next market-open proof: confirm exact production universe/identities and readiness first; test one owner-authorized bounded lease against actual LTP source, timestamps, visible-browser/NIFTY priority, server/provider connection/rate usage and cleanup; classify gaps explicitly. If cached identity unavailable, leave target unobserved; don't broaden scope to fill missing data. No automatic observation or strategy cutover based on this synthetic proof. For subsequent autonomous paper observation, use the existing session-clock and no-replay logic, persisted read-only scope each window, shared process lease and bounded provider budget after live proof; validate aggregate usage/free quotas and restart recovery. A status display must show last real observation, gaps/unobserved windows and session cutoffs. Separate large-universe research scans from exact saved setup/holding risk watch.

Executable prospective paper events require independent verified bid/ask depth, causal expected-session/entry/exit policy, ledger dedupe and position/risk/cost gates, proof of source continuity and independent paper validation. Keep real-money OFF. No strategy parameters or SL/target changes are authorised by this display pilot.
