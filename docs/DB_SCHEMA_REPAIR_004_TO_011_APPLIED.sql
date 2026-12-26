-- APPLIED 2026-12-26 AFTER EXPLICIT OWNER APPROVAL AND REHEARSAL.
-- Historical receipt: do not rerun; exact baseline guard rejects already repaired DB.
-- Target: project crimson-mountain-88821720 / production br-calm-lab-a1yqdtpl / neondb.
-- Pre-repair backup: br-morning-boat-a1bd1vca (no compute, retained).
-- All 99 connector transaction statements below were applied atomically and verified.
BEGIN;
SET LOCAL lock_timeout='5s';

SET LOCAL statement_timeout='60s';

LOCK TABLE public.alembic_version IN ACCESS EXCLUSIVE MODE;

DO $$ BEGIN IF current_database()<>'neondb' OR (SELECT array_agg(version_num::text) FROM public.alembic_version) IS DISTINCT FROM ARRAY['004_historical_ingestion']::text[] THEN RAISE EXCEPTION 'Unexpected baseline DB revision'; END IF;
IF (SELECT catalog_hash FROM (SELECT md5(jsonb_agg(to_jsonb(q) ORDER BY kind,tbl,name)::text) AS catalog_hash,COUNT(*)::int AS object_count FROM (SELECT 'column' AS kind,c.relname AS tbl,a.attname AS name,format_type(a.atttypid,a.atttypmod) AS def,
jsonb_build_object('not_null',a.attnotnull,'default',pg_get_expr(d.adbin,d.adrelid),'identity',a.attidentity,'generated',a.attgenerated,'comment',col_description(c.oid,a.attnum))::text AS attrs
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
WHERE n.nspname='public' AND c.relkind IN ('r','p') AND a.attnum>0 AND NOT a.attisdropped
UNION ALL SELECT 'constraint',c.relname,con.conname,pg_get_constraintdef(con.oid,true),jsonb_build_object('type',con.contype,'validated',con.convalidated,'deferred',con.condeferrable,'initially_deferred',con.condeferred)::text
FROM pg_constraint con JOIN pg_class c ON c.oid=con.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
UNION ALL SELECT 'index',c.relname,i.relname,pg_get_indexdef(i.oid),jsonb_build_object('unique',ix.indisunique,'valid',ix.indisvalid,'primary',ix.indisprimary)::text FROM pg_index ix JOIN pg_class c ON c.oid=ix.indrelid JOIN pg_class i ON i.oid=ix.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
ORDER BY 1,2,3) q) h) IS DISTINCT FROM '70224552115be71096d72cfac2cf655c' THEN RAISE EXCEPTION 'Baseline catalog differs from rehearsed snapshot; STOP and re-audit'; END IF;
IF (SELECT seq_hash FROM (SELECT md5(jsonb_agg(to_jsonb(q) ORDER BY name)::text) AS seq_hash,COUNT(*)::int AS sequence_count FROM (SELECT c.relname AS name,format_type(s.seqtypid,NULL) AS type,s.seqstart,s.seqincrement,s.seqmax,s.seqmin,s.seqcache,s.seqcycle,owner.relname AS owner_table,a.attname AS owner_column FROM pg_sequence s JOIN pg_class c ON c.oid=s.seqrelid JOIN pg_namespace n ON n.oid=c.relnamespace LEFT JOIN pg_depend d ON d.objid=c.oid AND d.deptype IN ('a','i') LEFT JOIN pg_class owner ON owner.oid=d.refobjid LEFT JOIN pg_attribute a ON a.attrelid=owner.oid AND a.attnum=d.refobjsubid WHERE n.nspname='public' ORDER BY c.relname) q) h) IS DISTINCT FROM '3dffa6848a9d993cbe563c97972aed09' THEN RAISE EXCEPTION 'Baseline sequences differ; STOP and re-audit'; END IF;
IF NOT EXISTS (SELECT 1 FROM (SELECT (SELECT count(*) FROM public.positions) positions,(SELECT count(*) FROM public.fills) fills,(SELECT count(*) FROM public.bars_daily) bars,(SELECT max(date) FROM public.bars_daily) last_bar,(SELECT count(*) FROM public.lab_strategies) strategies,(SELECT count(*) FROM public.lab_studies) studies,(SELECT count(*) FROM public.ai_agent_executions) ai_executions,(SELECT count(*) FROM public.ai_research_assessments) ai_assessments,(SELECT count(*) FROM public.paper_daily_history)+(SELECT count(*) FROM public.paper_orders)+(SELECT count(*) FROM public.paper_trades)+(SELECT count(*) FROM public.paper_holdings) old_paper_rows) checks WHERE positions=1 AND fills=2 AND bars=570922 AND last_bar=DATE '2026-12-24' AND strategies=10 AND studies=0 AND ai_executions=7 AND ai_assessments=0 AND old_paper_rows=0) THEN RAISE EXCEPTION 'Baseline data changed; STOP and re-audit'; END IF; END; $$;

