# Broad NSE cash-equity discovery (local/manual only)

## Scope and verified December 26, 2026 baseline

The new scanner is independent of the frozen 70-symbol Strategy Lab paper study and legacy EOD planner. It enumerates every regular Indian NSE cash equity in the actual Upstox BOD master, without a Nifty 500 cap. It only pre-qualifies instruments for future research; it **does not activate a strategy, add a paper study, send trading signals or place orders**. Existing paper-study data and historical US data are unchanged.

One public Upstox BOD master download yielded 10,039 unique NSE_EQ identities, including 2,843 raw EQ rows. Of these, 2,467 regular identities became pending candidates; 7,196 other series, 374 funds/non-regular equity identities, and two non-NORMAL securities were explicitly excluded. Master parsing retains exact NSE_EQ|ISIN/provider key, normalized alias, security type, series, name and exclusion reason. Duplicate aliases collapse; conflicting identifiers/symbols fail closed. ETF/fund/REIT/InvIT checks use ISIN prefix plus explicit instrument names, not broad keywords such as GOLD that would incorrectly exclude genuine companies. Index constituent lists only label tiers, never restrict eligibility.

The four-symbol private-cache smoke test used exactly four authenticated, read-only Upstox historical requests. Each returned 293 actual completed daily bars through 2026-12-24. Three sample securities passed the discovery policy, and one was excluded for exceeding the configured lot affordability cap. This was a diagnostic sample, not broad-coverage completion: 2,463 eligible identities remained UNSCANNED and the census was PARTIAL. No production database writes, broker operations or automated scanner activation were performed.

## Qualification rules and caveats

- Current master, exact NSE_EQ|ISIN, exchange NSE, EQ series, NORMAL security type, valid INE identity, non-fund/non-ETF/non-REIT/non-InvIT.
- Daily OHLCV from exact Upstox instrument only, finite positive prices, consistent high/low and nonnegative volume, completed NSE exchange sessions, no conflicting duplicate candles. Require latest completed session, >=252 valid daily bars, and no missing dates in the most recent 252 expected sessions.
- Default 20-day turnover at least INR 10 crore; price floor INR 50; computed Wilder ATR14 not over 6% (configured risk threshold). Research capital INR 20,000 is independent of paper-study capital. The existing 25% allocation constraint means minimum lot cost <= INR 5,000 by default; `UNAFFORDABLE` is explicit rather than an apparently passed false status.
- Check the existing verified split/bonus list. Normalize only a known action when the raw discontinuity is consistent with its declared ratio, never infer a split silently. Unexplained overnight gaps above 25% or inconsistent known actions become `CORPORATE_ACTION_REVIEW`. This is a conservative preliminary price-continuity screen, **not** an exhaustive official corporate-action audit; a complete independently validated NSE corporate-action source is still required before activating broad strategy execution.
- No stale/failed/unknown data is called qualified. `UNSCANNED`, `STALE_DATA`, `FETCH_ERROR`, `AUTH_REQUIRED`, `RATE_LIMITED`, `REFETCH_REQUIRED`, `DATA_ERROR`, `HISTORY_GAPS` are separate from real filter rejections. Qualifying discovery rows are not recommendations or ranked strategy signals.

## Exact local workflow (Windows PowerShell)

