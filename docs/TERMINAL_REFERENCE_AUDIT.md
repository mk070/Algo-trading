# Terminal reference audit — December 2026

Compared the original and pinned branch Swing Trading Algo Plan requirements and visible chart/news/scanner references against the application. This release prioritizes accurate, auditable market and paper-trade presentation without changing the frozen weekly experiment.

| Reference requirement | Implementation / remaining limitation |
|---|---|
| TradingView-style dark chart, range selection, volume and indicators | Lightweight Charts with zoom/pan, progressive older-page requests, source-pinned history and explicit coverage. Daily range controls through 5Y and all loaded; actual maximum varies by instrument/provider. Verified 1,200 RELIANCE daily candles on two pages, Feb 22 2022–Dec 24 2026. |
| Click a paper trade and inspect execution | Swing holding/fill and F&O event/position chart entry points; exact recorded entry, exit, stop and target if present, plus source and time. Existing time-exit strategies do not invent price targets. Older records with missing metadata remain missing. |
| Accurate option history | Exact option instrument key only; expired-contract free history can be unavailable. Execution audit remains visible; no proxy underlying or synthetic option candles. |
| Actual prices, broker balances and data status | Removed hard-coded fallback prices, hypothetical market curves, fake percentile and disconnected broker balances in relevant terminal views. Missing/stale data states visible. Some legacy provider quote-change estimators and watchlist/heatmap default assumptions remain to be audited separately; this is not a guarantee that every legacy display is verified. |
| Chronological news timeline and filterable categories | Actual publication time, source, category, neutral unknown severity and distinct empty/error states. Global, orders/deals and personal-watchlist scopes remain follow-up; no extra provider polling. |
| ScanTheCharts-style discovery | Existing funnel, trend template and relative strength remain. Persistent side-by-side scanner/chart and additional technical screen modes are separate unimplemented work; do not claim all screenshot modes exist. |
| Strategy Lab and paper trade comparison | Distinct Swing/F&O strategy controls and paper monitor. Existing registry and active studies unchanged. Backtests display returned results with accurate pagination counts; legacy backend preview remains limited to 50. Legacy journal and backtest symbol links do not invent a matching modern paper-trade identity. |
| India-first, manual broker execution | India-only scheduled research; US selector retained as requested, no new US scans. No real order execution. |
| Stronger F&O research | Separate FNO_STRATEGIST_PLAYBOOK.md defines three research hypotheses and evidence gates; not activated during the frozen first week. |

First-week experiment: each current strategy starts with independent INR 20,000 simulated capital, no top-ups, daily resets or strategy changes. Telegram eligible paper signals only. Live-market execution and weekly paper P&L remain to be verified during actual sessions. No guaranteed return or win rate.
