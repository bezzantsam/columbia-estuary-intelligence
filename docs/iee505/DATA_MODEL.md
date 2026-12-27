# Data model — Columbia Estuary Intelligence (PostgreSQL)

Schema `cei`: 15 tables, 4 views and 4 functions (one of them in two forms), defined by the SQL files in `db/migrations/` and nothing else. Each
file has comments that say what its columns mean. This page says how the parts fit together, which choices were made
and why.

| File | What it creates or changes |
|---|---|
| `db/migrations/0001_core_ingest.sql` | the tables for sources, variables, runs, stations, raw files and observations |
| `db/migrations/0002_seed_vocabulary.sql` | reference rows: 88 variables, 16 sources |
| `db/migrations/0003_scenes.sql` | the scene tables, the seasons and the functions that derive a season |
| `db/migrations/0004_views_functions.sql` | the views for reading and `nearest_observation()` |
| `db/migrations/0005_row_level_security.sql` | row-level security with read-only policies |
| `db/migrations/0006_revoke_truncate_and_sqlite_copy_mode.sql` | takes back every privilege except reading; adds the run mode `sqlite_copy` |
| `db/migrations/0007_dataset_screening_ranges.sql` | `dataset_range`: plausible ranges for one dataset |
| `db/migrations/0008_crab_per_tow_and_copy_record.sql` | the view `nwfsc_dungeness_per_tow`; `sqlite_copy`, the record of what was copied |
| `db/migrations/0009_sentinel_medians_at_or_below_zero.sql` | lets a Sentinel-2 median red be at or just below 0 |
| `db/migrations/0010_review_time_finite_numbers_and_origins.sql` | the time of a person's review; refuses NaN and Infinity everywhere; keeps real and synthetic readings apart |
| `db/migrations/0011_observation_series_index.sql` | an index for `/sources` and `/series` |

The migrations create an empty schema and its vocabulary. Real rows come in only through `load-scenes`, `copy-sqlite`
or `ingest` (`README.md` section 5). Scene features are **unvalidated reflectance proxies**; no table, view or column
here is a finding.

## 1. Entity-relationship diagrams

Two diagrams, each made to be read on one printed page (landscape). `ingest_run`, `station` and `variable` are in both:
they join the two halves.

**Station observations: where each reading came from.**

![ER diagram of the station observations](er_observations.svg)

**Satellite scenes and the conditions matched to them.**

![ER diagram of the scenes](er_scenes.svg)

Both show the primary and foreign keys between the tables drawn, and the main columns. The largest gaps are in `scene` (11 of 48 columns), `scene_feature`
(6 of 24), `scene_condition` (10 of 19) and `scene_tide_change` (7 of 14). Every column of `observation` is in the
diagram of section 5.11. Every table with every column is in [er_diagram.svg](er_diagram.svg), which is a reference and
too large for a page.

`scripts/iee505_er_diagrams.py` writes the sources (`er_*.mmd`) from the catalog of a migrated database, and
`tests/pg/test_er_diagrams.py` fails when a source no longer matches the schema. The pictures are made from them with
`@mermaid-js/mermaid-cli`. `schema_migrations` is not drawn.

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

One relationship has no foreign key on purpose: `observation.raw_sha256` names `raw_file.sha256`, which is not unique,
because the same answer fetched twice gives two `raw_file` rows. `validate` looks for hashes without a `raw_file` row
instead. For rows of `ingest` that is a failure. For rows of `copy-sqlite` it is a warning, because the SQLite store may
lack the file.

**Deferred** means that the key is checked at COMMIT, not at each statement (section 5.2). The indexes beyond the keys
are in 0001, 0003 and 0011.

## 3. Tables

What one row is, and what the SQL does not say by itself. A dictionary of every column with the field it comes from, as
of 2026-12-27, is in [working-papers/COLUMN_DICTIONARY.md](working-papers/COLUMN_DICTIONARY.md).

### 3.1 `source` — an ingestion pipeline

One row per provider pipeline, for example `noaa_coops`: the 16 of the code registry
(`src/estuary_intelligence/ingest/sources/__init__.py`), and `scene_records`, to which the loads of scene files belong.

### 3.2 `variable` — controlled vocabulary