SET LOCAL lock_timeout = '5s';

SET LOCAL statement_timeout = '60s';

LOCK TABLE public.alembic_version IN SHARE MODE;

LOCK TABLE public.positions, public.fills IN ACCESS EXCLUSIVE MODE;

DO $$ BEGIN
  IF current_database() IS DISTINCT FROM 'neondb' THEN RAISE EXCEPTION 'Unexpected database name'; END IF;
  IF (SELECT array_agg(version_num::text ORDER BY version_num) FROM public.alembic_version) IS DISTINCT FROM ARRAY['004_historical_ingestion']::text[] THEN RAISE EXCEPTION 'Unexpected migration revision'; END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='positions' AND column_name='initial_qty') THEN RAISE EXCEPTION 'Schema changed; re-run preflight'; END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='positions' AND column_name='highest_price_since_entry') THEN RAISE EXCEPTION 'Schema changed; re-run preflight'; END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='positions' AND column_name='target_partial_completed') THEN RAISE EXCEPTION 'Schema changed; re-run preflight'; END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='positions' AND column_name='target_partial_qty') THEN RAISE EXCEPTION 'Schema changed; re-run preflight'; END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='positions' AND column_name='total_reduced_qty') THEN RAISE EXCEPTION 'Schema changed; re-run preflight'; END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='positions' AND column_name='partial_exit_alerted_at') THEN RAISE EXCEPTION 'Schema changed; re-run preflight'; END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='fills' AND column_name='fill_reason') THEN RAISE EXCEPTION 'Schema changed; re-run preflight'; END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='fills' AND column_name='idempotency_key') THEN RAISE EXCEPTION 'Schema changed; re-run preflight'; END IF;
  IF (SELECT COUNT(*) FROM public.positions) <> 1 THEN RAISE EXCEPTION 'Row count changed; re-run preflight'; END IF;
  IF (SELECT COUNT(*) FROM public.fills) <> 2 THEN RAISE EXCEPTION 'Row count changed; re-run preflight'; END IF;
END; $$;

ALTER TABLE public.positions ADD COLUMN initial_qty INTEGER;

ALTER TABLE public.positions ADD COLUMN highest_price_since_entry DOUBLE PRECISION;

ALTER TABLE public.positions ADD COLUMN target_partial_completed BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE public.positions ADD COLUMN target_partial_qty INTEGER NOT NULL DEFAULT 0;

ALTER TABLE public.positions ADD COLUMN total_reduced_qty INTEGER NOT NULL DEFAULT 0;

ALTER TABLE public.positions ADD COLUMN partial_exit_alerted_at TIMESTAMPTZ;
ALTER TABLE public.fills ADD COLUMN fill_reason VARCHAR(50) DEFAULT 'MANUAL';

ALTER TABLE public.fills ADD COLUMN idempotency_key VARCHAR(100);

UPDATE public.positions p SET initial_qty = COALESCE(
    (SELECT f.qty FROM public.fills f WHERE f.position_id=p.id AND f.side='BUY' ORDER BY f.id LIMIT 1),
    p.qty + COALESCE((SELECT SUM(f.qty) FROM public.fills f WHERE f.position_id=p.id AND f.side='SELL'), 0))
    WHERE p.initial_qty IS NULL;

UPDATE public.positions p SET total_reduced_qty = COALESCE(
    (SELECT SUM(f.qty) FROM public.fills f WHERE f.position_id=p.id AND f.side='SELL'), 0)
    WHERE p.total_reduced_qty = 0;

