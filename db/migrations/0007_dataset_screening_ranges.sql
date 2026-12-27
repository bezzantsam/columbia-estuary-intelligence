-- 0007_dataset_screening_ranges.sql
-- Plausible ranges for one dataset, checked before the general range of the variable.
-- Applied files 0001-0006 are not edited.
--
-- Why: the SQLite view observations_screened applies units.SITE_RANGES before
-- units.PLAUSIBLE_RANGES (ingest/core.py Store._create_screen_view). The PostgreSQL view had
-- only the general ranges, so SATURN-02 salinity read while the sensors were out of the water
-- was flagged in SQLite and passed here. The view below gives the same flags as SQLite.
--
-- Rows are units.SITE_RANGES. A change there needs a new migration (tests/pg/
-- test_schema_constraints.py compares the two). Stored observations are never changed.
--
-- Nothing here needs superuser.

CREATE TABLE cei.dataset_range (
    source_id      text NOT NULL REFERENCES cei.source (source_id),
    dataset        text NOT NULL CHECK (dataset <> ''),
    variable       text NOT NULL REFERENCES cei.variable (variable),
    plausible_min  double precision NOT NULL,
    plausible_max  double precision NOT NULL,
    reason         text NOT NULL CHECK (reason <> ''),
    PRIMARY KEY (source_id, dataset, variable),
    CONSTRAINT dataset_range_ordered CHECK (plausible_min <= plausible_max)
);
COMMENT ON TABLE cei.dataset_range IS
    'Inclusive plausible bounds for one variable of one dataset, in the canonical unit (units.SITE_RANGES). Used by cei.observations_screened instead of the bounds in cei.variable. Bounds flag values; they never reject or change a stored observation.';

INSERT INTO cei.dataset_range (source_id, dataset, variable, plausible_min, plausible_max, reason) VALUES
    ('cmop_saturn', 'saturn02_100_P_CT',  'salinity',  5, 42, 'ocean buoy, 1 m: river water is diluted before it gets there; lower readings are the sensor out of the water'),
    ('cmop_saturn', 'saturn02_600_P_CT',  'salinity', 25, 42, 'ocean buoy, 6 m: in sea water; lower readings are the sensor out of the water'),
    ('cmop_saturn', 'saturn02_1100_P_CT', 'salinity', 25, 42, 'ocean buoy, 11 m: in sea water; lower readings are the sensor out of the water'),
    ('cmop_saturn', 'saturn02_1600_P_CT', 'salinity', 25, 42, 'ocean buoy, 16 m: in sea water; lower readings are the sensor out of the water'),
    ('cmop_saturn', 'saturn02_2100_P_CT', 'salinity', 25, 42, 'ocean buoy, 21 m: in sea water; lower readings are the sensor out of the water'),
    ('cmop_saturn', 'saturn02_3500_P_CT', 'salinity', 25, 42, 'ocean buoy, 35 m: in sea water; lower readings are the sensor out of the water');

-- Same columns in the same order, so the view is replaced in place and keeps its grants.
CREATE OR REPLACE VIEW cei.observations_screened
WITH (security_invoker = true) AS
SELECT o.*,
       CASE WHEN o.value IS NULL THEN 'null_value'
            WHEN coalesce(d.plausible_min, v.plausible_min) IS NULL THEN 'no_range_defined'
            WHEN o.value BETWEEN coalesce(d.plausible_min, v.plausible_min)
                             AND coalesce(d.plausible_max, v.plausible_max) THEN 'pass'
            ELSE 'out_of_plausible_range' END AS screen_flag
FROM cei.observation o
JOIN cei.variable v ON v.variable = o.variable
LEFT JOIN cei.dataset_range d
       ON d.source_id = o.source_id AND d.dataset = o.dataset AND d.variable = o.variable;
COMMENT ON VIEW cei.observations_screened IS
    'Every observation plus screen_flag from the inclusive plausible range of its dataset (cei.dataset_range) or, where there is none, of its variable (cei.variable). Flags only; stored values are never altered or removed.';

-- Row-level security and privileges, as 0005 and 0006 did for the tables that existed then.
ALTER TABLE cei.dataset_range ENABLE ROW LEVEL SECURITY;
CREATE POLICY dataset_range_read_all ON cei.dataset_range FOR SELECT TO PUBLIC USING (true);

-- The view runs with the caller's rights, so every role that could read it must also be able to
-- read this table. Give SELECT, and nothing else, to the roles that hold SELECT on cei.variable
-- (on Supabase that includes `anon` and `authenticated`, granted by 0005).
DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON cei.dataset_range FROM %I', r);
        END IF;
    END LOOP;
    REVOKE ALL ON cei.dataset_range FROM PUBLIC;

    FOR r IN
        SELECT DISTINCT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(g.rolname) END
        FROM pg_class c
        CROSS JOIN LATERAL aclexplode(c.relacl) a
        LEFT JOIN pg_roles g ON g.oid = a.grantee
        WHERE c.oid = 'cei.variable'::regclass
          AND a.privilege_type = 'SELECT' AND a.grantee <> c.relowner
    LOOP
        EXECUTE format('GRANT SELECT ON cei.dataset_range TO %s', r);   -- r is already quoted
    END LOOP;
END
$$;
