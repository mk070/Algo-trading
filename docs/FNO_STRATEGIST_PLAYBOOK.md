# F&O Strategist Master — research-only playbook

Independent strategy research role for Indian NIFTY long-option paper trading.
Version: 2026-12-26. This is a **research specification**, not a recommendation,
live strategy configuration, promise of returns or instruction to place orders.

## 1. Mandate and frozen comparison

- Keep the Dec 28–Jan 1 active study unchanged: each strategy has its own ₹20,000
  paper starting capital, no reset or top-up; existing EMA50/20-bar breakout
  and 30-minute opening-range breakout (ORB) are the controls. Jan 2 review.
- Scope: NIFTY index, intraday completed 15-minute bars, simulated long CE or
  PE only. No broker orders, short options, futures leverage, paid data, or
  automatic activation of research candidates.
- 70–80% wins is an aspiration to investigate, never a guarantee or sole
  optimization objective. At 70% wins, ₹100 average winner and ₹300 average
  loser, expected P&L is −₹20/trade BEFORE costs. Seven wins in ten is weak
  evidence (approximate 95% Wilson interval 40–89%, assuming independent
  trials). Even 70/100 has an approximate interval 60–78%; dependence makes
  these optimistic. A strategy can win often yet have ruinous tail losses.
- SEBI's FY25–FY26 study reports 87.7% of individual equity-derivatives traders
  lost money in FY26. That is a population finding, not a personalized forecast.
- Do not change risk limits, timing, capital or active templates to manufacture
  more trades. No signal is preferable to an unexecutable or stale signal.

## 2. Evidence and data inventory

| Evidence | What it can establish | What it cannot |
|---|---|---|
| Upstox analytics token; actual active contract metadata, 15m candles, chain and bid/ask checked | Primary available underlying and current-contract history; contract identity and indicative depth | Future quote freshness, fill guarantee, complete expired option history |
| Angel One read-only quote/candle check | Independent underlying data cross-check, same contract identity | Replacement for an unavailable primary executable option quote |
| Dec 14–24, 2026 audit | NIFTY: 234 bars on each; near-ATM Jan 5 CE: 223 Upstox/171 Angel; corresponding PE: 234 each; January future: 234 each | Reliable backtest on a long history of expired option fills |
| Existing one-per-slot observation archive | Actual completed underlying OHLC, matched CE/PE contract observations, snapshot timestamps, depth, OI and provenance | Full option chain, complete intrabar path, full tick feed or held contract exit history |
| Actual paper event ledger | Observed quotes, recorded simulated entries/exits, reasons, fees | Actual broker executions or fill probabilities |
| Underlying-only historical replay | Rule mechanics, directional event frequency and subsequent *underlying* movements | Options returns, net P&L, slippage or realized win rate |
| NSE published EOD reports | Contract and end-of-day context | Intraday depth, executable prices or option paths |

Expired historical options candles have plan restrictions (Upstox documentation
identifies Plus access); do not assume account entitlements, scrape restricted
feeds, buy subscriptions, reconstruct missing premium history using an option
pricing formula, or substitute futures/index returns for options returns. No
interpolation of missing bid/ask. A Saturday response can have current server
timestamp yet an old last trade; check exchange calendar and relevant quote time.
A quote never establishes that an order would actually fill.

Use prospective primary observations to expand evidence: preserve exact contract
key, strike, expiry, lot/tick from current metadata, underlying bar close time,
source and quote timestamp, bid/ask and available size, observation status, and
strategy/version. Avoid collecting or publishing restricted market data beyond
applicable access and retention terms. Archive is currently one sample per
completed 15m slot; that is **not** sufficient to reconstruct a candidate's
fresh follow-up 60-second entry or held-contract exit. Candidate shadow evaluation
would require explicit same-contract entry/exit quote observations at the actual
evaluation times, under a separate approved design and bounded provider/storage
budget. Until then, classify candidates as directional hypotheses only. Existing
live study's event records remain distinct. Never backfill an invented old quote
or silently replace it with the nearest available quote.

## 3. Common execution specification for comparable future tests

