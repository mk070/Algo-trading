# India swing research — forward paper evidence
**Scope:** NSE equities only, experimental signals, independent INR 20,000 virtual per strategy. Never place broker orders. No US research or automatic promotion.

## Evidence as of December 26, 2026
All 10 fixed registry strategies were evaluated on the frozen local NSE universe at INR 20,000, 7-session holds, whole shares, delivery fees and slippage, using the same chronological windows (2023–24, 2025, January–November 5 2026). Nine executable strategies lost net in each window; RSI(2) dip (S04) generated zero eligible fills under the cost-to-risk gate. The sample uses a survivor-biased frozen universe and mixed historic price bases; do not interpret it as pristine out-of-sample evidence or an investment recommendation.

Monday comparison: S01 trend pullback; S02 Donchian breakout; S03 55-day breakout control; S05 three-down-closes. INR 20,000 independently each, 7-session target, 0.5% risk and maximum five positions. Experimental paper only. All future strategy changes create a new frozen comparison rather than editing recorded results.

Lower-turnover hypotheses (exploratory already-consumed periods, no retuning):

| Hypothesis | 2023–24 | 2025 | 2026 to Nov 5 |
|---|---:|---:|---:|
| Monthly 12-1 momentum | +15.24% | -4.46% | -1.13% |
| Weekly breakout | +16.31% | +1.58% | -3.91% |
| Weekly 52-week proximity + liquidity | -2.32% | -5.72% | -0.51%* |
| Risk-adjusted 6/12-month momentum | +2.42% | -0.38% | 0.00% (no fills) |

*Unresolved historical price-basis changes, notably VEDL, can invalidate drawdown and P&L. The existing dataset includes 68 zero-volume Jan 15, 2026 holiday rows and extreme mixed basis jumps in TECHM, TRENT, VEDL. Preserve raw storage, exclude untradeable observations and quarantine unresolved series. No strategy qualifies for promotion. Future research may freeze weekly breakout and monthly momentum as distinct comparisons rather than tuning the consumed history.

## Prospective evaluation
Freeze definitions, universe, version, fees, capital and portfolio controls before observation. Record next-eligible actual simulated opens, whole shares, fees, rejected signals and no-trade sessions. Compare cash and NIFTYBEES, track trade count, expectancy, profit factor, drawdown, sample uncertainty, and signal/price availability. Test prospective changes separately; target sufficient independent observations (e.g., 100 closed trades, positive net expectancy, PF >= 1.3, predefined drawdown limit) before considering validation. Low frequency may require years; a few profitable weeks are insufficient.

## Research sources
Primary / methodology:
- [Chui et al., Indian stock liquidity and momentum, 2023](https://doi.org/10.1016/j.pacfin.2023.102193)
- [NSE's Nifty200 Momentum 30 methodology](https://niftyindices.com/indices/equity/strategy-indices/nifty200-momentum-30-index-static)
- [IIM Ahmedabad India factor data](https://web.iima.ac.in/~iffm/Indian-Fama-French-Momentum/)
- [Broker's current charges](https://zerodha.com/charges) — verify when simulating; version historical assumptions.
- [NSE notice for Jan 15, 2026 holiday](https://archives.nseindia.com/content/circulars/CMTR72260.pdf)

Public ideas, not evidence of an edge:
- [Reddit weekly relative-strength discussion](https://www.reddit.com/r/IndianStreetBets/comments/1s559cm)
- [Medium momentum portfolio example](https://factorlab.medium.com/constructing-a-simple-momentum-portfolio-using-past-returns-1864cb6ca35f)
- [Motilal Oswal YouTube stage-two checklist](https://www.youtube.com/watch?v=gFXDoz22j6k)
- [Open-source breakout scanner](https://github.com/KTS-o7/open-breakout-scanner)

## December 26 evidence review
The [NSE Momentum30 official methodology](https://www.niftyindices.com/indices/equity/strategy-indices/nifty200-momentum-30) uses risk-adjusted six- and twelve-month momentum and semiannual rebalancing. That and [Chui et al. 2023](https://doi.org/10.1016/j.pacfin.2023.102193) do not validate this project's seven-session swing hypotheses. Keep the four already active paper comparisons fixed at INR 20,000 per strategy. Prior net-negative chronological tests outweigh generic momentum claims; no promotion to a money-making or live-order strategy. Additional variants require prospective, preregistered evaluation with realistic costs and sufficient independent observations.