One row per variable name with the only unit its values may have. 57 of the 88 also have a plausible range. The rows
were generated from `src/estuary_intelligence/ingest/units.py`, and a test compares the two. A range only *flags* a
reading; it never refuses one, because an odd reading can be real.

On 2026-12-27 the full store held 3,825 flagged readings among 7,352,486, about 1 in 2,000. All are from the sensors of
CMOP SATURN (`cmop_saturn`):

| Variable | Flagged | Of these below zero |
|---|---:|---:|
| `salinity` | 1,488 | 5 |
| `dissolved_oxygen` | 969 | 969 |
| `dissolved_oxygen_saturation` | 969 | 969 |
| `water_temperature` | 399 | 398 |

**Oxygen below zero?** Water cannot hold less than no oxygen, so such a number cannot be right. It is what the
provider sends; the parser converts the unit and changes nothing else. The range of both oxygen variables starts at 0, so
the view `observations_screened` marks the reading `out_of_plausible_range`. The stored value stays as it was sent. Why the
sensors report such numbers was not examined.

#### `dataset_range` — bounds for one dataset

One row where a single dataset needs a tighter range than its variable. There are six, all for salinity at SATURN-02, an
ocean buoy about 9 km off the river mouth. A value near zero is normal in the river; at that buoy it means that the
sensors were out of the water.

### 3.3 `ingest_run` — one run of one source

One row per execution of a fetch, copy or scene load. `mode` says which: `backfill`, `update` and `catalog` are
fetches, `scene_load` reads record files, `sqlite_copy` copies from the SQLite store. The row is written before any data
and finished in every outcome, so a failed run stays visible with its error.

#### `sqlite_copy` — what a copy from the SQLite store covered

One row per finished copy that covered something new: which variables, which days and which SQLite runs. It is written
in the transaction that marks the run `succeeded`, so a failed copy leaves none (section 5.10).

### 3.4 `station`

One row per station of a source. `metadata_status = 'placeholder'` marks a row that exists only because a reading
needed it (section 5.2).

### 3.5 `raw_file` — one archived HTTP response

One row per response: address with credentials removed, status, time, length, and the SHA-256 of the body. It is a log
of fetches: fetching the same body again adds a row.

### 3.6 `observation` — one standardized value

One row per reading. `value` is in the canonical unit; `original_value` and `original_unit` are what the provider sent.
NULL in `value` means that the provider sent a blank. NULL in `depth_m` means that the provider states no depth, not
that the reading is from the surface; the zero level of a depth differs by mounting (`docs/DATA_DICTIONARY.md` §1.2).

`time_basis` says how to read `timestamp_utc`. Only `instant_utc` is an instant.

> **Rows with a `local_…` time basis are labelled with a date.** Their `timestamp_utc` is midnight UTC of a local
> calendar date. Never join them to a scene time and never convert them to another zone. `nearest_observation` and both
> scene views use `instant_utc` rows only. Definitions: `docs/DATA_DICTIONARY.md` §2.1.

### 3.7 `season` — lookup

Four fixed rows with the months of each season. The rule is in section 5.5.

### 3.8 `scene` — one processed satellite scene

One row per record file (`first_scene_record.json`), found by `(provider, provider_scene_id)`. Loading a record again
updates the row and keeps `scene_id`. What differs between the two kinds of record:

| Column | Sentinel-2 record | PlanetScope record |
|---|---|---|
| `provider` | as written | the record has no such field; the loader supplies `planetscope` |
| `cloud_cover_fraction` | `cloud_cover_percent` ÷ 100 | `cloud_cover`, already a fraction |
| `platform`, `tile`, `collection`, `sun_elevation_deg` | present | NULL |
| `item_type`, `instrument`, `quality_category`, `software_git_commit`, `input_files` | NULL | present |
| `footprint_geojson` | NULL: neither record has it | NULL |

`load_run_id`, `record_path` and `record_sha256` lead back to the file the row came from. The loader accepts only the
record versions it has a mapping for (`RECORD_SCHEMA_VERSIONS` in `pg/scenes.py`).

**A person's review** is three columns: `manual_review_status` (`pending`, `accepted` or `rejected`),
`manual_review_note` and `manual_reviewed_at_utc`, which is NULL until a person has reviewed the scene. Who it was is
not stored.

