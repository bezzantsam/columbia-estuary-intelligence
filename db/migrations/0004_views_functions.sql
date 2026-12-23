-- 0004_views_functions.sql
-- Read layer: screening view, nearest-observation function, scene/condition views.
-- Views use security_invoker so row-level security applies to the caller (PostgreSQL 15+).

-- ---------------------------------------------------------------------------
-- observations_screened: port of the SQLite view of the same name
-- (ingest/core.py Store._create_screen_view). Adds a flag; changes nothing.
--   null_value | out_of_plausible_range | no_range_defined | pass
-- ---------------------------------------------------------------------------
CREATE VIEW cei.observations_screened
WITH (security_invoker = true) AS
SELECT o.*,
       CASE WHEN o.value IS NULL THEN 'null_value'
            WHEN v.plausible_min IS NULL THEN 'no_range_defined'
            WHEN o.value BETWEEN v.plausible_min AND v.plausible_max THEN 'pass'
            ELSE 'out_of_plausible_range' END AS screen_flag
FROM cei.observation o
JOIN cei.variable v ON v.variable = o.variable;
COMMENT ON VIEW cei.observations_screened IS
    'Every observation plus screen_flag from the inclusive plausible range of its variable. Flags only; stored values are never altered or removed.';

-- ---------------------------------------------------------------------------
-- nearest_observation: live lookup that mirrors first_scene.match_station.
-- Nearest NON-NULL INSTANT observation to p_at within +/- p_tolerance. Never interpolates.
-- Returns zero rows when nothing qualifies, otherwise exactly one row.
-- Ties (equal distance before and after) resolve to the earlier timestamp, as
-- match_station does when it scans rows in time order.
-- ---------------------------------------------------------------------------
CREATE FUNCTION cei.nearest_observation(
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
    SELECT o.source_id, o.dataset, o.station_id, o.variable, o.aggregation, o.timestamp_utc,
           o.value, o.unit,
           round((abs(extract(epoch FROM (o.timestamp_utc - p_at))) / 60.0)::numeric, 2)::double precision,
           o.original_value, o.original_unit, o.vertical_datum, o.quality_flag, o.qualifier,
           o.raw_sha256, o.data_origin
    FROM cei.observation o
    WHERE o.variable = p_variable
      AND o.station_id = p_station_id
      AND (p_source_id IS NULL OR o.source_id = p_source_id)
      AND o.time_basis = 'instant_utc'          -- date-labelled rows are not instants
      AND o.value IS NOT NULL                   -- provider-missing values are skipped, not filled
      AND o.timestamp_utc BETWEEN p_at - p_tolerance AND p_at + p_tolerance
    ORDER BY abs(extract(epoch FROM (o.timestamp_utc - p_at))), o.timestamp_utc,
             o.source_id, o.dataset, o.aggregation
    LIMIT 1
$$;
COMMENT ON FUNCTION cei.nearest_observation(text, text, timestamptz, interval, text) IS
    'Nearest non-null instant_utc observation of a variable at a station within +/- tolerance of an instant; zero rows if none. Never interpolates. offset_minutes is rounded to 2 decimals; the tolerance test uses the unrounded time difference.';

-- ---------------------------------------------------------------------------
-- v_scene_conditions: one row per scene, matched conditions pivoted to columns.
-- ---------------------------------------------------------------------------
CREATE VIEW cei.v_scene_conditions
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
    f.median_red_green_ratio_water, f.validation_status AS feature_validation_status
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
COMMENT ON VIEW cei.v_scene_conditions IS
    'One row per scene: season, usability and the recorded station conditions pivoted to columns (canonical units). tide_* columns are for the station of the matched water level; other tide stations are in cei.scene_tide_change. Feature columns are unvalidated reflectance proxies.';

-- ---------------------------------------------------------------------------
-- v_scene_nearest_observation: for every recorded condition, the nearest observation
-- found LIVE in cei.observation with the same variable, station and tolerance.
-- Empty live_* columns mean the store holds no qualifying observation.
-- ---------------------------------------------------------------------------
CREATE VIEW cei.v_scene_nearest_observation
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
    make_interval(secs => c.tolerance_minutes * 60.0), c.source_id) n ON true;
COMMENT ON VIEW cei.v_scene_nearest_observation IS
    'Each recorded scene condition beside the nearest observation found live in cei.observation (same variable, station, tolerance; never interpolated). Use it to cross-check a record against the store.';
