# Swing real-money readiness research protocol v1

**Status:** research only; no real orders, activation, recommendations, or guarantee. This protocol was designed before completion of the private five-year deep backfill, on source revision `bb24ca5`. It does not change Monday's independent ₹20,000 paper studies. Real-money readiness is a separate, later decision requiring independently verified evidence and explicit review.

## Why the original 70/30 replay is insufficient

The existing deep replay does separate warmup (252 observed sessions) and chronological development/holdout balances and does not queue trades before evaluation start. However, discontinuous resets and end-of-period marks should not be mistaken for held-through live execution. A single chronological split is not proof against overfitting; earlier experimentation, strategy/horizon comparisons, and selection on a current-qualified survivor list can contaminate retrospective holdout. A nominal five-year source span is not point-in-time membership. The frozen verified subset had 2,467 eligible identities all attempted, 737 qualified, 1,715 excluded and 15 unavailable at freeze. This is a dated source audit, not a statement that 737 have five-year complete histories; the deep cache can exclude more for missing sessions, revisions or corporate-action ambiguity. The CLI displays actual immutable cohort counts and status, not these counts as guarantees.

Bailey et al. show why investing-strategy selection can overfit even with simple holdouts and propose CSCV/PBO as a diagnostic. Bailey and López de Prado's Deflated Sharpe Ratio addresses multiple testing and non-normal returns. This project has already tried many variants; without complete trial history, do not claim a valid PBO/DSR computation or pristine holdout. SEBI's official studies document substantial retail losses in intraday cash equities and equity derivatives; these are different populations from Swing and are not estimates of this system's results.

