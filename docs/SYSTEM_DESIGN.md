# Swing Intel — system design
**Scope:** Indian equity swing research and NIFTY F&O intraday paper simulation, with owner-only signals. Revision: December 27, 2026. The design separates the deployed single-owner terminal, the verified local research tools, and the proposed scalable architecture. No broker order placement. No paid infrastructure assumed.

## 1. Requirements and constraints

- Real broker data: Upstox Analytics read-only token primary, Angel One SmartAPI secondary. Historical candles and live market snapshots are distinct. Source, exact instrument identity and exchange timestamps are required; stale/unavailable data is not an actionable signal. Do not synthesize prices, fills, targets or P&L.
- Swing: scan all qualifying NSE equities eventually; technical, fundamental, sector/news and liquidity filters; valid setups use saved entry/stop/target. Separate frozen forward paper study (four strategies each INR 20,000; no top-up, no midweek changes).
- F&O: NIFTY intraday completed bars plus exact options chain, bid/ask, lot size and fees; two existing forward paper strategies. Long options only in current experimental engine. Separate research master with three inactive hypotheses and evidence thresholds.
- Responsive terminal: separate discovery, strategy configuration, paper accounts and signals; chart audit opens the exact stored identity. Mobile-first navigation and clear empty/error states.
- Free-tier infrastructure, bounded API traffic and database egress. First-week study uses genuine closed/active session data, not guaranteed profits or win rate.

## 2. Current deployed architecture

```mermaid
flowchart LR
    U[Owner browser / mobile] --> V[Vercel React + Vite]
    V -->|Authenticated HTTPS /api| R[Render FastAPI]
    R --> Q[Provider manager]
    Q --> UP[Upstox read-only V3 quotes and candles]
    Q --> AO[Angel One FULL quotes and candles]
    Q -. display-only fallback .-> Y[Public delayed provider]
    R --> PG[(Neon PostgreSQL)]
    R --> C[Chart history and trade audit]
    R --> S[Swing Strategy Lab]
    R --> F[NIFTY F&O paper engine]
    GH[GitHub Actions enabled workflows] -->|Authenticated scheduled evaluation| R
    S --> PG
    F --> PG
    S --> N[Deduplicated Telegram paper alerts]
    F --> N
    L[Owner local research worker] -->|Throttled read-only| UP
    L --> SQ[(Private SQLite NSE discovery)]
    L --> SM[F&O offline research master]
    SQ -. proposed compact summary sync only .-> PG
```

Vercel rewrites /api to Render; the local frontend proxies to localhost FastAPI. Render free instances can cold-start or restart and their disk is ephemeral. Neon stores paper state, history, signals, audit events and configuration. GitHub Actions is the durable external trigger for paper runs, rather than depending on a sleeping free backend. Local development runs without duplicate background jobs or Telegram. The dashed discovery sync is **not deployed**.

## 3. Data contracts and source selection

| Channel | Source and freshness contract | Failure behavior |
|---|---|---|
| Equity/index quote | Upstox V3 FULL one batched GET (up to 500 keys); explicit previous close or provider net change; Angel One FULL <=50 keys per request with exact exchange/token and shared pacing; trade timestamp, not response timestamp | Fresh broker first; genuine broker last trade retained over delayed public snapshot; closed-market label; unavailable fields stay null |
| OHLC history | Bounded Upstox V3 history pages; Angel One/approved fallback when initial source inaccessible; source-pinned paging, OHLC/date validation | No mixing providers mid-page, no filling missing candles from LTP |
| F&O market observations | NIFTY completed 15m bars, exact CE/PE instrument/expiry, actual executable bid/ask, open interest, lot size, quote freshness; optional independent Angel One check | No eligible contract/signal distinct from provider error; no fictitious expired option history |
| News/fundamentals | Available source and publication time, explicit unknown coverage and evidence | Unknown is not clear; no fabricated data |
| Streaming | Current UI polling of visible quote panels approximately every 10 seconds during open hours; existing alert SSE and bounded Angel One monitoring subscriptions | SSE connected does not imply market ticks; verify actual timestamps. Full Upstox WebSocket transport is a future optimization, not a live guarantee |

The decision lane requires a fresh real-time quote and exact market identity. A delayed/stale quote is display-only. Market holidays and completed sessions use exchange calendars. Chart history can be older even when the quote feed is current. Price and target overlays are recorded-plan/recorded-trade annotations; plan does not imply entry.

## 4. Workflows and state

