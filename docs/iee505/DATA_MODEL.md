# Data model — Columbia Estuary Intelligence (PostgreSQL)

Schema `cei`, PostgreSQL 15+ (developed on 17.12), Supabase-compatible. Defined by the SQL files in
`db/migrations/` and nothing else; this document describes those files.

| File | What it creates |
|---|---|
| `db/migrations/0001_core_ingest.sql` | `schema_migrations`, `source`, `variable`, `ingest_run`, `station`, `raw_file`, `observation` |
| `db/migrations/0002_seed_vocabulary.sql` | reference rows: 88 variables, 16 sources (generated from the code) |
| `db/migrations/0003_scenes.sql` | `season`, season functions, `scene`, `scene_check`, `scene_feature`, `scene_condition`, `scene_tide_change`, source `scene_records` |
| `db/migrations/0004_views_functions.sql` | `observations_screened`, `nearest_observation()`, `v_scene_conditions`, `v_scene_nearest_observation` |
| `db/migrations/0005_row_level_security.sql` | row-level security, read-only policies, guarded Supabase grants |
| `db/migrations/0006_revoke_truncate_and_sqlite_copy_mode.sql` | no new object: revokes every table privilege except `SELECT` from `PUBLIC` (and from `anon` / `authenticated` where they exist), corrects the header comment of 0005 (section 7), and adds `sqlite_copy` to the `ingest_run.mode` CHECK |
| `db/migrations/0007_dataset_screening_ranges.sql` | `dataset_range` with six reference rows (SATURN-02 salinity), its read-only policy and grants; replaces the view `observations_screened` so that it uses them |
| `db/migrations/0008_crab_per_tow_and_copy_record.sql` | view `nwfsc_dungeness_per_tow`; `sqlite_copy` with its read-only policy and grants; a CHECK that `observation.depth_m` is finite |
| `db/migrations/0009_sentinel_medians_at_or_below_zero.sql` | no new object: replaces the CHECKs on `scene_feature.median_red_reflectance_water` and `median_red_green_ratio_water`, so that a Sentinel-2 scene may have a median red at or just below 0 (section 3.10) |
| `db/migrations/0010_review_time_finite_numbers_and_origins.sql` | column `scene.manual_reviewed_at_utc` (section 3.8); CHECKs that refuse NaN and ±Infinity in the twelve number columns that still took them, and equal values for `degrees true` as `deg_true` (section 5.12); `nearest_observation()` with `p_data_origin` (section 4.2); replaces the views `v_scene_nearest_observation` and `nwfsc_dungeness_per_tow` (section 4.5) |
| `db/migrations/0011_observation_series_index.sql` | index `observation_series` on `observation`, for `/sources` and `/series` |
| `db/seeds/synthetic_seed.sql` | optional fixture rows, all synthetic (section 9) |

**What is and is not in the database.** The migrations create an empty schema plus vocabulary rows;
the seed adds only synthetic rows. Real rows enter only when someone runs `load-scenes` (the 30 real
Sentinel-2 record files in `results/first_scenes/`), `copy-sqlite` or `ingest`
(`src/estuary_intelligence/pg/cli.py`; see `docs/iee505/README.md`). Section 10 records the
architect's own checks, which used a rolled-back transaction. The PlanetScope path has only ever run on synthetic data. Scene
features are **unvalidated reflectance proxies**; no table, view or column here is a finding.

## 1. Entity-relationship diagram

Source: `docs/iee505/er_diagram.mmd` (identical to the block below). Rendered with
`@mermaid-js/mermaid-cli` 12.2.0 to `docs/iee505/er_diagram.svg` and `docs/iee505/er_diagram.png`.
The diagram shows every column of ten tables and abridges four: `scene` (28 of 48 columns),
`scene_feature` (12 of 24), `scene_condition` (14 of 19) and `scene_tide_change` (11 of 14), which
keep their keys and main columns. `schema_migrations` is not drawn. The dictionary in section 3
lists every column.

![ER diagram](er_diagram.svg)

```mermaid
erDiagram
    source ||--o{ station : "has"
    source ||--o{ ingest_run : "is run as"
    source ||--o{ raw_file : "fetched from"
    source ||--o{ observation : "provides"
    ingest_run ||--o{ raw_file : "fetched"
    ingest_run ||--o{ observation : "wrote (last)"
    ingest_run ||--o{ scene : "loaded (last)"
    ingest_run ||--o| sqlite_copy : "covered (copies only)"
    station ||--o{ observation : "measured at"
    variable ||--o{ observation : "is a value of"
    raw_file }o..o{ observation : "parsed from (sha256, no FK)"
    season ||--o{ scene : "calendar season of"
    scene ||--o| scene_feature : "has proxies"
    scene ||--o{ scene_check : "passes or fails"
    scene ||--o{ scene_condition : "matched to"
    scene ||--o{ scene_tide_change : "tide before"
    variable ||--o{ scene_condition : "is a value of"
    station ||--o{ scene_condition : "read at"
    station ||--o{ scene_tide_change : "read at"
    source ||--o{ dataset_range : "has"
    variable ||--o{ dataset_range : "narrowed by"

    source {
        text source_id PK
        text title
        text data_origin "real or synthetic"
        timestamptz created_at
    }
    variable {
        text variable PK
        text canonical_unit "unique with variable"
        float8 plausible_min
        float8 plausible_max
    }
    dataset_range {
        text source_id PK, FK
        text dataset PK
        text variable PK, FK
        float8 plausible_min "used before the variable's own"
        float8 plausible_max
        text reason
    }
    ingest_run {
        text run_id PK
        text source_id FK
        text mode "backfill, update, catalog, scene_load, sqlite_copy"
        date window_start
        date window_end
        timestamptz started_at_utc
        timestamptz finished_at_utc
        text status "running, succeeded, failed"
        int requests
        int observations
        text error
        text schema_version
        text data_origin
    }
    sqlite_copy {
        text run_id PK, FK
        text variables "array; null = every variable"
        date first_day "null = no limit"
        date last_day "null = no limit"
        text sqlite_run_ids "array of SQLite run ids"
    }
    station {
        text source_id PK, FK
        text station_id PK
        text name
        float8 latitude
        float8 longitude
        text horizontal_datum
        jsonb extra
        text metadata_status "provider or placeholder"
        text data_origin
        timestamptz updated_at_utc
    }
    raw_file {
        bigint raw_file_id PK
        text sha256 "not unique"
        text source_id FK
        text dataset
        text station_id
        text request_url
        jsonb request_params
        int http_status
        timestamptz retrieved_at_utc
        text archive_path
        bigint bytes
        text run_id FK
        int observations
        text note
    }
    observation {
        text source_id PK, FK
        text dataset PK
        text station_id PK, FK
        text variable PK, FK
        text aggregation PK
        timestamptz timestamp_utc PK
        text time_basis "instant_utc or a date label"
        float8 value "canonical unit, null if missing"
        text unit FK
        text original_value
        text original_unit
        float8 latitude
        float8 longitude
        text vertical_datum
        float8 depth_m
        text quality_flag
        text qualifier
        text raw_sha256
        timestamptz ingested_at_utc
        text run_id FK
        text data_origin FK
    }
    season {
        text season PK
        smallint sort_order
        smallint_array months
        text description
    }
    scene {
        bigint scene_id PK
        text provider "planetscope or sentinel-2-l2a"
        text provider_scene_id "unique with provider"
        timestamptz acquired_utc
        date acquired_local_date "generated"
        text season FK "generated"
        int season_start_year "generated"
        text data_origin "real or synthetic"
        text record_mode
        float8 cloud_cover_fraction "0 to 1"
        float8 cloud_cover_source_value
        text cloud_cover_source_unit "fraction or percent"
        float8 clear_fraction
        jsonb aoi_geojson
        jsonb footprint_geojson
        float8 aoi_min_lon
        float8 aoi_min_lat
        float8 aoi_max_lon
        float8 aoi_max_lat
        float8 clear_water_fraction
        boolean usable_by_automated_criteria
        text manual_review_status "pending, accepted, rejected"
        text record_schema_version
        text record_sha256
        text record_path
        text software_git_commit
        jsonb provider_metadata
        text load_run_id FK
    }
    scene_feature {
        bigint scene_id PK, FK
        text feature_extent "aoi or full_raster"
        bigint pixel_count
        bigint water_pixel_count
        float8 clear_valid_fraction
        jsonb quality_mask
        float8 median_ndwi_water
        float8 median_red_reflectance_water
        float8 median_green_reflectance_water
        float8 median_red_green_ratio_water
        text validation_status "always unvalidated"
        jsonb provider_features
    }
    scene_check {
        bigint scene_id PK, FK
        text check_name PK
        boolean passed
    }
    scene_condition {
        bigint scene_id PK, FK
        text variable PK, FK
        text unit FK
        text source_id FK
        text station_id FK
        text record_key
        boolean matched
        float8 tolerance_minutes
        timestamptz matched_timestamp_utc
        float8 offset_minutes
        float8 value "canonical unit"
        float8 original_value
        text original_unit
        text quality_flag
    }
    scene_tide_change {
        bigint scene_id PK, FK
        text source_id PK, FK
        text station_id PK, FK
        float8 lookback_hours
        float8 tolerance_minutes
        timestamptz at_timestamp_utc
        float8 at_value_m
        timestamptz before_timestamp_utc
        float8 before_value_m
        float8 change_m
        text direction "rising, falling, steady"
    }
```

## 2. Keys and relationships

