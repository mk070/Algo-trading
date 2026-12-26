# Paper-trading deployment checklist — 2026-12-26

## Goal and limits

Prepare the platform for the next regular NSE session (Monday, 2026-12-28) using simulated positions only, existing free-tier services, and no automatic broker orders. A daily swing strategy can produce a valid daily equity row without a trade; fills are simulated at the eligible next session open, not fabricated to make the UI active.

## Confirmed operational blockers

- Vercel frontend and Render liveness returned HTTP 200, but Render DB health reported DOWN with a quota-exceeded error. The configured deployed database host differs from the locally configured, reachable Neon database. Do not discard the old database: its earlier Lab records have not been inspected.
- On the reachable local Neon database, the strategy registry, runs, studies, evaluations and Lab daily rows were empty. Two older paper accounts and 108 signals remain. Latest stored daily bar date: 2026-12-21. The canonical YAML defines 10 strategies; empty database tables do not mean the code was lost.
- Read-only Upstox Analytics API returned four valid TCS daily sessions (Dec 21, 22, 23, 24). This confirms one current history path, not intraday freshness or full-universe coverage.
- The last scheduled GitHub Actions run failed during required-secret validation. Both BACKEND_URL and API_TOKEN were missing, and the nightly evaluation endpoint was never called.
- The reachable database records Alembic revision 004, while source head is 011. Eight columns are missing in positions/fills; some later tables already exist. A blind migration or stamp can damage history. See DB_SCHEMA_RECOVERY.md for the guarded, separately reviewed plan.

## Before enabling any paper study in the hosted environment

1. Review local code diff and run the isolated regression suite and frontend production build. Exclude unrelated existing Cycle 4 state deletions/modifications and uncommitted user changes from any commit.
2. Confirm the intended Neon target with the owner. Preserve prior DB and connection config; do not print connection strings. Reconcile the chosen database schema using a validated disposable PostgreSQL branch and the recovery plan; no blind migration/stamp.
3. Confirm Render is using the approved DATABASE_URL and its DB health reports readiness, not just HTTP 200. Keep Render on free web compute. The former Render cron definition is removed from the local blueprint because cron services have a minimum monthly charge; verify any previously provisioned cron separately. Keep the old Cycle 4 gate disabled and use Strategy Lab only after its data/readiness checks pass.
4. Configure GitHub repository Actions secrets using the existing Render service origin as BACKEND_URL and the existing backend APP_TOKEN as API_TOKEN. Values belong in the secure dashboards, not chat, source files, logs, or terminal output. Confirm GitHub Actions runs on the correct branch and deploy the reviewed code to the existing Vercel and Render services. Do not purchase plans or grant broad credentials.
5. Initialize the Lab registry from canonical YAML via its sync operation; choose a clearly recorded paper-study configuration (strategy variants, simulated capital, risk, start date). The old Cycle 3/4 research must not be silently replaced, and historical screening is not proof of prospective profitability. Preserve existing data. No live broker order paths or credentials should be used for executions.
6. Refresh NSE bars with bounded API requests and verify every eligible symbol's latest completed session. No synthetic prices or stale bars may appear as current. Verify API/UI behavior and that the paper study is ACTIVE, non-test, and has the intended configuration.
7. On the first regular market date, check the nightly workflow, market data date, successful evaluation record, and real-date daily paper ledger rows. A green GitHub status alone is insufficient; no trades on a given day can be a legitimate outcome. Do not backfill or fabricate results to report success.

## Relevant destinations

- Vercel frontend: https://algo-trading-xi-opal.vercel.app/
- Render backend liveness: https://algo-trading-g9j5.onrender.com/healthz
- Render DB readiness: https://algo-trading-g9j5.onrender.com/api/health/db
- GitHub repository: https://github.com/mk070/Algo-trading
- Nightly workflow: https://github.com/mk070/Algo-trading/actions/workflows/lab_nightly.yml

No live schema or deployed service changes have been made by this audit. The production target decision and dashboard access are outstanding.

## Verified local results

- Full isolated backend regression suite: 420 passed (160 warnings; no failing tests). Network constrained, no real database credentials or working paper ledger in the disposable checkout.
- Frontend strict TypeScript and production Vite build passed; 2 mocked Playwright browser tests passed (login remount and pending-to-done polling).
- Corrected historical ingestion function used the existing read-only Upstox Analytics credential for TCS: 23 bars through 2026-12-24; neither Angel One nor Yahoo fallback was called. No rows were written to Neon.
- All 10 enabled strategies completed a 7-session historical replay on the exact frozen 70-equity dataset (92,107 bars), with 5,807 historical simulated trades. This is full-history screening, NOT evidence of out-of-sample validation or profitability. Retest old stored ranks with the corrected execution engine rather than interpreting legacy runs as current.
- Four representative strategies in an isolated historical test study produced 96 daily equity rows and 2 simulated trade rows; replay produced the same counts, confirming idempotent persistence. This was an explicitly test-only study on data through 2026-11-05, not a Monday/live production run.
- The old local Cycle 4 gate was disabled, and the local blueprint uses only the free web service with Strategy Lab enabled. Existing Cycle 4 state and user edits were untouched. Deployment, schema repair, registry initialization on the real target, and actual first-session validation remain pending.
