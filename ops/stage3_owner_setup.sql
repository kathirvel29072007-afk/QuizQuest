-- ops/stage3_owner_setup.sql
-- Run ONCE as the table owner (postgres).
-- Safe to re-run: if migration 001 is already recorded, it does nothing.
-- Requires psql 10 or later (for \if and \ir).
-- Run from the QuizQuest folder with:
--   psql -h localhost -p 5432 -U postgres -d quizquest_db -f ops/stage3_owner_setup.sql
\set ON_ERROR_STOP on

BEGIN;

-- Create the migration record table only if it doesn't exist (owner has the privilege)
CREATE TABLE IF NOT EXISTS schema_migrations (
    name TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- The Flask app's role may read and record migrations, and nothing more
GRANT SELECT, INSERT ON schema_migrations TO kathirvel;

-- Stop a second owner session from applying the same migration at the same time
LOCK TABLE schema_migrations IN EXCLUSIVE MODE;

-- Check whether migration 001 is already recorded
SELECT NOT EXISTS (
    SELECT 1 FROM schema_migrations
    WHERE name = '001_stage3_publish_and_autosave.sql'
) AS needs_apply \gset

\if :needs_apply
    \echo 'Applying 001_stage3_publish_and_autosave.sql'
    -- \ir resolves the path relative to THIS script's folder (ops/), so it works from any working directory
    \ir ../migrations/001_stage3_publish_and_autosave.sql
    INSERT INTO schema_migrations (name) VALUES ('001_stage3_publish_and_autosave.sql');
\else
    \echo 'Migration 001 is already applied. Nothing to do.'
\endif

COMMIT;