| Table | Primary key | Unique | Foreign keys |
|---|---|---|---|
| `source` | `source_id` | | |
| `variable` | `variable` | `(variable, canonical_unit)` | |
| `dataset_range` | `(source_id, dataset, variable)` | | `source_id` → `source`; `variable` → `variable` |
| `ingest_run` | `run_id` | `(run_id, data_origin)` | `source_id` → `source` |
| `sqlite_copy` | `run_id` | | `run_id` → `ingest_run` |
| `station` | `(source_id, station_id)` | | `source_id` → `source` |
| `raw_file` | `raw_file_id` (identity) | | `source_id` → `source`; `run_id` → `ingest_run` |
| `observation` | `(source_id, dataset, station_id, variable, aggregation, timestamp_utc)` | | `source_id` → `source`; `(source_id, station_id)` → `station` **deferred**; `(variable, unit)` → `variable (variable, canonical_unit)`; `(run_id, data_origin)` → `ingest_run (run_id, data_origin)` |
| `season` | `season` | `sort_order` | |
| `scene` | `scene_id` (identity) | `(provider, provider_scene_id)` | `season` → `season`; `load_run_id` → `ingest_run` |
| `scene_check` | `(scene_id, check_name)` | | `scene_id` → `scene` ON DELETE CASCADE |
| `scene_feature` | `scene_id` | | `scene_id` → `scene` ON DELETE CASCADE |
| `scene_condition` | `(scene_id, variable)` | | `scene_id` → `scene` ON DELETE CASCADE; `(variable, unit)` → `variable`; `(source_id, station_id)` → `station` **deferred** |
| `scene_tide_change` | `(scene_id, source_id, station_id)` | | `scene_id` → `scene` ON DELETE CASCADE; `(source_id, station_id)` → `station` **deferred** |
| `schema_migrations` | `filename` | | |

One relationship has no foreign key on purpose: `observation.raw_sha256` joins `raw_file.sha256`,
which is not unique (the same response body fetched twice gives two `raw_file` rows; in the existing
store 3,583 rows hold 2,450 distinct hashes). `validate` looks for hashes without a `raw_file` row
instead. For rows of `ingest` that is a failure, because `run_source` stores the observations and their
raw file in one transaction. For rows of `copy-sqlite` it is a warning: the copy stores the observations
first and the raw files at the end, and reports a hash the SQLite store cannot explain instead of
refusing the row. A NULL hash names no file and is not counted.

Indexes beyond the keys: `observation (variable, timestamp_utc)`,
`observation (station_id, variable, timestamp_utc)`, `observation (run_id)`,
`ingest_run (source_id, started_at_utc DESC)`, `raw_file (sha256)`, `raw_file (run_id)`,
`scene (acquired_utc)`, `scene (season, season_start_year)`, `scene (load_run_id)`,
`scene_condition (source_id, station_id, variable)`.

## 3. Data dictionary

Types: `float8` = `double precision`. "Null?" says whether NULL is allowed. "Maps from" names the
existing field and the file that defines it. Abbreviations for files:

- **core** = `src/estuary_intelligence/ingest/core.py` (dataclasses `Observation`, `Station`, `RawPayload`, `Request`; `Store` methods; `_DDL`)
- **units** = `src/estuary_intelligence/ingest/units.py`
- **registry** = `src/estuary_intelligence/ingest/sources/__init__.py`
- **fs** = `src/estuary_intelligence/first_scene.py` (PlanetScope record, schema 1.0)
- **fss** = `src/estuary_intelligence/first_scene_sentinel.py` (Sentinel-2 record, schema 1.2)
- **insitu** = `src/estuary_intelligence/insitu.py` (shape of the station rows inside a record)
- **analyze** = `src/estuary_intelligence/analyze.py`, **sentinel** = `src/estuary_intelligence/sentinel.py`, **prov** = `src/estuary_intelligence/provenance.py`

### 3.1 `source` — an ingestion pipeline

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `source_id` | text | no | | PK; not empty | pipeline id, e.g. `noaa_coops` | `source_id` class attribute, **registry** `REGISTRY` |
| `title` | text | yes | | | one-line description | `title` class attribute of each source class in `ingest/sources/*.py` |
| `data_origin` | text | no | | `real` \| `synthetic`; an id starting `SYNTHETIC_` must be `synthetic` | origin label | new |
| `created_at` | timestamptz | no | | default `now()` | row creation | new |

Seeded rows: the 16 ids of `REGISTRY` (0002) and `scene_records` (0003), the lineage source for scene loads.

### 3.2 `variable` — controlled vocabulary

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `variable` | text | no | | PK; `^[a-z][a-z0-9_]*$` | canonical variable name | key of **units** `CANONICAL_UNITS` |
| `canonical_unit` | text | no | | unique with `variable` | the only unit a stored value of this variable may have | value of **units** `CANONICAL_UNITS` |
| `plausible_min` | float8 | yes | canonical | both bounds or neither; min ≤ max | inclusive lower plausible bound | **units** `PLAUSIBLE_RANGES[variable][0]` |
| `plausible_max` | float8 | yes | canonical | | inclusive upper plausible bound | **units** `PLAUSIBLE_RANGES[variable][1]` |

88 variables, 57 with a range, generated from **units** at commit `1df29c7` by a script, not typed.
Verified equal to the two dictionaries after migration (section 10). Bounds only *flag* observations
(`observations_screened`); they never reject one.

#### `dataset_range` — bounds for one dataset (migration 0007)

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `source_id` | text | no | | PK; FK `source` | pipeline | **units** `SITE_RANGES` key, part 1 |
| `dataset` | text | no | | PK; not empty | dataset, as in `observation.dataset` | **units** `SITE_RANGES` key, part 2 |
| `variable` | text | no | | PK; FK `variable` | canonical variable name | **units** `SITE_RANGES` key, part 3 |
| `plausible_min` | float8 | no | canonical | min ≤ max | inclusive lower bound, used instead of the variable's | **units** `SITE_RANGES[…][0]` |
| `plausible_max` | float8 | no | canonical | | inclusive upper bound, used instead of the variable's | **units** `SITE_RANGES[…][1]` |
| `reason` | text | no | | not empty | why this dataset has its own bounds | comment above **units** `SITE_RANGES` |

Six rows: salinity of the SATURN-02 buoy at 1 m (5 to 42) and at 6, 11, 16, 21 and 35 m (25 to 42).
A test compares them with `SITE_RANGES`, so a change in the code needs a new migration.

### 3.3 `ingest_run` — one run of one source

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `run_id` | text | no | | PK | uuid4 hex | **core** `Store.start_run` |
| `source_id` | text | no | | FK `source` | | `ingest_runs.source_id` |
| `mode` | text | no | | `backfill` \| `update` \| `catalog` \| `scene_load` \| `sqlite_copy` (CHECK `ingest_run_mode_check`, widened by migration 0006) | first three are the values in the existing store; `scene_load` is new for scene loads; `sqlite_copy` is a copy from the SQLite store by `pg copy-sqlite`, so that a copy is not mistaken for a provider backfill. Copies made before 0006 were recorded as `backfill` and are not rewritten. The weekly re-read of the last 60 days is a second `update` run with its own row | `ingest_runs.mode` |
| `window_start`, `window_end` | date | no | | end ≥ start | inclusive date window | `ingest_runs.window_start/_end` (TEXT `YYYY-MM-DD`) |
| `started_at_utc` | timestamptz | no | | | | `ingest_runs.started_at_utc` |
| `finished_at_utc` | timestamptz | yes | | ≥ start; NULL exactly when `status = 'running'` | | `ingest_runs.finished_at_utc` |
| `status` | text | no | | `running` \| `succeeded` \| `failed` | | `ingest_runs.status` |
| `requests`, `observations` | integer | no | count | ≥ 0, default 0 | counts; for `scene_load`: record files read, scenes written; for `sqlite_copy`: 0 requests, rows written | `ingest_runs.requests/.observations` |
| `error` | text | yes | | | `ExceptionType: message` | `ingest_runs.error` |
| `schema_version` | text | no | | | `core.SCHEMA_VERSION` when the run started | `ingest_runs.schema_version` |
| `data_origin` | text | no | | `real` \| `synthetic`; unique with `run_id` | origin of everything the run writes | new |

#### `sqlite_copy` — what a copy from the SQLite store covered (migration 0008)

One row per `copy-sqlite` run that ended well and covered at least one new SQLite run. It is written
in the transaction that marks the run `succeeded`, so a failed copy leaves none. Section 5.10 says
how a later copy uses it.

| Column | Type | Null? | Constraint | Meaning |
|---|---|---|---|---|
| `run_id` | text | no | PK; FK `ingest_run` | the copy; its source is `ingest_run.source_id` |
| `variables` | text[] | yes | | the variables that were copied; NULL = every variable |
| `first_day`, `last_day` | date | yes | last ≥ first | inclusive UTC days that were copied; NULL = no limit |
| `sqlite_run_ids` | text[] | no | not empty | run ids of the SQLite `ingest_runs` table whose rows inside the selection are all stored here (or were already stored in a newer version) |

### 3.4 `station`

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `source_id` | text | no | | PK part; FK `source` | | **core** `Station.source_id` |
| `station_id` | text | no | | PK part | provider id, e.g. `9439040`, `USGS-14246900` | `Station.station_id` |
| `name` | text | yes | | | provider name | `Station.name` |
| `latitude` | float8 | yes | degrees N, WGS84 | −90..90; NULL together with longitude | | `Station.latitude` |
| `longitude` | float8 | yes | degrees E, WGS84 | −180..180 | | `Station.longitude` |
| `horizontal_datum` | text | yes | | | `WGS84` or NULL | `Station.horizontal_datum` |
| `extra` | jsonb | no | | JSON object, default `{}` | provider extras | `Station.extra` (SQLite `extra_json` TEXT) |
| `metadata_status` | text | no | | `provider` \| `placeholder` | `placeholder` = row exists only to satisfy a foreign key | new (section 5.2) |
| `data_origin` | text | no | | `real` \| `synthetic` | | new |
| `updated_at_utc` | timestamptz | no | | default `now()` | when the metadata was last written; a copy keeps the time from SQLite and never replaces newer metadata | `stations.updated_at_utc` |

### 3.5 `raw_file` — one archived HTTP response

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `raw_file_id` | bigint | no | | PK, identity | surrogate key (SQLite table had none) | new |
| `sha256` | text | no | | 64 hex; not unique | hash of the response body | **core** `RawPayload.sha256` |
| `source_id` | text | no | | FK `source` | | argument of `Store.record_raw` |
| `dataset` | text | no | | | | `Request.dataset` |
| `station_id` | text | yes | | no FK (a request need not name a station) | | `Request.station_id` |
| `request_url` | text | no | | | URL with credentials redacted | `redact_url(Request.url)` |
| `request_params` | jsonb | yes | | | query parameters, credentials redacted | `redact_params(Request.params)` (SQLite `request_params_json`) |
| `http_status` | integer | no | | 100..599 | | `RawPayload.status` |
| `retrieved_at_utc` | timestamptz | no | | | | `RawPayload.retrieved_at_utc` |
| `archive_path` | text | yes | | | path of the archived body | `RawPayload.archive_path` |
| `bytes` | bigint | no | bytes | ≥ 0 | body length | `len(RawPayload.content)` |
| `run_id` | text | no | | FK `ingest_run` | | argument of `record_raw` |
| `observations` | integer | no | count | ≥ 0 | rows parsed from this response | argument `n_obs` |
| `note` | text | yes | | | e.g. provider reported no data | `ParseResult.note` |