Primary references:
- [Bailey, Borwein, López de Prado and Zhu, The Probability of Backtest Overfitting (2016/2017), journal DOI 10.21314/JCF.2016.322, UC repository](https://escholarship.org/uc/item/4w1110bb).
- [Bailey and López de Prado, The Deflated Sharpe Ratio (2014), authors' manuscript](https://ssrn.com/abstract=2460551).
- [SEBI, equity cash intraday study and press release, July 24, 2024](https://www.sebi.gov.in/media-and-notifications/press-releases/jul-2024/sebi-study-finds-that-7-out-of-10-individual-intraday-traders-in-equity-cash-segment-make-losses_84948.html).
- [SEBI, updated equity F&O study press release, September 23, 2024](https://www.sebi.gov.in/media-and-notifications/press-releases/sep-2024/updated-sebi-study-reveals-93-of-individual-traders-incurred-losses-in-equity-fando-between-fy22-and-fy24-aggregate-losses-exceed-1-8-lakh-crores-over-three-years_86906.html).

These sources motivate conservative controls, **not** the specific numerical gates below. Our gates are predeclared engineering/research criteria, not SEBI requirements, confidence intervals, or proof of future profitability.

## Locked protocol: no parameter optimization

1. Require immutable five-year cohort completion (`COMPLETE` or explicit `SUBSET_COMPLETE` opt-in), no pending/retry members, actual READY identities and exact common-calendar dates, finite valid OHLCV. Preserve frozen identity, audit counts, explicit unavailable status and source PARTIAL. Reject missing or invalid input; do not backfill or synthesize anything in this evaluator.
2. Lock canonical registry semantic SHA-256 and normalized source hashes for signal functions, historical engine, and indicators at bb24ca5. Run all ten enabled registered rules in original order, seven-session holding only, no ranking or automatic selection, original 0.5% / ₹100 risk, max five concurrent slots, max ₹4,000 per allocation, ₹20,000 independent cash per strategy and all original cost gates. No capital top-ups, increased risk, or post-results tuning. Record protocol and hashes in the result.
3. Use 252 sessions solely for causal indicator warmup; on the remaining five-year sessions choose earliest 70% as development, purge an eight-session embargo (seven holding + one next-open entry), then use remaining holdout. Both start flat with independent fixed cash. The embargo is idle (no trades or fitted labels); historical embargo observations may contribute to causal indicator warmup. No position carry, no borrowing future closes for entries. For the December 24, 2026 five-year window, 989 evaluation sessions split into 692 development, 8 embargo, 289 holdout sessions. An `END_OF_DATA` marked terminal liquidation is not a real rule exit: include its estimated P&L in all-trade metrics, but exclude it from natural sample counts. Record exact counts and distinguish the mark from an observed real execution.
4. For each period and strategy, run baseline historical next-open and stop model plus an independent execution re-run with 1.25× modeled all-leg fees and 20 bps per side (baseline 10 bps). The stress engine is a separate local namespace loaded from the same audited source and does not mutate the application engine. It re-evaluates sizing, fees, stops, cash, rejections and daily marked drawdown. These remain daily-bar estimates, not an order-book or fill replay at either cost model.
5. Severe 2× fee capacity check is separately reported analytically. The modeled ₹13.50 DP sell fee plus 18% GST becomes ₹31.86 at 2×, already greater than ₹25 (25% of the original ₹100 per-trade risk), before any other cost. Consequently the historical engine's unchanged fee gate would refuse every such entry. Do not loosen the sizing or fee cap to manufacture trades. The predeclared practicable stress threshold is 1.25×, not the structurally impossible 2× condition.
6. Measure regime sensitivity using the share of the frozen **survivor cohort** above its own trailing 200-session SMA at signal close: WEAK ≤35%; FAVORABLE ≥65%; MIXED otherwise. This is a labeled causal breadth proxy on the retrospectively selected subset, **not an independent Nifty index regime**. Require sufficient breadth universe and natural trade count per regime; never claim unrepresented regimes passed.

## Historical scorecard gates

All gates below must pass in both development and holdout, baseline and stressed, unless otherwise specified. A missing/nonfinite metric is a missing gate, not zero or success.

| Gate | Baseline | Practical stress |
|---|---|---|
| Natural rule-exit samples (excludes terminal mark) | ≥100 per period | ≥100 per period |
| After-cost net portfolio P&L, including terminal marks | >₹0 | >₹0 |
| After-cost net natural exits | >₹0 | >₹0 |
| After-cost profit factor on both all and natural exits | ≥1.30 | ≥1.10 |
| Mean net natural expectancy | >0 R | >0 R |
| Daily mark-to-market peak-to-trough drawdown | ≤10% | ≤15% |
| Date, holding boundary, math audit | Zero invalid entries; signal close then next-open; rule exits within seven-session horizon; terminal marks only period end | Same |
| Allocation/risk/fees and slots | ₹4,000 cap, ₹100 initial modeled risk, estimated costs ≤25% risk, peak opening/intraday occupancy ≤5 | Same, using stressed fee schedule |
| Observed entry/exit session liquidity | Fill size ≤0.1% actual daily volume on both sides; no claim about available intraday liquidity | Same |
| Reconciliation | Ledger count, P&L, declared evaluation boundary reconcile | Same |
| Regime evidence (baseline holdout only) | ≥30 complete identities for breadth; ≥20 natural exits in each WEAK/MIXED/FAVORABLE; no unclassified signals; each regime net >0 and finite PF ≥1.0 | Diagnostic regime counts shown |

Profit factor is positive net P&L summed over winning trades divided by absolute net P&L summed over losing trades. No loss denominator => indeterminate, not infinity/capped success. Natural win rate is descriptive; never target 70–80% by tuning away genuine losses. The portfolio uses whole fills and original slot/fee gates, not hypothetical raw signal counts. Stop losses, including gaps through stops, can exceed the initial modeled risk. The S04 time-only model imputes 2% initial risk per share, not an actual stop or loss guarantee. This cost/risk model has previously produced zero executable trades; leave that result honest.

Passing all historical gates earns only `HISTORICAL_SCREEN_PASS_ONLY` for that fixed rule. Any failed/missing gate is `FAILED_HISTORICAL_GATES`. Partial deep backfill, missing audited members, inconsistent counts, changed strategy/indicator/execution code or invalid calendar block evaluation. No ranking, promotion or live recommendation.

## Further evidence required before any separate live decision

- Repair survivorship and availability bias using licensed, historically point-in-time membership and delisting data or an independently designed prospective universe. Verify actual corporate actions (splits, bonuses, dividends), historical prices, intraday bid/ask/depth/gaps, brokerage/statutory charges and realistic execution. Daily volume is only a loose feasibility check. Commercial redistribution and regulatory obligations are separate. No new paid provider is authorized here.
- Keep a complete immutable record of all tested strategies, parameter variants, holding windows, universe choices, data corrections and rejected runs. Use preregistered chronological walk-forward or purged folds with embargo and selection entirely inside training; use CSCV/PBO and DSR only with a complete trial matrix and appropriate statistical assumptions. Do not reuse, optimize, rerank or claim a new independent holdout after inspecting its outcomes. The current historical evaluation is an evidence screen on a biased population.
- Complete separate prospective paper validation **after** freezing the exact code/config/universe policy and evaluation plan; at least 100 natural closed trades and 90 completed market sessions per strategy, positive after-cost net P&L / PF ≥1.30, daily MTM drawdown ≤10%, genuine timestamps/price and cash/fee reconciliation, no top-ups/daily resets, no undocumented missing/skipped orders, one rule version throughout. This is a minimum evidence threshold, not a statistically sufficient sample guarantee. A single week of paper activity is a smoke test only. Keep this fixed ₹20,000 paper study unchanged until its planned report.
- Separately review trade-operational reliability, timestamped provider/quote freshness, market-hours/holiday handling, kill switch, gap/tail risk, exposure and concentration, broker connectivity, exchange and regulatory requirements, data licenses, and individual suitability/risk/capital limits. Any live order workflow requires explicit user action and independent review. This scorecard never authorizes it.

The local scorecard always states `real_money_ready: false`, even if every retrospective screen passes, because point-in-time membership, multiple-testing audit, complete corporate-action/execution evidence, independent forward paper, and real-money review are unresolved.

## Private offline CLI

From the repo root with `backend` on PYTHONPATH:

```powershell
$env:PYTHONPATH="$PWD\backend"
python -m app.engine.swing_readiness --cache <private-subset-cache> --cohort <frozen-id> --verified-subset
```

Default is a read-only status/plan check. Only after all deep member statuses are terminal and source audit is intact, append `--evaluate` to execute all fixed baseline/stress runs. The CLI prints aggregate JSON only; does not contact brokers/provider APIs, write research or production databases, publish raw candles or modify paper studies. Save aggregate output privately if useful; no authorization for public upload. Do not run costly full evaluation during an active data worker if resources conflict. Synthetic tests verify partial data never enters computation and a positive historical screen cannot set real readiness.
