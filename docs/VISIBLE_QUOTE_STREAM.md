# Visible market-price data lane (India)

This UI consumes the authenticated batched LTPC endpoint
`GET /api/market/quote-stream?symbols=...&market=IN` and the existing
`GET /api/quotes` as a snapshot fallback for the same visible union.

* One shared browser fetch-SSE quote connection for the non-chart UI, with a hard
  40 unique-symbol cap. Pinned index/stock widgets, visible watchlist/portfolio
  rows, search results and research-card observations register via
  IntersectionObserver; hit-testing removes elements covered by dialogs.
* Hidden or unmounted views release subscriptions. The store aborts immediately
  on document hide and clears authenticated data on workspace lock. Reconcile is
  debounced to avoid subscription churn while scrolling. Quote ticks are
  coalesced before rendering; offscreen watchlist rows use stable per-symbol
  subscriptions instead of repainting the entire list.
* Chart full mode is separate and is merged server-side into the same bounded
  upstream provider connection by the chart/quote stream backend. No per-row or
  upstream browser WebSocket. Broker credentials and owner tokens stay out of
  URLs, local persistence, and quote payload display.
* On unsupported or failed stream, the browser requests snapshots only for
  visible keys that lack a fresh tick. An explicit refresh is visible-only.
  Market-window/hidden-tab gating prevents continuous polling outside regular
  Indian equity hours; the server calendar remains authoritative.
* India watchlist, tracked-position and portfolio display calls opt into
  `include_quotes=false`, retaining metadata and broker-reported holdings/cash
  but avoiding whole-list independent provider quote requests. Original API
  defaults and paper/signal paths are unchanged. Broker holdings snapshots
  remain provenance-separated from quote-derived estimates.
* A position mark is displayed with quote source/time; new estimates require a
  fresh real observation and positive actual cost basis/quantity. Missing or
  stale quotes do not become entry price, zero P&L, or full portfolio totals.
  An incomplete portfolio total shows unavailable and coverage instead. A
  manually recorded India exit requires its actual executed fill price.
* Scan candidates, regime, fundamental valuations, and coverage/census prices
  remain recorded historical evidence. Any additional observed LTP is separately
  labelled; it does not reclassify a strategy or change risk sizing, trigger
  approval, history, or the paper ledger. The external/native heatmap stays on
  its independent existing data lane and US strategy/data logic is unchanged.
* A real provider stream, venue session and deployment performance should be
  checked during the next authorized open session; fixture tests do not prove
  real live ticks. The UI rejects unverifiable price/source/time, future/stale
  live ticks and wrong symbol/market. Explicit BSE quote fallbacks require BSE
  identity instead of guessing an NSE price from the same ticker.

## Combined chart + visible-quote verification

The two browser SSE routes are owner-authenticated display interfaces; the
backend uses one Upstox V3 upstream socket per app process, sharing exact
instrument keys and upgrading LTPC to full for an opened chart, downgrading
back to LTPC only if another viewer still needs that instrument. Conservative
application caps (not a claim that the vendor plan guarantees throughput)
are 40 unique visible LTPC keys, 6 distinct full-chart keys, 12 full references,
96 total references, and 2 active batch viewers. Each LTPC subscriber coalesces
to the latest value no faster than 0.75 seconds; SSE leases are bounded at
15 minutes and renew by reconnect/visibility. Run only a single server process
for this shared socket guarantee; broker account and other app connections
still count against the vendor's plan. No upgrade or paid service is assumed.
Provider limit/cap errors remain unavailable, not fabricated values.

Combined staging validation: TypeScript and Vite production build, 28 focused
backend regressions, 12 browser/chart/visible/portfolio/market regressions,
and an additional combined browser test all passed. The cross-component test
uses mocked SSE: one visible LTPC subscription, one selected full chart
subscription while the covered workspace unsubscribes, then exactly one
restored visible batch when the chart closes. Actual upstream socket
upgrade/downgrade and identity behavior are covered by a fake-socket backend
test, not by the browser mock. A separate local owner-authenticated preview
was independently confirmed to render genuine live data; this combined
staging branch did not make actual provider requests. Long-lived hosted
streaming/free-tier uptime still needs runtime verification. The whole-session server MARKET_CLOSED event suppresses periodic REST fallback
and stream reconnection for that IST date, while an initial missing or explicit
visible snapshot remains available. Resuming a visible tab re-checks readiness
once; the next IST market date clears the gate. Transient provider errors
continue bounded fallback.