### 3.6 `observation` — one standardized value

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `source_id` | text | no | | PK part; FK `source` | | **core** `Observation.source_id` |
| `dataset` | text | no | | PK part | provider product | `Observation.dataset` |
| `station_id` | text | no | | PK part; FK `station` (deferred) | | `Observation.station_id` |
| `timestamp_utc` | timestamptz | no | UTC | PK part | an instant **only** when `time_basis = 'instant_utc'` | `Observation.timestamp_utc` (`YYYY-MM-DDTHH:MM:SSZ` text) |
| `time_basis` | text | no | | one of the 9 values below | how to read `timestamp_utc` | `Observation.time_basis`; constants `INSTANT` … `LOCAL_MONTH` in **core** |
| `variable` | text | no | | PK part; FK `variable` | | `Observation.variable` |
| `aggregation` | text | no | | PK part; not empty | e.g. `instantaneous`, `daily_mean` | `Observation.aggregation` |
| `value` | float8 | yes | `unit` | finite or NULL | value in the canonical unit; NULL = provider missing | `Observation.value` |
| `unit` | text | no | | FK with `variable` → must be the canonical unit | | `Observation.unit` |
| `original_value` | text | yes | | | provider's value text, verbatim | `Observation.original_value` |
| `original_unit` | text | yes | | | provider's unit as written | `Observation.original_unit` |
| `latitude`, `longitude` | float8 | yes | degrees, WGS84 | −90..90, −180..180 | | `Observation.latitude/.longitude` |
| `vertical_datum` | text | yes | | | `MLLW` for CO-OPS water level | `Observation.vertical_datum` |
| `depth_m` | float8 | yes | m, positive down | finite or NULL | NULL = the provider states no depth. The zero level differs by mounting (water surface or mean sea level): `docs/DATA_DICTIONARY.md` §1.2 | `Observation.depth_m` |
| `quality_flag` | text | yes | | | provider quality/approval code | `Observation.quality_flag` |
| `qualifier` | text | yes | | | provider qualifier text | `Observation.qualifier` |
| `raw_sha256` | text | yes | | 64 hex | joins `raw_file.sha256` | `Observation.raw_sha256` |
| `ingested_at_utc` | timestamptz | no | | default `now()` | when this version of the value was ingested. A provider fetch stamps the clock; a copy keeps the time stored in SQLite (a row copied before migration 0008 has the time of that copy until the next copy replaces it, §5.10) | set in `Store.upsert_observations` |
| `run_id` | text | no | | FK with `data_origin` → `ingest_run` | run that wrote this version | argument of `upsert_observations` |
| `data_origin` | text | no | | `real` \| `synthetic`, default `real`; must equal the run's | | new |

`time_basis` values, checked against the code and against the existing store
(`data/processed/cei.sqlite`, 7,328,776 rows, read-only): `instant_utc`, `utc_day`,
`local_standard_day`, `local_day`, `local_stat_week`, `local_period`, `local_season`,
`local_stat_month`, `local_month`. All nine occur in the store.

> **`local_*` rows are date labels, not instants.** Their `timestamp_utc` is midnight UTC of a local
> calendar date (or of 1 January for `local_season`). Storing them as `timestamptz` does not make
> them instants. Never join them to a scene time, never convert them to another zone, and never feed
> them to `nearest_observation` — the function and both scene views filter on
> `time_basis = 'instant_utc'` for this reason. Definitions: `docs/DATA_DICTIONARY.md` §2.1.

### 3.7 `season` — lookup

| Column | Type | Null? | Constraint | Meaning |
|---|---|---|---|---|
| `season` | text | no | PK | `winter`, `spring`, `summer`, `autumn` |
| `sort_order` | smallint | no | unique, 1..4 | display order |
| `months` | smallint[] | no | | calendar months, e.g. `{12,1,2}` |
| `description` | text | no | | wording of the convention |

Four fixed rows inserted by 0003. Convention and caveat: section 5.5.

### 3.8 `scene` — one processed satellite scene

Record paths use `r` for the parsed `first_scene_record.json`.

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `scene_id` | bigint | no | | PK, identity | surrogate key | new |
| `provider` | text | no | | `planetscope` \| `sentinel-2-l2a` | | Sentinel: `r.provider` (**fss** `_write_bundle`). Planet: the record has **no** `provider` key (**fs** `run_first_scene`); the loader supplies `planetscope` |
| `provider_scene_id` | text | no | | unique with `provider`; starts `SYNTHETIC_` exactly when synthetic | provider's scene id | `r.selection.scene.id` |
| `acquired_utc` | timestamptz | no | UTC | | acquisition instant | `r.selection.scene.acquired` (validated by **prov** `acquisition_timestamp_utc`) |
| `acquired_local_date` | date | — | | generated | date in America/Los_Angeles | `cei.local_date(acquired_utc)` |
| `season` | text | — | | generated; FK `season` | meteorological season of the local month | `cei.season_of(acquired_utc)` |
| `season_start_year` | integer | — | | generated | year the season began | `cei.season_start_year(acquired_utc)` |
| `data_origin` | text | no | | `real` \| `synthetic` | | derived: `synthetic` when `r.mode = 'dry_run_synthetic'`, else `real` |
| `record_mode` | text | no | | `live` \| `dry_run_synthetic`; dry run ⇒ synthetic | | `r.mode` |
| `data_origin_note` | text | yes | | | the record's own sentence | `r.data_origin` (free text) |
| `cloud_cover_fraction` | float8 | yes | fraction 0–1 | 0..1; consistent with the source value | catalog cloud cover, scene-wide | Planet: `r.selection.scene.cloud_cover` (already a fraction). Sentinel: `r.selection.scene.cloud_cover_percent ÷ 100` |
| `cloud_cover_source_value` | float8 | yes | as `…_source_unit` | | the catalog number as written | same fields, unconverted |
| `cloud_cover_source_unit` | text | yes | | `fraction` \| `percent` | | `fraction` for Planet, `percent` for Sentinel |
| `clear_fraction` | float8 | yes | fraction 0–1 | 0..1 | Planet catalog clear share | `r.selection.scene.clear_percent ÷ 100` (Planet only) |
| `collection` | text | yes | | | STAC collection | `r.catalog.collection` (Sentinel) |
| `catalog_endpoint` | text | yes | | | STAC search URL | `r.catalog.endpoint` (Sentinel) |
| `platform` | text | yes | | | e.g. `sentinel-2a` | `r.selection.scene.platform` (Sentinel) |
| `tile` | text | yes | | | MGRS tile | `r.selection.scene.tile` (Sentinel) |
| `processing_baseline` | text | yes | | | | `r.selection.scene.processing_baseline` (Sentinel) |
| `sun_elevation_deg` | float8 | yes | degrees | −90..90 | | `r.selection.scene.sun_elevation_degrees` (Sentinel) |
| `item_type` | text | yes | | | e.g. `PSScene` | `r.selection.scene.item_type` (Planet) |
| `instrument` | text | yes | | | | `r.selection.scene.instrument` (Planet) |
| `quality_category` | text | yes | | | | `r.selection.scene.quality_category` (Planet) |
| `selection_rule` | text | yes | | | how the scene was chosen | `r.selection.rule` |
| `aoi_geojson` | jsonb | no | | JSON object with `type` | area of interest, GeoJSON geometry, EPSG:4326 | `r.request.aoi` |
| `footprint_geojson` | jsonb | yes | | JSON object with `type` | scene footprint | not present in either record today; stays NULL |
| `aoi_min_lon`, `aoi_max_lon` | float8 | no | degrees E | −180..180; min ≤ max | bounding box of the AOI | min/max of `r.request.aoi.coordinates` |
| `aoi_min_lat`, `aoi_max_lat` | float8 | no | degrees N | −90..90; min ≤ max | | same |
| `clear_water_fraction` | float8 | yes | fraction 0–1 | 0..1 | clear water pixels ÷ pixels | `r.usability.clear_water_fraction` (**fs** `assess_usability`) |
| `min_clear_water_fraction` | float8 | yes | fraction 0–1 | 0..1 | threshold used | `r.usability.min_clear_water_fraction` |
| `min_water_pixels` | bigint | yes | pixels | ≥ 0 | threshold used | `r.usability.min_water_pixels` |
| `usable_by_automated_criteria` | boolean | yes | | | all automated checks passed, as the record states | `r.usability.usable_by_automated_criteria` |
| `manual_review_status` | text | no | | `pending` \| `accepted` \| `rejected`; default `pending` | human review state | `pg review`; until a person reviewed the scene, the text before the first `:` of `r.usability.manual_review` (the code only ever writes `pending: …`) |
| `manual_review_note` | text | yes | | | what the person wrote | `pg review`; until then `r.usability.manual_review` verbatim |
| `manual_reviewed_at_utc` | timestamptz | yes | UTC | | when a person last set the status; NULL = nobody has (migration 0010). Who it was is not stored | `pg review` |
| `record_schema_version` | text | no | | not empty | `1.0` (Planet) or `1.2` (Sentinel; `1.1` for records made before 2026-12-26). Stored as written; the loader rejects a record whose version is not in `RECORD_SCHEMA_VERSIONS` (`pg/scenes.py`) | `r.schema_version` |
| `record_created_at_utc` | timestamptz | yes | | | | `r.created_at_utc` |
| `record_path` | text | yes | | required for real scenes | path of the record file | loader |
| `record_sha256` | text | yes | | 64 hex; required for real scenes | SHA-256 of the record file bytes | loader |
| `software_git_commit` | text | yes | | 7–40 hex | code revision that produced the features | `r.scene_provenance.software.git_commit` (Planet; **prov** `current_git_commit`). Sentinel records carry none |
| `input_files` | jsonb | yes | | JSON object | raster filenames and hashes | `r.scene_provenance.inputs` (Planet) |
| `attribution` | text | yes | | | required credit line | `r.attribution` |
| `scientific_caveat` | text | yes | | | | `r.scientific_caveat` |
| `provider_metadata` | jsonb | no | | JSON object, default `{}` | anything else worth keeping verbatim (e.g. `r.selection.considered`, `r.scene_provenance.processing`) | loader's choice |
| `load_run_id` | text | no | | FK `ingest_run` | run that last loaded the row | loader (`ingest_run.mode = 'scene_load'`, source `scene_records`) |
| `loaded_at_utc` | timestamptz | no | | default `now()` | | loader |

