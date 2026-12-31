# India fundamentals coverage: 31 December 2026

## Current verified addition
The display-only, dated issuer evidence set now contains 13 exact symbols rather than 10. Added BAJFINANCE, FEDERALBNK and SUNPHARMA because they are in the current paper cohort; all six current paper holdings have a dated issuer filing available. This is not a live valuation feed or a trading input. No data was added to FundamentalSnapshot, no scores or estimated ratios were generated, and no live provider calls were needed by the application.

- [BAJFINANCE consolidated filing, 19 October 2026, p. 14](https://nsearchives.nseindia.com/corporate/BAJFINANCE_19102026172017_BMOutcome_19102026.pdf#page=14)
- [FEDERALBNK consolidated results, 16 October 2026, p. 11](https://www.federal.bank.in/documents/10180/0/FBL_BM%20Outcome_Q2_S.pdf#page=11)
- [SUNPHARMA press release, 30 October 2026, pp. 1 and 3](https://sunpharma.com/wp-content/uploads/2026/10/Press-Release-Sun-Pharma-Q2FY27-Financial-Result.pdf)

These published disclosures concern the September quarter and are separately dated from the 31 December review. The existing 10 records retain their original 30 December review dates. INR lakh ÷100 and INR million ÷10 where specified; EPS unchanged. Reported and adjusted Sun Pharma profits are separate. Missing current P/E/P/B, sector median and current ownership stay unavailable.

## Scalable lawful acquisition
NSE's [April 2025 circular](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/NSE_Circular_02042025_0.pdf), [XBRL taxonomies](https://betanseapi.nseindia.com/static/companies-listing/xbrl-information) and [integrated filing page](https://betanseapi.nseindia.com/companies-listing/corporate-integrated-filing) indicate machine-readable integrated filings, with an explicit CSV download control. [NSE terms](https://betanseapi.nseindia.com/static/nse-terms-of-use) prohibit systematic or automated website collection. Do not build a scraper, undocumented API client, or claim exchange redistribution rights. The private owner may use legitimate permitted exports or issuer-provided/authorized files for local research; any commercial reuse needs explicit rights review. No new paid source without approval.

Recommended sequence:
1. Import an authorized filing manifest offline. Map exact ISIN/exchange identity and filing timestamp, consolidated vs standalone, accounting taxonomy, fiscal period, currency/unit, restatement and publication date.
2. Parse approved local XBRL files offline; validate against the source statement and compare like periods without estimating missing fields or conflating bank, NBFC, insurance and industrial metrics. Record evidence and reject ambiguous or conflicting statements.
3. Store immutable source/version, verification and freshness per field; rate-limit and deduplicate refresh work. Use the existing read-only display path, never auto-promote into paper or live strategy filters.
4. Expand through the owner watchlist and existing paper cohort first, then eligible NSE universe, publish verified-vs-unavailable counts, and reconcile data licensing before any public SaaS expansion. All-stock verified coverage, current valuation, sector comparator methodology, and access to a suitable authorized acquisition source remain outstanding.

No automated NSE site fetching was added here. Do not label this 13-symbol evidence as full coverage.

## Local research usefulness
The cached research GET and deterministic opportunity dossier now expose these same local dated facts as a separate expandable issuer-evidence panel. It remains visible even when external AI is disabled or not yet analyzed; no quota is consumed, no provider is called, and these facts do not alter ratio checks, candidate scores, strategy gates, bull/bear classification, or paper/live execution. Other markets do not receive the Indian filing for a colliding symbol. The 13-symbol source set is still partial; a research status of NOT_ANALYZED remains accurate for external AI.
