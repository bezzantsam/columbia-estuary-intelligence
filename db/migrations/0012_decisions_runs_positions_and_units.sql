-- 0012_decisions_runs_positions_and_units.sql
-- Rules that the documents state and that only the Python code kept until now.
-- (a) A scene is accepted or rejected only with a note and a time.
-- (b) An observation and a raw file name a run of their own source.
-- (c) A position has both coordinates or none; a failed run says why.
-- (d) A scene condition is converted only between units that have a rule, and has an original value and its
--     unit, or neither.
-- (e) v_scene_conditions shows when a person reviewed the scene.
-- Applied files 0001-0011 are not edited. No stored row is changed.
--
-- Nothing here needs superuser. Nobody else can read or write these tables until the migration ends.

-- ---------------------------------------------------------------------------
-- All locks first. A copy, a load, an ingest and a request of the page take these tables in different orders,
-- so no fixed order avoids a deadlock with all of them. This waits for one table while it holds none of the
-- others, and takes the others only if they are free; if not, it lets go and tries again. The name of the view
-- stands for all tables of the scenes.
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    LOOP
        BEGIN
            LOCK TABLE cei.observation IN ACCESS EXCLUSIVE MODE;
            LOCK TABLE cei.raw_file, cei.ingest_run, cei.v_scene_conditions IN ACCESS EXCLUSIVE MODE NOWAIT;
            EXIT;
        EXCEPTION WHEN lock_not_available THEN      -- the lock on observation is gone here
            PERFORM pg_sleep(0.1);
        END;
    END LOOP;
END
$$;

-- ---------------------------------------------------------------------------
-- A stored row that breaks a rule stops the migration here, by name. It is not corrected: what is right
-- is not known to a migration. `pg review` works in a database that has 0010 and not yet this file.
-- ---------------------------------------------------------------------------
DO $$
DECLARE
    found bigint;
    named text;
BEGIN
    WITH by_run AS (
        SELECT o.source_id, o.run_id, count(*) AS n,
               count(*) FILTER (WHERE (o.latitude IS NULL) <> (o.longitude IS NULL)) AS half
        FROM cei.observation o GROUP BY o.source_id, o.run_id
    ), broken(line) AS (
        SELECT format('scene %s is %s without a note or without a review time', provider_scene_id, manual_review_status)
        FROM cei.scene
        WHERE manual_review_status IN ('accepted', 'rejected')
          AND (manual_reviewed_at_utc IS NULL OR coalesce(manual_review_note, '') !~ '\S')
        UNION ALL
        SELECT format('%s observation(s) of %s name run %s of %s', b.n, b.source_id, b.run_id, r.source_id)
        FROM by_run b JOIN cei.ingest_run r USING (run_id) WHERE r.source_id <> b.source_id
        UNION ALL
        SELECT format('%s raw file(s) of %s name run %s of %s', count(*), f.source_id, f.run_id, r.source_id)
        FROM cei.raw_file f JOIN cei.ingest_run r USING (run_id) WHERE r.source_id <> f.source_id
        GROUP BY f.source_id, f.run_id, r.source_id
        UNION ALL
        SELECT format('%s observation(s) of %s have only one of latitude and longitude', sum(half), source_id)
        FROM by_run GROUP BY source_id HAVING sum(half) > 0
        UNION ALL
        SELECT format('run %s failed and has no error text', run_id)
        FROM cei.ingest_run WHERE status = 'failed' AND coalesce(error, '') !~ '\S'
        UNION ALL
        SELECT format('scene_condition %s %s: %s %s became %s %s, for which there is no rule', s.provider_scene_id,
                      c.variable, coalesce(c.original_value::text, '(no original value)'),
                      coalesce(c.original_unit, '(no unit)'), coalesce(c.value::text, '(no value)'), c.unit)
        FROM cei.scene_condition c JOIN cei.scene s USING (scene_id)
        WHERE NOT (original_value IS NULL AND original_unit IS NULL) AND NOT coalesce(
            original_unit = unit AND value = original_value
            OR original_unit = 'degrees true' AND unit = 'deg_true' AND value = original_value
            OR original_unit IN ('ft^3/s', 'ft3/s') AND unit = 'm3/s'
               AND abs(value - original_value * 0.028316846592) <= 1e-9 * greatest(abs(value), 1.0)
            OR original_unit = 'ft' AND unit = 'm'
               AND abs(value - original_value * 0.3048) <= 1e-9 * greatest(abs(value), 1.0)
            OR original_unit = 'cm/s' AND unit = 'm/s'
               AND abs(value - original_value / 100.0) <= 1e-9 * greatest(abs(value), 1.0), false)
    )
    SELECT count(*), string_agg(line, '; ' ORDER BY line) FILTER (WHERE nr <= 10)
    INTO found, named FROM (SELECT line, row_number() OVER (ORDER BY line) AS nr FROM broken) AS b;
    IF found > 0 THEN
        RAISE EXCEPTION 'What is stored breaks a rule of this migration in % place(s). A scene: decide again with `pg review`, which stores the note and the time, or UPDATE cei.scene SET manual_review_status = ''pending''. An observation or a raw file: set its run_id to the run of its own source that wrote it. A position: set the missing coordinate, or both to NULL. A run: write in error why it failed. A scene condition: correct it with UPDATE, or delete its scene and bring that back with load-scenes after this. Then run migrate again. %: %',
            found, CASE WHEN found > 10 THEN 'The first 10' ELSE 'They are' END, named;
    END IF;
