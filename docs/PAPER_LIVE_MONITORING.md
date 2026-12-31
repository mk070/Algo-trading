# Live-style paper monitoring: staged risk-only polling candidate

## What the engine actually does

- A 15-minute completed candle is an entry-rule input and archive coverage slot,
  not a continuous watch. F&O's frozen long-option strategy enters only on a
  genuinely later executable ask and exits on the existing 25% observed
  premium-stop rule or 30-minute time exit. It has **no fixed profit target**.
- Existing chart WebSocket deliberately decodes display LTPC/OHLC; it does not
  retain option book depth. Neither a chart LTP nor bar high/low is an
  executable bid/ask. Do not use these to synthesize a fill.
- Current QStash timing-only run does not evaluate strategies. Passing the
  schedule trial does not prove risk timing, fill quality, or notification latency.

## Candidate

This patch adds a separate exact-held-contract risk path, disabled by default
(`FNO_RISK_MONITOR_ENABLED=false`). It polls the actual NFO market-status and
fresh exact held-contract book with the existing Upstox validations, no candle
or ATM scan. With no open paper position it makes no provider request. It only
acts on existing same-session positions, validates the identical locked position
lineage, rejects older/repeated marks, reuses the existing simulated exit
ledger and dedupe, and never creates or fills a new candidate. It preserves the
full entry-scan observation/candidate record. No fixed target is invented, and
no risk observation is added to 15-minute archive counts.

The optional awake backend job runs nominally every 10 seconds, with scheduler
coalescing/no delayed backlog. The separate exact-book provider cache and lock
do not seize the primary entry scan provider lock; both share the existing
account-wide rate-limit layer. The existing evaluation handles open risk as
well. Shared service exclusion and locked lineage fail closed on state
contention; do not claim the interval is guaranteed. Process-local authenticated
`GET /api/fno/risk-monitor-status` displays the last actual check, not continuous
or durable coverage. Keep flag OFF until source proof, provider quota and
concurrency tests and explicit paper rollout review are complete. No live order
capabilities. No production database migration.

## Production design still required

1. A single always-on, server-side strategy coordinator (not phone/browser),
   separate exact instrument subscriptions for held and eligible symbols; use
   established authenticated streaming protocol. The current display decoder
   deliberately lacks bid/ask. Confirm full-depth source, per-instrument time
   semantics, fresh market-state proof, lot/tick/identity and gap behavior before
   using executable books. Where streaming cannot certify the full book, use
   bounded exact contract REST confirmation; never substitute last trade price.
2. Evaluate frozen entry rules only when their required candle closes or
   event-based threshold is genuinely observed. Pending signals require a
   genuinely later executable ask plus all existing risk checks. Do not alter
   strategy definitions to force trades. Risk exits have priority independent
   of entry scans, including paused strategies with existing holdings.
3. One transactionally serialized paper ledger and deterministic event IDs;
   reconnect/restart invalidates stale quotes, records gaps and never replays
   hypothetical fills. Network wait outside row lock, recertify lineage under
   lock. Distinct signal, fill, risk observation, and delivery evidence.
4. Notification cooldown applies only to manual connection tests. Real paper
   events flow to the durable outbox, not the test cooldown. Present push
   acceptance vs phone receipt honestly. The existing awake-worker 60s fallback remains; this candidate requests an
   early wake only after a durable eligible paper alert commit. Its actual
   observed-to-device latency still needs a live paper event measurement. QStash can schedule/retry work, not provide a persistent
   live market-data connection by itself.
5. Free Render may sleep; no promised real-time or SLA. Measure session-open
   continuity, provider and DB quotas, observed-to-ledger-to-device latency,
   dropped frames, reconnection, duplicate suppression, timeouts, exit windows,
   and true forward paper outcomes before considering reliable live signals.
   Keep real money off; actual execution would need independent broker-side
   risk controls and regulatory/market-data permission review.
