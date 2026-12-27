-- 0010_review_time_finite_numbers_and_origins.sql
-- (a) When a person reviewed a scene.
-- (b) No number column takes NaN or Infinity; "degrees true" to deg_true must not change the number.
-- (c) A synthetic reading is never matched to a real scene.
-- (d) A crab catch that was never copied is unknown, not zero.
-- Applied files 0001-0009 are not edited. No stored row is changed.
--
-- Nothing here needs superuser.

-- ---------------------------------------------------------------------------
-- (a) A review is made with `pg review` and is of the record that was stored at that time.
-- The rule for a record that is loaded again is in pg/scenes.py (_REVIEW_RULE).
-- ---------------------------------------------------------------------------
ALTER TABLE cei.scene ADD COLUMN manual_reviewed_at_utc timestamptz;
COMMENT ON COLUMN cei.scene.manual_reviewed_at_utc IS
    'When a person last set manual_review_status with `pg review`; NULL when nobody has. If the record changed after that, the status is pending again and manual_review_note holds the earlier review. Who reviewed is not stored.';

-- ---------------------------------------------------------------------------
-- (b) PostgreSQL counts NaN as larger than every number, so NaN and Infinity pass CHECK (x > 0);
-- and a CHECK that compares with a NULL passes whatever the other side is. JSON has no word for
-- either value. 0008 and 0009 closed this for depth_m and the medians; these are the other columns.
--
-- A stored value that breaks a rule stops the migration here, by name. It is not corrected: which
-- number is right is not known to a migration.
-- ---------------------------------------------------------------------------
DO $$
DECLARE
    found bigint;
    named text;
BEGIN
    WITH number(place, name, value) AS (
        SELECT format('scene %s', s.provider_scene_id), 'cloud_cover_source_value', s.cloud_cover_source_value
        FROM cei.scene s
        UNION ALL
        SELECT format('scene_condition %s %s', s.provider_scene_id, c.variable), v.name, v.value
        FROM cei.scene_condition c JOIN cei.scene s USING (scene_id) CROSS JOIN LATERAL (VALUES
            ('tolerance_minutes', c.tolerance_minutes), ('offset_minutes', c.offset_minutes),
            ('original_value', c.original_value)) AS v(name, value)
        UNION ALL
        SELECT format('scene_tide_change %s %s', s.provider_scene_id, t.station_id), v.name, v.value
        FROM cei.scene_tide_change t JOIN cei.scene s USING (scene_id) CROSS JOIN LATERAL (VALUES
            ('lookback_hours', t.lookback_hours), ('tolerance_minutes', t.tolerance_minutes),
            ('at_value_m', t.at_value_m), ('before_value_m', t.before_value_m)) AS v(name, value)
        UNION ALL
        SELECT format('variable %s', x.variable), v.name, v.value
        FROM cei.variable x CROSS JOIN LATERAL (VALUES
            ('plausible_min', x.plausible_min), ('plausible_max', x.plausible_max)) AS v(name, value)
        UNION ALL
        SELECT format('dataset_range %s %s %s', d.source_id, d.dataset, d.variable), v.name, v.value
        FROM cei.dataset_range d CROSS JOIN LATERAL (VALUES
            ('plausible_min', d.plausible_min), ('plausible_max', d.plausible_max)) AS v(name, value)
    ), broken(line) AS (
        SELECT format('%s: %s is %s', place, name, value) FROM number
        WHERE value IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)
        UNION ALL
        SELECT format('scene_condition %s %s: %s degrees true became %s deg_true',
                      s.provider_scene_id, c.variable, c.original_value, c.value)
        FROM cei.scene_condition c JOIN cei.scene s USING (scene_id)
        WHERE c.original_unit = 'degrees true' AND c.unit = 'deg_true' AND c.value <> c.original_value
    )
    SELECT count(*), string_agg(line, '; ' ORDER BY line) FILTER (WHERE nr <= 10)
    INTO found, named FROM (SELECT line, row_number() OVER (ORDER BY line) AS nr FROM broken) AS b;
    IF found > 0 THEN
        RAISE EXCEPTION '% stored value(s) are not a finite number or were changed by a conversion that must not change them. Correct each value with UPDATE, or delete the scene it belongs to (DELETE FROM cei.scene WHERE provider_scene_id = ...); run migrate again; then bring a deleted scene back with load-scenes. %: %',
            found, CASE WHEN found > 10 THEN 'The first 10' ELSE 'They are' END, named;
    END IF;
END
$$;