Use the current project's paper engine as the reference, not a new execution
model. Confirm against the checked-out code/version whenever a new study starts.

- Only completed 15m index bars with timestamps ordered and unique; no partial
  bar or forward-looking daily high/low. Market holidays and closed sessions
  produce no entries. Use IST exchange session. Project deliberately stops
  earlier than the latest exchange schedule for some contracts: no new entry
  after 14:30, close cutoff 15:15, conservative regular observation window
  09:15–15:30. Exchange hours and expiry calendars are dynamic.
- Max one technical candidate per strategy/session, even if rejected; no
  retrigger after rejection to cherry-pick. Preserve rejected candidates.
- Long CE for bullish or long PE for bearish; use nearest ATM within 0.25%,
  expiry 7–21 calendar days away. Deterministically rank by strike distance,
  earliest expiry, strike and key **before** affordability. Never select a far
  OTM contract just because it is cheap. One whole lot only, dynamic lot/tick,
  ₹2,000 maximum full-premium-plus-estimated-cost amount AND enough remaining
  virtual cash. Record inability to afford rather than fractional lots.
- Require valid actual bid/ask, bid>0, ask>=bid, spread/mid<=3%, both visible
  side sizes, volume and OI at least one lot. Quote age <=20s, snapshot age <=60s
  per current code. Revalidate exact pending contract and affordability at a
  *later* fresh observed executable ask; never use signal-bar close directly.
  Current pending limit is 10 minutes; scheduler follow-up is bounded rather
  than a promise of latency. No fill when the pending observation is missing.
- Paper buy at adverse ask, sell at adverse bid, modeled 0.1% additional
  adverse slippage floored at one tick and adverse tick rounding. Current
  engine uses 25% observed-premium stop, 30-minute time exit and 15:15 close
  cutoff, on a fresh valid observed quote; an observed stop may gap far below
  its reference price and entire premium can be lost. Missing quote is
  unresolved/unpriced, not an invented stop fill. No simulated expiry exercise.
  These shared rules hold constant during comparing signal hypotheses.
- Model entry and exit brokerage (currently modeled ₹20/order), exchange,
  SEBI, IPFT, stamp duty, STT and GST on applicable components. Check
  current published charges each study; this is a model, not a contract note.
  Report actual engine costs, then stress additional slippage by one/two
  ticks and 2x the modeled slippage **without reselecting winners**.

## 4. Registered research candidates in replay

All five use the previous section's identical simulation/risk framework.
Observe only the first qualifying event per session. Freeze exact parameters
before evaluating evidence; cannot edit parameters halfway through a test.
Thresholds below are hypotheses, not proven edge or user trading instructions.

Common indicator convention: input is completed chronological NIFTY index
15m bars across sessions. ATR14 = arithmetic mean of latest 14 true ranges
(max of high−low, abs(high−prior close), abs(low−prior close)); use ATR at
the prior completed bar when evaluating a new bar and freeze it for any
multi-bar event. Require at least 100 valid historical bars for warmup.
EMA20/50 use standard alpha 2/(span+1) and SMA seed; do not use NIFTY spot
volume/VWAP when actual traded volume is not available. Do not resample
missing bars as zero-volume candles. Skip inconsistent or incomplete sessions.

### A. ORB retest (primary registered hypothesis)

Compare against the existing 30-minute ORB control. Opening range high H and
low L are from the two completed bars ending 09:30 and 09:45 IST. After
09:45 a completed close >H+0.10*ATR signals a provisional up-break. Within
the next two complete bars require abs(low−H)<=0.15*ATR and close>H
(a retest); invalidate if any intervening close is below H. On the very next
completed bar require close above that retest bar's high, otherwise expire the
pattern. Downside mirror: close<L−0.10*ATR, abs(high−L)<=0.15*ATR and
close<L, next close below retest low; invalidate closes above L.
Freeze ATR at the prior bar to provisional breakout. Never trigger before
the confirmation closes. Hypothesis: delayed retest rejects failed breaks,
but can miss clean impulsive trends and raises entry-lag/cost risk.

