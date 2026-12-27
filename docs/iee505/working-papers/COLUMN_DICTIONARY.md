> **Appendix of `docs/iee505/DATA_MODEL.md`:** the column-by-column dictionary of the PostgreSQL schema, as of 2026-12-27, and the hand checks of its first version. Where it differs from the SQL files, the SQL files are right.

# Column dictionary, and other text taken out of the data model

Until 2026-12-27 this was part of `docs/iee505/DATA_MODEL.md`. It was moved here because the SQL files say most
of it, with their comments, and stay up to date by themselves. The section numbers are those of the old file. The
scene features named here are **unvalidated reflectance proxies**.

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
| `error` | text | yes | | not blank when `status = 'failed'` (migration 0012) | `ExceptionType: message` | `ingest_runs.error` |
| `schema_version` | text | no | | | `core.SCHEMA_VERSION` when the run started | `ingest_runs.schema_version` |
| `data_origin` | text | no | | `real` \| `synthetic`; unique with `run_id` and `source_id` | origin of everything the run writes | new |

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
| `request_url` | text | no | | | URL with credentials redacted | `redact_text(redact_url(Request.url))` |
| `request_params` | jsonb | yes | | | query parameters, credentials redacted: every name that ends in key, token, secret, password, passwd or signature | `redact_request_params(Request.params)` (SQLite `request_params_json`) |
| `http_status` | integer | no | | 100..599 | | `RawPayload.status` |
| `retrieved_at_utc` | timestamptz | no | | | | `RawPayload.retrieved_at_utc` |
| `archive_path` | text | yes | | | path of the archived body | `RawPayload.archive_path` |
| `bytes` | bigint | no | bytes | ≥ 0 | body length | `len(RawPayload.content)` |
| `run_id` | text | no | | FK with `source_id` → `ingest_run` (migration 0012) | run of the same source | argument of `record_raw` |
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
| `latitude`, `longitude` | float8 | yes | degrees, WGS84 | −90..90, −180..180; both or neither (migration 0012) | | `Observation.latitude/.longitude` |
| `vertical_datum` | text | yes | | | `MLLW` for CO-OPS water level | `Observation.vertical_datum` |
| `depth_m` | float8 | yes | m, positive down | finite or NULL | NULL = the provider states no depth. The zero level differs by mounting (water surface or mean sea level): `docs/DATA_DICTIONARY.md` §1.2 | `Observation.depth_m` |
| `quality_flag` | text | yes | | | provider quality/approval code | `Observation.quality_flag` |
| `qualifier` | text | yes | | | provider qualifier text | `Observation.qualifier` |
| `raw_sha256` | text | yes | | 64 hex | joins `raw_file.sha256` | `Observation.raw_sha256` |
| `ingested_at_utc` | timestamptz | no | | default `now()` | when this version of the value was ingested. A provider fetch stamps the clock; a copy keeps the time stored in SQLite (a row copied before migration 0008 has the time of that copy until the next copy replaces it, §5.10) | set in `Store.upsert_observations` |
| `run_id` | text | no | | FK with `source_id` and `data_origin` → `ingest_run` (migration 0012) | run of the same source that wrote this version | argument of `upsert_observations` |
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
| `manual_review_status` | text | no | | `pending` \| `accepted` \| `rejected`; default `pending`; the last two only with a note and a time (migration 0012) | human review state | `pg review`; `pending` until a person reviewed the scene |
| `manual_review_note` | text | yes | | not blank with `accepted` or `rejected` | what the person wrote | `pg review`; until then `r.usability.manual_review` (the code only ever writes `pending: …`) |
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

#### A person's review: the rules, as of 2026-12-27

Three columns hold a person's review:

| Column | Type | Null? | Unit | Constraint | Meaning | Maps from |
|---|---|---|---|---|---|---|
| `manual_review_status` | text | no | | `pending` \| `accepted` \| `rejected`; default `pending`; the last two only with a note and a time (migration 0012) | human review state | `pg review`; `pending` until a person reviewed the scene |
| `manual_review_note` | text | yes | | not blank with `accepted` or `rejected` | what the person wrote | `pg review`; until then `r.usability.manual_review` (the code only ever writes `pending: …`) |
| `manual_reviewed_at_utc` | timestamptz | yes | UTC | | when a person last set the status; NULL = nobody has (migration 0010). Who it was is not stored | `pg review` |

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
`scripts/cei start` shows that line as a warning. A decision set by hand in SQL needs a note and a time as
well (migration 0012). In a database without that migration, one without a time is kept by the same rule and
marked `time not recorded` when the record changes.

`review` refuses when the record file on disk is not the one that is loaded, or when a changed record is
loaded while it waits: the person looks at the files, so the stored record has to be the same. It cannot know
which preview was looked at, so it prints the start of the record's hash and the time it was loaded.

Decisions are made with `pg review`, not in the record file, which has no time for one: a scene whose
`usability.manual_review` says `accepted` or `rejected` is loaded as `pending`, with those words in the note.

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
- conversion is auditable: when `original_unit = unit` the two numbers are equal; when `original_unit` is `ft^3/s` and `unit` is `m3/s`, `value = original_value × 0.028316846592` (**units** `FT3S_TO_M3S`) to within 1e-9 relative; `degrees true` and `deg_true` are two names of one unit, so the numbers are equal (migration 0010); `ft` to `m` is × 0.3048 and `cm/s` to `m/s` ÷ 100. Any other pair, an original value without its unit or a unit without its value is refused (migration 0012).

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

## 4. Columns of two views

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

## 5.10 Copies made before migration 0008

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

- After the upgrade to 0008, copy from the newest store. A row of an old copy takes the version of the
  first store that is copied; an older store gives an older version until the newer one is copied.
- The version of `copy-sqlite` from before 0008 is not used on a database that has 0008. Its rows would
  be stamped with the time of the copy, and nothing would tell them from the others.
- Station metadata has no run. What an old copy wrote keeps its late `updated_at_utc` until the station
  row in SQLite is updated after that copy, which every later fetch that returns the station does.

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