ALTER TABLE cei.scene
    ADD CONSTRAINT scene_cloud_cover_source_value_finite
        CHECK (cloud_cover_source_value NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8));
ALTER TABLE cei.scene_condition
    ADD CONSTRAINT scene_condition_tolerance_finite
        CHECK (tolerance_minutes NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)),
    ADD CONSTRAINT scene_condition_offset_finite
        CHECK (offset_minutes NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)),
    ADD CONSTRAINT scene_condition_original_value_finite
        CHECK (original_value NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)),
    -- As in 0003, plus one pair: the scene loader writes a wind direction as "degrees true" and deg_true.
    DROP CONSTRAINT scene_condition_conversion,
    ADD CONSTRAINT scene_condition_conversion CHECK (
        value IS NULL OR original_value IS NULL OR original_unit IS NULL
        OR (original_unit = unit AND value = original_value)
        OR (original_unit = 'degrees true' AND unit = 'deg_true' AND value = original_value)
        OR (original_unit IN ('ft^3/s', 'ft3/s') AND unit = 'm3/s'
            AND abs(value - original_value * 0.028316846592) <= 1e-9 * greatest(abs(value), 1.0))
        OR (original_unit <> unit
            AND NOT (original_unit = 'degrees true' AND unit = 'deg_true')
            AND NOT (original_unit IN ('ft^3/s', 'ft3/s') AND unit = 'm3/s')));
ALTER TABLE cei.scene_tide_change
    ADD CONSTRAINT scene_tide_change_lookback_finite
        CHECK (lookback_hours NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)),
    ADD CONSTRAINT scene_tide_change_tolerance_finite
        CHECK (tolerance_minutes NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)),
    ADD CONSTRAINT scene_tide_change_readings_finite
        CHECK (at_value_m NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)
               AND before_value_m NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8));
ALTER TABLE cei.variable
    ADD CONSTRAINT variable_plausible_range_finite
        CHECK (plausible_min NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)
               AND plausible_max NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8));
ALTER TABLE cei.dataset_range
    ADD CONSTRAINT dataset_range_plausible_range_finite
        CHECK (plausible_min NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)
               AND plausible_max NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8));

-- ---------------------------------------------------------------------------
-- (c) The nearest reading now has to be of one origin. The function of 0004 keeps its arguments and
-- its callers. It means real readings, except at a station whose id says SYNTHETIC_, which can only
-- be synthetic (station_synthetic_prefix_labeled, 0001). Pass p_data_origin to choose.
-- ---------------------------------------------------------------------------
CREATE FUNCTION cei.nearest_observation(
    p_variable    text,
    p_station_id  text,
    p_at          timestamptz,
    p_tolerance   interval,
    p_source_id   text,
    p_data_origin text)
RETURNS TABLE (
    source_id      text,
    dataset        text,
    station_id     text,
    variable       text,
    aggregation    text,
    timestamp_utc  timestamptz,
    value          double precision,
    unit           text,
    offset_minutes double precision,
    original_value text,
    original_unit  text,
    vertical_datum text,
    quality_flag   text,
    qualifier      text,
    raw_sha256     text,
    data_origin    text)
LANGUAGE sql STABLE PARALLEL SAFE
AS $$
    SELECT o.source_id, o.dataset, o.station_id, o.variable, o.aggregation, o.timestamp_utc,
           o.value, o.unit,
           round((abs(extract(epoch FROM (o.timestamp_utc - p_at))) / 60.0)::numeric, 2)::double precision,
           o.original_value, o.original_unit, o.vertical_datum, o.quality_flag, o.qualifier,
           o.raw_sha256, o.data_origin
    FROM cei.observation o
    WHERE o.variable = p_variable
      AND o.station_id = p_station_id
      AND o.data_origin = p_data_origin
      AND (p_source_id IS NULL OR o.source_id = p_source_id)
      AND o.time_basis = 'instant_utc'          -- date-labelled rows are not instants
      AND o.value IS NOT NULL                   -- provider-missing values are skipped, not filled
      AND o.timestamp_utc BETWEEN p_at - p_tolerance AND p_at + p_tolerance
    ORDER BY abs(extract(epoch FROM (o.timestamp_utc - p_at))), o.timestamp_utc,
             o.source_id, o.dataset, o.aggregation
    LIMIT 1
$$;
COMMENT ON FUNCTION cei.nearest_observation(text, text, timestamptz, interval, text, text) IS
    'Nearest non-null instant_utc observation of one data_origin (real or synthetic) of a variable at a station within +/- tolerance of an instant; zero rows if none. Never interpolates. offset_minutes is rounded to 2 decimals; the tolerance test uses the unrounded time difference.';

