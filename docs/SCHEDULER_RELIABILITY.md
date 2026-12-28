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
| Vercel Schedules beta (existing host) | 5,000 Hobby runs/month but fixed 15-minute start jitter and possible further delays. Unsuitable for precision F&O admission; possible separately reviewed after-close Swing only. Actual entitlement unverified. [Vercel concepts](https://vercel.com/docs/schedules/concepts#jitter) |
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

### 29 December operational plan: verified constraints, not active cutover

A fresh public GitHub API read of the 28 December runs confirms the native event creation and execution timings:

| Run | Created IST | Runner start after creation | Evaluation step start/end after creation | Result |
| --- | --- | --- | --- | --- |
| 52225160290 manual | 10:04:41 | 9s | 15s / 24s | Step success |
| 52246924439 manual | 12:50:23 | 8s | 13s / 22s | Step success |
| 52248907716 manual | 13:04:06 | 9s | 15s / 23s | Step success |
| 52224477369 manual | 09:59:14 | 9s | skipped | Read-only preflight |
| 52299560868 native schedule | 18:26:32 | 10s | skipped | Late event, no evaluation |

Source: public [GitHub workflow runs](https://github.com/mk070/Algo-trading/actions). A successful evaluation step is not an independent proof of an executable quote, fill, signal, or trade. Only three actual prospective observations were retained on 28 December (3/24). The three bounded manual run timings suggest native **event formation** was the observed first-stage bottleneck: queue/start happened quickly on these few samples. No guarantee about future jobs or Render cold start follows. A Cloudflare clock may improve formation timing, but it cannot guarantee downstream execution.

The read-only next-session calendar check matches Tuesday 29 December as a regular day under the current repository calendar and NSE's published [2026 holiday notice](https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf). Recheck official exchange updates before interpreting coverage. Expected prospective trigger times are 09:32, 09:47, 10:02, 10:17, 10:32, 10:47, 11:02, 11:17, 11:32, 11:47, 12:02, 12:17, 12:32, 12:47, 13:02, 13:17, 13:32, 13:47, 14:02, 14:17, 14:32, 14:47, 15:02, 15:17 IST (24, not 25 underlying candle bars). Swing remains 17:15 and 19:15; no new strategy rules. Before market, use existing authorized read-only GitHub workflow history and existing production health/owner-only readiness where permitted, not any workflow dispatch or market-data run. At the first intended slot and after market, compare actual evidence and failures; if no new run starts, report missing rather than substitute a different observation. The previous 28 December fallback expired and must not be extended silently.

A new isolated shadow-only timing candidate in [ops/paper_scheduler](../ops/paper_scheduler/README.md) records potential Cloudflare dates and duplicate/late/missing timing, requires no credential or dispatch token, and cannot call the market or paper system. Actual account access, resource creation, real delivery timing, CPU quota and cutover approval remain unresolved. After observed shadow timing passes, use the already reviewed single-primary live candidate only with an explicitly authorized scoped token and handoff; keep clocks disabled until then. Vercel Hobby's jitter means its 15-minute window cannot cover this precision need (even the 09:32 event may start at 09:47). Third-party free HTTP cron-to-Render is also not recommended: [cron-job.org's documented 30-second timeout](https://cron-job.org/en/faq/) is shorter than an ordinary free Render cold start and would expose a backend credential to another service. No artificial warmup, no new accounts/credentials, and no paid tier are introduced here.
