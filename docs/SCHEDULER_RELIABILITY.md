# Scheduler reliability and free-tier operational evidence

## Current architecture (28 December 2026)

The paper-only system uses GitHub Actions to invoke authenticated Render endpoints. The repository is public and standard Linux GitHub-hosted runners are free under [GitHub's billing terms](https://docs.github.com/en/actions/concepts/billing-and-usage). Native GitHub schedule triggering is best-effort, **not a reliable real-time clock**; GitHub documents delays and dropped queued events under load ([schedule event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)).

| Existing clock | Literal cron (UTC) | Actual IST times |
|---|---|---|
| F&O | `2,17,32,47 4-9 * * 1-5` | 24 slots, 09:32 through 15:17 |
| Swing | `45 11,13 * * 1-5` | 17:15 and 19:15 |

The previously documented Swing retry at 18:45 IST was a display/comment error, not the configured schedule. Correcting the display does not change either cron or trading rules.

A successful/green workflow is not a completed market observation. For example, public [F&O scheduled run 52299560868](https://github.com/mk070/Algo-trading/actions/runs/52299560868) was created at 12:56 UTC on 28 December (18:26 IST, outside the research window); its regular-session gate correctly skipped readiness and paper POST, and the job concluded success. At the read-only public history check at approximately 14:21-14:25 UTC, this was the only F&O native schedule run in history. The two manually dispatched 28 December backup jobs were separate. Their dispatch receipts alone do not prove fills. No backup was extended beyond the original session, and missing slots are not reconstructed.

Public Swing scheduled history showed 23 runs, all failed, latest 25 December; the latest three had failed before backend evaluation in the required-secrets validation step. The 25 December job explicitly reported missing repository secret names. This is historical evidence, not proof of current missing secrets. Current cron-event creation, runner start, backend readiness, actual completed-session data, paper ledger and Telegram delivery must each be verified independently. Do not expose private result JSON in this public repository.

## Constraints and options

| Option | Cost and reliability constraints |
|---|---|
| Render Free web + in-memory scheduler | Existing service; sleeps after 15 idle minutes and typically takes about a minute to wake, so in-process APScheduler is not a dependable wall-clock runner. Free hours are shared (750/workspace/month). [Render Free](https://render.com/docs/free) |
| Render Cron | Not free: minimum $1/month for each cron service. The earlier local dedicated Render cron definition was removed. No claim of an active free Render cron. [Render cron pricing](https://render.com/docs/cronjobs) |
| GitHub native schedule | Standard runner free for public repository, but schedule event may be dropped or late. Manual dispatch can form a run independently, yet runner startup still has no timing guarantee. |
| Vercel legacy Cron | Hobby daily only, start can vary within the hour; unsuitable for 15-minute F&O. [Legacy limits](https://vercel.com/docs/schedules/cron-jobs/manage-cron-jobs) |
| Vercel Schedules beta (existing host, preferred to evaluate) | Public beta allows recurring minute cron and private scheduled functions; 5,000 Hobby runs/month (26 per regular market day fits), but exact project entitlement, timestamp semantics, timing and durable claim storage must be verified. [Vercel Schedules](https://vercel.com/changelog/vercel-schedules-is-now-in-public-beta) |
| Cloudflare Worker + D1 (candidate fallback) | Free Worker 100k requests/day, 5 triggers/account, 10 ms CPU per cron and 15-minute wall time; D1 5 GB total, 5M rows read/day, 100k written/day. Independent clock plus atomic slot claims possible; actual free account/runtime not provisioned or verified. [Worker limits](https://developers.cloudflare.com/workers/platform/limits/), [D1 pricing](https://developers.cloudflare.com/d1/platform/pricing/) |
| Upstash QStash | Free tier 1,000 messages/day; retry-based delivery can be late or duplicated, so never point it directly at paper mutations without time/idempotency gates. [QStash](https://upstash.com/qstash), [retry docs](https://upstash.com/docs/qstash/features/retry) |
| Laptop scheduled runner | No new cloud cost, but sleep, power and network connectivity prevent durable independent operation. Today's temporary backup is not an ongoing scheduler. |

## Remediation boundaries

The proposed offline-tested alternate clock lives in [ops/paper_scheduler](../ops/paper_scheduler/README.md), disabled and not registered. It consumes one slot in a durable ledger before attempting GitHub workflow dispatch; an accepted response is not evaluation evidence. A queued external job validates intended UTC time again before readiness and POST. The still-current native clock is primary until an explicit coordinated handoff. Do not enable two schedulers concurrently; never repeat an ambiguous POST, recreate prior F&O observations, alter paper capital or strategy parameters, add live broker orders, or turn on paid services. No free schedule establishes real-money readiness, guaranteed order timing, or stop execution.

Monitor durable actual endpoint attempts, completed evaluations, real sampled slots, paper event claims and Telegram statuses. Preserve distinct **missed / skipped / incomplete / verified** evidence. Render cold start, provider failure, database quotas, workflow delay and missing permissions are separate failure modes. Independent fresh-slot coverage must be measured before considering a release reliable.

### NSE closing-auction daily-bar finalization (effective 7 December 2026)

NSE's December 3 go-live notices [Capital Market CMTR77754](https://nsearchives.nseindia.com/content/circulars/CMTR77754.pdf) and [F&O FAOP77753](https://nsearchives.nseindia.com/content/circulars/FAOP77753.pdf), and its [CAS FAQ (Q2, Q7, Q12, Q13, Q17)](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf), establish the revised regular-session timings. Equity cash continuous trading remains 09:15–15:30 IST; eligible derivatives-listed equity securities enter the closing auction to determine their official close, with matching through 15:45 IST. Non-expiring index derivatives and stock derivatives may continue through 15:45 IST (expiring index contracts cease at 15:30 on expiry day). These are exchange timings, **not a strategy rule change**.

To avoid treating any mixed-universe partial daily bar as finalized, `get_last_completed_trading_session` now uses the conservative 15:45 IST daily cutoff on regular NSE sessions from December 7 onward. Manual Swing study/nightly evaluation in the 15:30–15:45 closing-auction gap returns `WAITING_DAILY_FINALIZATION` before data refresh/persistence/notifications; the usual after-close 17:15 / 19:15 jobs remain unchanged. 15:45 is the earliest finalization boundary, not a guarantee a provider has published the complete candle; all existing per-symbol data checks still apply. Historical day membership, previous close rules, US times, holiday and explicit special-session handling remain unchanged.

F&O uses `get_last_completed_continuous_session` to retain its frozen NIFTY 25×15-minute regular-session research data, 09:30 observation start, 14:30 entry cutoff, and 15:15 exit cap. No new observations or entries are authorized in the 15:30–15:45 exchange extension. Research window status should not be confused with the exchange being closed.
