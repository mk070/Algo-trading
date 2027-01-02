# NIFTY F&O evidence review, 1 January 2027

**Decision: insufficient evidence for live trading.** No strategy demonstrated
repeatable net option profits. The index results are retrospective. The second
window was inspected first. Both windows are now seen data.

## Affordability comes first

The read-only Upstox snapshot at 13:04 IST had 65-unit near-ATM contracts
expiring Jan 12. The option feed clock was about one second ahead of the
local snapshot clock. After four seconds both quotes passed the engine's
freshness and contract checks. One lot including adverse entry pricing and
estimated round-trip charges came to INR 14,996.86 for CE and INR 11,586.08
for PE. Both failed the INR 2,000 full-premium cap. This single observation
cannot estimate rejection frequency. There was no order or simulated fill.
Keep the cap and investigate the rejection distribution before tuning signals.

## Matched index replay

Each cell shows favorable signals / triggers and mean signed NIFTY points
30 minutes after the trigger. Negative moves count against the forecast,
flat moves are misses. No option quotes were paired in this study.

| Default rule or research candidate | Jul 5–Oct 2, 2026 (63 sessions) | Oct 3–Dec 31, 2026 (56 sessions) |
|---|---:|---:|
| 20-bar EMA50 breakout | 27/54, −2.52 | 29/54, −10.15 |
| 30-minute opening range | 27/52, −2.18 | 36/54, +10.97 |
| ORB retest | 3/7, −2.08 | 5/6, +17.17 |
| EMA reclaim | 14/29, −6.24 | 10/20, +1.35 |
| Failed ORB | 0/1, −5.80 | No triggers |
| Morning trend ORB | 3/4, −6.44 | 4/6, +12.33 |
| Regime ORB | 1/1, +4.40 | 1/1, +24.00 |

The morning breakout illustrates why hit rate alone misleads. Even three
hits in four left a negative mean in the earlier window. Two regime signals
cannot establish an edge. No thresholds changed after comparing these windows.

## Reproduction

Base c1aefc3 plus local fno-strategist-research-v3 changes. Follow the
[window check commands](../skills/fno-strategist/SKILL.md). On Jan 1,
Upstox returned 1,725 and 1,698 index candles including ten calendar days
of warmup per window. The normalizer retained 1,725 and 1,680 expected-slot
bars respectively. Excluded the [Nov 8 special session](https://archives.nseindia.com/content/circulars/CMTR76941.pdf)
and rebuilt warmup Nov 9, 11, 12 and 13. The offline and application
comparisons agreed on every trigger timestamp and direction. The offline
comparison excluded special bars while preserving the gap in the calendar.

SHA-256 of normalized timestamp-sorted rows encoded with Python
JSON defaults and sorted object keys, earlier window first.

    fbfd9e8cfcc70088afd055a175f40f35385f75e14e3089b72fcc35571806a2b5
    bba58991e2f55150ddd052db52c7ea6481de8557b77509b5922d376064504d74

## Sources and next evidence

Use [Upstox history](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/)
for index movements and [published charges](https://upstox.com/brokerage-charges/)
for cost checks. [ORB research on futures](https://www.sciencedirect.com/science/article/pii/S1544612312000438)
motivates checking subperiods. It cannot validate NIFTY options. Apply
[the forward evidence gates](FNO_STRATEGIST_PLAYBOOK.md) to exact-contract
quotes, fresh delayed entries, marked holdings and observed exits with
rejections and unresolved positions retained. Never infer option P&L from
index points or substitute an expired candle close for an executable bid.
