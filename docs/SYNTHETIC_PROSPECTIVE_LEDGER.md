# Synthetic prospective Swing ledger foundation

**Unwired development-only prototype.** No existing frozen paper study,
provider, API route, scheduler, production database, broker order or execution
integration is included. The explicitly independent synthetic fixtures use
`synthetic-` study IDs, dates after January 1, 2027, synthetic instrument,
calendar and quote-source identities and private local `synthetic-*.sqlite3`
files. It requires explicit opt-in in development/test and a caller-supplied
existing private directory. Create is exclusive (never truncates); reopening
requires the exact frozen config. There is no automatic creation on import,
new-study activation or use of actual provider responses. Do not point this
at existing databases, and do not bypass the synthetic namespace to use it in
an actual study.

## Transaction and evidence contract

- Explicit publish requires exact Setup/config/revision/instrument/finalized
  candle manifest, certified synthetic prior and following session and
  decision time equal to publication. The exact published session is retained;
  an unmatched setup or calendar cannot transition.
- Each command has a unique 32-hex ID and expected account/event version.
  SQLite BEGIN IMMEDIATE serializes concurrent writers. The append-only event
  chain includes command evidence, immutable receipt, full derived aggregate
  state, predecessor hash, and durable head version/hash updated in the same
  transaction. Same command and exact payload returns the existing receipt;
  changed payload is collision, stale CAS or backward clock fails closed.
  Source quote ID is claimed even on rejected samples, preventing a later
  altered quote payload under the same ID; certified executable samples also
  advance per-instrument time watermark. No inferred prices/fills.
- Entry delegates to the existing prospective paper policy under the transaction
  with a fresh derived account snapshot. Cash debit and position/risk capacity
  claim happen atomically with the simulated fill (no separate unexecuted
  pending-order reservation, as no order is sent). Reconcile cash, entry basis,
  exits, realized P&L, open risk, unique instruments and capacity on reopen and
  every transition. Account equity is **book capital plus realized P&L**, not a
  marked market equity series. The frozen numerical risk limits are synthetic
  fixtures, not a new approved trading policy.
- Pausing new entries does not disable open-risk surveillance or stop-side
  simulated exit. Surveillance preserves last verified bid and its timestamp,
  flags stale/unverified/stop review; never creates P&L. The stop exit requires a
  distinct later fresh, matching verified bid/ask/depth sample, continuous
  verified session, bid at or below stop, full bid quantity, adverse slippage,
  exact frozen fee identity and positive fee. Only full synthetic stop exits
  are modeled; no time-exit/partial fill/cutoff fill inferred. Missed or stale
  exit evidence leaves position open and requires explicitly unresolved risk
  tracking. Gap risk can exceed initial modeled stop risk.
- Storage bounded to 256 events and 256 KiB per snapshot/command. No retention
  deletion. SQLite quick check, exact stored config/genesis, expected schema
  objects, canonical data, chain/monotonic time, durable head and account
  reconciliation reject ordinary corruption, truncation, mismatched settings
  and restarts with incompatible evidence. Hashes detect accidental corruption
  and inconsistent state, **not** a malicious owner replacing the entire file
  and hashes. No raw provider history is stored; only synthetic transition
  evidence. Explicit lifecycle recovery/export/archive is future work.

## Before actual prospective paper cohort integration

Require owner approval for a separate preregistered future study; authenticated
book-timestamp/source/depth and official exchange-calendar adapters; trusted
clock and source identities, independent exact cost version/sizing; verified
completed candle lineage and expected session; durable operational alert,
scheduler and observation continuity; explicit exit policy including time exits,
gaps, unresolved missed-session and stale-risk handling; broader account
mark-to-market, reservations, exposure/drawdown and independent reconciliation;
audited persistence/backup/recovery and privacy. The current study and all
existing scheduler/DB paths remain untouched. Synthetic tests demonstrate
logic, not executable live quotes, observed paper fills, operational coverage,
profitability, market readiness or real-money permission.
