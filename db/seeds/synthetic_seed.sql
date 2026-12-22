-- synthetic_seed.sql
-- ============================================================================
--  SYNTHETIC DATA. EVERY ROW IN THIS FILE IS FABRICATED.
--  Nothing here is a satellite, tide-gauge, weather or river observation, and
--  nothing computed from it is a result. It exists only so the schema, the
--  constraints, the views and the read layer can be exercised without real data.
-- ============================================================================
-- How to recognize these rows anywhere in the database:
--   * every id starts with  SYNTHETIC_SEED_   (source, station, run, scene)
--   * every row that has the column carries  data_origin = 'synthetic'
--   * station names and notes say SYNTHETIC; values are round or follow an exact
--     12-hour sine (real tides do not), coordinates are round numbers
--   * quality_flag is 'SYNTHETIC'; no archive file and no scene record file exists
--     (archive_path, record_path, record_sha256 are NULL). raw_sha256 is the
--     SHA-256 of a label string, not of a file.
-- Values sit inside units.PLAUSIBLE_RANGES so every constraint and screen passes.
--
-- Load (idempotent: it first deletes its own SYNTHETIC_SEED_ rows, then re-inserts):
--   psql "$CEI_DATABASE_URL" -v ON_ERROR_STOP=1 -f db/seeds/synthetic_seed.sql
--   python -m estuary_intelligence.pg.migrate --seed
-- Remove: run only the DELETE block below.
--
-- Contents: 3 sources, 3 stations, 3 runs, 2 raw-file rows, ~2,000 observations over
-- 2026-07-01..03 UTC (water level, wind, discharge), 4 scenes (3 planetscope,
-- 1 sentinel-2-l2a) with features, checks, matched conditions and tide change.

BEGIN;

-- ---------------------------------------------------------------------------
-- 0. Remove this seed's earlier rows (children first). Touches SYNTHETIC_SEED_ ids only.
-- ---------------------------------------------------------------------------
DELETE FROM cei.scene       WHERE left(provider_scene_id, 15) = 'SYNTHETIC_SEED_';   -- cascades to scene_* tables
DELETE FROM cei.observation WHERE left(source_id, 15) = 'SYNTHETIC_SEED_';
DELETE FROM cei.raw_file    WHERE left(source_id, 15) = 'SYNTHETIC_SEED_';
DELETE FROM cei.ingest_run  WHERE left(run_id, 15) = 'SYNTHETIC_SEED_';
DELETE FROM cei.station     WHERE left(source_id, 15) = 'SYNTHETIC_SEED_';
DELETE FROM cei.source      WHERE left(source_id, 15) = 'SYNTHETIC_SEED_';

-- ---------------------------------------------------------------------------
-- 1. Sources, stations, runs
-- ---------------------------------------------------------------------------
INSERT INTO cei.source (source_id, title, data_origin) VALUES
    ('SYNTHETIC_SEED_tide_met', 'SYNTHETIC seed source: fabricated tide and wind values (not a provider)', 'synthetic'),
    ('SYNTHETIC_SEED_river',    'SYNTHETIC seed source: fabricated river discharge values (not a provider)', 'synthetic'),
    ('SYNTHETIC_SEED_scenes',   'SYNTHETIC seed source: fabricated scene rows (no record file exists)', 'synthetic');

INSERT INTO cei.station (source_id, station_id, name, latitude, longitude, horizontal_datum, extra, metadata_status, data_origin) VALUES
    ('SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_A',  'SYNTHETIC seed tide and wind station A (not a real station)', 46.2, -123.8, 'WGS84', '{"synthetic": true}', 'provider', 'synthetic'),
    ('SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_B',  'SYNTHETIC seed tide station B (not a real station)',          46.3, -124.0, 'WGS84', '{"synthetic": true}', 'provider', 'synthetic'),
    ('SYNTHETIC_SEED_river',    'SYNTHETIC_SEED_RIVER_A', 'SYNTHETIC seed river station A (not a real station)',         46.1, -123.2, 'WGS84', '{"synthetic": true}', 'provider', 'synthetic');

