# Production host QStash timing-only probe (disabled)

This deliberately tiny route measures QStash deliveries on the existing Render
host after the owner has authorized a production-host timing trial. It is not a
paper execution endpoint and cannot run F&O, Swing, strategy, broker or
Telegram work. No migration, DB adapter, new scheduler or changes to scheduler
startup/primary clock are included. The main application's normal startup
behavior still applies to any Render restart; stage rollout after current
evaluations finish and compare existing ledger/study/settings before/after.

## Deploy safely

1. Confirm free-tier entitlement/available quota in the selected QStash region.
   Review the NSE calendar and choose exactly one normal session. The example
   date below is Dec 31, 2026; revise all date-specific values together if the
   actual test date changes.
2. Merge only the reviewed change into the currently deployed, tested release.
   Keep existing `NITIARC_QSTASH_TIMING_ONLY` false/unset for initial inspection.
   Existing `APP_TOKEN` and real-money locked/off, provider credentials, paper
   controls, current GitHub schedules and all database settings stay unchanged.
   Default-disabled POST to the exact endpoint returns 404, including to a
   correctly signed request; protected API still requires owner bearer.
3. After healthy release and no running evaluation, configure only these five
   env vars in Render's private secret controls. Never paste signing credentials
   into chat or repository, and never use signing key as APP_TOKEN:
   - `NITIARC_QSTASH_TIMING_ONLY=true`
   - `NITIARC_QSTASH_TIMING_DATE=2026-12-31`
   - `NITIARC_QSTASH_TIMING_URL=https://algo-trading-g9j5.onrender.com/api/internal/qstash/timing`
   - `QSTASH_CURRENT_SIGNING_KEY`: chosen QStash region's current key
   - `QSTASH_NEXT_SIGNING_KEY`: same region's next key
   Missing/invalid config fails closed. No QSTASH_TOKEN needed by receiver.
   Do not roll or reset existing signing keys/tokens.
4. Verify Render release SHA, healthy DB readiness and unchanged paper study,
   ledger and active controls. Confirm unsigned POST and APP_TOKEN-only POST to
   exact timing endpoint receive 401. The route is hidden from OpenAPI and is
   the only new non-bearer route, signed with official QStash verification.
   The exact raw path, Host, canonical HTTPS signature subject, raw UTF-8
   request body, issuer, expiry/not-before and both keys are checked; proxy
   forwarded-host fields are not trusted.
5. Publish one genuine signed smoke message from same QStash region to the
   exact URL, retries=0, exact raw compact JSON without trailing whitespace:
   `{"kind":"smoke","test_id":"nitiarc-qstash-timing-v1-2026-12-31"}`
   Inspect the one sanitized host stdout receipt and corresponding QStash event.
   A green QStash delivery alone is not signed receiver proof. No QStash
   schedule before a successful smoke and safe release verification.

## One-session timing test

Set one schedule after successful smoke, enough time before 09:32 IST:
```
destination: https://algo-trading-g9j5.onrender.com/api/internal/qstash/timing
cron (UTC): 2,17,32,47 4-9 31 12 *
body: {"kind":"scheduled","test_id":"nitiarc-qstash-timing-v1-2026-12-31"}
```
This is exactly 24 intended slots (04:02–09:47 UTC, 09:32–15:17 IST).
Free quota is ample in nominal message count but verify account usage first.
Set retries=0 if supported; if not, document default and require no retries for
a pass. Do not alter existing schedules. The cron date/month expression would
recur annually, so arrange cleanup **before** creating it. No dispatch to any
existing paper route is permitted, even after success. There is no trading
logic or DB access anywhere inside this timing route. Valid duplicates and
late receipts are no-ops and recorded separately. Out-of-date signed messages
return OUTSIDE_TRIAL_DATE_NOOP rather than executing; invalid credentials are
rejected. A regular app telemetry HTTP counter is not a trade record.

After 15:20 IST (last nominal slot + 3 minutes), delete only the trial schedule
and verify deletion. Allow any unexpected retry records to settle for evidence
export, then turn timing flag false after current evaluation is complete and
verify the route again returns 404. If quota/security/identity failure, stop
trial immediately; no automatic replay, schedule cutover or activation.
Export the exact host stdout JSON rows matching the fixed test ID; no private
unrelated logs, credentials or market data. Export all matching QStash log
pages before retention expiry. The logs' responseBody is guaranteed only on
ERROR; receipt timestamp must come from the actual production-host stdout.

## Offline report

Run (JSON arrays of all matching pages and host receipt objects):
```
python ops/qstash_timing/report.py 2026-12-31 https://algo-trading-g9j5.onrender.com/api/internal/qstash/timing <schedule-id> qstash_logs.json receiver_receipts.json
```
The report requires one CREATED event with exact encoded body, creation
within 3 minutes of a unique nominal slot, corresponding verified host
receipt within the same original window, DELIVERED, no retries/errors,
duplicates or unmatched messages. Missing evidence fails; a receipt is never
used to assign an original slot. QStash does not guarantee an explicit
original occurrence timestamp in its logs; even all 24 nominal matching
timestamps are bounded timing evidence, not independently supplied
occurrence identity. Actual hosted strategy/quote observations, reliable
paper ledger/risk/exit and single-writer cutover require separate verification.
A successful timing test is not a production-grade service SLA or evidence of
profitability, and does not authorize an external scheduler cutover or orders.

## Local tests

From backend, run `python -m pytest -q tests/test_qstash_timing.py tests/test_auth_regression.py`.
Synthetic signing material only, official SDK receiver, ASGI fixtures and offline
QStash logs. No live QStash/Render/DB/provider actions for the timing tests.
The existing auth suite retains its usual configured isolated test DB behavior.

Official references:
- https://upstash.com/docs/qstash/sdks/py/examples/receiver
- https://upstash.com/docs/qstash/howto/signature
- https://upstash.com/docs/qstash/howto/receiving
- https://upstash.com/docs/qstash/features/schedules
- https://upstash.com/docs/qstash/api-reference/logs/list-logs
- https://upstash.com/pricing/qstash
- https://render.com/docs/free