### B. EMA pullback/reclaim (exploratory hypothesis)

After 09:45, on the prior completed bar require EMA20>EMA50 and EMA50 above
its value four bars earlier. For the prior three completed bars require all
closes above their EMA50 and at least one low within 0.15*ATR of that
bar's EMA20 (ATR frozen from prior bar to confirmation). Candidate only if
current completed close is above both prior bar high and current EMA20
and EMA20 remains above EMA50. Downside mirror: EMA20<EMA50, falling EMA50,
all closes below their EMA50, at least one high within 0.15*ATR of its EMA20,
close below prior low and EMA20 while separation remains negative.
Hypothesis: trend continuation after pullback instead of chasing a raw
breakout; vulnerable to trend reversal, lag and range whipsaws.

### C. Failed ORB in compressed regime (exploratory hypothesis)

Same opening range. Before first provisional breach, require prior-completed
abs(EMA20−EMA50)<=0.5*ATR and H−L<=1.5*ATR. After 09:45, first completed bar
high>H+0.10*ATR yet closes within (L,H) is a potential upper failure;
the *next* completed close must be lower than the failure bar's close and
still inside range for bearish candidate; otherwise expire. Mirror for lower
failure: low<L−0.10*ATR, close inside, next close higher and inside. If a bar
breaches both sides, reject ambiguous pattern. Freeze ATR before breach;
never act on intrabar lookahead. Hypothesis: failed break may revert in
compressed/choppy conditions; risk of countertrend acceleration on strong
trend days. Bearish mapping is long PE, not uncovered option selling.

### D. Morning trend breakout (TREND_ORB_V1, exploratory, Jan 1 2027)

Test whether filtering weak breaks and late chases improves net expectancy
versus CONTROL_ORB. Consume the first close outside the 30-minute range,
through 11:30 IST inclusive. Require extension of 0.15 to 0.80 prior ATR14,
prior EMA20 above EMA50 and EMA50 rising over four bars, positive body and
close in the top quarter. Mirror for downside. No retry. These thresholds
are unvalidated. Include D in multiple testing corrections. Earlier smoke
results exclude D.

### E. Opening range by regime (REGIME_ORB_V1, exploratory, Jan 1 2027)

At 09:45 IST freeze the signed change over 12 close-to-close steps divided
by the sum of absolute changes over those steps, including the overnight
gap. Zero travel gives no trade. Absolute efficiency at least 0.40 needs
EMA20/50 alignment and four-bar EMA50 slope matching the sign. At most
0.20 means range. Skip the middle and contradictory trends.

Use only the first high or low outside the opening range by more than
0.10 prior ATR14. Freeze that ATR. Reject two-sided breaches. In trend,
require an aligned close more than 0.10 and at most 0.80 ATR beyond the edge.
The next close must clear the breach bar extreme, remain within 1.50 ATR of
the edge and agree with EMA20 and EMA alignment. In range, require opening
width at most 1.50 ATR and a breach close strictly inside. The next close
must stay inside and reverse more than 0.10 ATR from the breach close.
Confirm by 12:30 inclusive. No retries. Include E in multiplicity correction.
See the [two-window review](FNO_WINDOW_REVIEW.md) for evidence limits.

## 5. Scientific protocol and promotion gate

1. Register research ID, hypothesis, exact feature/parameter definition, source
   and allowed data, unchanged risk and cost model, seed, commit, pre-declared
   splits, missing-data policy, sample/acceptance targets, and one primary
   comparison. Keep a ledger of **all** tested variants, including failures.
2. Validate timestamp/contract/holiday correctness and no future leakage with
   unit fixtures (explicitly test-only, never production prices), real
   underlying historical replay, indicator warmup, missing bars, upward/downward
   mirrors, incomplete retest, both-side breach, stale quotes, one-candidate
   invariant, affordable/unaffordable full lots, delayed expiry, no duplicate
   fills, restart persistence and 15:15 cutoff. Test 25 Dec holiday as no trade.
