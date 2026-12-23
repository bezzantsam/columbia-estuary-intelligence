-- 0001_core_ingest.sql
-- Columbia Estuary Intelligence: core ingestion tables (PostgreSQL 15+, Supabase-compatible).
--
-- Ports the SQLite store in src/estuary_intelligence/ingest/core.py (_DDL, schema 1.3)
-- to PostgreSQL and adds what SQLite did not have: foreign keys, CHECK constraints, a
-- controlled variable vocabulary and real timestamp types.
--
-- Applied by `python -m estuary_intelligence.pg.migrate`, which wraps this file and its
-- bookkeeping row in ONE transaction. Do not add BEGIN/COMMIT here. By hand:
--   psql -v ON_ERROR_STOP=1 -1 -f db/migrations/0001_core_ingest.sql
-- No extensions, no superuser-only features, no PostGIS.

CREATE SCHEMA IF NOT EXISTS cei;

-- Bookkeeping (the runner also creates this table before the first migration).
CREATE TABLE IF NOT EXISTS cei.schema_migrations (
    filename    text PRIMARY KEY,
    sha256      text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    applied_at  timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE cei.schema_migrations IS
    'One row per applied migration file: filename and SHA-256 of the file bytes as applied.';

-- ---------------------------------------------------------------------------
-- source: one ingestion pipeline (ingest/sources/__init__.py REGISTRY).
-- ---------------------------------------------------------------------------
CREATE TABLE cei.source (
    source_id    text PRIMARY KEY CHECK (source_id <> ''),
    title        text,
    data_origin  text NOT NULL DEFAULT 'real' CHECK (data_origin IN ('real', 'synthetic')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    -- An id that says SYNTHETIC must be labeled synthetic.
    CONSTRAINT source_synthetic_prefix_labeled
        CHECK (left(source_id, 10) <> 'SYNTHETIC_' OR data_origin = 'synthetic')
);
COMMENT ON TABLE cei.source IS
    'Ingestion pipeline (source_id of ingest/sources/*). Rows for the 16 registered sources are seeded in 0002.';

-- ---------------------------------------------------------------------------
-- variable: controlled vocabulary, canonical unit and plausible range.
-- Seeded in 0002 from src/estuary_intelligence/ingest/units.py.
-- ---------------------------------------------------------------------------
CREATE TABLE cei.variable (
    variable        text PRIMARY KEY CHECK (variable ~ '^[a-z][a-z0-9_]*$'),
    canonical_unit  text NOT NULL CHECK (canonical_unit <> ''),
    plausible_min   double precision,
    plausible_max   double precision,
    -- Lets other tables reference (variable, unit) so a row cannot carry a non-canonical unit.
    CONSTRAINT variable_unit_uq UNIQUE (variable, canonical_unit),
    CONSTRAINT variable_range_both_or_neither
        CHECK ((plausible_min IS NULL) = (plausible_max IS NULL)),
    CONSTRAINT variable_range_ordered CHECK (plausible_min <= plausible_max)
);
COMMENT ON TABLE cei.variable IS
    'Variable vocabulary: canonical unit (units.CANONICAL_UNITS) and inclusive plausible bounds (units.PLAUSIBLE_RANGES). Bounds flag values in cei.observations_screened; they never reject or change a stored observation.';

-- ---------------------------------------------------------------------------
-- ingest_run: one row per source per CLI run (SQLite ingest_runs).
-- ---------------------------------------------------------------------------
CREATE TABLE cei.ingest_run (
    run_id           text PRIMARY KEY CHECK (run_id <> ''),
    source_id        text NOT NULL REFERENCES cei.source (source_id),
    mode             text NOT NULL CHECK (mode IN ('backfill', 'update', 'catalog', 'scene_load')),
    window_start     date NOT NULL,
    window_end       date NOT NULL,
    started_at_utc   timestamptz NOT NULL,
    finished_at_utc  timestamptz,
    status           text NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
    requests         integer NOT NULL DEFAULT 0 CHECK (requests >= 0),
    observations     integer NOT NULL DEFAULT 0 CHECK (observations >= 0),
    error            text,
    schema_version   text NOT NULL,
    data_origin      text NOT NULL DEFAULT 'real' CHECK (data_origin IN ('real', 'synthetic')),
    CONSTRAINT ingest_run_window_ordered CHECK (window_end >= window_start),
    CONSTRAINT ingest_run_finished_after_start
        CHECK (finished_at_utc IS NULL OR finished_at_utc >= started_at_utc),
    CONSTRAINT ingest_run_running_iff_unfinished
        CHECK ((status = 'running') = (finished_at_utc IS NULL)),
    CONSTRAINT ingest_run_synthetic_prefix_labeled
        CHECK (left(run_id, 10) <> 'SYNTHETIC_' OR data_origin = 'synthetic'),
    -- Target of observation's (run_id, data_origin) foreign key.
    CONSTRAINT ingest_run_origin_uq UNIQUE (run_id, data_origin)
);
CREATE INDEX ingest_run_source_started ON cei.ingest_run (source_id, started_at_utc DESC);
COMMENT ON TABLE cei.ingest_run IS
    'Run lineage: one row per source per ingest run. mode catalog is used by the bathymetry catalog, whose asset table is not ported. mode scene_load is a scene-record load (0003): requests = record files read, observations = scenes written.';

-- ---------------------------------------------------------------------------
-- station: provider station (SQLite stations).
-- ---------------------------------------------------------------------------
CREATE TABLE cei.station (
    source_id         text NOT NULL REFERENCES cei.source (source_id),
    station_id        text NOT NULL CHECK (station_id <> ''),
    name              text,
    latitude          double precision CHECK (latitude BETWEEN -90 AND 90),
    longitude         double precision CHECK (longitude BETWEEN -180 AND 180),
    horizontal_datum  text,
    extra             jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(extra) = 'object'),
    -- 'placeholder': created only so observations or scene conditions can reference the
    -- station before (or without) provider metadata; name and coordinates are unknown.
    metadata_status   text NOT NULL DEFAULT 'provider'
                      CHECK (metadata_status IN ('provider', 'placeholder')),
    data_origin       text NOT NULL DEFAULT 'real' CHECK (data_origin IN ('real', 'synthetic')),
    updated_at_utc    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_id, station_id),
    CONSTRAINT station_lat_lon_both_or_neither
        CHECK ((latitude IS NULL) = (longitude IS NULL)),
    CONSTRAINT station_synthetic_prefix_labeled
        CHECK (left(station_id, 10) <> 'SYNTHETIC_' OR data_origin = 'synthetic')
);
COMMENT ON TABLE cei.station IS
    'Provider station metadata. metadata_status = placeholder marks rows inserted only to satisfy a foreign key.';