```mermaid
sequenceDiagram
    participant T as GitHub scheduler
    participant A as FastAPI
    participant D as Neon
    participant P as Market providers
    participant M as Telegram
    T->>A: authenticated read-only preflight
    A->>D: verify schema, active study, flags
    A-->>T: readiness or blocker
    T->>A: authorized market-session evaluation
    A->>P: completed bars / exact quotes
    P-->>A: timestamped data
    A->>A: filter, evaluate rules, simulate fees and whole lots
    A->>D: persist idempotent paper records
    alt Newly recorded eligible event
        A->>M: private paper signal
    else No signal or invalid data
        A-->>T: explicit status, no invented notification
    end
```

Swing forward study is evaluated after session close, uses completed real bars and next-session execution assumptions, and persists per-strategy holdings, fills and daily equity. F&O is evaluated around completed 15-minute slots; an eligible candidate becomes a pending signal, then a later observed executable ask may enter a paper lot, and subsequent observed executable bid may exit. Expired pending ideas, unaffordable contracts, stale data and absent fills remain explicit statuses. Real-money execution is excluded.

F&O Strategy Master research replay is available from the private Strategy Lab and Backtests UI; offline ledger evidence audit remains separate. Current and draft rule parameters are compared against the same bounded completed-session candle dataset. The owner-only report stores aggregate outcomes, not raw candles, bid/ask quotes or individual trigger events. Underlying directional hits are not option trades. No activation without sufficient out-of-sample quote-backed paper evidence and owner review.

## 5. Storage and keys

| Domain | Current storage | Design considerations |
|---|---|---|
| Instruments and DailyBar | PostgreSQL models; existing symbol/date price identity | Migrate future market data to (exchange, instrument key, interval, timestamp, price-basis/source) via rehearsed migration; current symbol/date key cannot safely combine colliding India/US tickers |
| Scan and Signal | Completed scan session + exact signal id, state, levels, reasons | UI uses selected setup identity; suppress invalid/monitoring levels |
| Swing Lab | LabStudy, LabStudyStrategy, LabEvaluation, LabPaperHolding, LabPaperTrade, LabPaperDaily, benchmarks | Independent capital; transaction/idempotency; preserve exact execution metadata |
| F&O | SettingsKV namespaced state, individual events, per-slot observation samples | Store exact instrument/expiry/lot and observed bid/ask; never reconstruct missing prices |
| Discovery research | Private SQLite by exchange ISIN, compressed rolling history, request ledger, compact per-symbol latest result | Local worker is authoritative; current hosted UI explicitly reports unavailable if cache absent |
| Freshness / jobs / messaging | LatestQuote, JobRun, Alert and persisted paper events | Source, observed time, failures, duplicate suppression |

## 6. Broader NSE target architecture (in progress)

Verified Upstox master: 10,039 NSE_EQ instrument identities of all series, 2,843 raw EQ, 2,467 regular equity candidates after exclusions. These are candidates, not qualified trades. Local qualified counts grow only as actual history is acquired. Each candidate requires a completed latest session, 252 expected valid daily bars, turnover, affordability, ATR and corporate-action screening. New study membership is not automatically changed.

```mermaid
flowchart TD
    A[Official NSE EQ master] --> B[Exact exchange ISIN and regular equity filters]
    B --> C[Persistent pending candidate queue]
    C --> D[Read-only bounded history batches + cooldown]
    D --> E[Private compressed rolling candle cache]
    E --> F[History / price basis / liquidity / ATR / affordability checks]
    F --> G[Compact per-symbol qualification result]
    G --> H[Authenticated paginated coverage UI]
    G -. future idempotent compact summary only .-> I[(Neon discovery summary)]
    I -. future mobile coverage reads .-> H
    G -. independent reviewed study selection .-> J[Future strategy experiment]
```

Do not import an entire candle corpus into Neon on every run. Initial history can involve roughly 2,467 x 293 = 723,000 daily bars before filters. Local compressed cache prevents needless hosted DB egress. Current 300 requests/rolling 30 min is a rate budget, not a symbol cap; 2,467 history requests take at least multiple hours under that budget. Daily full coverage still requires efficient incremental acquisition or verified official bulk reports. The sampled NSE bulk archive timed out and is not treated as available. Respect provider rate limits and sealed private-use policy. Use a proposed paginated compact summary table with exchange ISIN, policy/master version, target and latest session, status/reason and metrics, idempotent upserts of changed rows, and cached aggregate counts; no raw market-data export to public Git. Rehearse schema and API on a branch before deployment and keep the first-week paper study frozen. For mobile, confirm actual hosted storage and schedule before claiming full scanner availability.

## 7. Reliability, security and operations