**A review lapses when the record changes.** It belongs to the record it was made of. Loading a record with another
SHA-256 sets the scene back to `pending` and keeps the earlier review in the note; loading the same record keeps the
review (`_REVIEW_RULE` in `pg/scenes.py`).

`review` also appends each decision to `results/scene_reviews.jsonl`, because it cannot be made again from other files,
and `load-scenes` reads it from there. What happens when the file and the database differ, case by case, is in
`working-papers/COLUMN_DICTIONARY.md` §3.8, as of 2026-12-27.

### 3.9 `scene_check` — automated usability checks

One row per check of a scene, passed or not. A Sentinel-2 record has 8 checks, a PlanetScope record 6. The list of
failed checks is not stored: `v_scene_conditions.failed_checks` derives it.

`offshore_haze_measure_within_limit` fails when the median 1.6 µm reflectance of the offshore water is above 0.0215, or
when there is too little offshore water to judge (`docs/FIRST_SCENE.md`). Haze, thin cloud and sun glint all raise that
value, so a failed check does not say which of them it was.

### 3.10 `scene_feature` — unvalidated reflectance proxies (one row per scene)

One row per scene: pixel counts, fractions, and four medians over the pixels that the mask counts as water. The numbers
of the two providers are not interchangeable: sensor, mask and extent differ (`feature_extent` is `aoi` for Sentinel-2
and `full_raster` for PlanetScope). `provider_features` keeps the record's own feature list word for word.

The bounds on the medians come from the processors. For PlanetScope a pixel counts only above 0. The Sentinel-2 product
can hold small negative reflectance over dark water, so a median red may be at or just below 0 there. Green may not: a
pixel counts as water only when green is above 0.

`validation_status` accepts only `unvalidated`. Any other word needs a new migration, which is a decision and not an
accident.

### 3.11 `scene_condition` — station observation matched to a scene (one row per variable)

Six rows per scene, from the `station_context` of the record:

| `record_key` | Record variable name | `variable` | Canonical unit | Record unit |
|---|---|---|---|---|
| `noaa_water_level` | `water_level_mllw` | `water_level` | m | m |
| `noaa_wind` | `wind_speed` | `wind_speed` | m/s | m/s |
| `noaa_wind` | field `wind_direction_degrees` | `wind_direction` | deg_true | degrees true |
| `noaa_wind` | field `wind_gust` | `wind_gust` | m/s | m/s |
| `usgs_instantaneous_discharge` | `instantaneous_discharge` | `discharge` | m3/s | ft^3/s |
| `usgs_tidally_filtered_discharge` | `tidally_filtered_discharge` | `discharge_tidally_filtered` | m3/s | ft^3/s |

Rules enforced by CHECK constraints:

- A matched row has a value, a time and an offset no larger than the tolerance (10 minutes for water level, 60 for the
  others). An unmatched row has no value. It keeps the station and, if known, how far away the nearest reading was.
- `discharge` may be negative, because the tide can turn the river around. The tidally filtered discharge, wind speed
  and gust may not.
- A conversion can be checked in the row: `value` = `original_value` × 0.028316846592 for ft³/s to m³/s. `degrees true`
  in a record and `deg_true` here are two names of one unit.

**Why there is no foreign key to `observation`.** The matched value is a copy from the scene's own record file. A scene
can be loaded before any station reading, and the record keeps what was known when the scene was processed, even if the
provider corrects the reading later. Wind is also another product (section 4.4). The view
`v_scene_nearest_observation` puts the copy beside the reading stored today.

**A match in time is not a match in place.** The discharge is measured at Port Westward, about 56 km upstream of the area
of the scenes (`results/first_scenes/README.md`). Each row names its station, and the system offers no interpretation.

### 3.12 `scene_tide_change` — observed water-level change before the overpass

One row per scene and tide station (Astoria and Cape Disappointment): the reading nearest the overpass, the one nearest
three hours earlier, the difference and its sign as `rising`, `falling` or `steady`. If one reading is missing, the
difference is NULL. A record entry with an error names neither the three hours nor the tolerance of 10 minutes; the
loader then writes the fixed values of the program that made the record.

### 3.13 `schema_migrations`

One row per applied migration file with the SHA-256 of its bytes.