UPDATE public.positions SET highest_price_since_entry=entry_price WHERE highest_price_since_entry IS NULL;

CREATE UNIQUE INDEX ix_fills_idempotency_key ON public.fills (idempotency_key);

DO $$ BEGIN
  IF (SELECT COUNT(*) FROM public.positions) <> 1 THEN RAISE EXCEPTION 'Row count changed during repair'; END IF;
  IF (SELECT COUNT(*) FROM public.fills) <> 2 THEN RAISE EXCEPTION 'Row count changed during repair'; END IF;
  IF EXISTS (SELECT 1 FROM public.positions WHERE initial_qty IS NULL) THEN RAISE EXCEPTION 'initial_qty backfill incomplete'; END IF;
  IF EXISTS (SELECT 1 FROM public.positions WHERE highest_price_since_entry IS NULL) THEN RAISE EXCEPTION 'high-water backfill incomplete'; END IF;
END; $$;

SET LOCAL lock_timeout = '5s';

SET LOCAL statement_timeout = '60s';

LOCK TABLE public.alembic_version IN SHARE MODE;

LOCK TABLE public.ai_agent_executions,public.ai_provider_usage,public.ai_research_assessments,public.fundamental_snapshots,public.lab_paper_benchmarks,public.lab_paper_daily,public.lab_paper_holdings,public.lab_paper_trades,public.lab_plan_items,public.lab_results,public.lab_runs,public.lab_strategies,public.lab_studies,public.lab_tomorrow_orders,public.paper_accounts,public.paper_daily_history,public.paper_orders,public.paper_trades,public.watchlist_items,public.watchlists IN ACCESS EXCLUSIVE MODE;

DO $$ BEGIN IF current_database() <> 'neondb' OR (SELECT array_agg(version_num::text) FROM public.alembic_version) IS DISTINCT FROM ARRAY['004_historical_ingestion']::text[] THEN RAISE EXCEPTION 'Unexpected database or revision'; END IF; IF EXISTS(SELECT 1 FROM public.paper_daily_history) OR EXISTS(SELECT 1 FROM public.paper_orders) OR EXISTS(SELECT 1 FROM public.paper_trades) OR EXISTS(SELECT 1 FROM public.paper_holdings) THEN RAISE EXCEPTION 'Paper run classification requires review'; END IF; END; $$;

ALTER TABLE public.ai_agent_executions ALTER COLUMN is_valid SET DEFAULT false;

ALTER TABLE public.ai_agent_executions ALTER COLUMN market SET DEFAULT 'IN'::character varying;

ALTER TABLE public.ai_agent_executions ALTER COLUMN prompt_version SET DEFAULT '1.0'::character varying;

ALTER TABLE public.ai_agent_executions ALTER COLUMN validation_status SET DEFAULT 'PENDING'::character varying;

ALTER TABLE public.ai_provider_usage ALTER COLUMN failed_count SET DEFAULT 0;

ALTER TABLE public.ai_provider_usage ALTER COLUMN request_count SET DEFAULT 0;

ALTER TABLE public.ai_provider_usage ALTER COLUMN reserved_count SET DEFAULT 0;

ALTER TABLE public.ai_provider_usage ALTER COLUMN total_input_tokens SET DEFAULT 0;

ALTER TABLE public.ai_provider_usage ALTER COLUMN total_output_tokens SET DEFAULT 0;

ALTER TABLE public.ai_research_assessments ALTER COLUMN market SET DEFAULT 'IN'::character varying;

ALTER TABLE public.ai_research_assessments ALTER COLUMN requires_human_review SET DEFAULT false;

ALTER TABLE public.fundamental_snapshots ALTER COLUMN completeness SET DEFAULT 'NONE'::character varying;

ALTER TABLE public.fundamental_snapshots ALTER COLUMN market SET DEFAULT 'IN'::character varying;

ALTER TABLE public.fundamental_snapshots ALTER COLUMN source SET DEFAULT 'yfinance'::character varying;

ALTER TABLE public.lab_paper_trades ALTER COLUMN created_at SET NOT NULL;
ALTER TABLE public.lab_paper_trades ALTER COLUMN gross_pnl SET DEFAULT '0'::double precision;