**A review belongs to the record it was made of.** `load-scenes` follows one rule (`_REVIEW_RULE` in
`pg/scenes.py`), in the same statement that writes the scene:

| The scene | What a load does with the three review columns |
|---|---|
| was never reviewed | takes status and note from the record |
| was reviewed, and the record has the same SHA-256 | keeps all three |
| was `accepted` or `rejected`, or `pending` with a person's note, and the record has another SHA-256 | sets `pending`; the note becomes `pending: the record changed after this review: <status>, <time>, of record sha256 <old hash>: <the person's note>`; the time stays |
| was set to `pending` without a note, or is waiting for a new review | keeps all three, whatever the record |

So an old review never counts for content the person did not see, and its words stay. Any change of the
file counts, also one that does not touch the image or the numbers: the loader cannot tell which changes
matter to a person. `load-scenes` names the scenes in that state in a line that starts with `NOTE:`, and
`scripts/cei start` shows that line as a warning. A status set by hand in SQL, without a time, is kept by
the same rule and marked `time not recorded` when the record changes; a review in the file below replaces it.

`review` refuses when the record file on disk is not the one that is loaded, or when a changed record is
loaded while it waits: the person looks at the files, so the stored record has to be the same. It cannot know
which preview was looked at, so it prints the start of the record's hash and the time it was loaded.

Decisions are made with `pg review`, not in the record file: a decision written into
`usability.manual_review` by hand is taken once, and later edits of it are ignored.

**Where a review is kept.** Everything else in this database can be made again from the SQLite store and the
record files. A review cannot, so `review` also appends it to `results/scene_reviews.jsonl`, one JSON object a
line: `provider`, `provider_scene_id`, `record_sha256`, `status`, `note`, `reviewed_at_utc`. The first review
creates the file. **Commit it to keep the reviews. The repository is public, and so are the notes from then
on**: no names and no email addresses in them. `load-scenes` brings the newest line of each scene (by time, not
by place) into the database and applies the rule above to it, so a new database ends in the same state as the
old one. The file and the database cannot differ without a word:

| What happens | Result |
|---|---|
| the file cannot be written, or only in part | `review` leaves the file and the database as they were and says so. It writes under a lock, so two people can review at once |
| the file is written, but the database does not confirm | `review` says so; the next `load-scenes` takes the review from the file |
| the file has a review that is newer than the database's, or that was edited | `load-scenes` takes it and names the scene in a `NOTE:` line |
| the database has a review that is newer than the file's, or that the file lacks | the database keeps it; `load-scenes` names the scene in a `NOTE:` line. Run `review` again to write it |
| the file has a review of a scene that is not in the database | `load-scenes` names it in a `NOTE:` line: its record is not loaded, or the id is wrong |
| the newest line of a scene has a date in the future | `review` refuses to add an older one, which the next load would ignore. Correct the date in the file, or the clock |
| a line of the file cannot be read, for example after a merge conflict | `load-scenes` and `review` stop and name the line: it could be the newest decision |
| the record gets the content back that was reviewed | the review counts again |

The file belongs to the checkout, not to a database: a review made on a second database of the same checkout
counts in the first one too. `review` prints the database it wrote to, and `--reviews-file` on `review` and
`load-scenes` names another file for a trial.

### 3.9 `scene_check` — automated usability checks

| Column | Type | Null? | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|
| `scene_id` | bigint | no | PK part; FK `scene` | | |
| `check_name` | text | no | PK part; `^[a-z][a-z0-9_]*$` | e.g. `wind_matched` | key of `r.usability.checks` (**fs** `assess_usability`; **fss** `_usability` adds `tile_covers_aoi` and `offshore_haze_measure_within_limit`) |
| `passed` | boolean | no | | | value of `r.usability.checks[name]` |

`r.usability.failed_checks` is not stored: it is the set of rows with `passed = false`, and
`v_scene_conditions.failed_checks` derives it.

A Sentinel-2 record of schema 1.2 has 8 checks, a PlanetScope record 6. `offshore_haze_measure_within_limit`
fails when the median 1.6 µm reflectance of the offshore water is above 0.0215, or when there is too little
offshore water to judge (`docs/FIRST_SCENE.md`). Haze, thin cloud and sun glint all raise that value, so a
failed check does not say which of them it was. The details in `r.usability.haze_check` are not stored; the
measure itself is in `scene_feature.provider_features`.

### 3.10 `scene_feature` — unvalidated reflectance proxies (one row per scene)

`P` = Planet `r.scene_provenance.features` (**analyze** `extract_features`); `S` = Sentinel `r.features` (**sentinel**, written by **fss**).

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `scene_id` | bigint | no | | PK; FK `scene` | | |
| `feature_extent` | text | no | | `aoi` \| `full_raster` | what the statistics cover | `full_raster` for Planet (`r.scientific_caveat`: "not clipped to the AOI"), `aoi` for Sentinel |
| `pixel_count` | bigint | yes | pixels | ≥ 0 | pixels in the extent | P `pixel_count`; S `aoi_pixels_full` |
| `covered_pixel_count` | bigint | yes | pixels | ≤ `pixel_count` | AOI pixels the tile covers | S `pixel_count_in_aoi` |
| `clear_valid_pixel_count` | bigint | yes | pixels | ≥ 0 | pixels that pass the quality mask | S `r.quality_mask.clear_valid_pixels` |
| `excluded_pixel_count` | bigint | yes | pixels | ≥ 0 | pixels the mask excluded | S `r.quality_mask.excluded_pixels` |
| `clear_valid_fraction` | float8 | yes | fraction | 0..1 | P: valid ÷ all raster pixels. S: valid ÷ **covered** AOI pixels | P `clear_valid_fraction`; S `clear_valid_pixel_fraction` |
| `water_pixel_count` | bigint | yes | pixels | ≥ 0, ≤ `pixel_count` | masked water pixels the medians are taken over | P `water_pixel_count`; S `ndwi_water_pixel_count` |
| `water_fraction_of_clear` | float8 | yes | fraction | 0..1 | | P `water_fraction_of_clear` |
| `water_pixels_ndwi_would_exclude` | bigint | yes | pixels | ≥ 0 | | P `water_pixels_that_ndwi_would_exclude`; S `scl_water_pixels_ndwi_would_exclude` |
| `median_ndwi_water` | float8 | yes | unitless | −1..1 | median NDWI over water pixels | P `median_ndwi_water`; S `median_ndwi_ndwi_water` |
| `median_red_reflectance_water` | float8 | yes | reflectance | ≤ 1.5; and > 0, or > −0.1 when `feature_extent` = `aoi` (migration 0009) | at or just below 0 is possible over very dark water in a Sentinel-2 scene | P `median_red_reflectance_water`; S `median_red_reflectance_ndwi_water` |
| `median_green_reflectance_water` | float8 | yes | reflectance | > 0, ≤ 1.5 | | P `median_green_reflectance_water`; S `median_green_reflectance_ndwi_water` |
| `median_red_green_ratio_water` | float8 | yes | ratio | NaN and ±Infinity refused; ≥ 0 unless `feature_extent` = `aoi` (migration 0009) | median of red ÷ green per water pixel; negative where red is | P `median_red_green_ratio_water`; S `median_red_green_ratio_ndwi_water` |
| `band_count` | integer | yes | | > 0 | | P `band_count` |
| `water_mask_mode` | text | yes | | | `ndwi` / `external` / `external_and_ndwi` | P `water_mask_mode` |
| `tile_coverage_of_aoi` | float8 | yes | fraction | 0..1 | | S `tile_coverage_of_aoi` |
| `scl_water_pixel_count` | bigint | yes | pixels | ≥ 0 | | S `scl_water_pixel_count` |
| `quality_mask_rule` | text | yes | | | mask rule in words | S `quality_mask` (text) |
| `quality_mask` | jsonb | yes | | JSON object | mask summary with per-class pixel counts | S `r.quality_mask` (**fss** `mask_summary`) |
| `interpretation` | text | yes | | | the record's caveat | P/S `interpretation` |
| `validation_status` | text | no | | must be `unvalidated` | no other value is permitted until a migration adds validated products | new |
| `features_csv_sha256` | text | yes | | 64 hex | hash of `scene_features.csv` if the loader reads it | loader |
| `provider_features` | jsonb | no | | JSON object, default `{}` | the feature dictionary verbatim. For Sentinel it also holds three features without a column of their own: `offshore_water_pixel_count`, `median_swir16_reflectance_offshore_water` and `offshore_water_fraction_above_haze_limit` | P or S, whole object |

The reflectance bounds come from the processors, and those differ:

- **PlanetScope** (**analyze** `extract_features`): a pixel counts only with green and red in (0, 1.5] and
  near-infrared in [0, 1.5]. Its medians are therefore above 0.
- **Sentinel-2** (**sentinel** `process_item_with_masks`): the product stores reflectance as a whole number ×
  0.0001 − 0.1, so that small negative results over dark water are kept. The processor leaves out stored 0
  (no data) and stored 1 (the lowest value the product can hold) and keeps everything above, up to 1.5. A
  median red can therefore be at or just below 0. Green cannot: a pixel counts as water only when green is
  above 0 and above near-infrared.

Until 2026-12-26 the Sentinel-2 processor also dropped every pixel at or below 0 in red or green or below 0 in
near-infrared, and 0003 had the matching limit "above 0" for both providers. Migration 0009 widened it for Sentinel-2. None of the 30
records needs it: their lowest median red is 0.0062. The two providers' numbers are not interchangeable:
different sensors, masks and extents (`feature_extent`).

### 3.11 `scene_condition` — station observation matched to a scene (one row per variable)

`c` = one entry of `r.station_context` (**fs** `match_station`, `collect_station_context`); `o` = `c.observation` (**insitu** `fetch_noaa` / `fetch_usgs`).

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `scene_id` | bigint | no | | PK part; FK `scene` | | |
| `variable` | text | no | | PK part; FK `variable` | canonical variable | table below |
| `unit` | text | no | | must be the variable's canonical unit | | **units** `CANONICAL_UNITS` |
| `source_id` | text | no | | FK `station` (deferred) | ingestion source that holds this station | `noaa_coops` for `o.source = "NOAA CO-OPS"`, `usgs_waterdata` for `"USGS"` |
| `station_id` | text | no | | FK `station` (deferred) | | `r.station_context.stations.noaa` / `.usgs` (present even when unmatched) |
| `record_key` | text | no | | | which entry it came from | key of `r.station_context` |
| `matched` | boolean | no | | see rules | a non-null value was found within tolerance | `c.matched` (for wind direction and gust: and the value is not null) |
| `tolerance_minutes` | float8 | no | min | > 0 | | `c.tolerance_minutes` (**fs** `STATION_SOURCES`: 10 water level, 60 others) |
| `matched_timestamp_utc` | timestamptz | yes | UTC | required when matched | time of the matched observation | `o.timestamp_utc` |
| `offset_minutes` | float8 | yes | min | ≥ 0; ≤ tolerance when matched | distance from `acquired_utc`; may be present when unmatched (nearest reading was too far) | `c.nearest_offset_minutes` |
| `value` | float8 | yes | `unit` | required when matched; NULL when unmatched | value in the canonical unit | `o.value`, converted with **units** `to_canonical` |
| `original_value` | float8 | yes | `original_unit` | NULL when unmatched | value as written in the record | `o.value` (wind: `o.wind_direction_degrees`, `o.wind_gust`) |
| `original_unit` | text | yes | | | unit as written in the record | `o.units` |
| `vertical_datum` | text | yes | | | `MLLW` for water level | `o.datum` |
| `quality_flag` | text | yes | | | same meaning as `observation.quality_flag` | NOAA `o.quality_level`; USGS `o.quality` |
| `qualifier` | text | yes | | | same meaning as `observation.qualifier` | NOAA `o.quality`; USGS `o.qualifier` |
| `records_returned`, `non_null_records` | integer | yes | count | ≥ 0; non-null ≤ returned | size of the window that was searched | `c.records_returned`, `c.non_null_records` |
| `error` | text | yes | | | exception class when the provider gave no usable data | `c.error` |

| `record_key` | Record variable name | `variable` | Canonical unit | Record unit |
|---|---|---|---|---|
| `noaa_water_level` | `water_level_mllw` | `water_level` | m | m |
| `noaa_wind` | `wind_speed` | `wind_speed` | m/s | m/s |
| `noaa_wind` | field `wind_direction_degrees` | `wind_direction` | deg_true | degrees true |
| `noaa_wind` | field `wind_gust` | `wind_gust` | m/s | m/s |
| `usgs_instantaneous_discharge` | `instantaneous_discharge` | `discharge` | m3/s | ft^3/s |
| `usgs_tidally_filtered_discharge` | `tidally_filtered_discharge` | `discharge_tidally_filtered` | m3/s | ft^3/s |

Rules enforced by CHECK constraints:

- matched ⇒ `value`, `matched_timestamp_utc` and `offset_minutes` are present and `offset_minutes ≤ tolerance_minutes`;
- unmatched ⇒ `value`, `matched_timestamp_utc` and `original_value` are NULL;
- `wind_direction` in 0..360; `wind_speed`, `wind_gust`, `discharge_tidally_filtered` ≥ 0 (the lower bounds of **units** `PLAUSIBLE_RANGES`). Instantaneous `discharge` may be negative: tidal reversal is real (**units** comment);
- conversion is auditable: when `original_unit = unit` the two numbers are equal; when `original_unit` is `ft^3/s` and `unit` is `m3/s`, `value = original_value × 0.028316846592` (**units** `FT3S_TO_M3S`) to within 1e-9 relative; `degrees true` and `deg_true` are two names of one unit, so the numbers are equal (migration 0010).

### 3.12 `scene_tide_change` — observed water-level change before the overpass

`t` = one entry of `r.tide_context` (**fss** `tide_change`, `collect_tide_context`). Only Sentinel records have a `tide_context`.

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `scene_id` | bigint | no | | PK part; FK `scene` | | |
| `source_id`, `station_id` | text | no | | PK part; FK `station` (deferred) | tide station | `noaa_coops`; station id from the key (`astoria_9439040`, `cape_disappointment_9440581`; **fss** `TIDE_STATIONS`) |
| `record_key` | text | no | | | | key of `r.tide_context` |
| `lookback_hours` | float8 | no | h | > 0 | | `t.lookback_hours`; an error entry omits it — use **fss** `TIDE_LOOKBACK_HOURS` (3) |
| `tolerance_minutes` | float8 | no | min | > 0 | | `t.match_tolerance_minutes`; error entry — **fss** `TIDE_MATCH_MINUTES` (10) |
| `at_timestamp_utc`, `at_value_m` | timestamptz, float8 | yes | UTC, m | both or neither | reading nearest the overpass | `t.at_overpass.timestamp_utc`, `.value` |
| `before_timestamp_utc`, `before_value_m` | timestamptz, float8 | yes | UTC, m | both or neither; before < at | reading nearest `lookback_hours` earlier | `t.before.timestamp_utc`, `.value` |
| `change_m` | float8 | yes | m | present exactly when both readings are; equals `at − before` to 3 decimals | | `t.change_m` |
| `direction` | text | yes | | `rising` \| `falling` \| `steady`; agrees with the sign of `change_m` | | `t.direction` |
| `vertical_datum` | text | yes | | | | `t.at_overpass.datum` |
| `error` | text | yes | | | | `t.error` |

### 3.13 `schema_migrations`

| Column | Type | Null? | Constraint | Meaning |
|---|---|---|---|---|
| `filename` | text | no | PK | migration file name |
| `sha256` | text | no | 64 hex | hash of the file bytes as applied |
| `applied_at` | timestamptz | no | default `now()` | |

## 4. Views and functions

### 4.1 `cei.observations_screened` (view)

Every column of `observation` plus `screen_flag`: `null_value` when `value` is NULL; otherwise
`no_range_defined` when neither its dataset nor its variable has a range; otherwise `pass` or
`out_of_plausible_range` (bounds inclusive). The range in `dataset_range` is used where there is one,
else the range in `variable`. Port of `Store._create_screen_view` in **core**; the SQLite view inlines
the ranges, this one joins the two tables.

Before migration 0007 the view had only the general ranges, so SATURN-02 salinity read while the
sensors were out of the water was flagged in SQLite and passed here. Both views now give the same
flags (`tests/pg/test_schema_constraints.py::test_observations_screened_gives_the_flags_of_the_sqlite_view`,
SYNTHETIC values at the bounds). Also checked once by hand on 2026-12-22 with real rows: `cmop_saturn`,
2025-07-09 to 2025-07-19, copied with `copy-sqlite` to a scratch database. All 44,686 rows had the
same flag in both stores; 306 SATURN-02 salinity rows that the general range passes were flagged.
Scene conditions record a station but no dataset, so the validation
check on them uses the general ranges only; salinity is not a scene condition.

### 4.2 `cei.nearest_observation(p_variable text, p_station_id text, p_at timestamptz, p_tolerance interval, p_source_id text DEFAULT NULL)`, and the same with `p_data_origin text`

Returns zero rows or one row: `source_id, dataset, station_id, variable, aggregation, timestamp_utc,
value, unit, offset_minutes, original_value, original_unit, vertical_datum, quality_flag, qualifier,
raw_sha256, data_origin`. `STABLE`, reads `observation` live.

It mirrors `match_station` in **fs**: the nearest **non-null** observation to the instant, accepted
only if it lies within the tolerance; **never interpolated**. Only `time_basis = 'instant_utc'`
rows qualify. A tie resolves to the earlier timestamp (what `match_station` does on time-ordered
rows). `offset_minutes` is rounded to 2 decimals as in the record; the tolerance test uses the
unrounded difference. One difference from `match_station`: when nothing lies within the tolerance
the function returns no row, so it cannot report how far the nearest reading was.

Only observations of one `data_origin` are considered (migration 0010). The form with six arguments takes it
as the last one. The form with five means `real`, except at a station whose id starts with `SYNTHETIC_`,
which can only hold synthetic rows. Before, a synthetic reading at a real station could be returned as the
nearest one.

### 4.3 `cei.v_scene_conditions` (view) — one row per scene

| Group | Columns |
|---|---|
| scene | `scene_id`, `provider`, `provider_scene_id`, `acquired_utc`, `acquired_local_date`, `season`, `season_start_year`, `data_origin`, `record_mode`, `cloud_cover_fraction`, `clear_fraction`, `aoi_min_lon`, `aoi_min_lat`, `aoi_max_lon`, `aoi_max_lat` |
| usability | `usable_by_automated_criteria`, `clear_water_fraction`, `manual_review_status`, `manual_review_note`, `failed_checks` (text[], sorted, `{}` when none), `checks_recorded`, `checks_all_passed` |
| water level | `water_level_matched`, `water_level_m`, `water_level_datum`, `water_level_time_utc`, `water_level_offset_minutes`, `water_level_tolerance_minutes`, `water_level_station_id` |
| tide | `tide_change_m`, `tide_direction`, `tide_lookback_hours` — for the station of the water-level condition; other stations are in `scene_tide_change` |
| discharge | `discharge_matched`, `discharge_m3s`, `discharge_original_value`, `discharge_original_unit`, `discharge_time_utc`, `discharge_offset_minutes`, `discharge_tolerance_minutes`, `discharge_station_id` |
| tidally filtered discharge | `discharge_tidally_filtered_matched`, `discharge_tidally_filtered_m3s`, `discharge_tidally_filtered_original_value`, `discharge_tidally_filtered_original_unit`, `discharge_tidally_filtered_time_utc`, `discharge_tidally_filtered_offset_minutes`, `discharge_tidally_filtered_tolerance_minutes`, `discharge_tidally_filtered_station_id` |
| wind | `wind_speed_matched`, `wind_speed_ms`, `wind_direction_matched`, `wind_direction_deg_true`, `wind_gust_matched`, `wind_gust_ms`, `wind_time_utc`, `wind_offset_minutes`, `wind_tolerance_minutes`, `wind_station_id` |
| counts | `conditions_recorded`, `conditions_matched` |
| proxies (unvalidated) | `feature_extent`, `pixel_count`, `water_pixel_count`, `clear_valid_fraction`, `median_ndwi_water`, `median_red_reflectance_water`, `median_green_reflectance_water`, `median_red_green_ratio_water`, `feature_validation_status` |

A scene with no row for a variable shows NULL in that group, including `…_matched` (NULL = not
recorded, `false` = recorded as unmatched). The view reads what the record stated; it does not
look anything up.

### 4.4 `cei.v_scene_nearest_observation` (view) — one row per recorded condition

`scene_id`, `provider`, `provider_scene_id`, `acquired_utc`, `data_origin`, `variable`, `unit`,
`source_id`, `station_id`, `tolerance_minutes`, `recorded_matched`, `recorded_value`,
`recorded_timestamp_utc`, `recorded_offset_minutes`, `live_matched`, `live_value`,
`live_timestamp_utc`, `live_offset_minutes`, `live_dataset`, `live_quality_flag`,
`live_data_origin`, `live_minus_recorded`.

The `live_*` columns come from `nearest_observation` on the current contents of `observation`,
with the condition's own variable, station and tolerance, and the scene's own `data_origin`. Empty `live_*` columns mean the store
holds no qualifying observation; a non-zero `live_minus_recorded` means the stored series and the
record disagree (for example a provisional value that the provider later revised).

**Wind is the exception: a non-zero difference there is not a revision.** The scene record takes
wind from the *hourly* CO-OPS product (**insitu** `fetch_noaa` sends `interval=h` for `wind`), while
the ingested store holds *6-minute* wind (`ingest/sources/noaa_coops.py` `plan` sends `interval`
only for `predictions`, so `wind` comes at the provider's 6-minute step; `API_ACCESS.md` §12.2).
The two are different products with different timestamps, so for
`wind_speed`, `wind_direction` and `wind_gust` the view usually matches a different reading and
`live_minus_recorded` is a difference between products. Observed on the local reference database
on 2026-12-22 for scene `S2B_T10TDS_20261021T191431_L2A`: the record's wind reading is at 19:00:00Z
(offset 21.69 min) and the store's nearest is at 19:24:00Z (offset 2.31 min), with non-zero
differences for all three wind variables; water level and both discharge variables on the same
scene match the same reading with a difference of 0. Compare wind in this view by timestamp, not
by value.

### 4.5 `cei.nwfsc_dungeness_per_tow` (view) — one row per survey tow

One row per NWFSC bottom-trawl tow in the Columbia-mouth box, with its Dungeness crab catch. The
provider's catch table lists only tows that caught crab, so an average over the stored catch rows
leaves out every empty tow and comes out too high. Port of `Store._create_trawl_per_tow_view` in
**core**, with the same 13 columns and one more, `data_origin`.

| `catch_status` | When | `crab_count`, `crab_weight_kg`, `crab_cpue_kg_per_ha` | the same with `_filled` |
|---|---|---|---|
| `caught` | the tow has a catch row | as recorded | as recorded |
| `zero_inferred` | no catch row, although the catches of that day were fetched or copied, and catch rows of that year are stored | NULL | 0 |
| `unknown` | the catches of that day are not known to be here | NULL | **NULL, never 0** |

Average a `_filled` column; `avg` leaves the NULL rows out. A caught tow can still have a NULL count:
the provider sometimes records a weight only. Runs and rows count only for tows of the same
`data_origin`, so synthetic catches never turn a real unknown tow into a zero.

Each `_filled` column follows its own variable (migration 0010). It is 0 only if that variable has a catch
stored in that year **and** a complete run covered it on the day of the tow: a succeeded `ingest`, which
always brings hauls and all three catch variables together, or a copy that lists it in `sqlite_copy`. Before,
any catch row of the year was enough, so `copy-sqlite` with one catch variable, or with a part of the year,
turned the rest into zeros. A copy covers only the tows that were ingested before it started: when the store
gains tows after a full copy and only a haul variable is copied next, the new tows are `unknown`
(`tests/pg/test_dungeness_tows.py::test_a_tow_that_came_after_the_full_copy_is_unknown_not_zero`). This
compares two times, so tows that the store was writing while the copy read it can still count as covered;
the next full copy brings their catches. A copy made before migration 0008 did not write down what it
covered: its empty tows are `unknown` until `copy-sqlite` is run again. The SQLite view keeps the older rule, because its loader
cannot reach that state: it stores the hauls and catches of a window in one transaction
(`tests/pg/test_dungeness_tows.py::test_the_sqlite_loader_never_stores_hauls_without_the_catches_of_their_days`).
Neither view can know of catches that the provider publishes later for a year already fetched; the next
fetch of that year brings them.

`performance` is the
survey's own rating; tows rated `Unsatisfactory` are included, as in SQLite.
`tests/pg/test_dungeness_tows.py::test_the_view_gives_the_rows_of_the_sqlite_view` holds the two views
to identical rows on captured responses after a complete load.

### 4.6 Season functions

`cei.local_date(timestamptz) → date`, `cei.season_of(timestamptz) → text`,
`cei.season_start_year(timestamptz) → integer`. All `IMMUTABLE`; they back the three generated
columns of `scene`.

## 5. Design decisions

### 5.1 The observation key is unchanged

`observation` keeps the SQLite primary key `(source_id, dataset, station_id, variable, aggregation,
timestamp_utc)` (**core** `KEY_COLUMNS`), so the 16 existing parsers and their `Observation` rows
need no change. `INSERT OR REPLACE` becomes
`INSERT … ON CONFLICT (source_id, dataset, station_id, variable, aggregation, timestamp_utc) DO UPDATE SET <every non-key column> = EXCLUDED.<column>`:
the latest write wins and a provisional value is replaced by its approved revision
(`docs/DATA_DICTIONARY.md` §1.3). A surrogate key was not added: nothing references an observation
row, and the natural key is what makes a reload idempotent.

### 5.2 Foreign keys, and the two traps

The SQLite schema has no foreign keys. This one has them, with two known hazards handled explicitly.

1. **Order.** `run_source` in **core** calls `upsert_observations` *before* `upsert_stations`
   inside one transaction. `observation → station` is therefore `DEFERRABLE INITIALLY DEFERRED`:
   it is checked at COMMIT, when both rows exist.
2. **No station metadata.** A NOAA CO-OPS predictions response carries no station metadata, so a
   parse can produce observations and no `Station` at all. Deferral cannot fix a row that never
   arrives. The store therefore inserts a placeholder before or with the observations:
   `INSERT INTO cei.station (source_id, station_id, metadata_status, data_origin) … ON CONFLICT DO NOTHING`
   with `metadata_status = 'placeholder'`. When real metadata arrives, `upsert_stations` overwrites
   the row and sets `metadata_status = 'provider'`. `upsert_stations` must use
   `ON CONFLICT DO UPDATE`, not delete-and-insert, because observations now reference the row.

Both are used together: the placeholder guarantees the row, the deferral removes any dependence on
statement order. The same pattern covers `scene_condition` and `scene_tide_change` — the Cape
Disappointment tide station (`9440581`) appears in scene records but is not an ingested station, so
the scene loader inserts it as a placeholder.

Cost to know about: a deferred constraint queues one check per row until COMMIT. `copy-sqlite`
therefore commits after every batch (5,000 rows unless `--batch-size` says otherwise).

Checked in section 10: an observation inserted before its station commits; an observation whose
station never appears fails at COMMIT.

### 5.3 Units cannot drift

`(variable, unit)` references `variable (variable, canonical_unit)` from both `observation` and
`scene_condition`, so a row cannot name an unknown variable or carry a non-canonical unit. Scene
records keep provider units (discharge in ft^3/s) while the store is canonical (m3/s);
`scene_condition` stores the canonical value **and** the record's original value and unit, and a
CHECK ties the two together with the exact factor from **units**.

### 5.4 One scene table for all providers; one cloud-cover unit

`scene.provider` is restricted to `planetscope` and `sentinel-2-l2a`. **Landsat is not included**:
the repository reads Landsat for quality checks (`public_optical_qa.py`, `public_acquisitions.py`)
but no code writes a scene record for it. Adding it later is a one-line migration.

Cloud cover is stored once, as a 0–1 fraction. Planet's `cloud_cover` already is one; Sentinel's
`cloud_cover_percent` is divided by 100. The catalog number and its unit are kept in
`cloud_cover_source_value` / `cloud_cover_source_unit`, and a CHECK refuses a row where the three
disagree (for example a percent copied into the fraction column).

Geometry is GeoJSON in `jsonb` plus four bounding-box numbers with range checks, because PostGIS is
not installed locally. Neither record currently contains the scene footprint, so
`footprint_geojson` stays NULL rather than being guessed.

### 5.5 Season is derived, by a calendar convention

`scene.season` is a generated column, not free text:

- convert `acquired_utc` to **America/Los_Angeles** and take the calendar month;
- December–February `winter`, March–May `spring`, June–August `summer`, September–November `autumn`
  (meteorological seasons, Northern Hemisphere).

**This is a calendar convention only.** It is not a hydrological season (water year, spring
freshet), not a tidal or upwelling season, and not a fisheries season. The repository defines no
season of its own for scenes; the only "season" in the code is the `local_season` time basis for
agency fishery totals (**core** `LOCAL_SEASON`), which is unrelated and is not used here.
`season_start_year` keeps a winter that spans New Year together (January 2026 belongs to winter 2025).

The functions are declared `IMMUTABLE` so they can back generated columns. They depend on the
server's time-zone database; if the rules for past Pacific time were ever changed, the stored
columns would need to be rebuilt.

### 5.6 Features as columns, checks as rows

`scene_feature` is one row per scene with typed columns, not an entity-attribute-value table: the
feature set is small and fixed by the code, typed columns allow range checks, and the read layer
needs no pivot. Provider-only features are nullable columns, and the whole feature dictionary is
kept verbatim in `provider_features`. `validation_status` accepts only `unvalidated`.

Usability checks are rows (`scene_check`) because their set differs by provider (Sentinel adds
`tile_covers_aoi` and `offshore_haze_measure_within_limit`) and may grow: the second of these came with
record schema 1.2 and needed no migration. `failed_checks` is derived, never stored twice.

### 5.7 Tide change has its own table

A matched condition is one observation. A tide change is the difference of two observations and
exists per tide station (two per Sentinel scene). Forcing it into `scene_condition` would have
needed columns that apply to one variable only, so it is `scene_tide_change`, and
`v_scene_conditions` brings the change at the water-level station back into the one-row view.

### 5.8 Synthetic data is labeled in the row and enforced

`data_origin` (`real` / `synthetic`) is a column on `source`, `station`, `ingest_run`,
`observation` and `scene`. Constraints make the label hard to get wrong: a scene id starts with
`SYNTHETIC_` exactly when the scene is synthetic; a dry-run record must be synthetic; an
observation's label must equal its run's (composite foreign key); a real scene must have the path
and SHA-256 of its record file.

The validation command applies the same rule (`src/estuary_intelligence/pg/validate.py`, check
`synthetic_label_mismatch`), and it is deliberately one-directional outside `scene`:

- **scenes:** prefix if and only if synthetic. A synthetic scene without the `SYNTHETIC_` prefix,
  or a real scene with it, is an offending row.
- **sources, stations, ingest runs, observations:** a `SYNTHETIC_` prefix (on `source_id`,
  `station_id` or `run_id`) requires `data_origin = 'synthetic'`, but not the reverse. A row may be
  labelled synthetic without a prefix. Example: the load run of a synthetic dry-run record has an
  ordinary uuid `run_id` and source `scene_records`, and is labelled synthetic.

### 5.9 Timestamps

Every time is `timestamptz`. SQLite stored ISO-8601 text ending in `Z`; PostgreSQL parses that
text directly. Clients should run with `TIME ZONE 'UTC'` so values print as they were written
(`scripts/pg_local.sh` sets it as the database default).

### 5.10 A copy never goes backwards, and a repeat reads only what is new

Two ways lead into `observation`, and they treat an existing row differently.

- **A provider fetch** (`run_source`, `PgStore.upsert_observations`): the latest write wins, and
  `ingested_at_utc` is the clock. The weekly re-read of the last 60 days in `ingest --mode update` is one.
- **A copy from SQLite** (`copy-sqlite`, `PgStore.copy_observations`): the later **ingest** wins. The
  row keeps the `ingested_at_utc` it has in SQLite. A stored row that was ingested later stays, so
  refreshing from a store that was left behind changes nothing. Each batch goes with `COPY` into a
  temporary table and from there in one `INSERT … ON CONFLICT … DO UPDATE … WHERE`.

**The one exception: rows written by a copy from before migration 0008.** They are stamped with the
time of that copy, which says nothing about the age of their value: the copy may have read a store that
was left behind, or read the store while an ingest was about to commit. The SQLite row replaces them and
brings its own ingest time. The copies are found by their run, which must have started before 0008 was
applied (`schema_migrations.applied_at`):

| Run | Why it is certain |
|---|---|
| mode `sqlite_copy` | only `copy-sqlite` writes it (since 0006) |
| mode `backfill`, ended, `requests` = 0 | copies had this mode until 0006. A provider run that stored a row counted at least one request before it |
| mode `backfill`, killed (`running`), no `raw_file` row | a provider run stores the `raw_file` row in the same transaction as the rows of that response |

**Not covered:** a killed run of mode `backfill` that has `raw_file` rows. It is either a provider fetch or
a copy from before 0006 that was killed after its last row, and nothing stored tells which. Its rows are
kept as fetched. If there is such a run, `copy-sqlite` names it in `note` every time. If it was a copy,
delete its rows and those of `sqlite_copy`, and copy again.

A repeat does not compare clocks to decide what is new, because a long run can commit rows that were
stamped before a copy started. It uses run ids: every SQLite row names the run that wrote it, and a
finished run writes nothing more. A copy that ends well records the finished runs it covered in
`sqlite_copy`; a later copy of the same or a narrower selection leaves their rows out. Two kinds of run
are not recorded, so their rows are read again every time: a run that is still `running` (or was
killed), and a run with a row that PostgreSQL refused. A copy that reads a row of a run SQLite does not
list records no run at all.

**"nothing new" is a statement about runs, not about rows.** When every listed run was already copied, no
value is read from SQLite and none is compared; the command only looks in the key's index whether the
selection matches anything, and says "no observations match" if it does not.

What this rests on, and what to do when it does not hold:

- Rows are written to SQLite only through `run_source`. A row added or changed by hand under the id of a
  run that was already copied is not noticed. Nor is a row of a run that SQLite does not list, when all
  the listed runs were copied. Nor are the missing rows of a trimmed store: after a copy
  from an extract that holds only part of a run, a copy from the full store leaves the rest of that run
  out. Copy extracts into a scratch database.
- Rows are not deleted from `observation`, or changed there, by hand.
- **The way out of all of these:** delete the rows of `sqlite_copy`. The next copy then reads everything
  and writes what is missing or different. A row whose `ingested_at_utc` is later in PostgreSQL stays.
- After the upgrade to 0008, copy from the newest store. A row of an old copy takes the version of the
  first store that is copied; an older store gives an older version until the newer one is copied.
- The version of `copy-sqlite` from before 0008 is not used on a database that has 0008. Its rows would
  be stamped with the time of the copy, and nothing would tell them from the others.
- Station metadata has no run. What an old copy wrote keeps its late `updated_at_utc` until the station
  row in SQLite is updated after that copy, which every later fetch that returns the station does.

On a database without 0008, `copy-sqlite` writes nothing and says to run `migrate`.

### 5.11 Normal forms, and where the model stops short on purpose

The test for each table: does every non-key column depend on the whole key, and on nothing but the key?

| Table | Normal form | Why |
|---|---|---|
| `source`, `variable`, `station`, `scene_check` | third | each non-key column describes exactly what the key names |
| `ingest_run` | third | one row per run |
| `raw_file` | second | one row per HTTP response, but `source_id` also follows from `run_id`, and `bytes` from `sha256` |
| `season` | third, if `months` is read as one value | `months` is an array; a strict reading of first normal form would give it its own table |
| `sqlite_copy` | third, if each list is read as one value | one row per finished copy; `variables` and `sqlite_run_ids` are arrays, read and compared as whole sets (§5.10) |
| `observation` | **first only** | five columns depend on part of the key, and one on `run_id` (below) |
| `scene` | second | three groups of columns can be computed from others in the row (below) |
| `scene_feature` | second | the fractions can be computed from the pixel counts stored beside them |
| `scene_condition` | **first only** | `unit` and `record_key` depend on `variable`, which is part of the key |
| `scene_tide_change` | **first only** | `record_key` depends on the station, which is part of the key; `change_m` and `direction` can be computed from the two readings |

**`observation` in detail.** The key is `(source_id, dataset, station_id, variable, aggregation,
timestamp_utc)`. The first five name a *series*. These columns are fixed by the series, or by part of
it, and are repeated on every reading:

| Column | Depends on | Exceptions in the store | If one copy were changed alone |
|---|---|---|---|
| `unit` | `variable` | 0 of 87 variables | refused: composite foreign key to `variable` (§5.3) |
| `latitude`, `longitude` | `source_id`, `station_id` | 0 of 1,086 stations | **not caught** |
| `depth_m` | `source_id`, `dataset`, `station_id` | 0 of 1,835 dataset and station pairs | **not caught** |
| `vertical_datum`, `time_basis` | the series | 0 of 5,405 series | **not caught** |
| `data_origin` | `run_id` | not applicable: new in PostgreSQL | refused: composite foreign key to `ingest_run` |

The exception counts come from one pass over all 7,344,345 rows of the SQLite store on 2026-12-26.
They show the dependencies hold in this data. They do not prove a provider will never move a sensor
under the same name, and then a coordinate on each reading would be a fact of its own.

**The normalized design** would add a `series` table (5,405 rows today) holding the five key columns
with `depth_m`, `vertical_datum` and `time_basis`, leave coordinates to `station` and the unit to
`variable`, and reduce `observation` to `(series_id, timestamp_utc)` plus the value, its flags and its
lineage. Changing a depth would then be one update instead of up to hundreds of thousands.

**Why it was not done.** The wide row is the shape the 16 parsers already produce and the shape of the
SQLite store, so a reload stays a plain insert-or-update on the natural key and the two stores can be
compared column by column. Each stored row also records what the provider said at the time, which
matters for lineage. The price is storage and the three "not caught" rows above. It is an accepted
redundancy, not an oversight, and the `series` table is the next step if this database becomes the
main store.

**Computed columns that are kept.** `scene.acquired_local_date`, `season` and `season_start_year` are
generated by the database, so they cannot disagree with `acquired_utc`. A CHECK ties
`cloud_cover_fraction` to the source value and unit, and others tie `change_m` and `direction` to the
two readings. The four `aoi_*` bounds are copied from `aoi_geojson` so that a box filter needs no
JSON parsing; nothing in the database compares them.

### 5.12 No number column takes NaN or Infinity

PostgreSQL counts NaN as larger than every number, so `CHECK (x > 0)` lets NaN and Infinity through, and a
CHECK that compares with a NULL passes whatever the other side is. JSON has no word for either value, so one
such row would break every API answer that contains it. `observation.value` and `scene_condition.value` were
closed from the start, `depth_m` by 0008 and the medians by 0009. Migration 0010 closes the other twelve:
`scene.cloud_cover_source_value`; `scene_condition.tolerance_minutes`, `offset_minutes`, `original_value`;
`scene_tide_change.lookback_hours`, `tolerance_minutes`, `at_value_m`, `before_value_m`; `plausible_min` and
`plausible_max` of `variable` and `dataset_range`. The test reads the list of number columns from the catalog,
so a new column is covered too
(`tests/pg/test_schema_constraints.py::test_no_number_column_of_any_table_takes_nan_or_infinity`).

If a database already holds such a value, 0010 stops before it changes anything and names the rows. It does
not correct them, because which number is right is not known to a migration.

## 6. SQLite ↔ PostgreSQL

| SQLite (`core._DDL`, schema 1.3) | PostgreSQL (`cei`) | Change |
|---|---|---|
| `observations` | `observation` | same key; `timestamp_utc`, `ingested_at_utc` TEXT → `timestamptz`; REAL → `float8`; adds `data_origin`; adds FKs to `source`, `station`, `variable`, `ingest_run`; CHECK on `time_basis`, coordinates, finite value |
| index `obs_var_time` | `observation_variable_time` | plus `observation_station_variable_time`, `observation_run`, and `observation_series` (0011) |
| `stations` | `station` | `extra_json` TEXT → `extra` jsonb; adds `metadata_status`, `data_origin`; coordinate checks |
| `raw_files` | `raw_file` | adds identity PK `raw_file_id`; `request_params_json` TEXT → `request_params` jsonb; FKs to `source`, `ingest_run` |
| `ingest_runs` | `ingest_run` | window TEXT → `date`; times → `timestamptz`; CHECK on `mode`, `status`, ordering; adds `data_origin`, modes `scene_load` and `sqlite_copy` |
| `schema_info` (key/value, `schema_version`) | `schema_migrations` | one row per applied file with its SHA-256 |
| — | `source`, `variable`, `dataset_range` | new lookup tables (SQLite had the vocabulary only in Python) |
| view `observations_screened` | view `observations_screened` | same flags; ranges come from `dataset_range`, then `variable` (§4.1) |
| view `nwfsc_dungeness_per_tow` | view `nwfsc_dungeness_per_tow` | same rows and columns; adds `data_origin` (§4.5) |
| `bathymetry_assets` | not ported | bathymetry catalog is outside scope; its runs (`mode = 'catalog'`) can still be recorded |
| `INSERT OR REPLACE` | `INSERT … ON CONFLICT … DO UPDATE` | same latest-wins result without deleting the row; a copy keeps the later ingest instead (§5.10) |
| — | `sqlite_copy` | new; which SQLite runs were already copied |
| — | `scene`, `scene_check`, `scene_feature`, `scene_condition`, `scene_tide_change`, `season` | new; scenes were JSON files only |

SQLite remains the existing store and the documented fallback; nothing here changes it.

## 7. Supabase notes

Nothing in this deliverable has been run against a Supabase project.

- No extensions are used; no PostGIS; no superuser-only statements.
- Row-level security is enabled on every `cei` table with a single `FOR SELECT TO PUBLIC USING (true)`
  policy. There is no write policy, so a role that is not the owner cannot insert, update or delete
  even if it is granted those privileges by mistake (checked locally, section 10).
- **That guarantee stops at `TRUNCATE`.** PostgreSQL does not apply row-level security to
  `TRUNCATE` (nor to the `REFERENCES` and `TRIGGER` privileges). A role that holds `TRUNCATE` on a
  `cei` table can empty it whatever the policies say. Read-only access therefore depends on two
  things: the policies, **and not granting `TRUNCATE`**. Migration 0006 revokes `TRUNCATE`,
  `INSERT`, `UPDATE`, `DELETE`, `REFERENCES` and `TRIGGER` on all `cei` tables from `PUBLIC` and,
  where they exist, from `anon` and `authenticated`; it cannot stop the owner from granting one
  later. The header comment of `0005_row_level_security.sql` says a non-owner role "can never
  write, even if it is later granted write privileges by mistake"; that sentence is wrong for
  `TRUNCATE` and is **superseded by the header comment of 0006** (an applied migration file is
  never edited). Tested locally: a role with only `SELECT` is refused `TRUNCATE` on all 15 tables;
  a role granted `TRUNCATE` by mistake does empty a table while its `INSERT` and `DELETE` are still
  stopped; a mistaken grant to `PUBLIC` made before 0006 is gone after it
  (`tests/pg/test_schema_constraints.py`: `test_a_role_with_only_what_the_migrations_grant_cannot_truncate_or_write`,
  `test_truncate_is_outside_row_level_security_so_it_must_never_be_granted`,
  `test_migration_0006_on_a_database_at_0005_revokes_a_mistaken_public_grant_and_adds_the_copy_mode`).
- `anon` and `authenticated` receive `USAGE` on the schema and `SELECT` on its tables and views only
  if those roles exist; the block is skipped on plain PostgreSQL. A test creates the two roles on a local
  server, gives them every privilege on new tables by default, as Supabase does, and checks that they
  hold `SELECT` only on the objects of 0008
  (`tests/pg/test_schema_constraints.py::test_migration_0008_takes_back_what_default_privileges_give_on_its_new_objects`).
- **Writes use the service connection**: the role that owns the tables (`postgres` on Supabase, the
  migrating role elsewhere) or `service_role`, which bypasses RLS. Its connection string is
  `CEI_DATABASE_URL`; never give it to a browser or put it in a file.
- Views are `security_invoker = true` (PostgreSQL 15+), so the caller's row-level security applies.
- `cei` is not exposed through Supabase's REST API unless it is added to the project's exposed
  schemas. That is a project setting and is left for the owner to decide.
- A table added by a later migration must enable RLS and add its read policy in that migration,
  and repeat the revoke of 0006; 0005 and 0006 cover only the tables that exist when they run. If a view reads the table, every
  role that can read the view needs `SELECT` on it too, because the views use the caller's rights:
  0007 grants it to the roles that hold `SELECT` on `variable`. 0008 does the same for its view (roles
  that can read `observation`) and for `sqlite_copy` (roles that can read `ingest_run`).
  Since 0010 the per-tow view also reads `ingest_run` and `sqlite_copy`, so a role that was given `SELECT`
  on `observation` alone needs it on those two as well. 0010 widens no privilege by itself.
- The `postgresql://…` pooler URL in transaction mode does not support session features; the
  migration runner uses one advisory transaction lock and plain statements, which is compatible,
  but this is untested.