3. On underlying history alone before option capture, compare candidate and
   controls on identical sessions. Report candidates, regime-specific counts,
   directional hit at the fixed next two *completed* bars (close relative to
   trigger close; no option-P&L implication), directional false positives
   (wrong sign or no favorable close at that horizon), and missing outcomes.
   Report next-bar delays and adverse underlying excursion separately. Never
   use these outcomes to select that same day's event.
4. For future actual quote capture, freeze rules in advance and compare shadow
   records against controls at paired eligible sessions, including all cash/no
   trade opportunities. No implicit additional data calls in active study.
   Measure data coverage, execution rejection rates and reasons separately from
   candidate frequency; report no-trade and unresolved quote gaps, not just fills.
5. If enough historical **real options quote** evidence later exists, split
   chronologically by whole sessions 60% development/20% validation/20% untouched
   holdout; remove boundary-spanning observations and prohibit tuned parameters
   from seeing holdout. Prefer additional prospective locked OOS weeks once
   candidate frozen. A/B/C remain separate IDs; A is primary, B/C exploratory
   and any additional tests require explicit multiplicity control (e.g. Holm).
   Do not select the best of many trials and report its naïve confidence interval.
6. Candidate readiness requires at minimum 150 completed independent-session
   out-of-sample paper trades per candidate plus sufficient covered regimes;
   one signal per day means likely many months, not one week. Measure after
   charges/slippage net mean and median, payoff ratio, profit factor, annualized
   results only for sufficient coverage, full equity/drawdown including open
   risk, worst session, losses in a row, count of unresolved entries/exits and
   opportunity/rejection rates. Compute 95% week/session block-bootstrap
   confidence intervals rather than treating correlated trades as independent.
7. Pre-register aspirational gates: positive net expectancy with lower 95%
   bootstrap bound >0, profit factor >=1.3, max drawdown <=20% of each starting
   ₹20k, stability across chronological halves and trend/range × volatility
   regimes (classify from lagged observations, not future prices), survival of
   conservative fee/slippage stress, no unresolved risk accounting, and no
   risk-limit violations. Compare matched sessions to both controls and cash;
   win rate and interval shown, 70–80% aspirational only. Small samples or
   insufficient regimes = inconclusive, not promotion. Stop/defer an
   implementation with faulty data or accounting; never paper over gaps.
8. Only after independent review, complete risk accounting and explicit owner
   approval for a future paper study may a new strategy be enabled; this does
   not imply real-money suitability. Weekly user review of current frozen
   study is separate from this longer research program.

## 6. Reusable strategist weekly checklist

- Refresh NSE holiday/session and derivative contract specs, broker account
  access/limits, quote timestamps, charges and archive coverage. Use official
  references, list date retrieved, verify provider data against actual responses.
- Read engine, strategy rules, archive, scheduler, active configuration and
  study status; never mutate the frozen study. Compare observed behavior to
  registered specification; record deviations as a new version requiring review.
- Review official material/primary papers first, then community hypotheses.
  Record each proposed idea and its market, date, execution assumptions and
  applicability; reject unsupported marketing claims or guru win percentages.
- Reconcile daily actual paper records against opening capital, cash, held
  cost, reserved pending capital, closed net P&L and mark-to-market (flag
  unpriced holdings); use full inventory, no daily deposits/reset. Distinguish
  hypothetical underlying directional statistics from executed paper P&L.
- Report with as-of timezone, source provenance, strategy/version, sample
  dates, eligible sessions, technical candidates, no-trades and reasons,
  actual paper fills/exits, realized and open P&L separately, charges,
  net expectancy, drawdown, payoff, win-rate interval, stress and data gaps.
  If no eligible trade exists, say so; alerts must never send invented signals.
- Independent reviewer checks reproducibility, leakage, sample adequacy and
  rejection/missing data accounting before any recommendation to run another
  **paper** test.

## 7. References and source hierarchy

Primary source checks on 2026-12-26 (docs may change):