ALTER TABLE public.lab_paper_trades ALTER COLUMN net_pnl SET DEFAULT '0'::double precision;

COMMENT ON COLUMN public.lab_paper_trades.trade_key IS 'SHA-256(study_id|strategy_id|config_hash|symbol|entry_date)';

ALTER TABLE public.lab_plan_items ALTER COLUMN created_at SET NOT NULL;

ALTER TABLE public.lab_plan_items ALTER COLUMN updated_at SET NOT NULL;

ALTER TABLE public.lab_results ALTER COLUMN created_at SET NOT NULL;

ALTER TABLE public.lab_runs ALTER COLUMN submitted_at SET NOT NULL;

ALTER TABLE public.lab_strategies ALTER COLUMN created_at SET NOT NULL;

ALTER TABLE public.lab_strategies ALTER COLUMN updated_at SET NOT NULL;

ALTER TABLE public.lab_studies ALTER COLUMN created_at SET NOT NULL;

ALTER TABLE public.lab_studies ALTER COLUMN is_test SET DEFAULT false;

ALTER TABLE public.lab_studies ALTER COLUMN updated_at SET NOT NULL;

ALTER TABLE public.paper_accounts ALTER COLUMN cash SET DEFAULT '17500'::double precision;

ALTER TABLE public.paper_accounts ALTER COLUMN cumulative_costs_paid SET DEFAULT '0'::double precision;

ALTER TABLE public.paper_accounts ALTER COLUMN initial_capital SET DEFAULT '17500'::double precision;

ALTER TABLE public.paper_accounts ALTER COLUMN peak_equity SET DEFAULT '17500'::double precision;

ALTER TABLE public.paper_accounts ALTER COLUMN realized_pnl SET DEFAULT '0'::double precision;

ALTER TABLE public.paper_accounts ALTER COLUMN total_equity SET DEFAULT '17500'::double precision;

ALTER TABLE public.paper_accounts ALTER COLUMN unrealized_pnl SET DEFAULT '0'::double precision;

ALTER TABLE public.paper_accounts ALTER COLUMN updated_at SET DEFAULT now();

ALTER TABLE public.paper_daily_history ALTER COLUMN is_complete_valuation SET DEFAULT true;

ALTER TABLE public.paper_orders ALTER COLUMN order_type SET DEFAULT 'MARKET'::character varying;

ALTER TABLE public.paper_trades ALTER COLUMN realized_pnl SET DEFAULT '0'::double precision;

ALTER TABLE public.paper_trades ALTER COLUMN regime_pass SET DEFAULT true;

ALTER TABLE public.watchlist_items ALTER COLUMN exchange SET DEFAULT 'NSE'::character varying;

ALTER TABLE public.watchlist_items ALTER COLUMN is_deleted SET DEFAULT false;

ALTER TABLE public.watchlist_items ALTER COLUMN source SET DEFAULT 'APP_MANUAL'::character varying;

ALTER TABLE public.watchlists ALTER COLUMN is_default SET DEFAULT false;

ALTER TABLE public.watchlists ALTER COLUMN is_deleted SET DEFAULT false;

ALTER TABLE public.watchlists ALTER COLUMN market SET DEFAULT 'IN'::character varying;

ALTER TABLE public.watchlists ALTER COLUMN updated_at SET DEFAULT now();

ALTER TABLE public.lab_paper_benchmarks ADD CONSTRAINT uq_lab_benchmarks_study_type_date UNIQUE (study_id, benchmark_type, session_date);

ALTER TABLE public.lab_paper_daily ADD CONSTRAINT uq_lab_paper_daily_study_strategy_date UNIQUE (study_id, strategy_id, session_date);

ALTER TABLE public.lab_paper_holdings ADD CONSTRAINT uq_lab_paper_holdings_study_strategy_symbol UNIQUE (study_id, strategy_id, symbol);

ALTER TABLE public.lab_tomorrow_orders ADD CONSTRAINT uq_lab_tomorrow_orders_key UNIQUE (order_key);

CREATE UNIQUE INDEX ix_lab_paper_trades_trade_key ON public.lab_paper_trades USING btree (trade_key) WHERE (trade_key IS NOT NULL);

