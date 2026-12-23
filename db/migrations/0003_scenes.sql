-- 0003_scenes.sql
-- Provider-neutral satellite scene records and the environmental conditions matched to them.
--
-- Source of every column is a first_scene_record.json written by
--   src/estuary_intelligence/first_scene.py            (PlanetScope, record schema 1.0; only ever run on synthetic data)
--   src/estuary_intelligence/first_scene_sentinel.py   (Sentinel-2 L2A, record schema 1.1; 25 real records in results/first_scenes/)
-- Field-by-field mapping: docs/iee505/DATA_MODEL.md.
--
-- Scene features are UNVALIDATED REFLECTANCE PROXIES. Nothing here is turbidity, plume extent
-- or any other finding.

-- ---------------------------------------------------------------------------
-- season: meteorological seasons, Northern Hemisphere. A calendar convention only;
-- NOT a hydrological season (water year, freshet) and NOT a fisheries season.
-- ---------------------------------------------------------------------------
CREATE TABLE cei.season (
    season       text PRIMARY KEY,
    sort_order   smallint NOT NULL UNIQUE CHECK (sort_order BETWEEN 1 AND 4),
    months       smallint[] NOT NULL,
    description  text NOT NULL
);
INSERT INTO cei.season (season, sort_order, months, description) VALUES
    ('winter', 1, '{12,1,2}',  'December, January, February (meteorological winter, Northern Hemisphere)'),
    ('spring', 2, '{3,4,5}',   'March, April, May (meteorological spring, Northern Hemisphere)'),
    ('summer', 3, '{6,7,8}',   'June, July, August (meteorological summer, Northern Hemisphere)'),
    ('autumn', 4, '{9,10,11}', 'September, October, November (meteorological autumn, Northern Hemisphere)');
COMMENT ON TABLE cei.season IS
    'Meteorological seasons (Northern Hemisphere) by calendar month. A calendar convention, not a hydrological or fisheries season.';

-- Local calendar date of an instant at the river mouth.
CREATE FUNCTION cei.local_date(p_at timestamptz) RETURNS date
LANGUAGE sql IMMUTABLE PARALLEL SAFE
RETURN (p_at AT TIME ZONE 'America/Los_Angeles')::date;
COMMENT ON FUNCTION cei.local_date(timestamptz) IS
    'Calendar date in America/Los_Angeles. Declared IMMUTABLE so it can back generated columns; it depends on the server time-zone database, so a change to past Pacific-time rules would need the stored columns rebuilt.';

CREATE FUNCTION cei.season_of(p_at timestamptz) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE
RETURN CASE extract(month FROM (p_at AT TIME ZONE 'America/Los_Angeles'))::int
           WHEN 12 THEN 'winter' WHEN 1 THEN 'winter' WHEN 2 THEN 'winter'
           WHEN 3 THEN 'spring' WHEN 4 THEN 'spring' WHEN 5 THEN 'spring'
           WHEN 6 THEN 'summer' WHEN 7 THEN 'summer' WHEN 8 THEN 'summer'
           ELSE 'autumn' END;
COMMENT ON FUNCTION cei.season_of(timestamptz) IS
    'Meteorological season (Northern Hemisphere) of the America/Los_Angeles calendar month of an instant. Calendar convention only.';

-- Year in which the season starts: December 2025, January 2026 and February 2026 are all winter 2025.
CREATE FUNCTION cei.season_start_year(p_at timestamptz) RETURNS integer
LANGUAGE sql IMMUTABLE PARALLEL SAFE
RETURN extract(year FROM (p_at AT TIME ZONE 'America/Los_Angeles'))::int
       - CASE WHEN extract(month FROM (p_at AT TIME ZONE 'America/Los_Angeles'))::int IN (1, 2) THEN 1 ELSE 0 END;
COMMENT ON FUNCTION cei.season_start_year(timestamptz) IS
    'Year the meteorological season containing the instant began (local time); keeps a winter that spans New Year in one group.';

-- Lineage source for scene loads: cei.scene.load_run_id points at an ingest_run of this source
-- (mode 'scene_load'). It is not an HTTP ingestion source and is not in the code registry.
INSERT INTO cei.source (source_id, title, data_origin) VALUES
    ('scene_records', 'first_scene_record.json files written by first_scene.py / first_scene_sentinel.py and loaded by the scene loader', 'real')
ON CONFLICT (source_id) DO NOTHING;

