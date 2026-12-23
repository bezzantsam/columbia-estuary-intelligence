-- 0006_revoke_truncate_and_sqlite_copy_mode.sql
-- Two forward-only corrections. Applied files 0001-0005 are not edited.
--
-- (a) Privileges that row-level security does not cover.
--
-- CORRECTION to the header comment of 0005_row_level_security.sql. That comment says a
-- non-owner role "can never write, even if it is later granted write privileges by mistake".
-- That is true for INSERT, UPDATE and DELETE only: with no policy for those commands,
-- row-level security refuses the INSERT and lets UPDATE and DELETE see no row. It is FALSE
-- for TRUNCATE. PostgreSQL does not apply row-level security to TRUNCATE (nor to REFERENCES
-- or TRIGGER); a role that holds the TRUNCATE privilege on a cei table can empty it whatever
-- the policies say. This comment supersedes that sentence.
--
-- The guarantee is therefore:
--   * INSERT / UPDATE / DELETE by a non-owner role: refused by row-level security (0005),
--     even if the privilege is granted by mistake;
--   * TRUNCATE (and REFERENCES, TRIGGER): prevented only by NOT GRANTING the privilege.
--     Read-only access depends on that as well as on the policies.
--
-- This file revokes every privilege other than SELECT on all cei tables from PUBLIC and,
-- where the roles exist, from the Supabase API roles `anon` and `authenticated`. On plain
-- PostgreSQL none of these is granted by default, so the statements state the intent and
-- undo a mistaken grant made before this migration ran. They cannot prevent a later GRANT
-- by the owner: do not grant TRUNCATE on a cei table to a role that must be read-only.
-- Tables created by a later migration must repeat the revoke.
--
-- (b) A run mode for the SQLite copy.
--
-- `pg copy-sqlite` used to record its runs as mode 'backfill', the mode of a provider
-- backfill, so the two could not be told apart by mode. The CHECK on cei.ingest_run.mode
-- now also allows 'sqlite_copy' and the command records that. Rows written by an earlier
-- copy keep 'backfill': nothing in the row distinguishes them, so they are not rewritten.
--
-- Nothing here needs superuser.

REVOKE TRUNCATE, INSERT, UPDATE, DELETE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA cei FROM PUBLIC;

DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE TRUNCATE, INSERT, UPDATE, DELETE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA cei FROM %I', r);
        END IF;
    END LOOP;
END
$$;

ALTER TABLE cei.ingest_run DROP CONSTRAINT ingest_run_mode_check;
ALTER TABLE cei.ingest_run ADD CONSTRAINT ingest_run_mode_check
    CHECK (mode IN ('backfill', 'update', 'catalog', 'scene_load', 'sqlite_copy'));

COMMENT ON TABLE cei.ingest_run IS
    'Run lineage: one row per source per ingest run. mode catalog is used by the bathymetry catalog, whose asset table is not ported. mode scene_load is a scene-record load (0003): requests = record files read, observations = scenes written. mode sqlite_copy is a copy from the SQLite store by pg copy-sqlite (0006): requests = 0, observations = rows written; copies made before 0006 were recorded as backfill.';