CREATE OR REPLACE FUNCTION cei.nearest_observation(
    p_variable   text,
    p_station_id text,
    p_at         timestamptz,
    p_tolerance  interval,
    p_source_id  text DEFAULT NULL)
RETURNS TABLE (
    source_id      text,
    dataset        text,
    station_id     text,
    variable       text,
    aggregation    text,
    timestamp_utc  timestamptz,
    value          double precision,
    unit           text,
    offset_minutes double precision,
    original_value text,
    original_unit  text,
    vertical_datum text,
    quality_flag   text,
    qualifier      text,
    raw_sha256     text,
    data_origin    text)
LANGUAGE sql STABLE PARALLEL SAFE
AS $$
    SELECT * FROM cei.nearest_observation(p_variable, p_station_id, p_at, p_tolerance, p_source_id,
        CASE WHEN left(p_station_id, 10) = 'SYNTHETIC_' THEN 'synthetic' ELSE 'real' END)
$$;
COMMENT ON FUNCTION cei.nearest_observation(text, text, timestamptz, interval, text) IS
    'As the function with p_data_origin, for real observations; for synthetic ones at a station whose id starts with SYNTHETIC_.';

CREATE OR REPLACE VIEW cei.v_scene_nearest_observation
WITH (security_invoker = true) AS
SELECT
    s.scene_id, s.provider, s.provider_scene_id, s.acquired_utc, s.data_origin,
    c.variable, c.unit, c.source_id, c.station_id, c.tolerance_minutes,
    c.matched               AS recorded_matched,
    c.value                 AS recorded_value,
    c.matched_timestamp_utc AS recorded_timestamp_utc,
    c.offset_minutes        AS recorded_offset_minutes,
    (n.timestamp_utc IS NOT NULL) AS live_matched,
    n.value                 AS live_value,
    n.timestamp_utc         AS live_timestamp_utc,
    n.offset_minutes        AS live_offset_minutes,
    n.dataset               AS live_dataset,
    n.quality_flag          AS live_quality_flag,
    n.data_origin           AS live_data_origin,
    n.value - c.value       AS live_minus_recorded
FROM cei.scene s
JOIN cei.scene_condition c ON c.scene_id = s.scene_id
LEFT JOIN LATERAL cei.nearest_observation(
    c.variable, c.station_id, s.acquired_utc,
    make_interval(secs => c.tolerance_minutes * 60.0), c.source_id, s.data_origin) n ON true;
COMMENT ON VIEW cei.v_scene_nearest_observation IS
    'Each recorded scene condition beside the nearest observation found live in cei.observation (same variable, station, tolerance and data_origin; never interpolated). Use it to cross-check a record against the store.';

-- ---------------------------------------------------------------------------
-- (d) nwfsc_dungeness_per_tow, as in 0008 except for when a missing catch is a zero.
--
-- 0008 asked only whether any catch of that year was stored. `pg copy-sqlite` can bring one catch
-- variable, or a part of a year, or both, and the rest then came out as 0. Now a column is filled
-- with 0 only if (1) that variable has a catch stored in that year, and (2) a complete fetch or copy
-- covered that variable on the day of the tow. A fetch always brings all three variables with the
-- hauls. A copy says what it covered in cei.sqlite_copy; one made before 0008 does not, and counts
-- for nothing until copy-sqlite is run again. So does a fetch with no request: that was a copy too.
-- A copy without dates covers every day, but only the tows that were in the SQLite store when it
-- started: a tow that was ingested later can have come here with a copy of other variables.
--
-- The SQLite view keeps the rule of 0008. There, hauls and catches of the same days are always
-- written together, by one fetch in one transaction. The rows of a complete copy are the same in both.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW cei.nwfsc_dungeness_per_tow
WITH (security_invoker = true) AS
WITH tows AS MATERIALIZED (
    SELECT station_id AS trawl_id, data_origin, min(timestamp_utc) AS tow_date, min(latitude) AS latitude,
           min(longitude) AS longitude, min(depth_m) AS depth_m, min(quality_flag COLLATE "C") AS performance,
           min(ingested_at_utc) AS ingested
    FROM cei.observation WHERE source_id = 'nwfsc_trawl' AND dataset = 'haul' GROUP BY station_id, data_origin),