ALTER TABLE public.paper_accounts ADD CONSTRAINT uq_paper_accounts_strategy_id UNIQUE USING INDEX ix_paper_accounts_strategy_id;

CREATE INDEX ix_paper_accounts_strategy_id ON public.paper_accounts (strategy_id);

ALTER TABLE public.paper_orders ADD CONSTRAINT uq_paper_orders_order_id UNIQUE USING INDEX ix_paper_orders_order_id;

CREATE INDEX ix_paper_orders_order_id ON public.paper_orders (order_id);

ALTER TABLE public.paper_trades ADD CONSTRAINT uq_paper_trades_trade_id UNIQUE USING INDEX ix_paper_trades_trade_id;
CREATE INDEX ix_paper_trades_trade_id ON public.paper_trades (trade_id);

SET LOCAL lock_timeout='5s';

SET LOCAL statement_timeout='60s';

LOCK TABLE public.alembic_version IN SHARE MODE;

LOCK TABLE public.ai_agent_executions,public.ai_research_assessments IN ACCESS EXCLUSIVE MODE;

DO $$ BEGIN IF current_database()<>'neondb' OR (SELECT array_agg(version_num::text) FROM public.alembic_version) IS DISTINCT FROM ARRAY['004_historical_ingestion']::text[] OR (SELECT COUNT(*) FROM public.ai_research_assessments)<>0 OR (SELECT COUNT(*) FROM public.ai_agent_executions)<>7 OR (SELECT pg_get_constraintdef(oid,true) FROM pg_constraint WHERE conrelid='public.ai_research_assessments'::regclass AND conname='ai_research_assessments_superseded_by_fkey') IS DISTINCT FROM 'FOREIGN KEY (superseded_by) REFERENCES ai_research_assessments(id)' THEN RAISE EXCEPTION 'FK replacement preflight changed'; END IF; END; $$;

ALTER TABLE public.ai_research_assessments DROP CONSTRAINT ai_research_assessments_superseded_by_fkey;

ALTER TABLE public.ai_research_assessments ADD CONSTRAINT fk_ai_assess_superseded FOREIGN KEY (superseded_by) REFERENCES public.ai_research_assessments(id) ON DELETE SET NULL;

DO $$ BEGIN IF (SELECT COUNT(*) FROM public.ai_research_assessments)<>0 OR (SELECT COUNT(*) FROM public.ai_agent_executions)<>7 OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='public.ai_research_assessments'::regclass AND conname='fk_ai_assess_superseded' AND convalidated=true AND confdeltype='n') THEN RAISE EXCEPTION 'FK replacement verification failed'; END IF; END; $$;

SET LOCAL lock_timeout='5s';

SET LOCAL statement_timeout='60s';

LOCK TABLE public.alembic_version IN ACCESS EXCLUSIVE MODE;

