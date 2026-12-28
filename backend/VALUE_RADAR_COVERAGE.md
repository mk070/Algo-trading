# Value Radar source and coverage audit (2026-12-28)

The existing database contains 2,745 active distinct Indian instrument symbols
but zero fundamental snapshots (all markets), no latest snapshot date.
The former "scanned" number represented inventory only. Automatic weekly job
called a nonexistent yfinance method and swallowed failures. Disabled that
unimplemented schedule, retained verified owner CSV import. Dashboard fetches
stored coverage on open / explicit refresh or explicit completed scan only,
not with periodic trade-plan polling. No provider requests in dashboard.

Rules unchanged: relative sector valuation green/yellow, ROCE or financial
ROE green/yellow, both latest-quarter revenue/profit YoY not red, completed
200-session price stabilisation or validated current stored base. Missing
sector comparisons, unknown growth or stale/incomplete price evidence remain
unknown. PE is not PB; an absolute margin is not a YoY percentage-point
change. Current stored source without true PB median cannot evaluate financial
valuation. The existing sector threshold config is a heuristic, not proof
of edge. No paper rule or trade activation.

Official Upstox source:
- https://upstox.com/developer/api-documentation/analytics-token/
- https://upstox.com/developer/api-documentation/get-key-ratios/
- https://upstox.com/developer/api-documentation/get-income-statement/
- https://upstox.com/developer/api-documentation/rate-limiting/
- https://upstox.com/developer/api-documentation/api-usage-policy/

Bounded actual read-only smoke check (2 NSE equities, 4 requests) returned
HTTP 200. Ratios endpoint yields company and sector benchmark (not explicitly
median) P/E, P/B, ROE, ROCE etc., but no valuation observation/filing date.
Quarterly consolidated statements returned four reporting periods from Sep
2026 to Dec 2025, lacking the same prior-year quarter needed to calculate true
YoY. Do not reinterpret last-quarter percentage change as YoY or current
ratios as historical point-in-time values; no snapshots written. Owner
authorized private research only. Upstox data cannot be shown to third
parties or redistributed; public/commercial requires separate data licensing.

After-market pilot design, not executed: select 5–10 qualified exact NSE ISINs
from the local ignored discovery SQLite, ensure no active discovery worker.
Share discovery lease/cooldown and request ledger, reserve each actual GET
before network call, one request/2s or slower, max 30 in pilot, stop immediately
on auth/429/unsupported errors. Separate ignored compact report keyed by
ISIN, endpoint, observation timestamp and availability flags, statement period
labels, success/failure, no raw payloads, no broker credentials, no actual
metric values in report, no Neon writes. Resume only missing successful
endpoint observations; failures require manual restart after cooldown. Compare
annual and quarterly labels and exact year-ago same-quarter availability;
do not persist inferred metrics or mark trade eligibility. Check source-specific
filing dates via company official filings/owner-authorized documented export.
A full pair of GETs per universe candidate would be 5,490 requests, not
approved or suitable for dashboard polling. Retain genuine point-in-time
provenance, consolidate same-period financial reports; compute a true peer
median only from comparable, complete, approved-source universe data.

NSE corporate XBRL filings offer structured financial reports, not unrestricted
bulk scraping/redistribution permission:
https://betanseapi.nseindia.com/static/companies-listing/xbrl-information
https://betanseapi.nseindia.com/static/market-data/nse-data-policy
No paid plan, broker orders, migration or production writes.

## Implemented manual pilot (2026-12-28 evening)

`backend/app/engine/fundamentals_pilot.py` is an opt-in, private local CLI, not an
API route or scheduler. It uses the read-only Analytics token, no order-capable
token fallback, exact qualified local NSE equity ISINs from a specified frozen
discovery session, 5–10 unique symbols, and at most 3 GETs per symbol (30 max):
key ratios, consolidated quarterly income, consolidated annual income.
The shared discovery lease and existing rolling request ledger reserve every
request before it starts; one request per two seconds or slower and immediate
halt on auth, rate limit, unexpected HTTP or payload. The private-only report
must be created beside the existing ignored discovery cache with a new
`fundamentals_pilot_*.json` name. An existing report is not overwritten or
rerun. No raw values, API payloads, credentials, market data history, Neon
writes, new database dependency, or strategy/paper rules are introduced.
Annual figures and provider change fields are never used as quarterly YoY.

The first evening availability pilot succeeded on five frozen Dec 24
qualified symbols with 15/15 HTTP 200 responses. The shared ledger confirmed
15 completed reservations, >2 seconds minimum spacing and release of the
lease. The original 737 qualified discovery results were unchanged. All
five supplied some company ratios and sector benchmark availability; the
benchmark definition and valuation observation date were not certified.
All five offered exact annual year-ago pairs, but none offered the latest
quarter's exact year-ago pair. No verified filing dates were available.
Therefore this is source availability evidence only: no snapshot is eligible
for Value Radar rule evaluation; its production database remains unchanged.
The private per-symbol report is ignored and not part of this commit.

To run another explicitly approved pilot after market close, supply the
existing cache path, frozen target, 5–10 exact qualified symbols,
a new ignored report filename, and the local owner's existing environment
file to `python -m app.engine.fundamentals_pilot --source <cache> --target
<YYYY-MM-DD> --symbols <symbols> --report <fresh-private-report.json>
--env-file <local-env> --private-use`. Do not run automatically or from
production. Stop on missing evidence; source-certified issuer filings,
comparable peer median methodology and dates must be established before
a real valuation snapshot is ingested. The provider terms permit private
analysis only, not SaaS data display to other users.
