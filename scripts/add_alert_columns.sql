-- Run this ONCE against the application's Postgres database after deploying
-- the email + in-app alerting feature.
--
-- Why this is needed: shared/db.py's init_db() runs
-- Base.metadata.create_all() on every startup, which only creates MISSING
-- TABLES - it never alters an existing table's columns (this bit the
-- project once already with `fix_sql`). The two new columns below
-- (shared/models.py -> Finding) will NOT appear on their own no matter how
-- many times the engine/api restart - this script is the only way they land.
--
-- Safe to run multiple times (IF NOT EXISTS) and safe to run before or
-- after upgrading the engine/api images - existing rows just get NULL in
-- both new columns, which is exactly the "never alerted / never
-- acknowledged yet" starting state the code already expects.

ALTER TABLE findings ADD COLUMN IF NOT EXISTS alerted_at TIMESTAMP NULL;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS acknowledged_at TIMESTAMP NULL;