DO $$ BEGIN IF current_database()<>'neondb' OR (SELECT array_agg(version_num::text) FROM public.alembic_version) IS DISTINCT FROM ARRAY['004_historical_ingestion']::text[] THEN RAISE EXCEPTION 'Unexpected DB revision'; END IF;
IF (SELECT catalog_hash FROM (SELECT md5(jsonb_agg(to_jsonb(q) ORDER BY kind,tbl,name)::text) AS catalog_hash,COUNT(*)::int AS object_count FROM (SELECT 'column' AS kind,c.relname AS tbl,a.attname AS name,format_type(a.atttypid,a.atttypmod) AS def,
jsonb_build_object('not_null',a.attnotnull,'default',pg_get_expr(d.adbin,d.adrelid),'identity',a.attidentity,'generated',a.attgenerated,'comment',col_description(c.oid,a.attnum))::text AS attrs
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
WHERE n.nspname='public' AND c.relkind IN ('r','p') AND a.attnum>0 AND NOT a.attisdropped
UNION ALL SELECT 'constraint',c.relname,con.conname,pg_get_constraintdef(con.oid,true),jsonb_build_object('type',con.contype,'validated',con.convalidated,'deferred',con.condeferrable,'initially_deferred',con.condeferred)::text
FROM pg_constraint con JOIN pg_class c ON c.oid=con.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
UNION ALL SELECT 'index',c.relname,i.relname,pg_get_indexdef(i.oid),jsonb_build_object('unique',ix.indisunique,'valid',ix.indisvalid,'primary',ix.indisprimary)::text FROM pg_index ix JOIN pg_class c ON c.oid=ix.indrelid JOIN pg_class i ON i.oid=ix.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
ORDER BY 1,2,3) q) h) IS DISTINCT FROM '90e1ef59aba537c4446a26b695125fc9' THEN RAISE EXCEPTION 'Catalog differs from reconciled rehearsal'; END IF;
IF (SELECT seq_hash FROM (SELECT md5(jsonb_agg(to_jsonb(q) ORDER BY name)::text) AS seq_hash,COUNT(*)::int AS sequence_count FROM (SELECT c.relname AS name,format_type(s.seqtypid,NULL) AS type,s.seqstart,s.seqincrement,s.seqmax,s.seqmin,s.seqcache,s.seqcycle,owner.relname AS owner_table,a.attname AS owner_column FROM pg_sequence s JOIN pg_class c ON c.oid=s.seqrelid JOIN pg_namespace n ON n.oid=c.relnamespace LEFT JOIN pg_depend d ON d.objid=c.oid AND d.deptype IN ('a','i') LEFT JOIN pg_class owner ON owner.oid=d.refobjid LEFT JOIN pg_attribute a ON a.attrelid=owner.oid AND a.attnum=d.refobjsubid WHERE n.nspname='public' ORDER BY c.relname) q) h) IS DISTINCT FROM '3dffa6848a9d993cbe563c97972aed09' THEN RAISE EXCEPTION 'Sequence definitions differ'; END IF;
IF NOT EXISTS (SELECT 1 FROM (SELECT (SELECT count(*) FROM positions) AS positions,(SELECT count(*) FROM fills) AS fills,(SELECT count(*) FROM bars_daily) AS bars,(SELECT max(date) FROM bars_daily) AS last_bar,(SELECT count(*) FROM lab_strategies) AS strategies,(SELECT count(*) FROM lab_studies) AS studies,(SELECT count(*) FROM ai_agent_executions) AS ai_executions,(SELECT count(*) FROM ai_research_assessments) AS ai_assessments,(SELECT count(*) FROM paper_daily_history)+(SELECT count(*) FROM paper_orders)+(SELECT count(*) FROM paper_trades)+(SELECT count(*) FROM paper_holdings) AS old_paper_rows,(SELECT count(*) FROM positions p WHERE p.initial_qty IS DISTINCT FROM COALESCE((SELECT f.qty FROM fills f WHERE f.position_id=p.id AND f.side='BUY' ORDER BY f.id LIMIT 1),p.qty+COALESCE((SELECT SUM(f.qty) FROM fills f WHERE f.position_id=p.id AND f.side='SELL'),0))) AS initial_qty_mismatches,(SELECT count(*) FROM positions p WHERE p.total_reduced_qty IS DISTINCT FROM COALESCE((SELECT SUM(f.qty) FROM fills f WHERE f.position_id=p.id AND f.side='SELL'),0)) AS reduced_qty_mismatches,(SELECT count(*) FROM positions WHERE highest_price_since_entry IS DISTINCT FROM entry_price) AS high_water_mismatches) checks WHERE positions=1 AND fills=2 AND bars=570922 AND last_bar=DATE '2026-12-24' AND strategies=10 AND studies=0 AND ai_executions=7 AND ai_assessments=0 AND old_paper_rows=0 AND initial_qty_mismatches=0 AND reduced_qty_mismatches=0 AND high_water_mismatches=0) THEN RAISE EXCEPTION 'Data preservation checks differ'; END IF; END; $$;

UPDATE public.alembic_version SET version_num='011_ai_research_agents' WHERE version_num='004_historical_ingestion';

DO $$ BEGIN IF (SELECT array_agg(version_num::text) FROM public.alembic_version) IS DISTINCT FROM ARRAY['011_ai_research_agents']::text[] THEN RAISE EXCEPTION 'Revision marker failed'; END IF; END; $$;

SELECT version_num FROM public.alembic_version;
COMMIT;