END
$$;

-- ---------------------------------------------------------------------------
-- (b) The key of 0001 was (run_id, data_origin); now it holds the source as well, so writing an observation
-- still checks one key against ingest_run. raw_file has no data_origin. run_id alone is unique, so the two
-- indexes refuse nothing: a foreign key needs one on exactly its columns.
-- ---------------------------------------------------------------------------
CREATE UNIQUE INDEX ingest_run_source_origin_uq ON cei.ingest_run (run_id, source_id, data_origin);
CREATE UNIQUE INDEX ingest_run_source_uq ON cei.ingest_run (run_id, source_id);
ALTER TABLE cei.observation
    ADD CONSTRAINT observation_run_source_fk FOREIGN KEY (run_id, source_id, data_origin)
        REFERENCES cei.ingest_run (run_id, source_id, data_origin);
ALTER TABLE cei.raw_file
    ADD CONSTRAINT raw_file_run_fk FOREIGN KEY (run_id, source_id) REFERENCES cei.ingest_run (run_id, source_id);

-- (c), and the end of the old keys
ALTER TABLE cei.observation
    DROP CONSTRAINT observation_run_fk,
    ADD CONSTRAINT observation_lat_lon_both_or_neither CHECK ((latitude IS NULL) = (longitude IS NULL));
ALTER TABLE cei.observation RENAME CONSTRAINT observation_run_source_fk TO observation_run_fk;
ALTER TABLE cei.raw_file DROP CONSTRAINT raw_file_run_id_fkey;
ALTER TABLE cei.ingest_run
    DROP CONSTRAINT ingest_run_origin_uq,
    ADD CONSTRAINT ingest_run_failed_has_error CHECK (status <> 'failed' OR coalesce(error, '') ~ '\S');

-- ---------------------------------------------------------------------------
-- (a) `pending` needs neither: it is also the state of a scene nobody has looked at, of a review taken back,
-- and of a review that lapsed because the record changed.
-- ---------------------------------------------------------------------------
ALTER TABLE cei.scene
    ADD CONSTRAINT scene_decision_has_note_and_time CHECK (
        manual_review_status NOT IN ('accepted', 'rejected')
        OR (manual_reviewed_at_utc IS NOT NULL AND coalesce(manual_review_note, '') ~ '\S'));

-- ---------------------------------------------------------------------------
-- (d) Before, any pair of units that 0010 did not name could hold any two numbers. These are the pairs that
-- ingest/units.py converts for the variables of a scene, plus the loader's "degrees true". A new unit needs
-- its factor in both places; tests/pg/test_schema_constraints.py compares them.
-- ---------------------------------------------------------------------------
ALTER TABLE cei.scene_condition
    DROP CONSTRAINT scene_condition_conversion,
    ADD CONSTRAINT scene_condition_conversion CHECK ((original_value IS NULL AND original_unit IS NULL) OR coalesce(
        original_unit = unit AND value = original_value
        OR original_unit = 'degrees true' AND unit = 'deg_true' AND value = original_value
        OR original_unit IN ('ft^3/s', 'ft3/s') AND unit = 'm3/s'
           AND abs(value - original_value * 0.028316846592) <= 1e-9 * greatest(abs(value), 1.0)
        OR original_unit = 'ft' AND unit = 'm'
           AND abs(value - original_value * 0.3048) <= 1e-9 * greatest(abs(value), 1.0)
        OR original_unit = 'cm/s' AND unit = 'm/s'
           AND abs(value - original_value / 100.0) <= 1e-9 * greatest(abs(value), 1.0), false));