Run from repository root using its installed backend virtualenv and configured read-only Upstox analytics token. If working in the isolated worktree with the existing main checkout virtualenv, use that interpreter and securely configure the process environment; do not copy tokens into Git, command history, source or logs.

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
& 'backend\.venv\Scripts\python.exe' -m app.engine.nse_discovery_cli refresh-master
& 'backend\.venv\Scripts\python.exe' -m app.engine.nse_discovery_cli status
& 'backend\.venv\Scripts\python.exe' -m app.engine.nse_discovery_cli run-batch --requests 60
# Repeat the same run-batch command later; it resumes pending/stale identities.
```

The actual rehearsal cache resides in the isolated worktree's **ignored** `data/nse_discovery/discovery.sqlite3`. The main local app can point to the same private file by setting the optional `NSE_DISCOVERY_DB_PATH` environment variable (absolute path). Do not publish or commit the cache, history, entire master, exported CSV or derived per-symbol census. Treat it as the owner's private market-data research, subject to Upstox's usage policy. Keep the file private on the owner's computer.

- A batch defaults to at most 60 historical requests. Each reservation is persisted before the external read; failures count toward budget. Minimum 2 seconds between calls, max 300 in a rolling 30-minute window and 4,000 in a rolling 24-hour window. These are request/time budgets, not symbol limits. The persisted ledger covers this single private discovery cache; leave headroom for other existing Upstox API consumers sharing the account. The local worker rejects higher settings, honors HTTP 429 cooldown, stops on missing/rejected credentials, transient fetch errors retry only on a later bounded invocation, and prevents concurrent workers with a persisted lease. Retry commands after the reported budget/cooldown; no automatic service or nightly workflow is enabled.
- First scan uses 430 calendar days; subsequently requests bounded incremental history with one-week overlap. Material revisions or absent overlap force a separately budgeted full refill; verified splits between refreshes also trigger a full refill. Compressed rolling history and compact latest metrics are stored in owner-private SQLite, keyed by exchange ISIN. No production `bars_daily` insert, cross-market symbol collision, or Neon egress. The old DailyBar schema is not used.
- Running the entire 2,467-candidate universe at 300 requests per rolling 30 minutes requires at least several hours of cumulative active windows, and early results become stale after a new session. Do not claim complete same-session coverage until the status explicitly says COMPLETE and no active candidate remains unresolved. Consider a verified official NSE bulk data source to make daily full-universe freshness efficient; the previous bulk bhavcopy probe timed out, so that path is not yet verified and is not used. Do not increase provider rates recklessly or acquire a paid service.

## Coverage UI and hosted design

The existing `/api/universe/coverage?market=IN` reads **only** this compact cache, with server-side pagination and explicit state (`MASTER_NOT_READY`, `CACHE_UNAVAILABLE`, `MASTER_STALE`, `PARTIAL`, `COMPLETE`). CSV export is the full private cached census. No provider calls and no Neon session are opened by NSE coverage GET. The deployed application requires its normal API bearer authentication and sets private/no-store caching for these responses. Data is not exposed through static/public artifacts. The universe audit panel labels discovery separately from the unchanged frozen paper study; it cannot enable trading.

**Render local filesystem is ephemeral** and does not automatically sync with the owner's computer. Until durable hosted storage is separately approved and rehearsed, a hosted/mobile app with no local discovery cache correctly shows MASTER_NOT_READY. The current deployment is not a fully populated hosted scanner. Do not upload the SQLite file, market candle corpus, master or census to the public repository or GitHub artifacts.

Proposed later free-tier durable design (not implemented here): keep provider acquisition/history on the owner-controlled local cache, maintain a compact private per-ISIN latest status table in existing Neon (small metadata fields, result session, reason code, freshness, qualification, threshold metrics, policy/master version, updated timestamp), with compound identity/session keys, batched idempotent upserts of changed summaries only, no raw candle payloads, authenticated paginated reads and cached aggregate counts. Existing KV storage is not suitable for one giant unpaginated JSON blob; a normalized table is preferable. Confirm licensing/private-use rules, traffic/storage limits, authentication and deployment target, test migrations and import/read performance on the isolated rehearsal branch, then seek explicit authorization for production writes and schedule. Preserve the frozen paper study and user-selected manual activation gates throughout. This proposed system does not exist in production yet.

Upstox references: https://upstox.com/developer/api-documentation/instruments/ ; https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/ ; https://upstox.com/developer/api-documentation/rate-limiting/ ; https://upstox.com/developer/api-documentation/api-usage-policy/ .