INSERT INTO cei.ingest_run (run_id, source_id, mode, window_start, window_end, started_at_utc, finished_at_utc,
                            status, requests, observations, error, schema_version, data_origin) VALUES
    ('SYNTHETIC_SEED_RUN_tide_met', 'SYNTHETIC_SEED_tide_met', 'backfill', '2026-07-01', '2026-07-03',
     '2026-07-04T00:00:00Z', '2026-07-04T00:00:01Z', 'succeeded', 1, 0, NULL, '1.3', 'synthetic'),
    ('SYNTHETIC_SEED_RUN_river', 'SYNTHETIC_SEED_river', 'backfill', '2026-07-01', '2026-07-03',
     '2026-07-04T00:00:00Z', '2026-07-04T00:00:01Z', 'succeeded', 1, 0, NULL, '1.3', 'synthetic'),
    -- scene load run: requests = record files read (none exist), observations = scenes written
    ('SYNTHETIC_SEED_RUN_scenes', 'SYNTHETIC_SEED_scenes', 'scene_load', '2026-07-01', '2026-12-01',
     '2026-07-04T00:00:02Z', '2026-07-04T00:00:03Z', 'succeeded', 0, 4, NULL, '1.3', 'synthetic');

-- ---------------------------------------------------------------------------
-- 2. Observations (all data_origin = 'synthetic', quality_flag = 'SYNTHETIC')
-- ---------------------------------------------------------------------------
-- 2a. Water level every 6 minutes at two stations: an exact 12-hour sine.
--     One reading is NULL on purpose (station A, 2026-07-01 19:18Z) so "nearest NON-NULL" is exercised.
INSERT INTO cei.observation (source_id, dataset, station_id, timestamp_utc, time_basis, variable, aggregation,
                             value, unit, original_value, original_unit, latitude, longitude, vertical_datum,
                             quality_flag, qualifier, raw_sha256, ingested_at_utc, run_id, data_origin)
SELECT 'SYNTHETIC_SEED_tide_met', 'water_level', st.station_id, t.ts, 'instant_utc', 'water_level', 'instantaneous',
       v.value, 'm', v.value::text, 'm', st.lat, st.lon, 'MLLW',
       'SYNTHETIC', NULL, encode(sha256('SYNTHETIC_SEED tide_met label, not a file'::bytea), 'hex'),
       '2026-07-04T00:00:01Z', 'SYNTHETIC_SEED_RUN_tide_met', 'synthetic'
FROM (VALUES ('SYNTHETIC_SEED_TIDE_A', 46.2, -123.8, 1.5, 1.0),
             ('SYNTHETIC_SEED_TIDE_B', 46.3, -124.0, 1.0, 0.5)) AS st(station_id, lat, lon, mean_m, amplitude_m)
CROSS JOIN generate_series('2026-07-01T00:00:00Z'::timestamptz, '2026-07-03T23:54:00Z'::timestamptz, interval '6 minutes') AS t(ts)
CROSS JOIN LATERAL (
    SELECT CASE WHEN st.station_id = 'SYNTHETIC_SEED_TIDE_A' AND t.ts = '2026-07-01T19:18:00Z'::timestamptz THEN NULL
                ELSE round((st.mean_m + st.amplitude_m
                            * sin(2 * pi() * extract(epoch FROM (t.ts - '2026-07-01T00:00:00Z'::timestamptz)) / 43200.0))::numeric, 3)::float8
           END AS value) v;

-- 2b. Hourly wind at station A: speed 4-7 m/s stepping by hour, direction 15 degrees per hour, gust = speed + 2.
--     No wind rows from 17:00Z to 21:00Z on 2026-07-02, so one scene has no wind match.
INSERT INTO cei.observation (source_id, dataset, station_id, timestamp_utc, time_basis, variable, aggregation,
                             value, unit, original_value, original_unit, latitude, longitude,
                             quality_flag, raw_sha256, ingested_at_utc, run_id, data_origin)
SELECT 'SYNTHETIC_SEED_tide_met', 'wind', 'SYNTHETIC_SEED_TIDE_A', t.ts, 'instant_utc', w.variable, 'instantaneous',
       w.value, w.unit, w.value::text, w.unit, 46.2, -123.8,
       'SYNTHETIC', encode(sha256('SYNTHETIC_SEED tide_met label, not a file'::bytea), 'hex'),
       '2026-07-04T00:00:01Z', 'SYNTHETIC_SEED_RUN_tide_met', 'synthetic'
