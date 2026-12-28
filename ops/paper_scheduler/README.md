# Optional external paper scheduler candidate (disabled)

This folder is an offline-tested candidate, not a deployed scheduler. No cron registration, Cloudflare account/database, Vercel schedule, credential, workflow dispatch or provider call is created by these files. The existing GitHub cron expressions and research rules are unchanged.

## Architecture

- One independent clock emits the original **24 F&O** UTC minutes (04:02, 04:17, 04:32, 04:47 through 09:47) and **two Swing** UTC minutes (11:45 and 13:45) on regular NSE weekdays only.
- The portable dispatcher checks the actual UTC clock and intended scheduled minute against the repository calendar, rejecting holidays, weekends, special sessions, unknown calendar years, future times, and late invocations. F&O dispatch age must be under 3 minutes; Swing under 5 minutes. This is scheduling admission, not a change to strategy windows. Dispatch sends only the intended slot to the existing GitHub workflow.
- An atomic persistent insert consumes each intended slot before the single outbound attempt. A duplicate, unavailable storage, timeout or ambiguous HTTP result cannot resend the same slot. A process crash after claim may leave a CLAIMED record; this is intentionally missing evidence, not permission to backfill.
- GitHub workflow-dispatch supports an optional intended UTC timestamp. Both workflows revalidate it **before readiness and before the POST**. F&O external intent must still be under 10 minutes old, Swing under 30 minutes old, same date and valid configured minute. Native schedules and ordinary owner manual runs keep their previous behavior when the input is empty. The backend still uses actual server time and its frozen strategy gates. A provider observation can arrive later than expected: judge actual archived slot, not intended clock.
- GitHub API accepted means dispatch only. With API version 2026-03-10, an accepted 200 receipt can include a run ID; an accepted 204 or unreadable receipt is unlinked. Neither proves a runner started, an evaluation completed, a quote was recorded, or Telegram delivered. Reconcile with public job steps and owner-only paper monitor, not with a fabricated outcome.
- No Render/Neon/provider access or APP_TOKEN is required by the portable clock. GitHub keeps current authorized secrets internally. If used, a **new fine-grained GitHub token limited to this repository, Actions: write**, stored only in the scheduler secret store, enables dispatch. Such a token can trigger other repo workflows too; account owner must explicitly provision and rotate it. No token value belongs in source or chat.

## Candidate Cloudflare adapter

`worker_candidate.mjs` is scheduled-handler-only; no public HTTP handler. It accepts the provider's original `controller.scheduledTime`. Candidate D1 schema stores only dispatch IDs/times/status and optional run ID, never paper/market data. The primary key makes `INSERT ... ON CONFLICT DO NOTHING` atomic. Maximum 26 claims and 26 outcome updates per regular day plus indexed writes. D1's current Free tier includes 5 GB total storage, 5M rows read/day, 100k rows written/day. Worker Free includes 100k daily requests, 10 ms CPU per cron invocation, 5 triggers/account and a 15-minute wall limit. Actual CPU/runtime and account availability have not been measured. Stay on Free; a quota failure must skip rather than incur paid usage or repeat a market request.

Do **not** use GitHub numeric weekday syntax for Cloudflare: its numeric weekdays differ. Candidate expressions, only if the owner authorizes the isolated cutover, would use named weekdays:
```text
2,17,32,47 4-9 * * MON-FRI
45 11,13 * * MON-FRI
```

No deploy configuration is present on purpose. Dry run is default; even with a token, dispatch requires LIVE_DISPATCH=true, PRIMARY_CLOCK=external, an explicit effective ACTIVE_FROM_UTC and working atomic claim storage. Calendar snapshot must be regenerated and compared whenever the repository holiday rules change.

## Existing-infrastructure option: Vercel Schedules