-- ---------------------------------------------------------------------------
-- scene: one processed satellite scene (one first_scene_record.json).
-- ---------------------------------------------------------------------------
CREATE TABLE cei.scene (
    scene_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Landsat is deliberately absent: no code path writes a scene record for it.
    provider            text NOT NULL CHECK (provider IN ('planetscope', 'sentinel-2-l2a')),
    provider_scene_id   text NOT NULL CHECK (provider_scene_id <> ''),
    acquired_utc        timestamptz NOT NULL,
    acquired_local_date date GENERATED ALWAYS AS (cei.local_date(acquired_utc)) STORED,
    season              text GENERATED ALWAYS AS (cei.season_of(acquired_utc)) STORED
                        REFERENCES cei.season (season),
    season_start_year   integer GENERATED ALWAYS AS (cei.season_start_year(acquired_utc)) STORED,

    data_origin         text NOT NULL CHECK (data_origin IN ('real', 'synthetic')),
    record_mode         text NOT NULL CHECK (record_mode IN ('live', 'dry_run_synthetic')),
    data_origin_note    text,           -- the record's own free-text data_origin sentence

    -- ONE cloud-cover unit: a 0-1 fraction. The catalog value and its unit are kept beside it.
    cloud_cover_fraction      double precision CHECK (cloud_cover_fraction BETWEEN 0 AND 1),
    cloud_cover_source_value  double precision,
    cloud_cover_source_unit   text CHECK (cloud_cover_source_unit IN ('fraction', 'percent')),
    clear_fraction            double precision CHECK (clear_fraction BETWEEN 0 AND 1),  -- Planet clear_percent / 100

    -- Provider-specific catalog metadata (NULL where the provider has no such field).
    collection           text,              -- Sentinel: STAC collection
    catalog_endpoint     text,              -- Sentinel: STAC search URL (no credentials)
    platform             text,              -- Sentinel: e.g. sentinel-2a
    tile                 text,              -- Sentinel: MGRS tile
    processing_baseline  text,              -- Sentinel
    sun_elevation_deg    double precision CHECK (sun_elevation_deg BETWEEN -90 AND 90),  -- Sentinel
    item_type            text,              -- Planet: e.g. PSScene
    instrument           text,              -- Planet
    quality_category     text,              -- Planet
    selection_rule       text,

    -- Geometry without PostGIS: GeoJSON plus a bounding box in WGS84 decimal degrees.
    aoi_geojson          jsonb NOT NULL CHECK (jsonb_typeof(aoi_geojson) = 'object' AND aoi_geojson ? 'type'),
    footprint_geojson    jsonb CHECK (jsonb_typeof(footprint_geojson) = 'object' AND footprint_geojson ? 'type'),
    aoi_min_lon          double precision NOT NULL CHECK (aoi_min_lon BETWEEN -180 AND 180),
    aoi_min_lat          double precision NOT NULL CHECK (aoi_min_lat BETWEEN -90 AND 90),
    aoi_max_lon          double precision NOT NULL CHECK (aoi_max_lon BETWEEN -180 AND 180),
    aoi_max_lat          double precision NOT NULL CHECK (aoi_max_lat BETWEEN -90 AND 90),

    -- Usability: automated minimums only; a person must still review the scene.
    clear_water_fraction          double precision CHECK (clear_water_fraction BETWEEN 0 AND 1),
    min_clear_water_fraction      double precision CHECK (min_clear_water_fraction BETWEEN 0 AND 1),
    min_water_pixels              bigint CHECK (min_water_pixels >= 0),
    usable_by_automated_criteria  boolean,
    manual_review_status          text NOT NULL DEFAULT 'pending'
                                  CHECK (manual_review_status IN ('pending', 'accepted', 'rejected')),
    manual_review_note            text,

    -- Provenance.
    record_schema_version  text NOT NULL CHECK (record_schema_version <> ''),
    record_created_at_utc  timestamptz,
    record_path            text,
    record_sha256          text CHECK (record_sha256 ~ '^[0-9a-f]{64}$'),
    software_git_commit    text CHECK (software_git_commit ~ '^[0-9a-f]{7,40}$'),
    input_files            jsonb CHECK (jsonb_typeof(input_files) = 'object'),   -- Planet: raster filenames + SHA-256
    attribution            text,
    scientific_caveat      text,
    provider_metadata      jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(provider_metadata) = 'object'),
    load_run_id            text NOT NULL REFERENCES cei.ingest_run (run_id),     -- the run that (last) loaded this row
    loaded_at_utc          timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT scene_provider_scene_uq UNIQUE (provider, provider_scene_id),
    -- Synthetic scenes are unmistakable: the id starts with SYNTHETIC_ exactly when the row is synthetic.
    CONSTRAINT scene_synthetic_iff_prefixed
        CHECK ((data_origin = 'synthetic') = (left(provider_scene_id, 10) = 'SYNTHETIC_')),
    CONSTRAINT scene_dry_run_is_synthetic
        CHECK (record_mode <> 'dry_run_synthetic' OR data_origin = 'synthetic'),
    -- A real scene must be traceable to the exact record file it was loaded from.
    CONSTRAINT scene_real_has_record_hash
        CHECK (data_origin = 'synthetic' OR (record_sha256 IS NOT NULL AND record_path IS NOT NULL)),
    CONSTRAINT scene_cloud_cover_conversion CHECK (
        (cloud_cover_fraction IS NULL AND cloud_cover_source_value IS NULL AND cloud_cover_source_unit IS NULL)
        OR (cloud_cover_source_unit = 'fraction' AND cloud_cover_fraction = cloud_cover_source_value)
        OR (cloud_cover_source_unit = 'percent'
            AND abs(cloud_cover_fraction - cloud_cover_source_value / 100.0) <= 1e-9)),
    CONSTRAINT scene_aoi_bbox_ordered CHECK (aoi_min_lon <= aoi_max_lon AND aoi_min_lat <= aoi_max_lat)
);
CREATE INDEX scene_acquired ON cei.scene (acquired_utc);
CREATE INDEX scene_season ON cei.scene (season, season_start_year);
CREATE INDEX scene_load_run ON cei.scene (load_run_id);
COMMENT ON TABLE cei.scene IS
    'One processed satellite scene per row, provider-neutral. Loaded from first_scene_record.json. Upsert on (provider, provider_scene_id).';