FROM generate_series('2026-07-01T00:00:00Z'::timestamptz, '2026-07-03T23:00:00Z'::timestamptz, interval '1 hour') AS t(ts)
CROSS JOIN LATERAL (SELECT extract(hour FROM (t.ts AT TIME ZONE 'UTC'))::int AS h) hr
CROSS JOIN LATERAL (VALUES
    ('wind_speed',     'm/s',      4.0 + (hr.h % 4)),
    ('wind_direction', 'deg_true', ((hr.h * 15) % 360)::float8),
    ('wind_gust',      'm/s',      6.0 + (hr.h % 4))) AS w(variable, unit, value)
WHERE NOT (t.ts BETWEEN '2026-07-02T17:00:00Z'::timestamptz AND '2026-07-02T21:00:00Z'::timestamptz);

-- 2c. Discharge every 15 minutes at the river station. Provider-style original unit ft^3/s,
--     stored in canonical m3/s with units.FT3S_TO_M3S = 0.028316846592.
INSERT INTO cei.observation (source_id, dataset, station_id, timestamp_utc, time_basis, variable, aggregation,
                             value, unit, original_value, original_unit, latitude, longitude,
                             quality_flag, raw_sha256, ingested_at_utc, run_id, data_origin)
SELECT 'SYNTHETIC_SEED_river', 'continuous', 'SYNTHETIC_SEED_RIVER_A', t.ts, 'instant_utc', 'discharge', 'instantaneous',
       q.cfs * 0.028316846592, 'm3/s', q.cfs::text, 'ft^3/s', 46.1, -123.2,
       'SYNTHETIC', encode(sha256('SYNTHETIC_SEED river label, not a file'::bytea), 'hex'),
       '2026-07-04T00:00:01Z', 'SYNTHETIC_SEED_RUN_river', 'synthetic'
FROM generate_series('2026-07-01T00:00:00Z'::timestamptz, '2026-07-03T23:45:00Z'::timestamptz, interval '15 minutes')
     WITH ORDINALITY AS t(ts, k)
CROSS JOIN LATERAL (SELECT (250000 + 1000 * (t.k % 10))::int AS cfs) q;

-- 2d. Tidally filtered discharge, hourly, constant 240000 ft^3/s.
INSERT INTO cei.observation (source_id, dataset, station_id, timestamp_utc, time_basis, variable, aggregation,
                             value, unit, original_value, original_unit, latitude, longitude,
                             quality_flag, raw_sha256, ingested_at_utc, run_id, data_origin)
SELECT 'SYNTHETIC_SEED_river', 'continuous', 'SYNTHETIC_SEED_RIVER_A', t.ts, 'instant_utc',
       'discharge_tidally_filtered', 'instantaneous',
       240000 * 0.028316846592, 'm3/s', '240000', 'ft^3/s', 46.1, -123.2,
       'SYNTHETIC', encode(sha256('SYNTHETIC_SEED river label, not a file'::bytea), 'hex'),
       '2026-07-04T00:00:01Z', 'SYNTHETIC_SEED_RUN_river', 'synthetic'
FROM generate_series('2026-07-01T00:00:00Z'::timestamptz, '2026-07-03T23:00:00Z'::timestamptz, interval '1 hour') AS t(ts);

-- 2e. Three daily means with a DATE-LABEL time basis (local_standard_day). They share the
--     station and variable with 2c but are not instants and must never be matched to a scene.
INSERT INTO cei.observation (source_id, dataset, station_id, timestamp_utc, time_basis, variable, aggregation,
                             value, unit, original_value, original_unit, latitude, longitude,
                             quality_flag, raw_sha256, ingested_at_utc, run_id, data_origin)
SELECT 'SYNTHETIC_SEED_river', 'daily', 'SYNTHETIC_SEED_RIVER_A', d.day, 'local_standard_day', 'discharge', 'daily_mean',
       254500 * 0.028316846592, 'm3/s', '254500', 'ft^3/s', 46.1, -123.2,
       'SYNTHETIC', encode(sha256('SYNTHETIC_SEED river label, not a file'::bytea), 'hex'),
       '2026-07-04T00:00:01Z', 'SYNTHETIC_SEED_RUN_river', 'synthetic'
FROM generate_series('2026-07-01T00:00:00Z'::timestamptz, '2026-07-03T00:00:00Z'::timestamptz, interval '1 day') AS d(day);

-- 2f. Run totals and raw-file lineage rows (no file exists: archive_path NULL, bytes 0).
UPDATE cei.ingest_run r
SET observations = (SELECT count(*) FROM cei.observation o WHERE o.run_id = r.run_id)
WHERE r.run_id IN ('SYNTHETIC_SEED_RUN_tide_met', 'SYNTHETIC_SEED_RUN_river');

