-- Comprehensive, idempotent catch-up script for the application Postgres
-- database. Run this ONCE against the real production database whenever
-- you see a `psycopg2.errors.UndefinedColumn` / "column ... does not
-- exist" error from the engine or API - it adds every column that
-- shared/models.py currently defines, for every table, in one pass.
--
-- WHY THIS EXISTS
-- shared/db.py's init_db() runs Base.metadata.create_all() on every
-- startup, which creates MISSING TABLES only - it never alters an
-- existing table to add a column the model has gained since that table
-- was first created. This has happened at least three times now as the app grew
-- (fix_sql, then alerted_at/acknowledged_at, and evidently at least one
-- more column somewhere, based on the errors you're seeing) - each time
-- it does, whichever database was created BEFORE that column existed in
-- the model needs this kind of script run against it once. There was
-- previously only a narrow script (scripts/add_alert_columns.sql,
-- alerted_at/acknowledged_at only) - it did not cover fix_sql or
-- anything else, which is the gap you ran into. This script replaces it
-- going forward: it is safe to run instead of, or in addition to, the
-- narrower one.
--
-- SAFETY
-- - Every statement uses ADD COLUMN IF NOT EXISTS - already-present
--   columns are a no-op, so this is safe to run against a fully
--   up-to-date database, safe to run more than once, and safe to run
--   without knowing exactly which columns your production tables are
--   missing.
-- - Every added column is created WITHOUT a NOT NULL constraint, even
--   for a handful of fields the Python model marks nullable=False
--   (e.g. findings.title_en). This is deliberate: adding a NOT NULL
--   column to a table that already has rows fails unless every existing
--   row gets a value, and guessing a safe default for old rows is an
--   app-specific judgment call this generic script can't make. The
--   practical effect is identical either way for a column this old -
--   if it were truly missing, existing rows will read as NULL/empty
--   for that field going forward, same as any other backfill gap.
-- - Table/primary-key columns themselves are NOT touched here - if the
--   table exists at all (which it must, for you to be hitting a
--   column-level error), its primary key already exists too.
--
-- After running this, if you still see a "column does not exist" (or
-- "relation does not exist") error, it means a column has been added to
-- the model that isn't listed below yet - tell me the exact error and
-- which table/column it names, and I'll add it here.

-- --- findings --------------------------------------------------------
ALTER TABLE findings ADD COLUMN IF NOT EXISTS server_name VARCHAR(128);
ALTER TABLE findings ADD COLUMN IF NOT EXISTS category VARCHAR(32);
ALTER TABLE findings ADD COLUMN IF NOT EXISTS severity VARCHAR(16);
ALTER TABLE findings ADD COLUMN IF NOT EXISTS finding_key VARCHAR(128);
ALTER TABLE findings ADD COLUMN IF NOT EXISTS title_en VARCHAR(256);
ALTER TABLE findings ADD COLUMN IF NOT EXISTS title_ar VARCHAR(256);
ALTER TABLE findings ADD COLUMN IF NOT EXISTS description_en TEXT;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS description_ar TEXT;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS recommendation_en TEXT;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS recommendation_ar TEXT;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS metric_value DOUBLE PRECISION;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS metric_unit VARCHAR(32);
ALTER TABLE findings ADD COLUMN IF NOT EXISTS raw_data JSON;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS fix_sql TEXT;                    -- the column from your error
ALTER TABLE findings ADD COLUMN IF NOT EXISTS narrative_source VARCHAR(16);
ALTER TABLE findings ADD COLUMN IF NOT EXISTS status VARCHAR(16);
ALTER TABLE findings ADD COLUMN IF NOT EXISTS detected_at TIMESTAMP;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMP;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS resolved_at TIMESTAMP;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS alerted_at TIMESTAMP;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS acknowledged_at TIMESTAMP;

-- --- snapshots ---------------------------------------------------------
ALTER TABLE snapshots ADD COLUMN IF NOT EXISTS captured_at TIMESTAMP;
ALTER TABLE snapshots ADD COLUMN IF NOT EXISTS data JSON;

-- --- query_samples -----------------------------------------------------
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS server_name VARCHAR(128);
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS query_hash VARCHAR(64);
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS sql_text TEXT;
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS database_name VARCHAR(128);
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS execution_count INTEGER;
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS avg_cpu_ms DOUBLE PRECISION;
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS avg_duration_ms DOUBLE PRECISION;
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS avg_logical_reads DOUBLE PRECISION;
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS total_cpu_ms DOUBLE PRECISION;
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS plan_xml TEXT;
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS plan_graph JSON;             -- Execution Plan Hotspot View
ALTER TABLE query_samples ADD COLUMN IF NOT EXISTS captured_at TIMESTAMP;

-- --- health_summary ------------------------------------------------------
ALTER TABLE health_summary ADD COLUMN IF NOT EXISTS status VARCHAR(16);
ALTER TABLE health_summary ADD COLUMN IF NOT EXISTS summary_en TEXT;
ALTER TABLE health_summary ADD COLUMN IF NOT EXISTS summary_ar TEXT;
ALTER TABLE health_summary ADD COLUMN IF NOT EXISTS critical_count INTEGER;
ALTER TABLE health_summary ADD COLUMN IF NOT EXISTS warning_count INTEGER;
ALTER TABLE health_summary ADD COLUMN IF NOT EXISTS info_count INTEGER;
ALTER TABLE health_summary ADD COLUMN IF NOT EXISTS narrative_source VARCHAR(16);
ALTER TABLE health_summary ADD COLUMN IF NOT EXISTS generated_at TIMESTAMP;

-- --- wait_type_explanations ---------------------------------------------
ALTER TABLE wait_type_explanations ADD COLUMN IF NOT EXISTS explanation_en TEXT;
ALTER TABLE wait_type_explanations ADD COLUMN IF NOT EXISTS explanation_ar TEXT;
ALTER TABLE wait_type_explanations ADD COLUMN IF NOT EXISTS guidance_en TEXT;
ALTER TABLE wait_type_explanations ADD COLUMN IF NOT EXISTS guidance_ar TEXT;
ALTER TABLE wait_type_explanations ADD COLUMN IF NOT EXISTS narrative_source VARCHAR(16);
ALTER TABLE wait_type_explanations ADD COLUMN IF NOT EXISTS generated_at TIMESTAMP;

-- --- finding_correlations -------------------------------------------------
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS server_name VARCHAR(128);
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS rule_key VARCHAR(64);
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS severity VARCHAR(16);
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS title_en VARCHAR(256);
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS title_ar VARCHAR(256);
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS narrative_en TEXT;
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS narrative_ar TEXT;
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS related_finding_ids JSON;
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS narrative_source VARCHAR(16);
ALTER TABLE finding_correlations ADD COLUMN IF NOT EXISTS generated_at TIMESTAMP;
