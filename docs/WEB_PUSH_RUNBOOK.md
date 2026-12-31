# NitiArc app notifications (review candidate; disabled by default)

This feature does not place orders, evaluate strategies, change capital, or
turn on real-money signals. The existing paper-alert mute controls Telegram
and app delivery together; individual devices separately opt in/out. A
Telegram failure does not block a queued app notice. Existing Telegram routing,
at-most-once attempts and paper ledger are otherwise unchanged. A generated
signal is not a simulated fill, and neither is a broker order.

## Architecture

- Installable first-party PWA, original NitiArc icons, no offline API cache
  and no background token persistence. Worker registration never requests
  notification permission.
- Settings → App notifications → Enable this device requests permission only
  on click, then registers a browser Push API subscription in the owner-only
  FastAPI API. iPhone/iPad requires iOS/iPadOS 16.4+ and Add to Home Screen.
- PostgreSQL/Neon stores opaque subscription identities and required
  Web Push endpoint/keys privately; no credentials returned by reads.
  Allowlisted HTTPS Apple, FCM and Mozilla push services, no redirects.
- Existing committed, explicitly eligible paper Alert rows form the exact
  inbox source. Only fresh notices after that device's opt-in enqueue.
  Master mute invalidates pre-change pending work. Notifications carry only
  a numeric notice ID, version and expiry; lock-screen messages have no
  symbols, prices, credentials or balances.
- Unique (Alert, device) outbox and leased claims protect concurrent workers.
  At most three attempts, bounded retry backoff, and expiry (F&O 5 min, Swing
  30 min). HTTP 404/410 revokes stale endpoints. Unknown network outcomes are
  uncertain; a stable OS tag collapses duplicates where supported. ACCEPTED
  means push-service acceptance, not proof a device displayed the notice.
- Tap opens the exact persisted notice in Settings inbox (7-day window) and
  explicit link to Swing or F&O paper performance. Owner authentication
  still required; no token embedded in links. The explicit Test this device
  button is rate-limited to 5 minutes per device and creates no trading Alert.
- Legacy backend worker runs once a minute only while backend is awake. This
  does not guarantee Render Free uptime.
- Hosted alternative: QStash signed request to /api/internal/push-dispatch.
  Exact canonical URL/body, current/next signing keys, JWT expiry, bounded
  work. A replay cannot create a signal or bypass the unique outbox. Separate
  from timing/strategy evaluation endpoints. No broker or APP_TOKEN
  credentials forwarded to the queue.

## Rollout checklist

This is a new migration, not part of the no-migration mobile release.
Review/test revision 012_web_push on a disposable PostgreSQL/Neon branch
first (SQLite test verifies additive DDL only). Ensure production paper
evaluations are not running, preserve ledger counts/settings, and coordinate
reviewed migration + app deployment after market. Schema readiness checks the
exact Alembic head. The staged code-only release permits only the complete
011_ai_research_agents predecessor with exactly the two new push tables
absent and both Web Push flags OFF. Health explicitly reports
web_push_migration_deferred=true and migration_pending=true; existing paper
jobs retain their verified schema. Any other drift still blocks jobs. Apply
012 only after this release is actually live, with the feature flags OFF and
no active evaluation. Old code must never restart against the new revision.
Do not change the market/scheduler gates. Compare /healthz release commit
and authenticated health/ledger checks before and after migration.
Do not downgrade after real subscriptions have been registered without a
separate data-preserving rollback plan.

All new flags default false. Leave OFF until branch/hosting checks pass.
Generate a VAPID P-256 keypair on a trusted machine and configure Render's
secret environment (raw base64url public uncompressed point = 65 bytes, raw
private scalar = 32 bytes; pywebpush supports this form). Never commit
private keys or put them in chat/frontend. Keep the same pair across
restarts. Rotation requires device re-subscription.

- WEB_PUSH_ENABLED=true only after reviewed migration and app release.
- WEB_PUSH_VAPID_PUBLIC_KEY=<public key>
- WEB_PUSH_VAPID_PRIVATE_KEY=<private key, secret>
- WEB_PUSH_VAPID_SUBJECT=mailto:<owner contact> (valid address; not localhost).
- Existing ALERTS_ENABLED and owner paper-alert preference remain authoritative
  for paper delivery; Telegram-specific settings remain unchanged.

Initially WEB_PUSH_QSTASH_ENABLED=false. Confirm actual owner phone
subscription, explicitly tap Test this device, verify OS notification and
tap, validate unsubscribe/permission denial. Lock-screen preview must not
disclose trading data. Test is labeled connection-only, not a paper signal;
push-service acceptance alone is not proof of display.

Only after actual isolated QStash timing and signed delivery proof, configure
the exact hosted callback URL (direct backend URL, no redirect), next/current
keys under QSTASH_CURRENT_SIGNING_KEY and QSTASH_NEXT_SIGNING_KEY, then
WEB_PUSH_QSTASH_URL=https://<backend>/api/internal/push-dispatch and
WEB_PUSH_QSTASH_ENABLED=true.

QStash POST body must be exactly:

    {"v":1,"task":"paper-push-dispatch"}

Do not include owner token, broker credentials, market data or raw
subscriptions. Create a separate bounded dispatch schedule only after verifying
plan capacity including retries and existing strategy schedules. Start with a
1–2 minute cadence during configured market/EOD notification windows, not
24/7; inspect signed callbacks, accepted/failed/late counts, duplicate
handling, retry/DLQ logs, Render cold-start and current free limits. Disabling
QStash returns to backend-awake worker; never operate duplicate schedulers
as a reliability assumption. The unique outbox is authority, not provider logs.

## Test boundaries

Backend tests use disposable SQLite/fixture data, fabricated P-256 keys,
signed JWTs, mocked transport. Browser tests mock permission and subscription
(no real network push) while checking actual manifest, service worker
registration, opt-in, inbox, iOS installation guidance and locked live control.
Node worker tests check expiry, safe tap routing and generic lock-screen
behavior. Real Apple/Android OS delivery, hosted QStash callback timing, and
production PostgreSQL concurrency have not been demonstrated. Device-level
smoke test is mandatory. Never describe this candidate as real-money-ready
infrastructure or a guaranteed alert channel.
