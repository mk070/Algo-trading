# NSE swing paper data quality (2026-12-24 snapshot)

Read-only aggregate inspection of the frozen 70-stock NSE universe, 600-day window, found 28,144 rows. 68 zero-volume rows occurred on the 15 January 2026 election closure. Removing them leaves 28,076 positive-volume rows. Three otherwise fresh tickers must be quarantined: TECHM, TRENT, VEDL. TATAMOTORS was stale. 66 symbols remain fresh with sufficient history.

| Symbol | Unresolved adjacent positive-volume close changes |
|---|---|
| TECHM | 2025-11-17 -49.53%, Yahoo to Upstox |
| TRENT | 2025-11-17 -33.13%, Yahoo to Upstox |
| VEDL | 2025-10-06 +167.14%, AngelOne to Yahoo; 2026-02-01 -64.03%, Yahoo to AngelOne; 2026-02-02 +169.47%, reverse; 2026-04-30 -64.90%, actual corporate action |

The first discontinuities precede corporate actions; they are consistent with mixed retrospective price scales, not evidence of market returns. Actual corporate-action changes also need share/entitlement accounting. Recorded raw/adjusted OHLC within this window had no material mismatches, but equality does not prove executable historical prices. No SQL rows are edited, deleted or rescaled. The loader discards nontradeable/invalid rows, screens for unresolved adjacent price jumps above +50% or below -33%, and rejects incomplete or unequal split-adjusted OHLC basis rather than inventing fills. Quarantined symbols and row counts are logged; current study evaluations preserve held/pending/traded records instead of silently replaying an incomplete universe. Existing historical study results are not proof of profitability; the fixed universe is subject to survivorship bias. Reconcile with primary unadjusted price and corporate-action records before re-admitting the symbols.

Official sources:
- 2026 NSE holidays: https://archives.nseindia.com/content/circulars/CMTR71775.pdf
- 15 Jan closure: https://archives.nseindia.com/content/circulars/CMTR72260.pdf
- 1 Feb 2026 budget session: https://nsearchives.nseindia.com/content/circulars/CMTR72349.pdf
- 2026 Muhurat times (including final CAS match): https://nsearchives.nseindia.com/content/circulars/CMTR76941.pdf
- 2027 holidays and announced Muhurat date, timing not yet published: https://nsearchives.nseindia.com/content/circulars/CMTR78111.pdf
- 2025 Budget and Muhurat: https://nsearchives.nseindia.com/content/circulars/CMTR65729.pdf and https://nsearchives.nseindia.com/content/circulars/CMTR70319.pdf
- TECHM bonus: https://insights.techmahindra.com/investors/intimation-record-date-issue-of-bonus-equity-shares.pdf
- TRENT bonus: https://nsearchives.nseindia.com/corporate/TRENT_06052026162245_SE-intimation-Revised-Record-date-Corrigendum.pdf
- VEDL demerger: https://nsearchives.nseindia.com/corporate/VEDL_16052026123241_VEDLSEIntimationCostofApportionmentsigned.pdf and https://nsearchives.nseindia.com/content/circulars/CMTR73856.pdf

Paper-only evaluation; this does not establish profitable strategies or validate live brokerage execution.