## 4. Views and functions

### 4.1 `cei.observations_screened` (view)

Every observation with a `screen_flag`: `pass`, `out_of_plausible_range`, `no_range_defined` or `null_value`. The range
of the dataset is used where there is one, otherwise that of the variable. A test holds it to the flags of the SQLite
view.

### 4.2 `cei.nearest_observation(variable, station, instant, tolerance, …)` (function)

Returns the nearest reading that has a value and lies within the tolerance, or no row. **It never interpolates.** Of two
readings equally far away it takes the earlier. It considers only readings of one `data_origin`, so a synthetic reading
is never matched to a real scene. It follows the rule by which the scene records were matched (`match_station` in
`src/estuary_intelligence/first_scene.py`).

### 4.3 `cei.v_scene_conditions` (view) — one row per scene

The scene, its checks, each condition with station, time and offset, the tide change at the station of the water level,
and the proxies: what `/scenes` filters on. NULL in a `…_matched` column means that nothing was recorded; `false` means
that a match was tried and not found.

### 4.4 `cei.v_scene_nearest_observation` (view) — one row per recorded condition

Puts the value in the record beside the value that `nearest_observation` finds in the stored series today. A difference
usually means that the provider corrected a provisional value.

**Wind is the exception.** The record has the *hourly* wind of NOAA CO-OPS, the store has the *6-minute* wind. They are
two products with different times, so a difference there is not a correction.

### 4.5 `cei.nwfsc_dungeness_per_tow` (view) — one row per survey tow

One row per tow of the NOAA bottom-trawl survey in the box at the river mouth, with its Dungeness crab catch. The
provider's catch table lists only tows that caught crab, so an average over it leaves out every empty tow and comes out
too high.

| `catch_status` | When | `crab_count`, `crab_weight_kg`, `crab_cpue_kg_per_ha` | the same with `_filled` |
|---|---|---|---|
| `caught` | the tow has a catch row | as recorded | as recorded |
| `zero_inferred` | no catch row, although the catches of that day are stored | NULL | 0 |
| `unknown` | the catches of that day are not known to be here | NULL | **NULL, never 0** |

To average, use a `_filled` column; NULL rows are left out by themselves. A zero is inferred for one variable at a time,
and only where a complete fetch or a recorded copy covered that variable on that day. Catches that the provider
publishes later are not known here until the year is fetched again. Tows that the survey rated `Unsatisfactory` are
included, with their rating in `performance`.

### 4.6 Season functions

`cei.local_date`, `cei.season_of` and `cei.season_start_year` compute the three generated columns of `scene`
(section 5.5).

## 5. Design decisions

### 5.1 The observation key is unchanged

`observation` has the key of the SQLite store: source, dataset, station, variable, aggregation, timestamp. The 16
parsers need no change, and writing a reading again replaces it: a provisional value gives way to its approved
revision. There is no surrogate key, because no table refers to a single observation and the natural key is what makes a
reload harmless.

### 5.2 Foreign keys, and the two traps

The SQLite schema has no foreign keys. This one does, and the existing code could break them in two ways:

1. **Order.** The parsers' driver writes observations before stations. The key from `observation` to `station` is
   therefore *deferred*: it is checked at COMMIT, when both are there.
2. **No station at all.** Some NOAA answers carry no station details. The store therefore first inserts a placeholder
   station, and real details replace it when they arrive.

The scene tables use the same two rules, because a scene record can name a station that was never ingested. The cost: a
deferred key queues one check per row until COMMIT, so `copy-sqlite` commits after every batch of 5,000 rows.

### 5.3 Units cannot drift

`(variable, unit)` refers to `variable (variable, canonical_unit)`, from observations and from scene conditions. A row
with an unknown variable or another unit is refused by the database, whichever program writes it.

### 5.4 One scene table for all providers; one cloud-cover unit

Both kinds of record describe the same thing, so they share a table, with NULL where a provider has no such field. The
list of providers is closed (`planetscope`, `sentinel-2-l2a`). Landsat is not in it, because no code writes a scene
record for it.

Cloud cover is stored once, as a fraction from 0 to 1. The number and unit of the catalog stay beside it, and a CHECK
refuses a row where they disagree, for example a percentage in the fraction column.

