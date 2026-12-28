# F&O private evidence scorecard and manual readiness

Research policy, reviewed December 27, 2026. This is an offline evidence audit, not investment advice, a trade instruction, a profit guarantee, or permission to enable a strategy or send an order. No provider requests, additional subscriptions, database schema changes or real execution are involved. The current December 28–January 1 paper study remains untouched: two existing controls, independently fixed ₹20,000 accounts, no top-up/reset, ₹2,000 maximum modeled full-premium-and-fee exposure per entry, no new strategy activation.

## What free sources can and cannot provide

- Standard [Upstox Analytics Token](https://upstox.com/developer/api-documentation/analytics-token/) is free, read-only, and supports market data, option chains and WebSocket without a static IP. Standard historical candles provide 15-minute data from January 2022 in requests bounded to a month. [V3 history documentation](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/) and [rate limits](https://upstox.com/developer/api-documentation/rate-limiting/) spell out retrieval limits and caps. Treat the existing shared application budget as stricter; do not compete with other workers, defeat 429s or use additional tokens to increase access.
- The [Upstox API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/) permits owner-private storage of depth data, long-term retention and paper/research use. It disallows showing market data to other users or redistributing it, even on a free platform. Keep raw samples in the authorized private archive; do not attach them to public reports, commit or share them. Aggregate metrics are for the owner's own workspace.
- [Upstox expired instrument candles](https://upstox.com/developer/api-documentation/get-expired-historical-candle-data/) require Plus. Those are OHLCV/OI, not the bid/ask path even with a subscription. Do not acquire a paid tier or use reconstructed premiums, inferred quotes, a different contract, or an underlying-index return as an option fill.
- [Angel One SmartAPI market data](https://smartapi.angelone.in/docs/MarketData) supports NFO active-contract candles and market depth; the [SmartAPI FAQ](https://smartapi.angelone.in/faq) describes free access. The broker's [historical data forum release](https://smartapi.angelone.in/smartapi/forum/topic/4012/release-note-free-historical-data-access-for-indices-nse-nfo-bse-bfo-mcx-and-cds-with-smartapi/16?lang=en-GB) specifies expired F&O history is unavailable. Preserve Angel One as an independent data cross-check, not a replacement for a missing executable primary quote or fabricated expired quote history.
- [SEBI August 20, 2026 FY25–FY26 study, pp. 5–6](https://www.sebi.gov.in/sebi_data/attachdocs/aug-2026/1787233506209.pdf) reports 87.7% of individual equity-derivatives traders were loss-makers in FY26; options represented 92% of aggregate individual losses. This is population-level evidence, not a prediction for an individual. Long options can lose the entire premium plus charges. Time decay, implied volatility, gaps and liquidity matter even if an underlying directional call is right.

## Evidence layers and necessary separation

| Layer | Existing source | What counts |
| --- | --- | --- |
| Historical direction | F&O Backtests aggregate | Completed NIFTY bars and 30-minute index direction only. Never counts toward options-profit sample. |
| Prospective quote archive | `fno_paper:v1:sample:` | At most 24 first observed samples per regular session, each with complete index candle, source, actual spot, matched near-ATM CE/PE quote timestamps/depth, exact contract/expiry/lot/tick. A sparse sample is not a full chain, intrabar path, executable future quote or held-contract exit. |
| Paper event ledger | `fno_paper:v1:event:` | Signal→later fresh ask→later fresh same-contract bid, original revision, actual quote evidence and modeled adverse-price fills, fees and net result. A signal, rejection, cancellation, missing exit or invalid pair is not a closed trade. |
| Paper state | `fno_paper:v1:state` | Fixed virtual balance, current rule, open/pending state, realized net; not a complete mark equity history. |

The existing `scripts/fno_strategist.py` auditor verifies genuine quote-backed **simulated** entry/exit pairs: chronology, same-session quote age ≤20s, same exact expiry/key/strike/tick/lot, one whole lot, 7–21 DTE entry, visible size, spread ≤3%, volume/OI, computed one-tick-or-0.1% adverse rounded execution, ₹2,000 budget, 25% observed premium stop/30-minute time exit and cutoff, fees and reconciled net P&L. It rejects stale/missing quotes and unmatched fills. The paper engine uses actual observed bid/ask but estimated execution and fees, not broker contract notes. Upstox's [charges schedule](https://upstox.com/brokerage-charges/) still lists ₹20 flat options brokerage, 0.15% sell STT from April 2026, 0.03553% NSE premium exchange fee from March 2026 and other applicable charges; recheck before any independent new study. Do not treat fee/slippage models as guaranteed. The 15-minute archive doesn't prove complete strategy evaluation coverage. In particular, no-signal days need explicit scheduler or decision evidence; optional follow-up after a paper signal can miss a later quote, and GitHub Actions/Render deliver best-effort timing.

## Mechanical gate proposals (freeze before collecting OOS)

The scorecard retains the existing stricter playbook minimum **150 completed quote-backed closed paper pairs per exact unrevised candidate, distinct forward sessions**, not 100 pooled across strategies or 10 chosen wins. One trade/session means at least 150 eligible trade days, usually many months due to rejection/no-signal days. Proposed extra coverage/regime thresholds below are research policy, not statistical or regulatory standards, and not proof of real-money suitability.

| Gate | Minimum to enter independent review |
| --- | --- |
| Registered research | Exact baseline strategy/revision/template/parameters, fixed code commit, documented pre-start timestamp, explicit verified completed NSE regular-session calendar and full bounded export. A supplied timestamp still needs independent authentication. |
| Data coverage | ≥95% of expected 24-slot quote observations, ≥90% complete sessions; no invalid/duplicate samples. Missed scheduler days stay visible. No skipped dates chosen on performance. |
| Genuine samples | ≥150 verified closed paper pairs on distinct forward sessions; no malformed, mixed revisions, duplicate candidates, missing/unresolved exits, unfinished signals or invalid risk accounting. Never pool same-day trades across strategies as independent samples. |
| Entry evidence | Exact archive signal timestamp, instrument identity, observed bid/ask/depth/volume/OI, near-ATM spot within 0.25%; if archive cannot prove the signal-specific observation, mark unavailable. Never substitute the closest quote. |
| Account integrity | Original ₹20k and existing risk policy, no pending/open risk, realized net and cash agree with complete ledger. Any old revision/capital history requires full independent account reconciliation. |
| Net profitability | Post-modeled-fee and adverse-slippage net expectancy >0, profit factor ≥1.3 (undefined if no observed losing trades), median and win rate reported but not sole criteria. |
| Risk | Closed-only peak-to-trough loss ≤20% of ₹20k, an incomplete lower bound; mandatory full equity/open-risk and combined-account review separately. Worst loss and longest loss streak reported. |
| Uncertainty | At least 20 observed trade weeks and deterministic 2,000-replicate week-block bootstrap 95% lower net-expectancy bound >0. Week blocks address within-week dependence but not all market dependence or selection bias. |
| Stability | Calendar-period halves each with ≥50 closed pairs and positive net expectancy; trend/range × high/low volatility four cells each ≥15 pairs. Regimes are lagged: previous five fully archived 24-slot sessions, absolute first-open to last-close movement ≥1% = trend otherwise range; average observed high-low range/open ≥1% = high vol otherwise low. These are 15:15 prefix proxies, not exchange day closes. |
| Stress | Positive mean with extra adverse slippage beyond recorded estimate (larger of two ticks or modeled adverse adjustment on both sides) and +25% fee stress. No reselecting winners. |

`INDEPENDENT_REVIEW_REQUIRED` if every mechanical gate passes, otherwise `NOT_READY`. `real_money_ready` is always false. Authentication of original complete exports and pre-registration, comparison against matched controls/cash and all no-trades/rejections, multiple-testing adjustment, true full equity and execution/operational risk, suitability, current legal/broker requirements, account funding and contract-note review remain **mandatory non-automated steps**. Existing sparse archive and ledger cannot fully establish them. Avoid claiming 100% return/70–80% option wins or readiness from directional samples, short runs, or scorecard tests. No live recommendation comes from these thresholds.

## Running the read-only audit

Use an owner-authorized complete private export of existing event and archive rows (JSON arrays of row payloads or `{key, value_json}` wrappers), plus the actual state payload (optional; without it account gates remain unavailable). The `sessions` JSON array must include every regular completed session in the forward period and, when available, five prior complete sessions for regime warm-up. `plan` is a frozen manifest, not a newly asserted retroactive approval. Example fields:

```json
{
  "strategy_id": "NIFTY_30M_OPEN_RANGE",
  "revision": 1,
  "template": "OPENING_RANGE",
  "parameters": {"opening_bars": 2},
  "initial_capital": 20000,
  "oos_start": "YYYY-MM-DD",
  "through": "YYYY-MM-DD",
  "registered_at": "ISO-8601 pre-start timestamp with offset",
  "export_as_of": "ISO-8601 export timestamp with offset",
  "code_commit": "exact 40-character revision hash"
}
```

```text
python scripts/fno_readiness.py --events-json PRIVATE_EVENTS.json --archive-json PRIVATE_ARCHIVE.json --sessions-json VERIFIED_SESSIONS.json --plan-json FROZEN_MANIFEST.json --state-json PRIVATE_STATE.json
```

This command reads files and prints only aggregated diagnostics plus input SHA256. No DB or market connection and no writes. Use only in the private workspace; keep raw exports outside version control. `backend/tests/test_fno_readiness.py` proves the no-data/missing/invalid/one-trade cases fail closed, exact archived signal match, and deterministic bootstrap arithmetic with explicitly synthetic test fixtures only. The current one-week study remains **observation-only**; evidence gathering and review continue across later authorized paper studies.

## Manual-only boundary

Continue read-only market data and paper mode. A future real-money decision is separate, requires complete evidence, individual risk assessment and explicit owner approval, and must use a manually confirmed broker workflow. No securities order automation or broker integration is introduced. Review [SEBI retail algo framework](https://www.sebi.gov.in/legal/circulars/sep-2025/extension-of-timeline-for-implementation-of-sebi-circular-dated-february-04-2025-on-safer-participation-of-retail-investors-in-algorithmic-trading-_96979.html) and broker/exchange requirements if the method ever changes; this report is not legal advice or a workaround. Stable private research and a positive simulated scorecard do not establish that a real order will execute or make money.


## Forward-study feasibility and execution-evidence audit (offline)

The companion `scripts/fno_forward_audit.py` addresses the separate economic and operational questions before even considering the 150-pair readiness scorecard. It consumes the same bounded, owner-private archive and event exports, optionally the attempt audit rows and latest state. It knows the **two frozen baseline rules only**; mixed revisions/other strategies are not accepted into that study. It never fetches data, constructs synthetic premiums, alters controls, starts an evaluation, writes the database or submits an order. Outputs are aggregate metrics for the owner's workspace; keep the licensed quote evidence and derived private report out of source control and public logs.

```text
python scripts/fno_forward_audit.py --archive-json PRIVATE_ARCHIVE.json --events-json PRIVATE_EVENTS.json --attempts-json PRIVATE_ATTEMPTS.json --state-json PRIVATE_STATE.json --start YYYY-MM-DD --through YYYY-MM-DD --export-as-of ISO_TIMESTAMP_WITH_OFFSET
```

Provide the **complete export for the inclusive regular-session study period**, not hand-selected profitable days. Use actual `session_date` for immutable event scope and actual `observed_at` for chronology. A later review/cancellation can refer to an earlier originating signal; it is never reinterpreted as a fill. Optional attempt inputs: records under `fno_paper:v1:attempt:`; optional state: `fno_paper:v1:state`. The `through` date must be completed at `export-as-of` according to the checked-in NSE calendar. Recheck later exchange notices manually. The script rejects unknown calendar years and does not send provider traffic. A completed 25th underlying bar at 15:30 is replay history, not a 25th prospective quote slot; exactly 24 eligible slots/regular day.

Interpret separately:

- **Quote feasibility:** one observed actual-lot adverse ask plus estimated BUY and SELL fees, aligned to the exchange tick. Compare against the frozen Rs2,000 absolute risk cap, independent of whether a technical signal exists. Screen the recorded quote for exact metadata, expiry, ATM, spread/liquidity/depth and staleness. Count both CE/PE observations only before the 14:30 entry cutoff. Later observations are exit-monitoring coverage, not entry opportunities. Cost-only eligibility does not imply passing quote gates, a technical entry, or profitability; a quote passing all gates at starting cash still requires a genuinely later ask, the original direction and current cash. Do not change to cheaper OTM strikes, narrow expiry, or loosen capital/risk to produce trades. If normal ATM cost is structurally inconsistent with the small virtual account, it is a feasibility finding, not an instruction to increase capital or change the frozen study.
- **Rejections and provenance:** an exact same-observation archived contract match can independently verify a cap rejection at initial cash using the same sizing arithmetic (including fees); no near-time quote or other expiry substitution. A rejected quote that is unavailable in the archive remains unverified, not a faulty or successful trade. Conflicting/duplicate event IDs, an impossible clock, revised parameters, and duplicate slots are flagged; ambiguous duplicate archive rows are excluded rather than cherry-picked. An unchanged quote count is not an evaluation count.
- **Follow-up:** the regular 15-minute schedule cannot by itself guarantee a fresh, strictly later quote inside the 10-minute pending window. The existing conditional one-minute follow-up must have actual persisted result evidence when a valid signal is emitted. `signals_without_later_recorded_attempt_observation` means no observed follow-up in the supplied record, not proof the runner never invoked the endpoint. A later observation is not proof of a held-contract ask, and not a simulated entry itself. Missing attempts remain unknown rather than inferred from archive counts. When no signal was accepted this test is not exercised; do not dispatch a dummy trade to manufacture evidence.
- **Exit and exposure:** actual verified simulated closed pairs can expose `observed_exit_lag_after_planned_seconds` (clock delay past intended 30-minute/15:15 time exit), and the peak simultaneous full-premium exposure across **closed intervals only**. A 25% observed stop is not continuous stop protection. The current engine enforces the absolute cap independently per account, not a combined portfolio guard; correlated NIFTY long options may be open together. Even with no recorded positions a later DB state is not proof of historical full equity; state timestamps and exact date matching are displayed. Missing/ambiguous lifecycle evidence is not equivalent to a zero-risk flat book. The peak computed from verified closed intervals is a lower bound, and is unavailable with no such pair. Actual broker execution and full mark-to-market path are still missing.

### Evidence collection plan without modifying the frozen experiment

1. At each authorized after-market check use only existing read-only archive, ledger and attempt rows plus the exact baseline configuration and immutable clock. Record observed eligible-slot denominator, count, missing slots and complete session count. Do not backfill missed quotes, silently extend any one-day fallback or retry an ambiguous paper POST.
2. Record actual economics of the observed two-contract near-ATM universe and the cap/rejection counts alongside coverage. If no legitimate quote fits, state that explicitly; do not report expected profit or replace it with directional accuracy.
3. Once a natural accepted signal occurs, audit signal observation, exact archive identity, follow-up observation deadline, entry quote and cash/risk arithmetic, actual later same-contract executable bid, observed exit time, net after modeled fees and adverse slippage. A missing exit or cutoff mark remains unresolved; never fabricate an overnight close. Track concurrent account exposure with active/open risk separately; require an independently reviewed portfolio-risk limit before real-money consideration, outside the frozen study.
4. Keep baseline two-account results separate, count no-trades/rejections/cancellations and all unavailable sessions, and use the existing scorecard only for at least 150 independently observed valid closed pairs on distinct OOS sessions. No pooling to inflate samples or reusing consumed directional-replay holdout. A five-session operational check can expose feasibility or cadence issues; cannot demonstrate stable net profitability, calibrated stop execution, full equity stress, or real-money readiness.