-- ---------------------------------------------------------------------------
-- raw_file: one row per fetched response (SQLite raw_files). Re-fetches append.
-- ---------------------------------------------------------------------------
CREATE TABLE cei.raw_file (
    raw_file_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sha256            text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    source_id         text NOT NULL REFERENCES cei.source (source_id),
    dataset           text NOT NULL,
    station_id        text,
    request_url       text NOT NULL,
    request_params    jsonb,
    http_status       integer NOT NULL CHECK (http_status BETWEEN 100 AND 599),
    retrieved_at_utc  timestamptz NOT NULL,
    archive_path      text,
    bytes             bigint NOT NULL CHECK (bytes >= 0),
    run_id            text NOT NULL REFERENCES cei.ingest_run (run_id),
    observations      integer NOT NULL CHECK (observations >= 0),
    note              text
);
CREATE INDEX raw_file_sha256 ON cei.raw_file (sha256);
CREATE INDEX raw_file_run ON cei.raw_file (run_id);
COMMENT ON TABLE cei.raw_file IS
    'One row per archived HTTP response. sha256 is not unique: the same body fetched again adds a row. observation.raw_sha256 joins here on sha256 (no foreign key for that reason).';

-- ---------------------------------------------------------------------------
-- observation: one standardized value per row (SQLite observations).
-- Natural key unchanged so ingest.core.Observation rows load as they are.
-- ---------------------------------------------------------------------------
CREATE TABLE cei.observation (
    source_id        text NOT NULL REFERENCES cei.source (source_id),
    dataset          text NOT NULL,
    station_id       text NOT NULL,
    timestamp_utc    timestamptz NOT NULL,
    time_basis       text NOT NULL,
    variable         text NOT NULL,
    aggregation      text NOT NULL CHECK (aggregation <> ''),
    value            double precision,
    unit             text NOT NULL,
    original_value   text,
    original_unit    text,
    latitude         double precision CHECK (latitude BETWEEN -90 AND 90),
    longitude        double precision CHECK (longitude BETWEEN -180 AND 180),
    vertical_datum   text,
    depth_m          double precision,
    quality_flag     text,
    qualifier        text,
    raw_sha256       text CHECK (raw_sha256 ~ '^[0-9a-f]{64}$'),
    ingested_at_utc  timestamptz NOT NULL DEFAULT now(),
    run_id           text NOT NULL,
    data_origin      text NOT NULL DEFAULT 'real' CHECK (data_origin IN ('real', 'synthetic')),
    PRIMARY KEY (source_id, dataset, station_id, variable, aggregation, timestamp_utc),
    -- Values actually written by the parsers: ingest/core.py constants INSTANT ... LOCAL_MONTH.
    -- Only instant_utc rows are instants. Every local_* basis is a DATE LABEL stored at
    -- 00:00:00Z of that local date; never join those rows to instants or shift them by a zone.
    CONSTRAINT observation_time_basis_known CHECK (time_basis IN (
        'instant_utc', 'utc_day', 'local_standard_day', 'local_day', 'local_stat_week',
        'local_period', 'local_season', 'local_stat_month', 'local_month')),
    -- Non-finite values are stored as NULL by the parsers (core.parse_number).
    CONSTRAINT observation_value_finite
        CHECK (value IS NULL OR value NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)),
    -- The variable must be in the vocabulary AND the row must carry its canonical unit.
    CONSTRAINT observation_variable_unit_fk
        FOREIGN KEY (variable, unit) REFERENCES cei.variable (variable, canonical_unit),
    -- Deferred: ingest.core.run_source upserts observations BEFORE stations in the same
    -- transaction, so the check must wait for COMMIT.
    CONSTRAINT observation_station_fk
        FOREIGN KEY (source_id, station_id) REFERENCES cei.station (source_id, station_id)
        DEFERRABLE INITIALLY DEFERRED,
    -- An observation's origin label cannot disagree with the run that wrote it.
    CONSTRAINT observation_run_fk
        FOREIGN KEY (run_id, data_origin) REFERENCES cei.ingest_run (run_id, data_origin)
);
-- Query patterns: a variable over time; one station's variable over time (nearest match).
CREATE INDEX observation_variable_time ON cei.observation (variable, timestamp_utc);
CREATE INDEX observation_station_variable_time ON cei.observation (station_id, variable, timestamp_utc);
CREATE INDEX observation_run ON cei.observation (run_id);
COMMENT ON TABLE cei.observation IS
    'Standardized observations in canonical units. Latest write wins on the primary key (ON CONFLICT DO UPDATE), as INSERT OR REPLACE did in SQLite. NULL value = provider missing; nothing is interpolated.';
COMMENT ON COLUMN cei.observation.timestamp_utc IS
    'An instant only when time_basis = instant_utc. For utc_day it is the start of the UTC day; for every local_* basis it is a date label at 00:00:00Z, not an instant.';