- [SEBI FY25–FY26 derivatives profitability study](https://www.sebi.gov.in/reports-and-statistics/research/aug-2026/study-profitability-of-individual-traders-in-the-equity-derivatives-segment-fy25-fy26-_103835.html) — context/risk, not an estimate for a specific person.
- [NSE contract specifications](https://betanseapi.nseindia.com/static/products-services/equity-derivatives-contract-specifications), [CAS 2.0 FAQ](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf), [derivatives reports](https://www.nseindia.com/all-reports-derivatives) — dynamic contracts/timing and EOD context, not intraday executable option premiums.
- [Upstox analytics token](https://upstox.com/developer/api-documentation/analytics-token/), [historical candles V3](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/), [expired candle access](https://upstox.com/developer/api-documentation/get-expired-historical-candle-data/), [full market quote](https://upstox.com/developer/api-documentation/get-full-market-quote-v3/), [rate limits](https://upstox.com/developer/api-documentation/rate-limiting/), [API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/), [charges](https://upstox.com/brokerage-charges/) — read-only data and provider constraints. Check actual entitlement and data quality; no claim that all expired history is free.
- [Angel One SmartAPI market data](https://smartapi.angelone.in/docs/MarketData) — secondary verification.
- Holmberg, Lönnbark & Lundström, [opening range breakout research](https://doi.org/10.1016/j.frl.2012.09.001) — crude-oil futures evidence motivates investigation, not validation of NIFTY options or proposed exact parameters.
- Gao et al., [Market intraday momentum](https://doi.org/10.1016/j.jfineco.2018.05.009) — ETF intraday momentum evidence motivates a trend hypothesis, not direct validation of Indian derivatives.
- Bailey et al., [Probability of Backtest Overfitting](https://doi.org/10.21314/JCF.2016.322) — methodology on risks of multiple backtests/selection.

Community ideas inspected (hypothesis sources ONLY; no audited performance or
endorsement; don't copy restricted content or import unknown code):

- [IndiaAlgoTrading NIFTY breakout discussion](https://www.reddit.com/r/IndiaAlgoTrading/comments/1tuvvqq/looking_for_feedback_on_a_intraday_nifty_breakout/) — separating index signal from options execution/friction.
- [Indian intraday algos discussion](https://www.reddit.com/r/IndiaAlgoTrading/comments/1x8w5bo/hitting_a_brick_wall_with_indian_intraday_algos/) — practical cautions around ORB/VWAP/gap-fade ideas and friction.
- [Community ORB backtester](https://github.com/rajneesh1997/nifty_backtest) and [cost-aware research lab](https://github.com/builditwithgk/dhan-nifty-algo-trading-lab) — existing project research references for experiment and cost-accounting ideas only; no claim that their code or profits were independently validated.
- Local project evidence: [initial F&O research audit](FNO_PAPER_RESEARCH.md),
  backend/app/fno/strategy_rules.py, backend/app/fno/engine.py,
  backend/app/fno/archive.py, backend/app/fno/service.py. The actual code and
  live provider evidence take priority over any community hypothesis.

**Original outcome:** three candidate drafts and reproducible research protocol.
No newly measured profitability or win-rate result. Frozen weekly paper study
continues unchanged.

## Historical fine-tuning (research only)

Strategy Lab offers a **Fine-tune** draft on each configured EMA/ORB rule and all five research candidates. Drafts have no paper account, cannot activate, and do not consume any configured strategy capacity. Compare the baseline revision and bounded parameters on the same verified completed NIFTY 15-minute sessions. Each draft has a content hash and exact baseline and draft parameters.

Backtests support up to 90 calendar days of direction-only evaluation. Upstox V3 history is acquired in disjoint chunks of at most 30 calendar days, with at most four requests including a ten-day warm-up. On a provider error, no additional chunks are fetched; missing or incomplete sessions and their subsequent warm-up are explicitly excluded. The read-only comparison may still show verified earlier sessions.

Direction hit rate based on index candles is not option win rate. The only available simulated premium P&L uses exact contemporaneous archived quotes, matching expiry/strike/instrument and actual executable bid/ask; missing expired option data remains absent. Drafts are exploratory and are not approved for forward-paper promotion or live execution.