INSERT INTO cei.raw_file (sha256, source_id, dataset, station_id, request_url, request_params, http_status,
                          retrieved_at_utc, archive_path, bytes, run_id, observations, note)
SELECT encode(sha256((label || ' label, not a file')::bytea), 'hex'), r.source_id, 'synthetic_seed', NULL,
       'synthetic://seed/' || r.source_id, '{"synthetic": true}'::jsonb, 200,
       '2026-07-04T00:00:00Z', NULL, 0, r.run_id, r.observations,
       'SYNTHETIC seed: no HTTP request was made and no file was archived'
FROM cei.ingest_run r
JOIN (VALUES ('SYNTHETIC_SEED_RUN_tide_met', 'SYNTHETIC_SEED tide_met'),
             ('SYNTHETIC_SEED_RUN_river',    'SYNTHETIC_SEED river')) AS l(run_id, label) USING (run_id);

-- ---------------------------------------------------------------------------
-- 3. Scenes (provider_scene_id starts with SYNTHETIC_; no image was read)
--    A  planetscope, 2026-07-01: everything matches
--    B  planetscope, 2026-07-02: no wind within tolerance
--    C  planetscope, 2026-12-01T03:00Z = 30 Nov local, so season is autumn; no observations stored for that date
--    D  sentinel-2-l2a, 2026-07-03: cloud cover given in percent; tide change at two stations
-- ---------------------------------------------------------------------------
INSERT INTO cei.scene (provider, provider_scene_id, acquired_utc, data_origin, record_mode, data_origin_note,
                       cloud_cover_fraction, cloud_cover_source_value, cloud_cover_source_unit, clear_fraction,
                       collection, platform, tile, processing_baseline, sun_elevation_deg,
                       item_type, instrument, quality_category, selection_rule,
                       aoi_geojson, aoi_min_lon, aoi_min_lat, aoi_max_lon, aoi_max_lat,
                       clear_water_fraction, min_clear_water_fraction, min_water_pixels,
                       manual_review_status, manual_review_note,
                       record_schema_version, record_created_at_utc, attribution, scientific_caveat, provider_metadata,
                       load_run_id)
SELECT v.provider, v.provider_scene_id, v.acquired_utc::timestamptz, 'synthetic', 'dry_run_synthetic',
       'SYNTHETIC seed row: fabricated catalog, feature and station values. Not a satellite or station observation.',
       v.cloud_fraction, v.cloud_source, v.cloud_unit, v.clear_fraction,
       v.collection, v.platform, v.tile, NULL, NULL,
       v.item_type, v.instrument, v.quality_category, 'SYNTHETIC seed: no selection was made',
       '{"type": "Polygon", "coordinates": [[[-124.2, 46.1], [-123.9, 46.1], [-123.9, 46.4], [-124.2, 46.4], [-124.2, 46.1]]]}'::jsonb,
       -124.2, 46.1, -123.9, 46.4,
       v.clear_water_fraction, 0.05, 10000,
       'pending', 'pending: SYNTHETIC seed row, there is no image to review',
       v.record_schema_version, '2026-07-04T00:00:00Z', 'SYNTHETIC seed data; no imagery or station data source.',
       'SYNTHETIC seed values. Not reflectance, not turbidity, not plume extent, not a result.',
       '{"synthetic": true}'::jsonb, 'SYNTHETIC_SEED_RUN_scenes'
FROM (VALUES
    ('planetscope',    'SYNTHETIC_SEED_PS_20260701_A', '2026-07-01T19:20:05Z', 0.03::float8,  0.03::float8, 'fraction', 0.91::float8, NULL, NULL, NULL, 'PSScene', 'SYNTHETIC', 'standard', 0.60::float8, '1.0'),
    ('planetscope',    'SYNTHETIC_SEED_PS_20260702_B', '2026-07-02T19:10:00Z', 0.20,          0.20,         'fraction', 0.55,         NULL, NULL, NULL, 'PSScene', 'SYNTHETIC', 'standard', 0.40,         '1.0'),
    ('planetscope',    'SYNTHETIC_SEED_PS_20261130_C', '2026-12-01T03:00:00Z', 0.25,          0.25,         'fraction', 0.10,         NULL, NULL, NULL, 'PSScene', 'SYNTHETIC', 'standard', 0.01,         '1.0'),
    ('sentinel-2-l2a', 'SYNTHETIC_SEED_S2_20260703_D', '2026-07-03T19:21:54Z', 0.065,         6.5,          'percent',  NULL,         'SYNTHETIC', 'SYNTHETIC', 'SYNTHETIC', NULL, NULL, NULL, 0.50, '1.1')
) AS v(provider, provider_scene_id, acquired_utc, cloud_fraction, cloud_source, cloud_unit, clear_fraction,
       collection, platform, tile, item_type, instrument, quality_category, clear_water_fraction, record_schema_version);