Geometry is GeoJSON with four bounding-box numbers. PostGIS is not installed locally, and no question in
`REQUIREMENTS.md` needs a spatial query.

### 5.5 Season is derived, by a calendar convention

`scene.season` is computed by the database from `acquired_utc`: take the month in America/Los_Angeles. December to
February is `winter`, March to May `spring`, June to August `summer`, September to November `autumn`.
`season_start_year` keeps one winter together: January 2026 belongs to winter 2025.

**This is a calendar convention only**, not a hydrological, tidal or fisheries season. Whether it is the rule the owner
wants is open question 1 in `REQUIREMENTS.md`. The functions use the server's time-zone rules; if the rules for past
Pacific time ever changed, the stored columns would have to be rebuilt.

### 5.6 Features as columns, checks as rows

The features are few and fixed by the code, so each is a typed column that a CHECK can bound. The checks differ by
provider and may grow, so each is a row; the eighth Sentinel-2 check needed no migration.

### 5.7 Tide change has its own table

A condition is one reading. A tide change is the difference of two, at each of two stations. In `scene_condition` it
would need columns that mean nothing for every other variable.

### 5.8 Synthetic data is labeled in the row and enforced

`data_origin` (`real` or `synthetic`) is a column of `source`, `station`, `ingest_run`, `observation` and `scene`; rows
of the other tables belong to one of these. The database enforces it:

- a scene id starts with `SYNTHETIC_` exactly when the scene is synthetic;
- a dry-run record is always synthetic;
- an observation has the label of its run (composite foreign key);
- a real scene must name its record file and the file's SHA-256.

For sources, stations and runs the prefix requires the label, but not the other way round: the run that loads a
synthetic record has an ordinary id. `validate` checks the same rules (`synthetic_label_mismatch`).

### 5.9 Timestamps

Every time is `timestamptz`, and the API returns UTC. The loaders refuse a time without a zone instead of guessing one.

### 5.10 A copy never goes backwards, and a repeat reads only what is new

Two ways lead into `observation`, and they treat an existing row differently:

- **A fetch from the provider:** the latest write wins.
- **A copy from SQLite (`copy-sqlite`):** the later *ingest* wins. A copied row keeps its time from SQLite, and a stored
  row that was ingested later stays. Copying from an old store therefore changes nothing newer.

A repeat asks which SQLite *runs* are new, not which times are later, because a long run can commit rows that were
stamped before the last copy began. A finished run writes nothing more, so `sqlite_copy` lists the finished runs of each
copy, and the next copy leaves their rows out. A run that was still going, or that had a row PostgreSQL refused, is not
listed and is read again.

**"nothing new" is a statement about runs, not about rows.** When every run was already copied, no observation is read at
all. The limits that follow:

- A row changed by hand in SQLite under the id of a copied run is not noticed. Rows are meant to be written by the
  ingest only.
- After a copy from a store that holds only part of a run, the rest of that run is left out later. Copy such extracts
  into a scratch database.
- **The way out of both:** delete the rows of `sqlite_copy`. The next copy reads everything again.

Rows copied before migration 0008 are a special case with rules of their own
([working-papers/COLUMN_DICTIONARY.md](working-papers/COLUMN_DICTIONARY.md), section 5.10).

### 5.11 Normal forms, and where the model stops short on purpose

The test for each table: does every column outside the key depend on the whole key, and on nothing else?

| Table | Normal form | Why |
|---|---|---|
| `source`, `variable`, `dataset_range`, `ingest_run`, `scene_check` | third | each column describes exactly what the key names |
| `season`, `sqlite_copy` | **not even first** | `months`, `variables` and `sqlite_run_ids` are arrays (below) |
| `station` | third, apart from a JSON column | `extra` (below); that a survey tow is a "station" is another matter (section 5.13) |
| `raw_file` | second, apart from a JSON column | `source_id` also follows from `run_id`, and `bytes` from `sha256` |
| `scene`, `scene_feature` | second, apart from JSON columns | some columns can be computed from others in the row |
| `scene_condition`, `scene_tide_change` | **first only** | `unit` or `record_key` depends on part of the key |
| `observation` | **first only** | seven columns depend on part of the key or on the run, and `value` on the original value and unit (below) |

