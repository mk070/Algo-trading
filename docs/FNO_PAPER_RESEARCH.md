# India F&O research — personal intraday paper signals
**Scope:** only NIFTY index options; private authenticated data and Telegram to the owner. No broker order API, no naked shorts, futures leverage or paid data. INR 20,000 independent virtual per strategy. Prefer intraday paper observation as the owner is a beginner; 2–3-session holding is a separate future comparator, not an assumed edge.

## Premium and practical limits
Premium is quoted per unit; a whole lot costs premium x current exchange lot size plus fees. At INR 100 and an illustrative actual observed lot size of 65, one lot costs INR 6,500 before fees; selling at INR 110 would yield INR 650 gross, before charges. The full premium can be lost. Direction, implied volatility, time decay and liquidity affect results. Intraday avoids overnight exposure only if the position actually exits; overnight holding adds gap risk and more time decay but may require fewer trades. A stop cannot guarantee maximum loss below premium paid. Do not buy far-OTM merely to meet the budget.

## Predeclared experimental hypotheses
1. Opening-range breakout: freeze first 30 minutes, use later completed 15-minute close beyond range.
2. Trend-aligned breakout: 20 completed 15-minute bar breakout with 50 EMA direction.

Full-lot long CE/PE only; dynamic contract and lot size; near ATM and 7–21 days to expiry. Require real fresh timestamped bid/ask, depth, liquidity and acceptable spread, affordable worst-case premium + fee budget (initial INR 2,000), genuine observed next quote for a paper fill, conservative bid/ask/slippage/fees, no leverage. Predeclare time/exit controls, no fabricated close on unavailable data. No eligible contract or no signal is a valid result; stale/unavailable data is a distinct failure. No historical live-profit claim.

## Verified data feasibility
Actual two-provider audit, Dec 14–24, 2026 (same active contracts, read-only):

| 15-minute history | Upstox | Angel One |
|---|---:|---:|
| NIFTY index | 234 | 234 |
| Active Jan 5 2027 near-ATM call | 223 | 171 |
| Active Jan 5 2027 near-ATM put | 234 | 234 |
| Active Jan 2027 NIFTY future | 234 | 234 |

