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
