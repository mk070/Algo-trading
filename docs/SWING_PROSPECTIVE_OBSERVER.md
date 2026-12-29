# Swing prospective observation foundation (development-only)

## Distinguish the three states

1. A previously recorded EOD setup is only a next-session candidate. The frozen
   Swing Lab continues its existing completed-session daily replay; the
   Dec 28-Jan 1 study, strategy hashes, ₹20k accounts, risk rules, watchlist
   lifecycle, scheduled runs and Telegram delivery are unchanged.
2. A prospective sample is evidence of an actual last-traded price observed
   during a bounded regular NSE continuous session. Its relation to the
   previously recorded entry/stop is descriptive, not a technical or risk
   validation, executable quote, signal, paper fill or exit.
3. A future prospective paper execution policy is a different, preregistered
   research revision. It requires the gates below and explicit approval before
   activation. The current daily evaluator is not that policy.

## Implemented safety boundary

- Default OFF: SWING_SHADOW_OBSERVER_ENABLED=false. Even when true, the endpoints
  require owner Bearer authentication, loopback caller and non-hosted development
  (or isolated test) environment. Production/Render/Vercel cannot activate it.
  No startup action, subscription, provider call, poll, scheduler or database
  migration is installed.
- GET /api/lab/swing-shadow/status?study_id=... reads only one in-process result
  (or the disabled/no-sample state). The Paper Trading Lab shows its own section,
  separate from the EOD watchlist and recorded paper-account results.
- POST /api/lab/swing-shadow/sample?study_id=... is an explicit diagnostic lease,
  not a job trigger. One in-process sample at a time, 60-second minimum interval,
  maximum 20-second demand lease, 24 existing target rows, eight unique symbols
  and 24 accepted observed events per symbol. Over-cap scope fails closed rather
  than quietly selecting favorites. Only the latest sample summary is held in
  memory, with first/last accepted evidence. A restart loses it; it cannot prove
  durable or continuous coverage.
- A read-only study snapshot is detached and the database connection released
  before observing. Exact selected active non-test ₹20k frozen cohort and prior
  finalized daily DONE evaluation must match; study window must include the
  current verified session. The prior evaluation must have ordered timestamps and a complete matching per-strategy daily ledger, including holding counts. Pending order identity (study, strategy/config,
  symbol, signal date, order key) must reconcile, with last completed data date
  and verified next NSE session. Stored next-session disagreement, old candidate,
  malformed levels, unknown config/identity or out-of-cohort records are excluded.
  Kill switch excludes candidates; existing eligible saved holdings may still
  be observed descriptively. Holding rows have no stored instrument key; cached
  exact current NSE equity resolution is required, not proof of historical
  corporate-action identity.
- Reuses the demand-driven chart-stream LTPC hub (one upstream connection per
  process) and existing cached NSE EQ instrument resolution only; no symbol
  search, REST fallback, market universe scan, data ingestion, quote from a fake
  symbol, trading-scoped token, broker action or order API. It respects existing
  hub capacity and releases every subscription even on cancellation. If identity,
  capacity, source or session is unavailable, evidence remains unavailable.
- Accepts a positive exact matching Upstox live last-trade observation with
  original exchange/provider/receipt clocks, regular verified NSE continuous
  session, age <=20 seconds and <=2 seconds future clock skew. Exchange and
  receipt must be post-start; repeated or out-of-order exchange timestamps are
  rejected. Only exact last observed price and clock facts are retained, not
  derived OHLC, executable bid/ask, historical crossings or a complete tape.
  The hub coalesces latest values (minimum 0.75 seconds for a display subscriber);
  therefore sample counts measure accepted observations only, never all trades.
- Missing observations are not no-signal evidence. The display explicitly says
  candidate/risk not evaluated and keeps recorded PENDING/OPEN_HOLDING separate.
  No paper ledger/portfolio/alerts/scheduler mutation, no live orders, no automatic
  entry/exit, and no real-market activation or provider test has been performed.

## Preregistered next-study contract (not activated)

Before any unattended paper entry/exit research, approve a new study/revision
and freeze the complete instrument universe, strategy config, execution semantics
and expected regular NSE session dates. Register the decision/quote/cost data
sources, cap and timing beforehand; keep an independent prospective sample.

Required gates:
- Immutable published EOD candidate identity, exact verified next-session date,
  strategy/config hash and prior-session evidence. No unpublished/rejected
  candidate replay entry, no next-available-row fallback after a missed planned
  session, no retrospective label based on daily candle high/low. Reconcile
  holding/trade keys and evaluation lineage; monotonic date/config/input identity
  checks prevent overlapping/revised evaluations from rewriting evidence.