-- 3a. Features: round, fabricated numbers. Unvalidated by definition.
INSERT INTO cei.scene_feature (scene_id, feature_extent, pixel_count, covered_pixel_count, clear_valid_fraction,
                               water_pixel_count, water_fraction_of_clear, water_pixels_ndwi_would_exclude,
                               median_ndwi_water, median_red_reflectance_water, median_green_reflectance_water,
                               median_red_green_ratio_water, band_count, water_mask_mode, tile_coverage_of_aoi,
                               scl_water_pixel_count, quality_mask_rule, interpretation, provider_features)
SELECT s.scene_id, v.extent, v.pixels, v.covered, v.clear, v.water, v.water_of_clear, v.ndwi_excluded,
       v.ndwi, v.red, v.green, v.ratio, v.bands, v.mask_mode, v.coverage, v.scl_water, v.mask_rule,
       'SYNTHETIC seed value; not derived from any image', '{"synthetic": true}'::jsonb
FROM (VALUES
    ('SYNTHETIC_SEED_PS_20260701_A', 'full_raster',   90000, NULL::bigint,  0.8::float8,  54000, 0.75::float8, 0,     0.5::float8, 0.10::float8, 0.20::float8, 0.5::float8, 4, 'ndwi', NULL::float8, NULL::bigint, NULL),
    ('SYNTHETIC_SEED_PS_20260702_B', 'full_raster',   90000, NULL,          0.5,          36000, 0.80,         0,     0.4,         0.12,         0.20,         0.6,         4, 'ndwi', NULL,         NULL,         NULL),
    ('SYNTHETIC_SEED_PS_20261130_C', 'full_raster',   90000, NULL,          0.1,            900, 0.10,         0,     0.3,         0.15,         0.20,         0.75,        4, 'ndwi', NULL,         NULL,         NULL),
    ('SYNTHETIC_SEED_S2_20260703_D', 'aoi',         1000000, 1000000,       0.8,         500000, NULL,         20000, 0.5,         0.05,         0.10,         0.5,         NULL, NULL, 1.0,        520000,       'SYNTHETIC seed: no mask was applied')
) AS v(provider_scene_id, extent, pixels, covered, clear, water, water_of_clear, ndwi_excluded, ndwi, red, green, ratio,
       bands, mask_mode, coverage, scl_water, mask_rule)
JOIN cei.scene s USING (provider_scene_id);

-- 3b. Matched conditions, taken from the synthetic observations above by the same rule the
--     pipeline uses: nearest non-null instant observation within the tolerance, never interpolated.
INSERT INTO cei.scene_condition (scene_id, variable, unit, source_id, station_id, record_key, matched, tolerance_minutes,
                                 matched_timestamp_utc, offset_minutes, value, original_value, original_unit,
                                 vertical_datum, quality_flag, qualifier)
SELECT s.scene_id, spec.variable, spec.unit, spec.source_id, spec.station_id, spec.record_key,
       n.timestamp_utc IS NOT NULL, spec.tolerance_minutes,
       n.timestamp_utc, n.offset_minutes, n.value, n.original_value::float8, n.original_unit,
       n.vertical_datum, n.quality_flag, n.qualifier
