# Scheduler Reliability & Production Hosting Architecture

## 1. The Operational Problem: Free-Tier Web Service Inactivity Sleep

On Render's Free tier, Web Services automatically spin down ("sleep") after approximately 15 minutes of inactivity (zero inbound HTTP requests). When the web service is asleep:
- The Python process is suspended.
- In-memory `APScheduler` background threads cease execution.
- Scheduled cron jobs (e.g., 16:00 IST post-market paper rebalance, 16:30 IST EOD scanner) will **NOT** fire at their scheduled wall-clock time if the dyno is sleeping.
- Upon receiving a new HTTP request, the dyno experiences a 30–50 second cold-start delay before responding.

## 2. Implemented Execution Architecture

To solve this within the existing architectural constraints without silent assumptions:

### A. Independent Render Cron Job Service (`render.yaml`)
- A dedicated Cron Job service (`algo-paper-daily`) has been configured in `render.yaml`.
- Schedule: `"30 10 * * 1-5"` (10:30 UTC = 16:00 IST, Monday through Friday).
- Operation: Render launches an independent ephemeral container, executes `run_paper_evaluation_once()`, marks the portfolios to market, commits results directly to the authoritative Neon PostgreSQL database, and cleanly exits.
- **Independence:** This cron job executes whether the primary web service is asleep or awake.

### B. Database-Level Idempotency (`UniqueConstraint`)
- The `paper_daily_history` table enforces a strict database constraint:
  `UniqueConstraint("strategy_id", "session_date", name="uq_paper_daily_strategy_date")`
- In `run_paper_evaluation_once()`, the engine queries Neon PostgreSQL before computing:
  If a row already exists for `(strategy_id, today, run_type='FORWARD')`, execution safely returns `ALREADY_COMPLETED`.
- Even if both the web scheduler and the Render Cron Job run concurrently on the same session date, duplicate fills or duplicate daily marks are strictly impossible.

### C. Missed-Run Detection & No-Fabrication Safety Rule
- When the daily evaluator runs, `detect_missed_paper_runs()` inspects the last 7 calendar days.
- It compares exchange business days (skipping official NSE holidays and weekends via `is_exchange_holiday("IN", date)`) against recorded `paper_daily_history` dates.
- If a trading session was missed (e.g. cloud provider outage), it is audited in `job_runs` with status `MISSED_RUN`.
- **Absolute Safety Invariant:** Fills are **NEVER fabricated** for past uninspected market events. If an evaluation was missed, cash is preserved and positions remain marked at their last verified price.

## 3. Hosting Tiers & Paid Infrastructure Requirements

| Hosting Option | Reliability Guarantee | Cost | Unattended Suitability |
| :--- | :--- | :--- | :--- |
| **Render Free Web + Render Free Cron** | **Best-effort:** Free cron jobs share free compute limits. Ephemeral build spin-up may take 1–2 minutes. | **$0 / month** | Suitable for forward observation with daily manual log verification. |
| **Render Starter Plan (Always-On Web)** | **Guaranteed:** Dyno never sleeps; in-memory APScheduler runs continuously without interruption. | **$7.00 / month** | Recommended for 100% unattended, zero-maintenance background automation. |
| **External Trigger (GitHub Actions / BetterStack)** | **High:** Free GitHub Actions workflow or BetterStack ping triggers an authenticated POST/CLI daily. | **$0 / month** | Dependable free alternative to keep the dyno awake or trigger execution. |

*Notice: No subscription has been modified or upgraded. The free Cron Job design provides the safest available execution path within current zero-cost constraints.*


### NSE closing-auction daily-bar finalization (effective 7 December 2026)

NSE's December 3 go-live notices [Capital Market CMTR77754](https://nsearchives.nseindia.com/content/circulars/CMTR77754.pdf) and [F&O FAOP77753](https://nsearchives.nseindia.com/content/circulars/FAOP77753.pdf), and its [CAS FAQ (Q2, Q7, Q12, Q13, Q17)](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf), establish the revised regular-session timings. Equity cash continuous trading remains 09:15–15:30 IST; eligible derivatives-listed equity securities enter the closing auction to determine their official close, with matching through 15:45 IST. Non-expiring index derivatives and stock derivatives may continue through 15:45 IST (expiring index contracts cease at 15:30 on expiry day). These are exchange timings, **not a strategy rule change**.

To avoid treating any mixed-universe partial daily bar as finalized, `get_last_completed_trading_session` now uses the conservative 15:45 IST daily cutoff on regular NSE sessions from December 7 onward. Manual Swing study/nightly evaluation in the 15:30–15:45 closing-auction gap returns `WAITING_DAILY_FINALIZATION` before data refresh/persistence/notifications; the usual after-close 17:15 / 18:45 jobs remain unchanged. 15:45 is the earliest finalization boundary, not a guarantee a provider has published the complete candle; all existing per-symbol data checks still apply. Historical day membership, previous close rules, US times, holiday and explicit special-session handling remain unchanged.

F&O uses `get_last_completed_continuous_session` to retain its frozen NIFTY 25×15-minute regular-session research data, 09:30 observation start, 14:30 entry cutoff, and 15:15 exit cap. No new observations or entries are authorized in the 15:30–15:45 exchange extension. Research window status should not be confused with the exchange being closed.