COMMENT ON COLUMN cei.scene.cloud_cover_fraction IS
    'Catalog cloud cover as a 0-1 fraction. Planet cloud_cover is already a fraction; Sentinel cloud_cover_percent is divided by 100. Scene-wide catalog metadata, not measured over the AOI.';
COMMENT ON COLUMN cei.scene.season IS
    'Meteorological season of the local acquisition date (cei.season_of). Calendar convention, not a hydrological or fisheries season.';

-- ---------------------------------------------------------------------------
-- scene_check: the automated usability checks, one row per check.
-- ---------------------------------------------------------------------------
CREATE TABLE cei.scene_check (
    scene_id    bigint NOT NULL REFERENCES cei.scene (scene_id) ON DELETE CASCADE,
    check_name  text NOT NULL CHECK (check_name ~ '^[a-z][a-z0-9_]*$'),
    passed      boolean NOT NULL,
    PRIMARY KEY (scene_id, check_name)
);
COMMENT ON TABLE cei.scene_check IS
    'usability.checks of the record, one row per named check. failed_checks is derived from this table, not stored.';

-- ---------------------------------------------------------------------------
-- scene_feature: unvalidated reflectance proxies, one row per scene.
-- ---------------------------------------------------------------------------
CREATE TABLE cei.scene_feature (
    scene_id                         bigint PRIMARY KEY REFERENCES cei.scene (scene_id) ON DELETE CASCADE,
    -- What the pixel statistics cover: Sentinel reads only the AOI; Planet uses the whole downloaded raster.
    feature_extent                   text NOT NULL CHECK (feature_extent IN ('aoi', 'full_raster')),
    pixel_count                      bigint CHECK (pixel_count >= 0),
    covered_pixel_count              bigint CHECK (covered_pixel_count >= 0),
    clear_valid_pixel_count          bigint CHECK (clear_valid_pixel_count >= 0),          -- Sentinel quality_mask
    excluded_pixel_count             bigint CHECK (excluded_pixel_count >= 0),             -- Sentinel quality_mask
    clear_valid_fraction             double precision CHECK (clear_valid_fraction BETWEEN 0 AND 1),
    water_pixel_count                bigint CHECK (water_pixel_count >= 0),
    water_fraction_of_clear          double precision CHECK (water_fraction_of_clear BETWEEN 0 AND 1),
    water_pixels_ndwi_would_exclude  bigint CHECK (water_pixels_ndwi_would_exclude >= 0),
    median_ndwi_water                double precision CHECK (median_ndwi_water BETWEEN -1 AND 1),
    -- Both processors keep only reflectance in (0, 1.5] (analyze.py, sentinel.py).
    median_red_reflectance_water     double precision CHECK (median_red_reflectance_water > 0 AND median_red_reflectance_water <= 1.5),
    median_green_reflectance_water   double precision CHECK (median_green_reflectance_water > 0 AND median_green_reflectance_water <= 1.5),
    median_red_green_ratio_water     double precision CHECK (median_red_green_ratio_water >= 0),
    band_count                       integer CHECK (band_count > 0),                       -- Planet
    water_mask_mode                  text,                                                 -- Planet
    tile_coverage_of_aoi             double precision CHECK (tile_coverage_of_aoi BETWEEN 0 AND 1),  -- Sentinel
    scl_water_pixel_count            bigint CHECK (scl_water_pixel_count >= 0),            -- Sentinel
    quality_mask_rule                text,                                                 -- Sentinel
    quality_mask                     jsonb CHECK (jsonb_typeof(quality_mask) = 'object'),  -- Sentinel: mask summary incl. per-class pixel counts
    interpretation                   text,
    -- The only permitted value until a later migration adds validated products.
    validation_status                text NOT NULL DEFAULT 'unvalidated' CHECK (validation_status = 'unvalidated'),
    features_csv_sha256              text CHECK (features_csv_sha256 ~ '^[0-9a-f]{64}$'),
    provider_features                jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(provider_features) = 'object'),
    CONSTRAINT scene_feature_water_within_pixels
        CHECK (water_pixel_count IS NULL OR pixel_count IS NULL OR water_pixel_count <= pixel_count),
    CONSTRAINT scene_feature_covered_within_pixels
        CHECK (covered_pixel_count IS NULL OR pixel_count IS NULL OR covered_pixel_count <= pixel_count)
);
COMMENT ON TABLE cei.scene_feature IS
    'Unvalidated reflectance proxies per scene (medians over masked water pixels). Not turbidity, not plume extent, not a finding.';