**Arrays and JSON.** By the textbook a column holds one value, so a table with a list in a column is not in the first
normal form.

- `sqlite_copy` has two lists: the variables and the SQLite runs that a copy covered. The programs look *inside* them, so
  they are not single values. Two more tables, `sqlite_copy_run (run_id, sqlite_run_id)` and
  `sqlite_copy_variable (run_id, variable)`, would be the textbook form, and a foreign key could then check the variable
  names. The lists were chosen because a row is written once, by one program, and never changed. The price: the database
  does not check what is in them.
- `season.months` only describes the four seasons to a reader. The function `season_of` holds the rule, and a test
  compares the two. The textbook form is a table with one row for each month.
- Eight JSON columns (`station.extra`, `raw_file.request_params`, four in `scene`, two in `scene_feature`) keep parts of
  the provider's answer or of the record as they came. They are stored and returned whole; no query looks inside. A part
  that a query needs has a column of its own.

**The choice for observations.** The key without the time names a *series*: source, dataset, station, variable and
aggregation. Left: the table as it was built, with the columns that repeat on every reading of a series. Right: a more
normalized design, which was **not** built: one row for each series and one for each reading.

![The observation table as built beside a more normalized design](er_observation_series.svg)

| Column | Depends on | Exceptions in the store | If one row were changed alone |
|---|---|---|---|
| `unit` | `variable` | 0 of 87 variables | refused by a foreign key (section 5.3) |
| `data_origin` | `run_id` | not in the SQLite store | refused by a foreign key |
| `latitude`, `longitude` | `source_id`, `station_id` | 0 of 1,086 stations | **not caught** |
| `depth_m` | `source_id`, `dataset`, `station_id` | 0 of 1,835 pairs of dataset and station | **not caught** |
| `vertical_datum`, `time_basis` | the series | 0 of 5,405 series | **not caught** |

The exceptions were counted over all 7,344,345 rows of the owner's SQLite store on 2026-12-26. They show that the
dependencies hold in this data. They do not prove that a provider will never move a sensor or change a unit under the
same name.

**The design on the right is not in the third normal form either.** What is still missing, at least:

- `depth_m` depends on source, dataset and station only, which is part of the key of a series. It would need a table of
  its own.
- `vertical_datum` and `time_basis` may depend on less than the whole series too: in the public sample both follow from
  source and dataset alone.
- In the public sample `value` can be computed from `original_value` and `original_unit`, and `original_unit` never
  changes within a series. In the third normal form a view would compute `value`, and the original unit would leave
  `reading` too.

**Why the wide table was chosen, in five lines:**

1. It is the shape that the 16 existing parsers and the SQLite store already use, so none of them had to change.
2. Loading a reading again is one insert-or-update on a key that the reading itself carries.
3. The two stores can be compared column by column, which is how a copy is checked.
4. Each row keeps what the provider said at the time, even if the details of a station change later.
5. The price is storage and the three "not caught" rows above; if this database becomes the main store, the `series` table is the next step.

**Computed columns that are kept.** The database generates the season columns itself, so they cannot disagree with the
time. CHECKs tie the cloud fraction to the catalog value, and the tide change and its direction to the two readings. The
four `aoi_…` bounds are copied from the GeoJSON; nothing in the database compares them.

### 5.12 No number column takes NaN or Infinity

PostgreSQL counts NaN as larger than every number, so a CHECK such as `x > 0` lets it through, and JSON cannot carry it:
one such row would break every API answer that contains it. Every number column therefore refuses both. A test reads the
list of number columns from the catalog, so a new column is covered too. Migration 0010 stops and names the rows if a
database already holds such a value; it does not guess the right number.

### 5.13 A survey tow is stored as a station

A tow of the bottom-trawl survey happens once: one date, one place, one haul of the net. The model has no table for it. Each of
the 972 tows is a row of `station` that is never visited again, and its numbers are rows of `observation`: three readings at
the net and, if it caught crab, three catch numbers. The parser and the SQLite store already did it this way, so
nothing had to be written for it. It costs this:

- 972 of the 1,086 stations are not stations. A list or a count of stations has to say so.
- Each number of a tow is a "series" of a single reading: 4,887 of the 5,405 series.
- Date, position, depth and the rating of the tow stand on each of its three to six rows, and nothing in the database
  makes them agree. The rating (`performance`) is in `quality_flag`, which means the quality of one reading everywhere else.
