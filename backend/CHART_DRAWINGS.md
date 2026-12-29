# Private chart drawings: local-first design (single owner)

Default: save/retrieve drawings locally only on completed edits. Existing stored
marks remain compatible, including older hidden creation types. The chart
toolbar surfaces eight tools, direct editing controls and one Cloud Sync
control; no JSON import/export or old-mark import controls clutter the chart.
Do not call cloud routes on chart open, quote update, rendering, drag, interval
timer, close, or reconnect. Cloud Sync exposes explicit Upload this device and
Download to this device. Upload first reads the current revision; different
remote data requires explicit owner reconciliation, and a CAS race returns
409 rather than silently overwriting. Identical sync is read-only; cleared docs
retain an empty tombstone and revision. Scope transitions never overwrite
a different scope. No background cloud writes.
GET and PUT /api/market/chart-drawings use the existing private owner bearer
header. Query: instrument, basis, scope. Instrument must be exact IN exchange
symbol or provider-specific equity ISIN/FO key; never unqualified symbols or
unknown exchange. Scope is chart timeframe (1m, 5m, 15m, 1h, 1D, 1W). Basis is
a controlled history price-basis@source pair; source changes isolate drawings.
Daily/weekly time anchors are calendar dates, intraday anchors UTC epoch seconds.
Normal market charts additionally display up to 512 value-free future planning
time points, generated from the project's reviewed exchange calendar by
`scripts/generate_chart_calendar.py` (calendar coverage 2020–2027; the horizon
is not guessed beyond it). 1D dates follow session days, 1W dates use Monday
period starts, and intraday timestamps follow session opening-aligned buckets
with holiday, early-close and known special-session handling. Unknown special
hours are not projected intraday. The future timeline is a separate whitespace
series only: it does not supply OHLC, volume, quotes, indicators or executable
orders. Recorded/audit datasets remain exact and unextended. The ordinary Fit
control fits observed candles plus useful right margin, not the entire planning
horizon. Any saved future anchor retains its original timestamp and price;
if genuine data later arrives at that time the native time coordinate is shared.
No market-data or calendar requests are made by this client-only projection.
Regenerate when reviewed exchange calendars change. Calendar projections are
planning convenience, not guaranteed future sessions or execution schedules.
PUT sends schema_version=1, base_revision, drawings. Returned scope/revision,
drawing list and server updated_at describe exactly one document. IDs unique,
prices finite positive, bounded style, plain text. Visual long_position and
short_position drawings store exactly three anchors (entry, stop, target),
strict price ordering and a later target time; never actual trade actions. Path stores 2-64 ordered time/price vertices (adjacent duplicates rejected); its connected segments are visual annotations only. Existing v1 documents remain compatible, and Path needs the additive server validator before explicit cloud upload. 100 records, 32KiB encoded
document, 33KiB request limit, 256 docs per single owner; no OHLC, provider
ticks, screenshots, credentials, order/strategy logic or arbitrary settings.

No schema change: current settings_kv PK keyed by chart-drawings:v1: plus
SHA-256 of canonical scope. Single-owner namespace stable across token rotation.
PostgreSQL transaction-scoped advisory try-lock serializes revision and document
cap checks even through transaction pooling; SQLite BEGIN IMMEDIATE locks
writers. GET addresses one exact row, PUT counts prefix only on actual creation,
no background reads or writes. Lock busy returns 503 for manual retry.
No data deletion or expiration: tombstones count toward cap. Preserve any required copy before clearing local data; if cap reached existing docs remain writable; future
explicit maintenance policy needed before tombstone reclamation.

Read-only usage snapshot: swing-trading project December 2026 period transfer
855,142,780 bytes; compute_time_seconds 46,811 (metric, not wall-clock active
time); production database 221,585,408 bytes; settings_kv total 32KiB.
Reported Free plan 1GiB logical branch limit, 5GB transfer, 100 CU-hours.
Absolute docs payload 256 x 32KiB = 8MiB (not counting SQL/page overhead).
Typical 50 charts x 20 drawings x 250 bytes = 250KB; twenty 5KB loads and
twenty 5KB saves daily would be ~6MB/month payload before database overhead,
but manual-only means no automatic DB compute wakeups at all. Database quota
and compute costs still depend on other workloads and idle suspend behavior;
not a guarantee of future zero cost. No paid services, migration, new branch
or production writes in development. Test with disposable SQLite only.
Public multi-user/collaboration/premium sync requires separate identity,
authorization, quotas, retention and market data licensing design; not enabled.

Interaction: arming a drawing does not disable native chart scale/scroll. A
captured single-pointer plot drawing/resize pauses plot pan only for the gesture;
axes, wheel and two-finger navigation remain usable. Modified wheel is guarded
inside the chart only (the rest of the page retains browser zoom). Two-finger
navigation cancels an unfinished drag without saving it. Position and Fibonacci
labels are compact contextual badges with semantic colors and collision handling;
selected drawings retain full entry/stop/target and risk/reward details.

Contextual drawing properties: double-click a visible unlocked drawing or select
it and choose Edit (including touch). The eight primary tools support precise
prices, exchange-local chart times where applicable, and red/green/yellow/blue
style selection. A changed time must exist on the observed or scheduled
time-only chart timeline; no nearest-candle remapping or synthetic price.
Long/short positions expose entry and target times plus exact entry, stop-loss
and target prices. The stop and target handles align to the same right edge;
stop dragging changes price only, and older stored stop timestamps are retained.
Risk/target zones keep semantic red/green colors; the chosen style colors the
entry line. Apply commits the entire valid edit once (one undo, device auto-save),
Cancel or Escape does not mutate. Existing cloud schema 1 and explicit revision-
checked Sync remain unchanged. These are user annotations, never broker orders.