- Single owner bearer app token; secrets in environment settings, never Vite bundle/Git. Broker analytics tokens read-only. Server-side identity validation, session calendars, idempotency and transaction boundaries for paper state; no execution token or order endpoint.
- Run preflight without evaluating, actual ingestion/evaluation only on valid session, no duplicate Telegram or local background execution. GitHub schedules can run late; record explicit job outcomes and actual observed times.
- Separate source correctness from uptime: healthy API is not proof of a new trade, a valid scan, a profitable strategy or live feed. Verify quote timestamps during the next open market. Market closed shows last available source/date.
- Observe deployed Git SHA at /healthz (validated public release metadata), provider timeouts, rate-limit cooldown, market calendar, app/database health, request budgets, archive freshness, cloud deployment commit, and paper result counts. Practical acceptance checks are full regression + desktop/mobile browser behavior, genuine read-only provider checks, live session verification, and first-week actual paper P&L.
- Free-tier risk: cold starts, temporary disk, outbound requests, DB storage/egress, GitHub schedule jitter. Batch, paginate, cache and skip closed-market polling; no paid service or data purchase without separate decision.
- For a future multi-user SaaS: tenant-scoped identities and auth, row isolation, durable job queue and licensed market-data distribution, abuse controls, operational SLOs and legal review. Current app is private personal research, not a commercial multi-user market-feed service.

## 8. Verified status and follow-ups

- Deployed baseline 89cde42: mobile navigation and sticky layout, actual broker quote routing, chart-history audit, local master coverage API and separate F&O research workflow. 630 backend and 39 targeted desktop/mobile browser tests passed; Render/Vercel and read-only paper preflights green.
- Setup chart redesign: compact planned reward/risk block, exact selected setup row, no monitoring fake levels; independently validated for plan-vs-monitoring and recorded-trade chart paths.
- Local broad NSE qualification is running in bounded batches; the full candidate set is not yet qualified, strategy signals do not yet cover the full set, and hosted summary persistence is pending.
- Monday December 28: pre-market readiness, open-session broker quote and F&O validation, post-close Swing evaluation. Fixed INR 20,000 independent paper accounts through week end, review actual results on January 2. No return/win-rate assurance.

Related: [NSE broad discovery](NSE_BROAD_DISCOVERY.md), [F&O strategy research](FNO_STRATEGIST_PLAYBOOK.md), [terminal reference audit](TERMINAL_REFERENCE_AUDIT.md), [Swing data quality](SWING_DATA_QUALITY.md), [scheduler reliability](SCHEDULER_RELIABILITY.md).


## 9. Strategy research and private-product acceptance (2026-12-27)

- Strategy Lab is the rule catalog/configuration workspace; Backtests is the execution and evidence workspace. Swing research variants validate only engine-consumed overrides, use the latest completed history, record an immutable parameter snapshot and exact input fingerprint, and cannot enter the frozen ranking. The existing weekly paper study is not modified. When an exact comparable baseline does not exist, the UI does not invent one.
- A historical run records raw eligible signals, slot/held rejections, whole-share and cost/cash rejections along with actual fills and costs. A low trade count is an evidence limit, not an execution failure. Never lower the sample gate to create a passing result.
- The separate private deep daily-history worker uses the same existing bounded Upstox request ledger, waits until the short discovery cohort is complete, validates overlap and calendar coverage, and preserves raw candles locally. Five-year target: 252 warmup sessions followed by 989 evaluation sessions (as of Dec 24). Development and chronological holdout use predeclared rule parameters; no orders, auto-promotion or point-in-time universe claim. Actual completed coverage and realized sample counts remain pending.
- F&O direction accuracy is not option profitability. Expired contract historical premium data is not available in the standard free plan. Preserve quote-backed sampled P&L separately, with explicit coverage and no synthetic prices.

### Acceptance gates before calling the private workspace market-ready

1. Accurate data and quote provenance across scanner, chart, heatmap, watchlist and backtest views, including explicit unknowns and blocked states.
2. Mobile and desktop workflow: sticky navigation, exact strategy/market context, accessible fine-tuning, no duplicate backtest runs, high-signal result/error states and responsive chart/entry audit.
3. Private authentication: owner token never exposed to external page scripts, exact public endpoint allowlist, safe cache/session behavior.
4. Operational verification: deployed commit and genuine completed-session data, market-open quote timestamps, scheduled paper evaluation, cost/quantity/exit accounting, deduplicated Telegram notifications.
5. Research evidence: complete or explicitly partial qualified universe, independently verified history, fixed capital/risk, out-of-sample evidence and week-end paper review.

For a commercial multi-tenant rollout, separately resolve data redistribution licensing, applicable regulatory/compliance review, independent tenant authentication and data isolation, durable queues, observability, and capacity/SLOs. A private research terminal with a healthy deployment and passing tests does not imply commercial readiness or profitable strategies.
