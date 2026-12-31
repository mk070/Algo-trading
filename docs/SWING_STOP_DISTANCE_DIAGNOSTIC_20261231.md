# Swing stop-distance audit - 31 Dec 2026

**Research-only; no active-study changes.** The executed 4- and 7-session models are not guaranteed holds: stop can close earlier. Every S01-S10 strategy except S04 uses actual modeled next-session fill minus the strategy's ATR multiplier x the signal-day daily ATR14. Registry descriptions suggesting prior channel low, prior day low, swing low and intraday NR7 buy-stop are not executable behavior. S04 has only a time exit. No fixed profit target is implemented in these rules. A target reference displayed elsewhere is not an execution target. Registry S03 minimum history says 110 bars but SMA200 needs at least 200 bars.

## Bounded retrospective diagnostic

Same immutable 533-name survivor subset and 252-session warmup as SWING_STRATEGY_KNOWLEDGE_BASE.md; cohort 041d2c10332e9212b051eabd7384db14b1fb9b75bf3766e02aa9bfc2277d375d. Development only: 29 Dec 2022–13 Oct 2025 (692 sessions, 944 bars including warmup). Existing 2025–26 holdout is consumed and was not reused for new contrasts. Engines, registry and cache byte hash verified; seven-session baselines exactly reconcile prior readiness report. No provider calls, database writes or new paid data. Frozen fee model, 10 bps each leg, INR 20,000 capital, 0.5% risk, five positions. A single wider contrast (+0.5 ATR) for the seven-session variants was chosen before executing the 12 replays. None of these contrasts is independent validation, optimization or a selection rule.

| Rule | 7d ATR | 7d natural exits | 7d stop % median (p10–p90) | Stops / first 2 sessions | 7d portfolio net | 4d portfolio net | Wider 7d ATR / net | Wider first 2 stops |
|---|---:|---:|---|---|---:|---:|---|---:|
| S01 | 1.5 | 381 | 5.34 (3.63–7.72) | 123 / 37 | -4562.62 | -11724.41 | 2.0 / -4399.93 | 15 |
| S02 | 1.5 | 501 | 5.45 (3.64–7.39) | 223 / 90 | -6038.15 | -15031.80 | 2.0 / -3705.27 | 33 |
| S03 | 2.0 | 428 | 7.07 (4.46–10.16) | 122 / 33 | -3460.09 | -6623.10 | 2.5 / -4057.45 | 15 |
| S05 | 1.5 | 448 | 5.63 (3.62–8.36) | 130 / 40 | -1754.03 | -9171.86 | 2.0 / -5113.53 | 23 |

Portfolio net includes terminal valuation marks. Stops/early counts exclude terminal marks; first two sessions counted by actual common market session indices (entry or next session). Modeled daily OHLC outcomes, not tick-level fills. The seven-session median actual initial risk was INR 92.57–94.13; distance in percent was not uniformly tight. Wider stops reduced early-stop counts partly by admitting different/fewer trades. All four wider variants lost money, S03/S05 deteriorated, and none cleared readiness. Do not widen active stops or change defaults.

| 7d baseline | Natural gross | Natural costs | Natural net | PF natural | Marked drawdown |
|---|---:|---:|---:|---:|---:|---:|
| S01 | 2953.73 | 7596.69 | -4642.91 | 0.750 | 26.92% |
| S02 | 3734.29 | 10000.34 | -6266.22 | 0.787 | 37.02% |
| S03 | 4751.78 | 8140.03 | -3388.36 | 0.822 | 26.55% |
| S05 | 7278.64 | 8858.06 | -1579.57 | 0.921 | 21.73% |

Fees overwhelmed gross gains even with seven sessions. Widening lowers allowable whole-share quantity; for high prices or wide stops no affordable share fits the INR 100 price-risk budget. Frozen flat sell DP fee plus other charges and fees <=25% of initial risk are structural constraints, not a reason to raise risk or weaken the fee gate. Some early stop events later saw price return above entry by planned final close (8/37 S01, 17/89 with follow-up S02, 6/33 S03, 10/40 S05). This is a descriptive hindsight check only, not an achievable alternate fill. Most early exits did not meet even that simple recovery check.

## References and proposed research sequence

* [Kaminski and Lo, MIT repository](https://dspace.mit.edu/entities/publication/bb69ca4b-0cdc-487f-831d-63b2e84fafee): stop effects depend on the return-generating process; index-futures/portfolio evidence is not a 4–7 session NSE stock rule.
* [Fidelity ATR education](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/atr): ATR is a volatility measure; use it to reason about normalized distance, not as a predictor or loss cap.
* [Chui et al., Indian BSE momentum/reversal and liquidity study](https://researcher.manipal.edu/p/en/research-outputs/momentum-reversals-and-liquidity-indian-evidence): supports stratification by liquidity, not copying a monthly return into a 4–7 day delivery strategy.
* [Zerodha published current charges](https://www.zerodha.com/charges/): delivery zero brokerage does not eliminate statutory charges. Posted DP INR 15.34 including GST differs from frozen INR 15.93; reconcile broker/account fee evidence before a new freeze.
* [QuantConnect LEAN fill model](https://github.com/QuantConnect/Lean/blob/master/Common/Orders/Fills/FillModel.cs): architecture reference for no same-bar/stale entry data and gap-aware execution, not a strategy source to copy. Review applicable license before reuse; none imported.
* [AQR long-horizon trend evidence](https://www.aqr.com/Insights/Research/Journal-Article/Time-Series-Momentum): longer horizons and different instruments; no claim of four-to-seven-day NSE profitability.

Recommended versioned work: finish documented paper window unchanged; repair semantic/UX labels and causal setup lineage, not hidden rule changes; before independent prospective windows preregister a structure-aware stop (signal-day confirmed pivot/low plus ATR buffer; exact prior-only definition, no retrospective pivot confirmation), liquidity/price impact gate and pre-entry risk feasibility; compare fixed 4/7-session outcomes with original and a no-signal/random-entry matched control under identical costs and exposure; validate net expectancy, sample, drawdown, gaps, costs and walk-forward stability against existing protocol, not simply win rate or stop-hit reduction. Do not optimize on consumed holdout. Existing evidence is negative and does not justify activating any new variant. Live observation requires actual-time quotes and market-session evidence; do not infer executable stop prices from OHLC. Real money remains OFF.

## Reproduce

Use named private immutable cache; do not redistribute candles. Load 533 READY rows, decompress candle JSON, filter only dates <= 2025-10-13, confirm common 944 dates (252 warmup + 692 development), enrich exactly once with production add_all_indicators, verify registry and engine hashes from app.engine.swing_readiness. For each S01/S02/S03/S05, run app.lab.engine.run_single_strategy_backtest with original parameters for 7 and 4 sessions, and a copied parameter set with stop_atr_mult += 0.5 for 7 sessions. Evaluation start 2022-12-29, capital=20000, risk_pct=0.5, max_positions=5. Group natural LabTradeRecord rows, (entry_price - stop_price) / entry_price * 100, stop reasons STOP_HIT/GAP_THROUGH_STOP, early indices as above, net costs and P&L from unmodified engine. Verify before/after file hash and seven-day baseline report values.