-- ---------------------------------------------------------------------------
-- scene_condition: the station observation matched to a scene, one row per variable.
-- Mirrors first_scene.match_station: nearest non-null observation, never interpolated.
-- ---------------------------------------------------------------------------
CREATE TABLE cei.scene_condition (
    scene_id               bigint NOT NULL REFERENCES cei.scene (scene_id) ON DELETE CASCADE,
    variable               text NOT NULL,
    unit                   text NOT NULL,                       -- canonical unit of `variable`
    source_id              text NOT NULL,
    station_id             text NOT NULL,
    record_key             text NOT NULL,                       -- station_context key, e.g. noaa_water_level
    matched                boolean NOT NULL,
    tolerance_minutes      double precision NOT NULL CHECK (tolerance_minutes > 0),
    matched_timestamp_utc  timestamptz,
    offset_minutes         double precision CHECK (offset_minutes >= 0),
    value                  double precision,                    -- canonical unit
    original_value         double precision,                    -- as written in the record
    original_unit          text,
    vertical_datum         text,
    quality_flag           text,
    qualifier              text,
    records_returned       integer CHECK (records_returned >= 0),
    non_null_records       integer CHECK (non_null_records >= 0),
    error                  text,
    PRIMARY KEY (scene_id, variable),
    CONSTRAINT scene_condition_variable_unit_fk
        FOREIGN KEY (variable, unit) REFERENCES cei.variable (variable, canonical_unit),
    -- Deferred so a loader may insert the condition and its (placeholder) station in any order.
    CONSTRAINT scene_condition_station_fk
        FOREIGN KEY (source_id, station_id) REFERENCES cei.station (source_id, station_id)
        DEFERRABLE INITIALLY DEFERRED,
    -- matched = a non-null value was found within the tolerance.
    CONSTRAINT scene_condition_matched_has_value CHECK (
        NOT matched OR (value IS NOT NULL AND matched_timestamp_utc IS NOT NULL
                        AND offset_minutes IS NOT NULL AND offset_minutes <= tolerance_minutes)),
    -- Unmatched rows carry no value; offset_minutes may still say how far the nearest reading was.
    CONSTRAINT scene_condition_unmatched_is_empty CHECK (
        matched OR (value IS NULL AND matched_timestamp_utc IS NULL
                    AND original_value IS NULL)),
    CONSTRAINT scene_condition_non_null_within_returned
        CHECK (non_null_records IS NULL OR records_returned IS NULL OR non_null_records <= records_returned),
    CONSTRAINT scene_condition_value_finite
        CHECK (value IS NULL OR value NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)),
    -- Hard physical limits (units.PLAUSIBLE_RANGES lower/upper bounds). Instantaneous discharge
    -- is NOT constrained to be non-negative: tidal reversal is real (units.py).
    CONSTRAINT scene_condition_wind_direction_range
        CHECK (variable <> 'wind_direction' OR value IS NULL OR value BETWEEN 0 AND 360),
    CONSTRAINT scene_condition_non_negative
        CHECK (variable NOT IN ('wind_speed', 'wind_gust', 'discharge_tidally_filtered')
               OR value IS NULL OR value >= 0),
    -- Unit conversion is auditable: same unit means same number; ft^3/s uses units.FT3S_TO_M3S.
    CONSTRAINT scene_condition_conversion CHECK (
        value IS NULL OR original_value IS NULL OR original_unit IS NULL
        OR (original_unit = unit AND value = original_value)
        OR (original_unit IN ('ft^3/s', 'ft3/s') AND unit = 'm3/s'
            AND abs(value - original_value * 0.028316846592) <= 1e-9 * greatest(abs(value), 1.0))
        OR (original_unit <> unit AND NOT (original_unit IN ('ft^3/s', 'ft3/s') AND unit = 'm3/s')))
);
CREATE INDEX scene_condition_station ON cei.scene_condition (source_id, station_id, variable);
COMMENT ON TABLE cei.scene_condition IS
    'Environmental condition matched to a scene: nearest non-null station observation within tolerance_minutes of acquired_utc; never interpolated. Values in canonical units with the record''s original value and unit kept.';

