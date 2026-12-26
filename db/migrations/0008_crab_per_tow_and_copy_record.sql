-- 0008_crab_per_tow_and_copy_record.sql
-- (a) One row per survey tow, including the tows that caught no crab.
-- (b) What each complete copy from the SQLite store has already brought over.
-- (c) A depth is a finite number or NULL.
-- Applied files 0001-0007 are not edited. No stored observation is changed.
--
-- Nothing here needs superuser.

-- ---------------------------------------------------------------------------
-- (a) nwfsc_dungeness_per_tow: port of the SQLite view of the same name
-- (ingest/core.py Store._create_trawl_per_tow_view).
--
-- Why: the NWFSC catch table lists only the tows that caught Dungeness crab. An average over
-- the stored catch rows therefore leaves out every empty tow and comes out too high. A tow with
-- no catch row is a zero ONLY if the catch data of its year were fetched, so:
--   caught         a catch row exists;
--   zero_inferred  no catch row, but other catch rows exist for that year: *_filled is 0;
--   unknown        no catch row at all for that year: *_filled is NULL, never 0.
-- Same columns as in SQLite, plus data_origin: synthetic catches must not make a real year look
-- fetched. tow_date is a local date label at 00:00:00Z (time_basis local_day), not an instant.
-- MIN of text is taken in byte order, as SQLite does, whatever the collation of the database.
-- MATERIALIZED: each part is computed once. The trawl rows are few among millions, so the planner
-- often expects a single tow and would otherwise recompute all catches for every one.
-- ---------------------------------------------------------------------------
CREATE VIEW cei.nwfsc_dungeness_per_tow
WITH (security_invoker = true) AS
WITH tows AS MATERIALIZED (
    SELECT station_id AS trawl_id, data_origin, min(timestamp_utc) AS tow_date, min(latitude) AS latitude,
           min(longitude) AS longitude, min(depth_m) AS depth_m, min(quality_flag COLLATE "C") AS performance
    FROM cei.observation WHERE source_id = 'nwfsc_trawl' AND dataset = 'haul' GROUP BY station_id, data_origin),
catches AS MATERIALIZED (
    SELECT station_id AS trawl_id, data_origin,
           max(value) FILTER (WHERE variable = 'dungeness_crab_count') AS crab_count,
           max(value) FILTER (WHERE variable = 'dungeness_crab_weight') AS crab_weight_kg,
           max(value) FILTER (WHERE variable = 'dungeness_crab_cpue') AS crab_cpue_kg_per_ha
    FROM cei.observation WHERE source_id = 'nwfsc_trawl' AND dataset = 'catch' GROUP BY station_id, data_origin),
catch_years AS MATERIALIZED (
    SELECT DISTINCT extract(year FROM timestamp_utc AT TIME ZONE 'UTC') AS yr, data_origin
    FROM cei.observation WHERE source_id = 'nwfsc_trawl' AND dataset = 'catch')
SELECT t.trawl_id, t.tow_date, t.latitude, t.longitude, t.depth_m, t.performance,
       CASE WHEN c.trawl_id IS NOT NULL THEN 'caught'
            WHEN y.yr IS NOT NULL THEN 'zero_inferred' ELSE 'unknown' END AS catch_status,
       c.crab_count, c.crab_weight_kg, c.crab_cpue_kg_per_ha,
       CASE WHEN c.trawl_id IS NOT NULL THEN c.crab_count WHEN y.yr IS NOT NULL THEN 0 END AS crab_count_filled,
       CASE WHEN c.trawl_id IS NOT NULL THEN c.crab_weight_kg WHEN y.yr IS NOT NULL THEN 0 END AS crab_weight_kg_filled,
       CASE WHEN c.trawl_id IS NOT NULL THEN c.crab_cpue_kg_per_ha WHEN y.yr IS NOT NULL THEN 0 END AS crab_cpue_kg_per_ha_filled,
       t.data_origin