- Vessel and swept area are only in the JSON column `station.extra`.
- The view of section 4.5 has to put each tow together again from its rows.

The separate entity would be `survey_tow`, with the key `trawl_id` and the columns date, position, depth, rating, vessel,
swept area and the three readings at the net; and `tow_catch`, with the key `(trawl_id, species)` and the columns count,
weight and catch per hectare. Both would name their run, as `observation` does. A tow without a row in `tow_catch` would
still not say whether it caught nothing or whether the catches were never fetched: the record of what was covered stays
necessary. This was not built. It is the better model if the survey becomes more than a list.

## 6. SQLite ↔ PostgreSQL

| SQLite | PostgreSQL (`cei`) | Change |
|---|---|---|
| `observations` | `observation` | same key; text times → `timestamptz`; adds `data_origin`, foreign keys and CHECKs |
| `stations` | `station` | JSON text → `jsonb`; adds `metadata_status`, `data_origin` |
| `raw_files` | `raw_file` | adds a surrogate key and foreign keys |
| `ingest_runs` | `ingest_run` | adds `data_origin` and the modes `scene_load` and `sqlite_copy` |
| `schema_info` | `schema_migrations` | one row per applied file with its SHA-256 |
| views `observations_screened`, `nwfsc_dungeness_per_tow` | views of the same names | same rows; the ranges come from tables |
| — | `source`, `variable`, `dataset_range`, `sqlite_copy` | new; the vocabulary was only in Python |
| — | the five scene tables and `season` | new; scenes were JSON files only |
| `bathymetry_assets` | not ported | outside the scope |

SQLite stays the existing store and the fallback. Nothing here changes it.

## 7. Supabase notes

The schema is written so that it could run on a hosted Supabase project. **Nothing has been run on one.**

- It uses no extension, no PostGIS and no superuser-only statement.
- Every table has row-level security with one policy that allows reading. No policy allows writing, so a role that does
  not own the tables cannot insert, update or delete, even if it is granted those rights by mistake.
- **Row-level security does not cover `TRUNCATE`.** A role that holds that right can empty a table. Migration 0006
  therefore takes back every right except `SELECT`; it cannot stop the owner from granting one later. The comment at
  the top of 0005 claims more than that and is corrected by the one in 0006, because an applied file is never edited.
- Supabase's roles `anon` and `authenticated` get read rights only if they exist. This was tested with two roles of
  those names on a local server.
- Writes use the role that owns the tables. Its connection string is `CEI_DATABASE_URL`; it never belongs in a browser
  or a file.
- Views run with the rights of the caller (`security_invoker`, PostgreSQL 15 or newer).
- A table added later must enable row-level security, add its reading policy and repeat the revoke of 0006 in its own
  migration. A role that reads a view needs `SELECT` on the tables behind it.

## 8. Running it locally

`scripts/cei start` does everything; `README.md` sections 4 and 5 have the single commands. The migration runner applies
the files in the order of their names, each in one transaction with its row in `schema_migrations`. It refuses to go on
if an applied file has changed or is missing. It prints host, port and database name, never the connection string.

## 9. Synthetic seed

`db/seeds/synthetic_seed.sql` is optional and every row in it is made up: 3 stations, 2,004 observations over three
days, and 4 scenes (three `planetscope`, one `sentinel-2-l2a`). Every id starts with `SYNTHETIC_SEED_`. It has the edge
cases on purpose: a NULL reading next to a scene time, a gap of five hours in the wind, a scene whose date differs
between UTC and local time, and a cloud cover given as a percentage. Loading it again replaces its own rows.

## 10. What was verified

The first version was checked by hand on 2026-12-22: 22 bad rows were refused, each by the intended constraint. Those
checks are now automated tests in `tests/pg/test_schema_constraints.py`, and the original list is in
[working-papers/COLUMN_DICTIONARY.md](working-papers/COLUMN_DICTIONARY.md). Not checked: a Supabase project, and
PostgreSQL 15 or 16 (only 17.12 was available). How it behaves with the full store is in `ARCHITECTURE.md` section 10.