FROM cei.scene s
CROSS JOIN (VALUES
    ('water_level',                'm',        'SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_A',  'noaa_water_level',                10),
    ('wind_speed',                 'm/s',      'SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_A',  'noaa_wind',                       60),
    ('wind_direction',             'deg_true', 'SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_A',  'noaa_wind',                       60),
    ('wind_gust',                  'm/s',      'SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_A',  'noaa_wind',                       60),
    ('discharge_tidally_filtered', 'm3/s',     'SYNTHETIC_SEED_river',    'SYNTHETIC_SEED_RIVER_A', 'usgs_tidally_filtered_discharge', 60),
    ('discharge',                  'm3/s',     'SYNTHETIC_SEED_river',    'SYNTHETIC_SEED_RIVER_A', 'usgs_instantaneous_discharge',    60)
) AS spec(variable, unit, source_id, station_id, record_key, tolerance_minutes)
LEFT JOIN LATERAL cei.nearest_observation(spec.variable, spec.station_id, s.acquired_utc,
                                          make_interval(mins => spec.tolerance_minutes), spec.source_id) n ON true
WHERE left(s.provider_scene_id, 15) = 'SYNTHETIC_SEED_';

-- 3c. Tide change over the 3 hours before the overpass, for the sentinel-2-l2a scene only
--     (only the Sentinel record has a tide_context). Difference of two observed readings.
INSERT INTO cei.scene_tide_change (scene_id, source_id, station_id, record_key, lookback_hours, tolerance_minutes,
                                   at_timestamp_utc, at_value_m, before_timestamp_utc, before_value_m,
                                   change_m, direction, vertical_datum)
SELECT s.scene_id, st.source_id, st.station_id, st.record_key, 3, 10,
       a.timestamp_utc, a.value, b.timestamp_utc, b.value, c.change_m,
       CASE WHEN c.change_m > 0 THEN 'rising' WHEN c.change_m < 0 THEN 'falling' WHEN c.change_m = 0 THEN 'steady' END,
       a.vertical_datum
FROM cei.scene s
CROSS JOIN (VALUES
    ('SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_A', 'synthetic_seed_tide_a'),
    ('SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_B', 'synthetic_seed_tide_b')) AS st(source_id, station_id, record_key)
LEFT JOIN LATERAL cei.nearest_observation('water_level', st.station_id, s.acquired_utc,
                                          interval '10 minutes', st.source_id) a ON true
LEFT JOIN LATERAL cei.nearest_observation('water_level', st.station_id, s.acquired_utc - interval '3 hours',
                                          interval '10 minutes', st.source_id) b ON true
CROSS JOIN LATERAL (SELECT round((a.value - b.value)::numeric, 3)::float8 AS change_m) c
WHERE s.provider_scene_id = 'SYNTHETIC_SEED_S2_20260703_D';

-- 3d. Usability checks, derived from the rows above with the rules of first_scene.assess_usability
--     (plus tile_covers_aoi for the Sentinel scene), then the overall flag.
INSERT INTO cei.scene_check (scene_id, check_name, passed)
SELECT s.scene_id, k.check_name, k.passed
FROM cei.scene s
JOIN cei.scene_feature f USING (scene_id)
CROSS JOIN LATERAL (VALUES
    ('clear_water_fraction_at_least_minimum', s.clear_water_fraction >= s.min_clear_water_fraction),
    ('water_pixels_at_least_minimum',         f.water_pixel_count >= s.min_water_pixels),
    ('red_and_green_medians_present',         f.median_red_reflectance_water IS NOT NULL AND f.median_green_reflectance_water IS NOT NULL),
    ('water_level_matched', (SELECT c.matched FROM cei.scene_condition c WHERE c.scene_id = s.scene_id AND c.variable = 'water_level')),
    ('wind_matched',        (SELECT c.matched FROM cei.scene_condition c WHERE c.scene_id = s.scene_id AND c.variable = 'wind_speed')),
    ('discharge_matched',   (SELECT bool_or(c.matched) FROM cei.scene_condition c WHERE c.scene_id = s.scene_id
                                                        AND c.variable IN ('discharge', 'discharge_tidally_filtered')))
) AS k(check_name, passed)
WHERE left(s.provider_scene_id, 15) = 'SYNTHETIC_SEED_';

INSERT INTO cei.scene_check (scene_id, check_name, passed)
SELECT s.scene_id, 'tile_covers_aoi', f.tile_coverage_of_aoi >= 0.99
FROM cei.scene s JOIN cei.scene_feature f USING (scene_id)
WHERE s.provider_scene_id = 'SYNTHETIC_SEED_S2_20260703_D';

UPDATE cei.scene s
SET usable_by_automated_criteria = (SELECT bool_and(c.passed) FROM cei.scene_check c WHERE c.scene_id = s.scene_id)
WHERE left(s.provider_scene_id, 15) = 'SYNTHETIC_SEED_';

COMMIT;