catches AS MATERIALIZED (
    SELECT station_id AS trawl_id, data_origin,
           max(value) FILTER (WHERE variable = 'dungeness_crab_count') AS crab_count,
           max(value) FILTER (WHERE variable = 'dungeness_crab_weight') AS crab_weight_kg,
           max(value) FILTER (WHERE variable = 'dungeness_crab_cpue') AS crab_cpue_kg_per_ha
    FROM cei.observation WHERE source_id = 'nwfsc_trawl' AND dataset = 'catch'
      AND variable IN ('dungeness_crab_count', 'dungeness_crab_weight', 'dungeness_crab_cpue')
    GROUP BY station_id, data_origin),
catch_years AS MATERIALIZED (
    SELECT extract(year FROM timestamp_utc AT TIME ZONE 'UTC') AS yr, data_origin,
           array_agg(DISTINCT variable) AS variables
    FROM cei.observation WHERE source_id = 'nwfsc_trawl' AND dataset = 'catch'
      AND variable IN ('dungeness_crab_count', 'dungeness_crab_weight', 'dungeness_crab_cpue')
    GROUP BY 1, 2),
covered AS MATERIALIZED (   -- variables NULL = every variable; a day NULL = no limit; copied_at NULL = a fetch
    SELECT data_origin, NULL::text[] AS variables, window_start AS first_day, window_end AS last_day,
           NULL::timestamptz AS copied_at
    FROM cei.ingest_run
    WHERE source_id = 'nwfsc_trawl' AND mode IN ('backfill', 'update') AND status = 'succeeded' AND requests > 0
    UNION ALL
    SELECT r.data_origin, k.variables, k.first_day, k.last_day, r.started_at_utc
    FROM cei.sqlite_copy k JOIN cei.ingest_run r USING (run_id)
    WHERE r.source_id = 'nwfsc_trawl' AND r.status = 'succeeded')
SELECT t.trawl_id, t.tow_date, t.latitude, t.longitude, t.depth_m, t.performance,
       CASE WHEN c.trawl_id IS NOT NULL THEN 'caught'
            WHEN z.count_is_zero OR z.weight_is_zero OR z.cpue_is_zero THEN 'zero_inferred' ELSE 'unknown' END AS catch_status,
       c.crab_count, c.crab_weight_kg, c.crab_cpue_kg_per_ha,
       CASE WHEN z.count_is_zero THEN 0 ELSE c.crab_count END AS crab_count_filled,
       CASE WHEN z.weight_is_zero THEN 0 ELSE c.crab_weight_kg END AS crab_weight_kg_filled,
       CASE WHEN z.cpue_is_zero THEN 0 ELSE c.crab_cpue_kg_per_ha END AS crab_cpue_kg_per_ha_filled,
       t.data_origin
FROM tows t
LEFT JOIN catches c ON c.trawl_id = t.trawl_id AND c.data_origin = t.data_origin
LEFT JOIN catch_years y ON y.yr = extract(year FROM t.tow_date AT TIME ZONE 'UTC') AND y.data_origin = t.data_origin
CROSS JOIN LATERAL (
    SELECT bool_or(v.variables IS NULL OR 'dungeness_crab_count' = ANY (v.variables))
               AND c.trawl_id IS NULL AND 'dungeness_crab_count' = ANY (y.variables) AS count_is_zero,
           bool_or(v.variables IS NULL OR 'dungeness_crab_weight' = ANY (v.variables))
               AND c.trawl_id IS NULL AND 'dungeness_crab_weight' = ANY (y.variables) AS weight_is_zero,
           bool_or(v.variables IS NULL OR 'dungeness_crab_cpue' = ANY (v.variables))
               AND c.trawl_id IS NULL AND 'dungeness_crab_cpue' = ANY (y.variables) AS cpue_is_zero
    FROM covered v
    WHERE v.data_origin = t.data_origin
      AND (v.copied_at IS NULL OR v.copied_at >= t.ingested)
      AND (v.first_day IS NULL OR v.first_day <= (t.tow_date AT TIME ZONE 'UTC')::date)
      AND (v.last_day IS NULL OR v.last_day >= (t.tow_date AT TIME ZONE 'UTC')::date)) z;
COMMENT ON VIEW cei.nwfsc_dungeness_per_tow IS
    'One row per NWFSC bottom-trawl tow in the Columbia-mouth box with its Dungeness crab catch. catch_status: caught; zero_inferred (no catch row, although the catches of that day were fetched or copied and that year has some: *_filled is 0); unknown (the catches of that day are not known to be here: *_filled is NULL, unknown is not zero). Each *_filled column follows its own variable, so one can be NULL where another is 0. Average *_filled over its non-NULL rows; the columns without _filled hold only tows that caught crab. Reading it needs SELECT on observation, ingest_run and sqlite_copy.';