## 8. Running it locally

```bash
scripts/pg_local.sh start                       # cluster in .pgdata, 127.0.0.1:55432, db cei
export CEI_DATABASE_URL="$(scripts/pg_local.sh url)"
.venv/bin/python -m estuary_intelligence.pg.migrate            # apply pending migrations
.venv/bin/python -m estuary_intelligence.pg.migrate --status   # list applied / pending
.venv/bin/python -m estuary_intelligence.pg.migrate --seed     # load the synthetic seed
scripts/pg_local.sh stop                        # stop; data stays
scripts/pg_local.sh reset                       # delete .pgdata and start empty
```

The local cluster uses trust authentication on the loopback interface and has no password. Docker
is not installed on the development machine, so there is no Docker Compose file; none was written
because it could not be tested.

The migration runner applies files in name order, each in one transaction with its bookkeeping row,
and refuses to continue if an applied file's SHA-256 has changed or the file is missing. It prints
host, port and database name, never the connection string.

## 9. Synthetic seed

`db/seeds/synthetic_seed.sql` — every row fabricated. Ids start with `SYNTHETIC_SEED_`,
`data_origin = 'synthetic'`, quality flag `SYNTHETIC`, no archive or record file. Three stations;
2,004 observations over 2026-07-01..03 UTC (water level every 6 minutes as an exact 12-hour sine,
hourly wind, discharge every 15 minutes in ft^3/s converted to m3/s, hourly tidally filtered
discharge, three date-labelled daily means); four scenes (three `planetscope`, one
`sentinel-2-l2a`) with features, checks, conditions and tide change. The conditions are produced by
`nearest_observation` from the synthetic observations, so recorded and live values agree by
construction. Built-in edge cases: one NULL water level next to a scene time; a five-hour wind gap;
a scene whose UTC date is 1 December but whose local date is 30 November (season `autumn`); cloud
cover given as a percent.

