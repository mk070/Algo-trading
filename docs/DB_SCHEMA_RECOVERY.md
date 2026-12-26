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
