# Signed F&O 15-minute slot primitive — NOT a completed scheduler cutover

This isolated, paper-only candidate leaves the existing Jan 1 timing-only
schedule and endpoint untouched. No provider or production DB requests were
made in testing. Existing GitHub/manual writer remains the default, and the
actual QStash endpoint is disabled by default. `FNO_SCHEDULER_GUARD_ENABLED=false`
(default) with `FNO_SCHEDULER_MODE=existing` follows the exact previous
legacy run/audit code path, with no scheduler-control reads/writes or added
result fields. The staged code can therefore be reviewed/deployed inert.
Changing mode alone never admits a writer; unknown modes fail closed.

## Why a distinct signed dated body

QStash cron schedules publish the configured message repeatedly. Do not derive
an intended slot from arrival time, unsigned headers, or the interval of the
last successful run. Instead, the offline planner
`scripts/fno_qstash_slot_plan.py SESSION CONFIG_HASH` constructs 24 primary one-shot
bodies, one per verified regular NSE session slot 09:32–15:17 IST, plus 20
conditional pre-cutoff follow-up bodies four minutes after their corresponding
primary. Each has the corresponding UTC epoch-second `Upstash-Not-Before` header. Each body contains
primary/follow-up kind, ISO session date, exact UTC intended time, slot index, and exact saved
strategy configuration hash (not account state). It is canonical serialized
JSON; send the bytes unchanged. The plan sets zero retries and a deterministic
QStash dedupe ID. It never sends requests or creates a schedule. Review the
actual QStash account allowance and queue retention before any publishing.
Primary source: [Upstash delayed publish](https://upstash.com/docs/qstash/api-reference/messages/publish-a-message)
and [schedules](https://upstash.com/docs/qstash/features/schedules).

`POST /api/internal/qstash/fno-slot` requires a separate opt-in
`NITIARC_QSTASH_FNO_EVALUATION=true`, exact canonical HTTPS URL
`NITIARC_QSTASH_FNO_URL`, both signing keys, `FNO_SCHEDULER_GUARD_ENABLED=true`, and
`FNO_SCHEDULER_MODE=qstash`.
It requires QStash JWT body and subject verification, exact Host/path, bounded
identity headers, no cron schedule id, and only a known weekday verified
regular exchange session. The signed body must be exact; any invocation before
its intended UTC time or at/after two minutes late is a no-op. The service
uses actual server time, not the signed intended clock, and rechecks the
window after provider I/O, locked strategy configuration, and before primary
ledger commit. Existing paper candidate rules, risk budgets and quote validation
are unchanged. The receipt exposes only slot/attempt status, never private
positions or credentials.

`GET /api/fno/scheduler-status` is owner-authenticated/read-only and exposes
explicit guard flag, runtime writer mode, exact saved rule hash, existing authority/active lease and
bounded today's 44 possible claims. It is not a current provider check.

## Durable authority and fail-closed behavior

The existing SettingKV table provides atomic control rows; no new migration.
The default guard-OFF legacy path remains original even with no authority row,
without additional claim rows. Guard-ON requires an explicitly
prepared `fno_scheduler:v1:authority` row, initially
`{"mode":"existing"}`, and a matching runtime mode. Both guarded writers
then serialize a CAS on this same authority row, claim one global active lease,
and for QStash insert an immutable date/slot/phase identity in the same transaction
before provider work. A mismatched environment or authority blocks both
writers; a QStash duplicate can never reclaim an already claimed slot.
PostgreSQL has a short lock timeout; SQLite independent-connection tests
verify one winner. The current release prior to this candidate did not honor
this guard, and staged guard-OFF replicas intentionally bypass it; drain all
of them before creating authority and enabling the guard.

A 3-minute lease deadline is diagnostic only: a crashed/ambiguous invocation
does not automatically release or replay its slot, even after expiry. Review
actual paper ledger/event/archive and process state before any manual
reconciliation. A normal returned result releases the global active claim and
terminalizes its slot. Ambiguous storage/worker failure leaves the claim
blocking. This deliberately favors missed observations over duplicate paper
events. A returned attempt is not an archived quote or confirmed fill.

No route exposes authority mutations. The helper
`configure_guarded_authority` is for separately reviewed operator use after
quiescence; it refuses an existing active/ambiguous lease and cannot create
a QStash authority directly. A QStash authority is date-scoped:
`{"mode":"qstash","session_date":"YYYY-MM-DD","config_hash":"..."}`.
After a session, review rows and choose an authorized future date or restore
existing mode only when idle. Never switch the guard OFF while any QStash
writer is active or a QStash authority remains: the exact original default
legacy path intentionally does not consult the authority row. Quiesce all
replicas, reconcile any ambiguous lease, restore guarded existing authority
and matching runtime, prove the existing writer is exclusive, then separately
review whether to remove the guard. Retain audit evidence; do not blindly delete
claims. No credential sharing, paid resource, automatic publisher, or
production configuration in this candidate.

## Conditional later-quote phase

The existing GitHub workflow observes a candidate, waits 60 seconds and makes
one conditional full provider observation for an unexpired pending signal.
An isolated 15-minute primary only would miss the 10-minute expiry window.
This candidate includes a separate signed phase (same date/slot/config hash,
intended four minutes after the primary), planned only before entry cutoff.
At most 44 authorized one-shot messages per session; no provider work for
follow-ups with no timely pending lineage. The exact primary must already
have returned READY from an actual paper observation, with durable terminal
claim and saved original candidate identity. At least 60 seconds must have
passed since both the primary returned and the original pending signal was
created; >95 seconds of expiry margin is required, matching the prior
workflow's evaluation timeout and safety margin.

The primary terminal claim preserves only the bounded exact saved pending
signal identity (strategy id, signal key, contract key, quantity and original
timestamps). A separate follow-up slot claim is consumed once. The existing
rule hash and exact pending identity are checked before provider work and under
the persisted account lock. It calls the existing full snapshot provider once
with exact pending contract keys, and the existing `_process_pending` only
for original matching accounts, with genuinely later executable ask, full
same-contract/depth/spread/cost/risk checks. It cannot create new candidates,
touch existing open-position risk or write extra 15-minute archive coverage.
All eligible changes commit atomically only within the signed window and
original expiries; an unavailable or stale book is not a fill. Real ledger
events retain the existing bounded notification path, no duplicate retries.
The follow-up is a separate attempt, not another completed-bar evaluation.
This is deliberately narrower than the previous full follow-up scan: no
unrelated new candidate, risk update or historical reconstruction.

## Blocking proof before any complete cutover

**Do not activate the candidate as the full live paper scheduler yet.**
SQLite isolated independent-connection tests and real-engine mocked-provider
primary/follow-up fixtures demonstrate bounded at-most-once behavior, pending
lineage, later fresh executable quote and stale-book rejection. No disposable
local PostgreSQL installation was present; the explicit test-only optional
concurrency fixture requires a loopback test database and
`NITIARC_DISPOSABLE_PG_TEST=1` (never a hosted production URL). The actual
Render/Neon concurrency, crash/recovery, provider latency and session delivery
are not proven. The risk poll remains OFF and its verified full-depth risk
path is a separate rollout. No change to strategy bars or 24 archive windows.

Before cutover: (1) verify actual Jan 1 timing-only receipt, provider archive,
and warm-host proof; (2) exercise the signed primary/follow-up claim, authority
concurrency and crash/recovery against isolated disposable PostgreSQL and
review actual deployment timeouts; (3) deploy code inert with guard OFF and existing mode, then stop new
GitHub/manual writers and drain any old in-flight or guard-OFF replica; only
after explicit authorization prepare existing authority, enable guard while
mode remains existing, verify all active replicas use guard and prove
exclusivity. Pause/drain again, review a date-specific QStash authority and
runtime switch together; mismatch safely blocks both writers; (4) publish only
authorized dated slots whose deadline can be met and verify actual
quote/evaluation/ledger/notification evidence, not delivery status alone.
Leave original Jan 1 timing trial unchanged. Never auto-enable real-money,
weaken strategy limits, fabricate fills, or manually trigger jobs just to
populate coverage.