- Preregister exact technical rule semantics on finalized time-stamped bars,
  decision time, gap/expiry policy and quote freshness. Original daily strategy
  rules use next-open modeling, not an intraday trigger: any different validation
  window or price-level trigger is a distinct strategy revision to test, never a
  silent upgrade of today's pending setup.
- Recorded executable side and depth after each decision (ask for buys, bid for
  exits), time/lot/tick validation, slippage, fees, DP/GST and gap constraints;
  size only from available per-strategy virtual cash and frozen risk constraints.
  No fabricated bid/ask from LTPC or filling from candle extremum. Separate
  pending, explicit reject, expired, unknown observation, modeled fill, exit and
  realized P&L. Idempotent order keys, verified risk/cost gates, aggregate open
  risk, durable event ordering and reconciliation across duplicate calls.
- Calendar-exact time exits and stop policy; kill/disable blocks new entries but
  must not silently halt tracking/exits of existing positions. Record unresolved
  exits when required executable quote is missing. A completed daily replay can
  be labeled historical only, not proof of intraday execution.
- Private permitted data source and retention agreement; append-only compact
  durable observation facts (study/setup ID, exact identity, rule/config, source,
  clocks, verified quote side/depth, observation/decision/fill provenance,
  explicit gaps, idempotent sequence), no raw feed or public redistribution.
  Define retention/budget and tested storage/restart/clock recovery before
  claiming a prospective archive. No paid service assumed.
- Unattended requires a verified always-on sampler/worker and reliable market
  calendar clock with bounded demand, heartbeats, reconnect/backoff, dedupe,
  coverage/missing-slot telemetry, no busy loops or blind retries. Visible UI
  quotes stop when the tab is hidden. Free Render sleep/GitHub scheduled delay
  cannot by themselves establish continuous coverage. Validate shadow timing and
  resource usage first, then separately approve activation; no automatic
  promotion to real money or paper execution based on this diagnostic.

Tests use synthetic source events and isolated DB fixtures. They verify scope,
freshness, clocks, no duplicate subscription, unavailable states and local access
gates. They do not prove actual provider delivery, quote coverage, execution,
strategy profitability, scheduler timing or unattended readiness.

## Explicit local shadow session runner

Owner-authenticated local start/stop extends the diagnostic to the regular NSE session. No startup task, browser subscription, provider polling from UI, production activation, scheduler, or ledger change. The backend process alone owns at most one session and excludes the manual sampler until stopped. It revalidates the published scope each minute, accepts a slot no more than five seconds late, and leases at most twenty seconds of LTPC demand; missed windows are counted and never replayed. The 375 regular-session minute slots end at 15:30 IST. A running laptop and backend are required; stop, clock failure, cutoff, flag revocation or process shutdown end observation. Only latest window and aggregate attempted/all/partial/unavailable/missed counts reside in memory; restart loses the record. Browser close does not stop a backend session; no claim of reliable uninterrupted or executable coverage. Status reads are explicit and do not initiate market demand.

## Opportunity watch scope and lifecycle evidence

The current daily Swing scan and the local shadow observer are distinct. Existing signal functions are daily completed-bar functions (next-day open model), not validated intraday rules. The frozen evaluation remains unchanged. The existing scope loader certifies only current published pending setups and open holdings. The explicit owner-local GET scope preview reads the bounded persisted scope (eight unique cached NSE-equity identities at most, 24 target rows; candidate symbol list before cached resolution); no live instruments are resolved, no provider is invoked, and no session starts. Oversize scope fails closed. F&O is a separately configured NIFTY paper strategy monitor using archived observation windows, not a whole-market or all-contract scanner. UI stages report actual persisted evidence or explicitly unknown/not evaluated, and must not be treated as a conversion funnel.

A broader trader-style intraday universe requires a separately preregistered revision: the universe and exact instrument identities available before the session (frozen, dated), deterministic daily and/or intraday completed-candle feature definitions with session/calendar and provenance checks, missing/stale candle policy, an explicit bounded priority/capacity allocation fixed up front (no cherry-picking later), separate per-instrument attempt/coverage/candidate/signal/risk evidence, exact executable quote/depth/fees and prospective simulated order policy, complete audit and gap/restart reconciliation. No backfilled replay may be represented as a live observation or fill. No expansion, new scheduling, candidate eligibility, or activation implemented here; LTPC does not satisfy the signal or risk gates.
