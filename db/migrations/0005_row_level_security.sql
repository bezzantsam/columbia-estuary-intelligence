-- 0005_row_level_security.sql
-- Read-only access for everyone who is not the table owner.
--
-- Row-level security is enabled on every cei table with ONE policy: SELECT for all rows.
-- No INSERT/UPDATE/DELETE policy exists, so a non-owner role can never write, even if it
-- is later granted write privileges by mistake. Writes use the service connection:
--   * plain PostgreSQL: the role that owns the tables (the one that ran the migrations);
--   * Supabase: the `postgres` role (owner) or `service_role` (BYPASSRLS).
-- Table owners are not subject to RLS (FORCE ROW LEVEL SECURITY is deliberately not set).
--
-- Role-agnostic: policies are granted TO PUBLIC, so this file runs unchanged on plain
-- PostgreSQL. The Supabase API roles `anon` and `authenticated` get SELECT privileges only
-- if those roles exist (guarded DO block). Nothing here needs superuser.

DO $$
DECLARE
    t record;
BEGIN
    FOR t IN
        SELECT c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'cei' AND c.relkind = 'r'
        ORDER BY c.relname
    LOOP
        EXECUTE format('ALTER TABLE cei.%I ENABLE ROW LEVEL SECURITY', t.relname);
        EXECUTE format('DROP POLICY IF EXISTS %I ON cei.%I', t.relname || '_read_all', t.relname);
        EXECUTE format('CREATE POLICY %I ON cei.%I FOR SELECT TO PUBLIC USING (true)',
                       t.relname || '_read_all', t.relname);
    END LOOP;
END
$$;

-- Supabase API roles: read-only privileges, only where the roles exist.
DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('GRANT USAGE ON SCHEMA cei TO %I', r);
            EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA cei TO %I', r);
            EXECUTE format('GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA cei TO %I', r);
            EXECUTE format('REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA cei FROM %I', r);
        END IF;
    END LOOP;
END
$$;
