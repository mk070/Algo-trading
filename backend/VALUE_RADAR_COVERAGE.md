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

## Official issuer filing validation (separate private dry run)

The 5-symbol API pilot failed the quarterly-pair/filing-date evidence gate.
Manual official issuer submissions provide a viable **partial** alternative
without further broker requests. Three reviewed September-quarter disclosures
are source-mapped in `app.engine.issuer_filing_validation`:

- [Balkrishna Industries, exchange submission](https://www.bkt-tires.com/wp-content/uploads/2026/11/Outcome-of-Board-meeting-dated-4.11.2026.pdf):
  signed 4 November 2026 (page 1); consolidated quarter ended 30 September
  2026 versus 30 September 2025, operating revenue and profit (page 2).
- [Reliance Industries, integrated financial filing](https://www.ril.com/sites/default/files/2026-11/SE_IFF.pdf):
  signed 30 October 2026 (page 1); consolidated operating revenue net of
  GST and group PAT including associates/JVs (page 10), same quarters.
  Do not use gross sales or pre-associate profit interchangeably.
- [IDFC FIRST Bank, integrated filing](https://www.idfcfirst.bank.in/content/dam/idfcfirstbank/pdf/financial-results/IDFC-FIRST-Bank-Integrated-filling-financials-26-27-Q2.pdf):
  signed 24 October 2026 (page 1); consolidated quarterly detailed statement
  (page 13), in lakhs, includes net profit and bank total income.
  The latter is separately labelled; it is not substituted for ordinary
  operating revenue in the existing screen.

All three actual private dry-run payloads passed identity, source, statement
scope, exact quarter/year-ago dates, units, filing-date and review-date
validation. Two provide ordinary revenue and profit growth; the bank provides
profit growth with bank total-income growth retained separately. All three
are partial, none provides a verified valuation benchmark or quality figure.
The existing fundamental evaluator's completeness and valuation results
remain PARTIAL and UNKNOWN. Date-level signed submissions are not an exact
exchange receipt timestamp; no point-in-time backtest authorization.
Do not infer growth from a zero or negative prior amount.

The manual CLI reads only a reviewed JSON input and produces a separate
ignored private report, both in local `data/nse_discovery/`. The input uses
the explicitly registered source, exact ISIN, dates, statement scope,
currency unit, source URL/page and reviewer-transcribed numeric cells. It
does not fetch documents or access live data, broker credentials, or the DB.
Use the test fixtures (synthetic values) for schema:
`python -m app.engine.issuer_filing_validation --reviewed-input
<issuer_filing_review_NAME.json> --report <issuer_filing_validation_NAME.json>
--as-of YYYY-MM-DD --private-use`. Do not commit actual evidence reports.
A future live import must preserve provenance beyond the old generic snapshot
fields and be independently reviewed because the Swing planner consumes
fundamental lights; do not alter the frozen paper study with these records.

### Defensible comparable peer benchmark

The [NSE Indices classification guide](https://niftyindices.com/resources/industry-classification)
distinguishes macro sector, sector, industry and basic industry and uses
business revenue composition. Its [classification methodology](https://www.niftyindices.com/docs/default-source/default-document-library/nse-indices_industry-classification-guideline-2023-07.pdf)
does not itself provide a true peer median. First establish a dated
classification/peer-membership mapping to the existing Value Radar sector
definition; a more granular industry would be a distinct methodology and
must not silently change screening rules. Priors and membership must be
frozen before inspecting returns; avoid choosing favourable comparisons.

For a private peer cohort, collect comparable consolidated, issuer-verified
statements known at valuation date plus same-session closes from already
authorized stored private data. Nonfinancial P/E should use trailing-four-
quarter diluted positive EPS with a consistent corporate-action/share basis;
bank P/B needs common equity attributable to owners and the matching share
count/date, not P/E. Predeclare treatment of nonpositive denominators,
duplicates and known exclusions; unknown rows cannot simply be removed to
manufacture a median. Require adequate comparable peers and report eligible
count, valid count, exclusions and coverage. Then use an equal-weight median
under that predeclared definition. No cohort with adequate certified
coverage was established from the three distinct reviewed issuers; unknown
medians remain unknown. A published cap-weighted index multiple or the
undefined Upstox sector benchmark is not the median. The current snapshot
model has no actual P/B fields or filing-level provenance representation;
that is a separate schema/import design decision, not an authorized live
migration or threshold change.

The [NSE data policy](https://www.nseindia.com/static/market-data/nse-data-policy)
includes corporate data and limits subscriber redistribution according to
agreement; exchange commercial data products are not necessarily free.
Public individual issuer filings can be inspected manually, but publication
does not authorize bulk scraping or republishing licensed broker/exchange
data. The least-cost private next step is reviewed official company filings
in small batches, using existing authorized local closes and a versioned
peer-classification inventory. If full days/filing provenance, peer metrics
or required data rights remain unavailable, keep valuation UNKNOWN. A public
SaaS display or turnkey bulk corporate dataset requires a separately
licensed data source; no paid purchase is authorized.
