# Owner-local comparison aggregate history

The existing owner-authenticated, loopback-development comparison GET route
and `?comparison=<id>` can reopen a completed, reconciled result after local
server restart, without needing the candle cache or rerunning the strategies.
The last four in-memory jobs and single-worker lock are unchanged. A failed,
partial, invalid or unfinished batch is never persisted. Reports with blocked
historical gates (including zero natural exits) may persist if complete and
reconciled; descriptive ranks and paper-review shortlist remain distinct.

Storage: Git-ignored `data/nse_discovery/comparison_history/<32-lowercase-hex-id>.json`.
Schema v1 stores aggregate-only report + canonical SHA-256 integrity checksum.
It validates ID, exact current frozen settings, coverage/data fingerprint,
date range, rows/base+stress, account reconciliation failure codes, ranking and
eligibility. No raw candles, symbol histories, credentials, database writes or
uploads. Integrity hash detects corruption, not deliberate owner modification.
A changed registry/settings or incompatible schema fails closed; no silent
reinterpretation of past reports. Writes are flushed and atomically published
via local hard link without overwriting existing files; unsupported filesystem,
corrupt file, or cap failure leaves a current memory result with explicit
nonpersisted warning. Limit is 64 reports and 256 KiB each; no automatic
deletion, no scan of the source corpus. User may decide later how to archive or
clear existing history. HTTP auth, local environment/loopback and no-store
headers are preserved.

For an older manually saved aggregate, there is an explicit internal import
method requiring a separately recorded SHA-256 of the exact original bytes.
No public upload or migration endpoint. In the owner-local backend environment:

```python
from app.lab.comparison import history
result = history.import_legacy("<32-lowercase-hex-id>", "<known-sha256>")
```

This reads only `data/nse_discovery/compare_<id>_aggregate.json`, verifies the
supplied digest and full aggregate schema, and saves a new envelope without
modifying the original. Missing/corrupt/unreconciled/incompatible reports are
not imported. Tests use only synthetic temporary reports; the owner’s actual
saved aggregate is not read or changed by implementation/testing.

Historical evidence remains consumed retrospective research, not independent
validation; no study or trading activation. No production deployment or new
provider/scheduler/DB calls.