FROM tows t
LEFT JOIN catches c ON c.trawl_id = t.trawl_id AND c.data_origin = t.data_origin
LEFT JOIN catch_years y ON y.yr = extract(year FROM t.tow_date AT TIME ZONE 'UTC') AND y.data_origin = t.data_origin;
COMMENT ON VIEW cei.nwfsc_dungeness_per_tow IS
    'One row per NWFSC bottom-trawl tow in the Columbia-mouth box with its Dungeness crab catch. catch_status: caught; zero_inferred (no catch row, but catches of that year are stored, so *_filled is 0); unknown (no catch of that year is stored, so *_filled is NULL: unknown is not zero). Average *_filled over its non-NULL rows; the columns without _filled hold only tows that caught crab.';

-- ---------------------------------------------------------------------------
-- (b) sqlite_copy: one row per COMPLETE `pg copy-sqlite` run that brought something new.
--
-- A SQLite observation names the SQLite run that wrote it, and a finished run writes nothing
-- more. So once every row of a finished run has been read and stored, no later copy needs to read
-- that run again. The row is written in the same transaction that marks the copy succeeded: a
-- copy that failed or was killed leaves none, and the next one reads everything it may have missed.
-- ---------------------------------------------------------------------------
CREATE TABLE cei.sqlite_copy (
    run_id          text PRIMARY KEY REFERENCES cei.ingest_run (run_id),
    variables       text[],         -- the selection that was copied; NULL = every variable
    first_day       date,           -- inclusive UTC day of timestamp_utc; NULL = no limit
    last_day        date,           -- inclusive UTC day of timestamp_utc; NULL = no limit
    sqlite_run_ids  text[] NOT NULL CHECK (cardinality(sqlite_run_ids) > 0),
    CONSTRAINT sqlite_copy_days_ordered CHECK (last_day >= first_day)
);
COMMENT ON TABLE cei.sqlite_copy IS
    'What a complete copy from the SQLite store covered: run_id is the copy (cei.ingest_run, mode sqlite_copy), sqlite_run_ids are the SQLite ingest_runs of that source whose rows inside the selection are all stored here. A later copy of the same or a narrower selection does not read them again. A SQLite run that was still running, or that had a row PostgreSQL refused, is not listed.';

-- ---------------------------------------------------------------------------
-- (c) The API returns depth_m as JSON, which has no NaN or Infinity. observation.value already
-- has this rule; every parser stores a missing depth as NULL.
-- ---------------------------------------------------------------------------
ALTER TABLE cei.observation ADD CONSTRAINT observation_depth_finite
    CHECK (depth_m IS NULL OR depth_m NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8));
COMMENT ON COLUMN cei.observation.depth_m IS
    'Depth in metres, positive down; NULL when the provider states none. The zero level differs by mounting (docs/DATA_DICTIONARY.md): below the water surface for floating sensors, below mean sea level for fixed ones.';

-- Row-level security and privileges, as 0007 did for the table it added: read-only for everyone
-- who is not the owner, and SELECT for the roles that can already read what the object is made of.
ALTER TABLE cei.sqlite_copy ENABLE ROW LEVEL SECURITY;
CREATE POLICY sqlite_copy_read_all ON cei.sqlite_copy FOR SELECT TO PUBLIC USING (true);

DO $$
DECLARE
    pair text[];
    r text;
BEGIN
    FOREACH pair SLICE 1 IN ARRAY ARRAY[['nwfsc_dungeness_per_tow', 'observation'], ['sqlite_copy', 'ingest_run']] LOOP
        FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                EXECUTE format('REVOKE ALL ON cei.%I FROM %I', pair[1], r);
            END IF;
        END LOOP;
        EXECUTE format('REVOKE ALL ON cei.%I FROM PUBLIC', pair[1]);

        FOR r IN
            SELECT DISTINCT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(g.rolname) END
            FROM pg_class c
            CROSS JOIN LATERAL aclexplode(c.relacl) a
            LEFT JOIN pg_roles g ON g.oid = a.grantee
            WHERE c.oid = format('cei.%I', pair[2])::regclass
              AND a.privilege_type = 'SELECT' AND a.grantee <> c.relowner
        LOOP
            EXECUTE format('GRANT SELECT ON cei.%I TO %s', pair[1], r);   -- r is already quoted
        END LOOP;
    END LOOP;
END
$$;