Vercel Schedules public beta supports private scheduled functions and recurring minute-level cron; Hobby includes 5,000 runs/month (26 x 22 weekdays ~= 572), but the fixed **15-minute Hobby start-jitter window** and possible further delay make it unsuitable for the current precision F&O clock. A 09:32 IST occurrence can begin at 09:47, beyond the 09:30–09:45 observed slot and our three-minute dispatch admission. This is not legacy Vercel Cron (Hobby daily only). Actual project/team entitlement remains unverified. Vercel may suit a separately reviewed after-market Swing schedule, but its current five-minute admission would also skip late deliveries; do not silently widen either gate. No adapter, production configuration, new route or account action is authorized. See [Vercel jitter and late delivery](https://vercel.com/docs/schedules/concepts#jitter).

## Safe rollout; not authorized by this candidate

1. Leave current study, provider rules, Telegram, â‚¹20k amount and backup boundary untouched. The 28 Dec temporary backup ended after that session and is not a permanent scheduler.
2. Pick one alternate clock. Verify zero-dollar account entitlement, quote freshness and access; configure only a preview/shadow environment with no token/dispatch first. Compare planned timestamps, delays and dropped invocations across at least one full regular market session and check holidays. Native workflow is still primary during dry-run.
3. Obtain explicit owner approval for real schedule handoff. Stop GitHub's native scheduled triggers via a separately reviewed change while preserving workflow_dispatch; let existing runs finish, verify no second writer, and then enable the external clock. Cloudflare changes can propagate for up to 15 minutes; stagger the handoff before market day, not mid-session. Do not run both native and external primary clocks. No retroactive dispatch of missed or ambiguous slots. The sample does not automatically turn off native cron.
4. Observe all fresh intended slots and compare dispatch receipts, job steps, durable endpoint attempts, original actual observation timestamps and sampled slot coverage. Swing completed daily evaluation and F&O fresh observed quotes are separate quality gates. A completed or green job may have skipped its POST; never label it paper execution without evidence. Roll back by stopping external live dispatch, verifying no in-flight runs and restoring the previous primary. No broker orders are involved.
5. Check monthly counters and token expiry. Do not rely on a free scheduler for real-money orders or guaranteed execution/stop timing.

## Local tests (offline)

Run `python scripts/paper_schedule_gate.py --generate-calendar` to produce the calendar snapshot; version the generated file and source together. Run `node --test ops/paper_scheduler/dispatcher.test.mjs` and the isolated Python `backend/tests/test_paper_schedule_gate.py`. Tests use fake dispatch, mock D1 and in-memory SQLite. No GitHub, broker, database or Telegram network call.

Source: [GitHub schedule limitations](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule), [GitHub REST workflow dispatch](https://docs.github.com/en/rest/actions/workflows?apiVersion=2026-03-10#create-a-workflow-dispatch-event), [Cloudflare cron syntax](https://developers.cloudflare.com/workers/configuration/cron-triggers/), [Cloudflare Free limits](https://developers.cloudflare.com/workers/platform/limits/), [D1 pricing](https://developers.cloudflare.com/d1/platform/pricing/), [Vercel Schedules beta](https://vercel.com/changelog/vercel-schedules-is-now-in-public-beta), [Vercel legacy Cron limits](https://vercel.com/docs/schedules/cron-jobs/manage-cron-jobs).

## Separate credential-free timing preview

The unregistered `shadow_worker.mjs` is deliberately separate from `worker_candidate.mjs`. It never calls dispatch, reads a credential, contacts Render, uses market data, writes a paper ledger, or sends a notification. Even if live-dispatch environment variables exist accidentally, only a single isolated `SHADOW_TIMING` binding can record compact timing evidence. No public HTTP route or production configuration is supplied. Use `shadow_schema.sql` in a **new, isolated Free D1 database**, never the live claims store. The proposed preview needs owner account access and separate approval to create resources; nothing is registered now.

The original intended time is taken from the documented [Cloudflare scheduled handler](https://developers.cloudflare.com/workers/runtime-apis/handlers/scheduled/), then the actual receipt is captured before any database work. Record the first/last receipt timestamps and aggregate early/on-time/late counts per valid slot with an atomic upsert. No payload or identity/token is stored. A duplicate adds one timing receipt; it is not a duplicate market request. Late invocations remain attributable to the original intended timestamp rather than shifted to another slot. If storage fails, timing evidence is unavailable, not inferred. The Free Worker 10 ms CPU and D1 limits must be measured in the real preview; 26 scheduled invocations per regular day is tiny compared with published limits, but this does not demonstrate latency or entitlement.

Preview checklist (not deployed or enabled by this change):

1. Confirm owner can sign in to a Free Cloudflare account. A dedicated timing-only Worker and isolated D1 store require approval for resource creation; no token is needed for this initial preview. If an account is unavailable, keep the current native clock and do not assume a preview was installed.
2. Configure only the two documented named-weekday cron expressions on this scheduled-only timing Worker, after market. Ensure account remains Free; avoid adding routes, provider access, or dispatch secrets. Allow Cloudflare's documented propagation interval (up to 15 minutes). Record at least one complete regular session, preferably three consecutive eligible sessions; require all **24 F&O** intended receipts within the three-minute gate and no unknown/invalid timing evidence before considering an active cutover trial. An initial bounded shadow sample with 24/24 does not imply real-order readiness or a durable service-level guarantee.
3. Keep GitHub native clock primary while previewing, so there is no duplicate paper execution. Export just the selected UTC day(s) from `shadow_timing` (timing metadata only), then run the local report:
   ```
   node ops/paper_scheduler/shadow_report.mjs 2026-12-29 2026-12-29T14:30:00Z exported_rows.json
   ```
   `exported_rows.json` must be a JSON array of rows (the query result alone). The report distinguishes waiting/future, missed, early-only, late-only, and on-time timing receipts; repeated deliveries count separately from unique slots. Do not label them actual paper observations, quote coverage or scheduler POSTs. The report rejects invalid/cross-day rows and does not infer an unknown calendar year as a holiday.
4. Only after timing evidence and explicit owner approval for credential scope and coordinated cutover: provision separate durable live claims and a fine-grained repository Actions-write token; disable native scheduled triggers, drain old workflows, and enable one new primary before market. Do not run both. Check the current authenticated Render readiness and paper runtime separately. External intended time is validated at workflow entry and before POST; if an observation arrives after its intended slot, do not attribute it to the original slot. Any stronger backend cross-boundary admission must be reviewed separately, not silently change frozen strategy execution.
5. Live timing gate is distinct from target reliability: capture intended time, dispatch acceptance, run creation/start, evaluation step start/finish, and actual provider observation time. The first clock may work while GitHub queue, Render cold start, provider, or DB fail. Compare evidence at each stage; roll back to the prior primary if failures recur. Never replay a missed intraday quote or ambiguity, and never inflate paper coverage/profit numbers.

Run both offline fixture suites (includes real in-memory SQLite on Node 22.13+ when available):

```
node --test ops/paper_scheduler/dispatcher.test.mjs ops/paper_scheduler/shadow_clock.test.mjs
```

No live timing measurements have been made by this code. Synthetic all-on-time and intentionally late/dropped/duplicate cases show that it classifies evidence, not that Cloudflare meets the timing requirement.