Loading it again is safe: it deletes its own `SYNTHETIC_SEED_` rows and re-inserts them in one
transaction.

## 10. What was verified

On a cluster created from empty (`scripts/pg_local.sh reset`), PostgreSQL 17.12, 2026-12-22:

| Check | Result |
|---|---|
| Migrations apply from empty | 5 applied (the five files that existed when these checks were made). With 0006 added, the same two runs on an empty scratch database on the same day gave "6 migration(s) applied, 0 already applied" |
| Second run | "nothing to do: all 5 migration(s) already applied"; with 0006, "nothing to do: all 6 migration(s) already applied" |
| Seed loaded twice | identical row counts both times (2,004 observations, 4 scenes, 24 conditions, 25 checks, 2 tide changes); 0 seed rows not labeled synthetic |
| `variable` equals **units** | 88 units equal, 57 ranges equal; 16 sources equal `REGISTRY` |
| Constraints reject bad rows | 22 statements refused, each by the intended constraint: cloud fraction 1.5; percent stored unconverted; provider `landsat`; duplicate scene; real scene with a `SYNTHETIC_` id; real scene without record hash; latitude 96.4; matched condition with no value; matched condition beyond tolerance; unknown variable (condition and observation); wind direction 400; unconverted discharge; tide direction against the sign; `validation_status = 'validated'`; non-canonical unit; unknown `time_basis`; observation labeled real from a synthetic run; observation with no station (fails at COMMIT); station latitude 95; running run with a finish time; write by a non-owner role |
| Deferred station key | observation inserted before its station, same transaction: commits |
| Latest-wins upsert | second write to the same key leaves 1 row with the new value |
| `nearest_observation` | skips a NULL reading; tie goes to the earlier reading; date-labelled daily row at the same timestamp is not returned; nothing within tolerance → 0 rows |
| Season boundaries | 2026-12-01T07:59:59Z → `autumn`; 08:00:00Z → `winter`; 2026-01-15 → winter, start year 2025 |
| Row-level security | 13 tables, 13 with RLS on, 13 SELECT policies, 0 others; a non-owner role granted INSERT/UPDATE/DELETE reads 4 scenes and changes none. `TRUNCATE` was not part of this hand check and is not covered by row-level security: see section 7 and migration 0006 |
| Runner refusals | edited applied file → refused; missing applied file → refused; failing new file → rolled back and not recorded; unreachable server with a password in the URL → error message contains no password |
| Real record shapes | all 25 Sentinel-2 records in `results/first_scenes/` and one PlanetScope dry-run record inserted with a throwaway mapping in one transaction without a constraint violation, then **rolled back** |

Not verified: anything on Supabase; performance at the size of the real store (7.3 million
observations; measured later, on 2026-12-26, see `ARCHITECTURE.md` §10); PostgreSQL 15 and 16 (only 17.12 was available). The checks above were run by hand
with `psql`; turning them into automated tests is the test deliverable.