-- ---------------------------------------------------------------------------
-- scene_tide_change: observed water-level change before the overpass, per tide station.
-- Mirrors first_scene_sentinel.tide_change (difference of two observed readings).
-- ---------------------------------------------------------------------------
CREATE TABLE cei.scene_tide_change (
    scene_id              bigint NOT NULL REFERENCES cei.scene (scene_id) ON DELETE CASCADE,
    source_id             text NOT NULL,
    station_id            text NOT NULL,
    record_key            text NOT NULL,                       -- tide_context key, e.g. astoria_9439040
    lookback_hours        double precision NOT NULL CHECK (lookback_hours > 0),
    tolerance_minutes     double precision NOT NULL CHECK (tolerance_minutes > 0),
    at_timestamp_utc      timestamptz,
    at_value_m            double precision,
    before_timestamp_utc  timestamptz,
    before_value_m        double precision,
    change_m              double precision,
    direction             text CHECK (direction IN ('rising', 'falling', 'steady')),
    vertical_datum        text,
    error                 text,
    PRIMARY KEY (scene_id, source_id, station_id),
    CONSTRAINT scene_tide_change_station_fk
        FOREIGN KEY (source_id, station_id) REFERENCES cei.station (source_id, station_id)
        DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT scene_tide_change_at_pair CHECK ((at_timestamp_utc IS NULL) = (at_value_m IS NULL)),
    CONSTRAINT scene_tide_change_before_pair CHECK ((before_timestamp_utc IS NULL) = (before_value_m IS NULL)),
    CONSTRAINT scene_tide_change_before_precedes CHECK (before_timestamp_utc < at_timestamp_utc),
    -- A change exists exactly when both readings exist, and equals their difference (3 decimals).
    CONSTRAINT scene_tide_change_needs_both
        CHECK ((change_m IS NOT NULL) = (at_value_m IS NOT NULL AND before_value_m IS NOT NULL)),
    CONSTRAINT scene_tide_change_is_difference
        CHECK (change_m IS NULL OR abs(change_m - (at_value_m - before_value_m)) <= 0.00051),
    CONSTRAINT scene_tide_change_direction_matches CHECK (
        (change_m IS NULL AND direction IS NULL)
        OR (change_m > 0 AND direction = 'rising')
        OR (change_m < 0 AND direction = 'falling')
        OR (change_m = 0 AND direction = 'steady'))
);
COMMENT ON TABLE cei.scene_tide_change IS
    'Observed water-level change over lookback_hours before the overpass at one tide station: difference of two observed readings, each the nearest non-null within tolerance_minutes. Nothing interpolated; a missing reading leaves change_m NULL.';
