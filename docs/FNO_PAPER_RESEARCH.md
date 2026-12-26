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