-- ---------------------------------------------------------------------------
-- (e) As in 0004, with one column more.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW cei.v_scene_conditions
WITH (security_invoker = true) AS
SELECT
    s.scene_id, s.provider, s.provider_scene_id, s.acquired_utc, s.acquired_local_date,
    s.season, s.season_start_year, s.data_origin, s.record_mode,
    s.cloud_cover_fraction, s.clear_fraction,
    s.aoi_min_lon, s.aoi_min_lat, s.aoi_max_lon, s.aoi_max_lat,
    -- usability
    s.usable_by_automated_criteria, s.clear_water_fraction,
    s.manual_review_status, s.manual_review_note,
    ck.failed_checks, ck.checks_recorded, ck.checks_all_passed,
    -- water level (m; vertical datum as recorded)
    wl.matched               AS water_level_matched,
    wl.value                 AS water_level_m,
    wl.vertical_datum        AS water_level_datum,
    wl.matched_timestamp_utc AS water_level_time_utc,
    wl.offset_minutes        AS water_level_offset_minutes,
    wl.tolerance_minutes     AS water_level_tolerance_minutes,
    wl.station_id            AS water_level_station_id,
    -- tide change at the same station as the matched water level
    tc.change_m              AS tide_change_m,
    tc.direction             AS tide_direction,
    tc.lookback_hours        AS tide_lookback_hours,
    -- discharge, instantaneous (m3/s; negative = tidal reversal)
    q.matched                AS discharge_matched,
    q.value                  AS discharge_m3s,
    q.original_value         AS discharge_original_value,
    q.original_unit          AS discharge_original_unit,
    q.matched_timestamp_utc  AS discharge_time_utc,
    q.offset_minutes         AS discharge_offset_minutes,
    q.tolerance_minutes      AS discharge_tolerance_minutes,
    q.station_id             AS discharge_station_id,
    -- discharge, tidally filtered (m3/s)
    qf.matched               AS discharge_tidally_filtered_matched,
    qf.value                 AS discharge_tidally_filtered_m3s,
    qf.original_value        AS discharge_tidally_filtered_original_value,
    qf.original_unit         AS discharge_tidally_filtered_original_unit,
    qf.matched_timestamp_utc AS discharge_tidally_filtered_time_utc,
    qf.offset_minutes        AS discharge_tidally_filtered_offset_minutes,
    qf.tolerance_minutes     AS discharge_tidally_filtered_tolerance_minutes,
    qf.station_id            AS discharge_tidally_filtered_station_id,
    -- wind (m/s, degrees true)
    ws.matched               AS wind_speed_matched,
    ws.value                 AS wind_speed_ms,
    wd.matched               AS wind_direction_matched,
    wd.value                 AS wind_direction_deg_true,
    wg.matched               AS wind_gust_matched,
    wg.value                 AS wind_gust_ms,
    ws.matched_timestamp_utc AS wind_time_utc,
    ws.offset_minutes        AS wind_offset_minutes,
    ws.tolerance_minutes     AS wind_tolerance_minutes,
    ws.station_id            AS wind_station_id,
    cn.conditions_recorded, cn.conditions_matched,
    -- unvalidated reflectance proxies
    f.feature_extent, f.pixel_count, f.water_pixel_count, f.clear_valid_fraction,
    f.median_ndwi_water, f.median_red_reflectance_water, f.median_green_reflectance_water,
    f.median_red_green_ratio_water, f.validation_status AS feature_validation_status,
    -- when a person last set manual_review_status; a new column of a view can only be the last one
    s.manual_reviewed_at_utc
FROM cei.scene s
LEFT JOIN cei.scene_feature f ON f.scene_id = s.scene_id
LEFT JOIN cei.scene_condition wl ON wl.scene_id = s.scene_id AND wl.variable = 'water_level'
LEFT JOIN cei.scene_condition q  ON q.scene_id  = s.scene_id AND q.variable  = 'discharge'
LEFT JOIN cei.scene_condition qf ON qf.scene_id = s.scene_id AND qf.variable = 'discharge_tidally_filtered'
LEFT JOIN cei.scene_condition ws ON ws.scene_id = s.scene_id AND ws.variable = 'wind_speed'
LEFT JOIN cei.scene_condition wd ON wd.scene_id = s.scene_id AND wd.variable = 'wind_direction'
LEFT JOIN cei.scene_condition wg ON wg.scene_id = s.scene_id AND wg.variable = 'wind_gust'
LEFT JOIN cei.scene_tide_change tc
       ON tc.scene_id = s.scene_id AND tc.source_id = wl.source_id AND tc.station_id = wl.station_id
LEFT JOIN LATERAL (
    SELECT coalesce(array_agg(c.check_name ORDER BY c.check_name) FILTER (WHERE NOT c.passed), '{}'::text[]) AS failed_checks,
           count(*)::int AS checks_recorded,
           bool_and(c.passed) AS checks_all_passed
    FROM cei.scene_check c WHERE c.scene_id = s.scene_id) ck ON true
LEFT JOIN LATERAL (
    SELECT count(*)::int AS conditions_recorded,
           count(*) FILTER (WHERE c.matched)::int AS conditions_matched
    FROM cei.scene_condition c WHERE c.scene_id = s.scene_id) cn ON true;