Both quote endpoints returned depth, volume, OI and timestamp fields. Upstox feed timestamp on Saturday was Dec 26 while last trade timestamp was Dec 24; neither represents a current executable order. Angel One login and NFO read-only data succeeded, while NFO trading entitlement was not confirmed in the account profile. No trading entitlement is needed for this private read-only paper research. Active candles are sufficient for the proposed technical indicators; fewer call candles reflect missing intervals/volume and must not be manufactured. Expired historical options remain unavailable in verified free access and cannot support full intraday historical profitability claims. [Angel One historical and market data](https://smartapi.angelone.in/docs/MarketData) and [Angel One expired data limitation](https://smartapi.angelone.in/smartapi/forum/topic/4012/release-note-free-historical-data-access-for-indices-nse-nfo-bse-bfo-mcx-and-cds-with-smartapi/16?lang=en-GB). [NSE daily contract-wise data](https://www.nseindia.com/all-reports-derivatives) can support EOD research but is not a substitute for prior intraday bid/ask history.

On Dec 26, 2026, actual read-only Upstox GETs for option contracts, chain, full quote, NFO market status and 15-minute underlying history returned HTTP 200. Saturday NFO status was NORMAL_CLOSE, not a signal. Contract metadata observed NIFTY lot size 65 and tick INR 0.05; always read live metadata, never hardcode. Upstox's free analytics token supports private market research but expired F&O historical candles may require Plus. Never substitute fabricated historical option premium or bid/ask fills. Prospectively collect market-open paper observations and be explicit that historically untested options strategies are hypotheses.

Evaluate actual coverage, accepted/rejected signal counts, whole-lot affordability, timestamp freshness, simulated net P&L after all fees, drawdown and uncertainty. Use honest no-trade days; keep changes frozen, separately version any comparator and do not promote on tiny samples. Free GitHub Actions/Render may be delayed and are **not** suitable for guaranteed latency-sensitive execution.
SEBI's FY26 study reports 87.7% of individual F&O traders lost money net; options account for 92% of aggregate individual losses. Paper testing, not a profit promise.

## Primary and educational sources
- [SEBI FY25–FY26 individual derivatives profitability study](https://www.sebi.gov.in/reports-and-statistics/research/aug-2026/study-profitability-of-individual-traders-in-the-equity-derivatives-segment-fy25-fy26-_103835.html)
- [NSE NIFTY F&O contract details](https://betanseapi.nseindia.com/static/products-services/equity-derivatives-nifty50)
- [NSE derivative reports](https://www.nseindia.com/all-reports-derivatives)
- [Upstox Analytics Token](https://upstox.com/developer/api-documentation/analytics-token/)
- [Option chain](https://upstox.com/developer/api-documentation/get-pc-option-chain/) and [full quote V3](https://upstox.com/developer/api-documentation/get-full-market-quote-v3/)
- [Upstox API plan/rate limits](https://upstox.com/developer/api-documentation/rate-limiting/) and [brokerage schedule](https://upstox.com/brokerage-charges/)
- [Upstox private-use data policy](https://upstox.com/developer/api-documentation/api-usage-policy/) — keep data private; no redistribution.
- [Zerodha options premium](https://support.zerodha.com/category/account-opening/glossary/futures-and-options/articles/what-is-option-premium) and [theta](https://support.zerodha.com/category/account-opening/glossary/futures-and-options/articles/what-is-theta)

Public ideas/engineering references only, not evidence of profit:
- [NIFTY ORB open-source backtester](https://github.com/rajneesh1997/nifty_backtest)
- [Open-source cost-aware research lab](https://github.com/builditwithgk/dhan-nifty-algo-trading-lab)
- [Reddit slippage discussion](https://www.reddit.com/r/IndiaAlgoTrading/comments/1sdwa4o)
- [Reddit breakout research discussion](https://www.reddit.com/r/IndiaAlgoTrading/comments/1tuvvqq/looking_for_feedback_on_a_intraday_nifty_breakout/)
- [Medium opening-range breakout experiment](https://medium.com/%40help_55043/i-backtested-niftys-most-popular-intraday-strategy-on-806-trades-only-1-in-4-made-money-c2b82e367868)
- [YouTube Zerodha Varsity theta](https://www.youtube.com/watch?v=fDLJlU8OdP8) and [option Greeks](https://www.youtube.com/watch?v=0EutlIjlhCM)

## Strategy editor and prospective evidence (December 26, 2026)
Two configurable, separately versioned rule families are sufficient for the first prospective paper cohort. Editable lookback/EMA and opening-range bars are hypotheses, not optimization or a promise of profitability. Freeze a variant before observation; record revision, completed candle, timestamp, actual contract metadata, executable bid/ask and depth, observed next quote, costs, rejected and missing-data reasons. Never infer a historical option execution from the underlying index candles. Compare cash/no-trade, net expectancy, profit factor, drawdown and count; small samples remain inconclusive. Pausing or editing must preserve old paper evidence. Actual NIFTY December 24 replay demonstrated four underlying technical triggers only, not historical option P&L. December 25 had no trading session.

- [Peer-reviewed opening-range breakout study](https://doi.org/10.1016/j.frl.2012.09.001) supports testing the hypothesis, not proven Indian options alpha.
- [Indian ORB author research](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=5198458) has broader-data, fee and significance limitations.
- [NSE CAS 2.0 circular effective December 7, 2026](https://nsearchives.nseindia.com/content/circulars/CMTR77754.pdf) and [exchange FAQ](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf): non-expiring equity derivatives generally trade until 15:45 IST, versus 15:30 for expiring contracts. The module retains an intentional conservative 09:15–15:30 strategy observation window with earlier exit cutoff; it is not the universal exchange close.
- [Upstox expired historical candle API](https://upstox.com/developer/api-documentation/get-expired-historical-candle-data/) requires Plus for expired instruments; do not manufacture historical fills or pay for a tier without owner approval.

## Pending paper fill cadence
The ordinary 15-minute workflow interval exceeds the ten-minute pending-signal lifetime. An eligible, persisted paper signal now permits one conditional later-quote observation after a 60-second wait in the same workflow. The runner checks the same pending signal identity and original expiry through the authenticated read-only status route, and does not blindly retry an ambiguous POST. No extra evaluation is made for absent, expired, closed-session, disabled, rejected or already resolved signals. The server still requires a genuinely newer, fresh executable quote, the same contract and risk cap. A failed/missing/stale follow-up means no invented fill; free scheduling remains best-effort. Historical replay and manual preflight never invoke the follow-up.
