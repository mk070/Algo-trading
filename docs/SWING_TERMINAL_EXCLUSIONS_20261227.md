# Private Swing research: reviewed terminal exclusions (December 27, 2026)

**Research only. No live order, no strategy or paper parameter changes, no provider retry or data repair.**

The original immutable five-year verified-subset cohort `b42f60a56a93cdb124ba2af3c091b1cf8e9b245cf27577a6e3029bf4185bb5bc` remains **SUBSET_PARTIAL**. Its source discovery remains **PARTIAL** (2,467 eligible/attempted, 737 qualified, 1,715 excluded, 15 unavailable). The long-window result contained 533 READY, 194 INCOMPLETE_HISTORY, seven CORPORATE_ACTION_REVIEW and three persistent DATA_ERRORs. The final bounded diagnostic retry preserved the original errors; no blind retry was authorized afterward.

The December 27 diagnostic artifact SHA-256 is `6643a4e96f170885e4d79d9233a9688086414d0600a1115e9ed706d40efd3151`. It documented exactly one non-calendar bar on April 26, 2025 for each of ARROWGREEN (1,242 bars, zero expected sessions missing), MACPOWER (1,241 bars, one expected session missing) and ROSSTECH (509 bars, 733 expected sessions missing). It found zero duplicate dates, unordered rows or invalid OHLCV fields. Their raw invalid responses were not retained. [Official NSE circular NSE/CMTR/67685 of April 25, 2025](https://nsearchives.nseindia.com/content/circulars/CMTR67685.pdf) identifies April 26 as a mock cash-market session and explains that resulting trades did not have funds settlement obligations. It is not a genuine session. The authoritative calendar remains unchanged.

## Conservative reviewed choice

Do not infer the values of discarded responses, silently remove a mock row, change the calendar, or reconstruct a missing real bar. Exclude the **entire** three unresolved companies from replay in a separate research snapshot instead. The original cohort, its three errors, attempt history and membership are retained unchanged; its source is never called complete.

The derived local cache `deep_verified_terminal_exclusions.sqlite3` contains the same 737 named identities and all original non-ready classifications, with the three known errors explicitly relabeled TERMINAL_DIAGNOSTIC_EXCLUDED **only in the derived snapshot**. Only the 533 original READY blobs are copied. Each is revalidated against the exact common 1,241 genuine sessions and finite valid OHLCV, the original overlap/quality requirements, and byte-level fingerprints. Never copy a non-ready raw record into the replay cache. The original private SQLite SHA was checked before and after derivation and did not change.

Derived cohort: `041d2c10332e9212b051eabd7384db14b1fb9b75bf3766e02aa9bfc2277d375d`. Status: **DERIVED_RESEARCH_TERMINAL**, not COMPLETE or SUBSET_COMPLETE. Ready blob fingerprint: `cd8ce130b12dec4403bc8608710c1784368c517714c1cbd57830d48ece211859`. Its metadata contains ancestor/source PARTIAL status, exact source audit, ancestor member fingerprint, diagnostic SHA and exact exclusions/provenance. The derived-ID and READY/member fingerprints are rechecked before evaluating. It preserves survivor, availability and complete-history selection bias and cannot establish point-in-time NSE returns or real-money readiness.

## Offline research

`nse_deep_backtest` and `swing_readiness` require explicit `--derived-subset` authorization; ordinary and verified-subset gates remain strict. The original source cannot be accepted through the derived flag. The original preregistered 7-day baseline and locked readiness protocol (including separate 252-session warmup, 692 development, eight embargo and 289 holdout sessions, fixed ₹20,000/.5%/five-position model, fees and stress thresholds) are not tuned based on the exclusions or results.

Actual worker is local only, below-normal priority, sequential baseline then readiness, with aggregate per-rule progress logs. The readiness evaluator always states real_money_ready=false given survivor/unavailable/execution and prospective-evidence gaps, even if a retrospective research screen passes. No new live-trading authority, no paper study reset and no public raw data distribution.
