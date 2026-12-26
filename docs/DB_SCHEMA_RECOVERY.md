# Database schema reconciliation (review only)

## Confirmed topology and drift

- The configured reachable database reports Alembic revision `004_historical_ingestion`, while the repository head is `011_ai_research_agents`.
- All current ORM tables exist, but `positions` lacks the six migration-006 tranche/partial-exit columns and `fills` lacks `fill_reason` and `idempotency_key`. Old startup `create_all()` created tables without advancing Alembic and could not add missing columns to existing tables.
- The previously created `fundamental_snapshots` table would conflict with revision 005's first `CREATE TABLE`; replaying migrations blindly is unsafe. Revision 008 also contains unconditional updates that label existing paper records `REPLAY`, which may alter forward history.
- The app now reports `CONNECTED` / `DEGRADED` and `MIGRATIONS_REQUIRED` separately. Startup no longer applies unversioned schema changes.

## Read-only preflight

Run from `backend` using the existing environment:

```powershell
.\.venv\Scripts\python.exe -m app.reconcile_schema
.\.venv\Scripts\python.exe -m app.reconcile_schema --emit-sql
```

The module only reads the catalog/revision and position/fill row counts. `--emit-sql` prints SQL for review; it has **no apply mode**, emits no credentials, does not create branches, and never stamps a revision. It refuses unexpected schema drift, incorrect existing column definitions, or conflicting idempotency indexes. Record the target fingerprint before proceeding; use the direct/unpooled URL for DDL, not runtime pooling.

## Controlled repair (not executed)

1. Verify the production target and actual owner-approved destination. Back up the target first (e.g., a disposable Neon branch/snapshot), ensure no fees beyond the user's constraints, and pause all writers. No new project or database retarget until expressly approved.
2. Reproduce the exact preflight against a disposable PostgreSQL clone and review the emitted SQL. Validate existing rows, all constraints/indexes, backfill values, uniqueness, and startup/API tests. The existing local migration-006 upgrade, downgrade and backfill regression exercises equivalent legacy-row rules on SQLite; that is not a substitute for executing the emitted Postgres SQL on an isolated Postgres clone.
3. If and only if the owner authorizes the reviewed production repair, run a fresh preflight against that exact target and execute its reviewed SQL in a single transaction with a short lock timeout, `psql -v ON_ERROR_STOP=1 -f repair.sql` (or an equivalent transaction-aware client). It adds only missing 006 columns/indexes and backfills newly created columns from historical fills. The SQL refuses changed migration revision, column presence, and row counts. It contains no deletes, historical-run updates, destructive DDL, or Alembic stamp.
4. Before commit, validation failures abort the transaction; do not force completion. If a problem is discovered after commit, stop writes and recover using the approved backup/snapshot. Do not drop the new columns blindly; they may contain newly committed records. Re-run the preflight/readiness check and API tests; verify row counts and uniqueness.

## Migration history remains open after the narrow repair

Do **not** stamp `011` just because all ORM columns then exist. Compare the target against a scratch database produced by the complete Alembic chain, including column types/defaults/nullability, primary and foreign keys (including delete behavior), unique constraints and indexes (including partial definitions), and every data migration's intended effects. Verify forward/replay run types separately; don't invent or overwrite them. Review and test any residual schema/data reconciliation on the disposable PostgreSQL target, then seek separate approval for the explicit repair and revision-recording action. Until then, the health endpoint correctly reports migration drift even if position queries succeed.

## 2026-12-26 completed production reconciliation

The earlier sections document the original preflight and recovery procedure. The following execution is now complete and should not be repeated.

- Rehearsal branch `br-fragrant-thunder-a1mxjkbr` (`paper-migration-rehearsal-dec26`), child of the production branch, contained 570,922 historical bars (through 2026-12-24), 10 Lab strategies, no studies, 1 position, 2 fills, 7 AI execution rows, and no AI assessments or legacy paper rows.
- A separate empty database `paper_schema_reference_dec26` on that same child branch was populated with migration DDL from the complete 001–011 chain. The first 010 revisions ran as generated Alembic PostgreSQL SQL, and 011 was emitted directly from its migration module against the known empty AI-table state, then executed. This produced 1,320 canonical catalog objects and 44 sequences.
- The clone repair restored all eight missing migration-006 columns and backfilled only newly added columns from the actual historical fills. The remaining reconciliation restored missing server defaults, nine timestamp NOT NULL constraints (zero preflight nulls), four Lab unique constraints and one partial unique trade-key index (zero duplicate groups), canonical uniqueness for the three legacy paper tables, and the migration-011 `ON DELETE SET NULL` foreign key. The old conflicting foreign key was replaced transactionally without deleting records. Existing valid extra indexes and the model-required LabStudyStrategy composite primary key were retained. All four legacy paper run-type tables were empty, so the migration-008 replay backfill was vacuous and no run history was rewritten.
- Full reference comparison after clone repair matched every canonical column, type, default, nullability, comment, constraint definition, index definition, and sequence definition/ownership exactly: 0 missing and 0 changed; nine harmless/model-required extras retained (one primary-key constraint and eight indexes including that PK). Clone revision advanced only after catalog and data-invariant guards passed.
- The owner explicitly approved the same production reconciliation. Created and verified a READY pre-repair backup branch `br-morning-boat-a1bd1vca` (`paper-pre-repair-backup-dec26`) with no compute. Fresh production read-only preflight matched the original snapshot exactly. The approved production target was project `crimson-mountain-88821720`, branch `br-calm-lab-a1yqdtpl`, database `neondb`.
- The exact 99-statement guarded transaction **committed successfully** on production. Revision 011 was recorded only after catalog, sequence and row/data guards matched the verified rehearsal. Independent post-commit read-only verification confirmed migration `011_ai_research_agents`, catalog hash `90e1ef59aba537c4446a26b695125fc9` (1,329 objects), sequence hash `3dffa6848a9d993cbe563c97972aed09` (44 definitions), unchanged counts of 570,922 daily bars through 2026-12-24, 1 position and 2 fills, 10 strategies, no studies, 7 AI executions, no assessments, and zero old paper rows. Initial quantity, reduced quantity and high-water backfill mismatch counts were all zero. No records were deleted.
- Exact audit SQL: `DB_SCHEMA_REPAIR_004_TO_011_APPLIED.sql`. This is a historical receipt, not a pending migration. Do not re-execute it. The pre-repair backup and isolated rehearsal were retained; no paid resource or broker order was created. If rollback is ever considered, obtain fresh owner approval, pause writers and review all writes after the backup before any data restore. Restoring the pre-repair branch would revert intervening data; do not automatically replace production.
