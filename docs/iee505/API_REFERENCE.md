# Read API reference — Columbia Estuary Intelligence

The system's own read-only HTTP API (version `1.3.0`), the page that uses it, and the validation command. It is for looking
things up and is not part of the demonstration. **Every route and parameter with its type and allowed values is in
`GET /openapi.json`**; a test compares that with the routes. This page has what a reader needs beyond it. How the outside
providers are read is another matter: [docs/history/API_ACCESS.md](../history/API_ACCESS.md).

**Every example is from the SYNTHETIC seed (`db/seeds/synthetic_seed.sql`), except those that say they show real rows. The
values are made up: none is an observation and none is a result.** `…` marks what was cut.

Scene features are **unvalidated reflectance proxies**. The API returns them as stored, labels them so, and derives nothing
from them.

## 1. Running it

```bash
.venv/bin/python -m estuary_intelligence.pg serve          # http://127.0.0.1:8765, with CEI_DATABASE_URL set
```

`--host`, `--port`, `--pages-dir` (section 3.11) and `--scenes-dir` (section 3.12) change the defaults. It is for local use:
one thread for each request and no login. Do not expose the port.

## 2. Rules that apply to every endpoint

| Topic | Rule |
|---|---|
| Methods | `GET` and `HEAD` only. Anything else on a path that exists is `405`. Each request uses a connection whose transactions are `READ ONLY`. |
| Content type | JSON for every response, errors included, except the pages of §3.11 and the pictures of §3.12. |
| Time | Instants are ISO-8601 UTC ending in `Z`. |
| Depth | `depth_m` is in metres, positive down. `null` means that the provider states no depth, not the surface (`DATA_MODEL.md` §3.6). |
| Missing | `null` is unknown or not recorded, never 0. The one zero the API infers is marked (`zero_inferred`, §3.9). |
| Units | Every value has its unit beside it, and `original_value` and `original_unit` where the source used another. Discharge is in `m3/s`, water level in `m` (`vertical_datum` names the zero level), wind in `m/s`, direction in `deg_true`, cloud cover a `fraction`. |
| Synthetic rows | Left out unless `include_synthetic=true`. Every scene, station and observation carries `data_origin`. |
| Parameters | An unknown, repeated, empty or malformed parameter is `400`; nothing is silently ignored. Write `Z` for UTC; a `+` in an offset must be percent-encoded (`%2B`). |

### Errors

```json
{"error":{"code":"invalid_parameter","message":"expected one of: planetscope, sentinel-2-l2a","parameter":"provider"}}
```

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_parameter` | A parameter is unknown, repeated, empty, malformed or outside a limit below, or a minimum is above its maximum. `parameter` names it. |
| 404 | `not_found` | Unknown path, or no such scene. A synthetic scene without `include_synthetic=true` counts as none. |
| 405 | `method_not_allowed` | Any method other than `GET` and `HEAD` on a path that exists. |
| 500 | `internal_error` | Unexpected failure. The message is always the same and has no SQL, driver text or address. |
| 503 | `database_unavailable` | The database cannot be reached. `/health` then says `"reachable": false`. |

### Limits

- A page holds 50 scenes, runs or raw files, 200 stations or tows, or 1,000 observations, unless `limit` says otherwise. The
  most is 200, and 5,000 for observations. `offset` goes up to 1,000,000,000. `/sources`, `/variables` and `/series` have no
  pages.
- A window of observations is at most 366 days. Dates run from year 1 to `9999-12-30`.
- A number in a filter lies between -1e15 and 1e15, a cloud fraction between 0 and 1, longitude and latitude within
  ±180 and ±90, a year between 1 and 9999. `nan` and `inf` are refused. A text has at most 200 characters.

A value outside a limit is **refused**, not capped.

## 3. Endpoints

### 3.1 `GET /health`

Whether the database answers, and how many migrations are applied.

```json
{"status":"ok","api_version":"1.3.0","read_only":true,"database":{"reachable":true,"migrations_applied":12,"latest_migration":"0012_decisions_runs_positions_and_units.sql"}}
```

### 3.2 `GET /scenes`

Scenes with the station conditions recorded for them. Filters combine with AND. Ordered by
`acquired_utc`, then `provider_scene_id`, then `provider`.

**Filters:** `start`, `end`, `provider`, `usable`, `manual_review_status`, `season`, `tide_direction`, `tide_station_id`,
`max_cloud_cover_fraction`, and a `…_min` and `…_max` for `water_level` (m), `discharge`, `discharge_tidally_filtered`
(both m3/s) and `wind_speed` (m/s). Ranges are inclusive; `end` is exclusive, but a date alone includes that whole UTC day.

- `usable` is the result of the automated checks, not a review. A scene with no recorded result matches neither value.
- `tide_direction` is tested at the station of the scene's water-level condition; `tide_station_id` names another one and
  needs `tide_direction`.
- **A range matches only scenes where that condition is matched,** however wide it is.

Response: `{"total", "limit", "offset", "items"}`. `total` counts every match, not the page. Each item has the fields of §3.3
except `checks`, `usability_thresholds`, `catalog`, `aoi_geojson` and `provenance`.

### 3.3 `GET /scenes/{provider}/{provider_scene_id}`

One scene with its features, conditions, tide-change rows and every automated check. An unknown `provider` is 400; an unknown scene is 404.

`GET /scenes/sentinel-2-l2a/SYNTHETIC_SEED_S2_20260703_D?include_synthetic=true`
(SYNTHETIC seed; one item of each list, and fields cut at `…`):

```json
{
  "provider": "sentinel-2-l2a", "provider_scene_id": "SYNTHETIC_SEED_S2_20260703_D",
  "acquired_utc": "2026-07-03T19:21:54Z", "acquired_local_date": "2026-07-03", "season": "summer",
  "data_origin": "synthetic", "record_mode": "dry_run_synthetic", …
  "cloud_cover": {"value": 0.065, "unit": "fraction", "original_value": 6.5, "original_unit": "percent"},
  "usable_by_automated_criteria": true, "failed_checks": [], "checks_recorded": 7,
  "manual_review_status": "pending", "manual_reviewed_at_utc": null, …
  "conditions_recorded": 6, "conditions_matched": 6,
  "conditions": [
    {"variable": "discharge", "matched": true, "value": 7079.211648, "unit": "m3/s",
     "original_value": 250000.0, "original_unit": "ft^3/s", "vertical_datum": null,
     "source_id": "SYNTHETIC_SEED_river", "station_id": "SYNTHETIC_SEED_RIVER_A",
     "record_key": "usgs_instantaneous_discharge", "matched_timestamp_utc": "2026-07-03T19:15:00Z",
     "offset_minutes": 6.9, "tolerance_minutes": 60.0, "quality_flag": "SYNTHETIC", … }, … ],
  "tide_changes": [
    {"station_id": "SYNTHETIC_SEED_TIDE_A", "lookback_hours": 3.0, "tolerance_minutes": 10.0,
     "at_overpass": {"timestamp_utc": "2026-07-03T19:24:00Z", "value": 0.831, "unit": "m"},
     "before": {"timestamp_utc": "2026-07-03T16:24:00Z", "value": 2.243, "unit": "m"},
     "change": {"value": -1.412, "unit": "m"}, "direction": "falling", "vertical_datum": "MLLW", … }, … ],
  "features": {
    "validation_status": "unvalidated",
    "note": "Unvalidated reflectance proxies, returned as stored. No physical quantity has been derived or validated from them, and no comparison between scenes is implied.",
    "values": {"median_ndwi_water": {"value": 0.5, "unit": "unitless"}, … }, … },
  "checks": [{"check_name": "clear_water_fraction_at_least_minimum", "passed": true}, … ],
  "usability_thresholds": { … }, "catalog": { … }, "aoi_geojson": { … },
  "provenance": {"record_path": null, "record_sha256": null, "load_run_id": "SYNTHETIC_SEED_RUN_scenes", … }
}
```

Field notes:

| Field | Meaning |
|---|---|
| `usable_by_automated_criteria`, `failed_checks`, `checks` | The automated checks of the record (`DATA_MODEL.md` §3.9). They are not a review. The API returns the result, not the value that was judged; that is in the record file. |
| `manual_review_status`, `manual_review_note`, `manual_reviewed_at_utc` | What a person decided after looking at the image, in their words, and when (`DATA_MODEL.md` §3.8). |
| `conditions[]` | One entry for each variable. `matched: false` means that no reading lay within `tolerance_minutes`; its values are then `null`. |
| `tide_changes[]` | The difference of two water levels at one station (`DATA_MODEL.md` §3.12). |
| `features.values` | The stored columns of `scene_feature`, each with its unit. The numbers of the two providers are not interchangeable (`DATA_MODEL.md` §3.10). |
| `attribution`, `scientific_caveat` | Text of the scene record, word for word. |
| `provenance` | The record file, its SHA-256 and the run that loaded it. |

### 3.4 `GET /stations`

**Filter:** `source_id`. Ordered by `source_id`, `station_id`. `GET /stations?include_synthetic=true` (SYNTHETIC rows shown; first item):

```json
{"source_id": "SYNTHETIC_SEED_river", "station_id": "SYNTHETIC_SEED_RIVER_A",
 "name": "SYNTHETIC seed river station A (not a real station)", "latitude": 46.1, "longitude": -123.2,
 "coordinate_unit": "degrees", "horizontal_datum": "WGS84", "metadata_status": "provider", "data_origin": "synthetic"}
```

`metadata_status: "placeholder"` marks a station whose name and position are unknown (`DATA_MODEL.md` §5.2). A survey tow
is in this list too (`DATA_MODEL.md` §5.13).

### 3.5 `GET /variables`

The 88 variables, ordered by name, each with `canonical_unit`, `plausible_min` and `plausible_max`. The bounds only flag a
value (`screen_flag`). Six salinity datasets have tighter ones that this route does not list (`DATA_MODEL.md` §3.2).

### 3.6 `GET /observations`

Stored observations of one variable at one station in a bounded window (FR-26).

**Required:** `station_id`, `variable`, `start` and `end` (at most 366 days). **Optional:** `source_id`, `dataset`,
`depth_min`, `depth_max`. For one depth give the same number twice; a row whose depth is unknown matches no depth filter.

**One station can report a variable at several depths at the same instant.** Without a `dataset` or depth filter all of them
come back together: the SATURN-02 buoy has six. Do not draw or average them as one series. `/series` (§3.8) says what a
station has.

Ordered by `timestamp_utc`, `source_id`, `dataset`, `aggregation`, so pages never overlap and never miss a row. An unknown
station gives an empty list. Only rows with `time_basis: "instant_utc"` are instants (`DATA_MODEL.md` §3.6).

Each row says where it comes from: `run_id` is the run that stored it (`/runs`, below), `ingested_at_utc` when this version of
the value was ingested, and `raw_sha256` the hash of the provider's answer it was read from (`/raw-files`, below; `null` when
none was named).

`GET /observations?station_id=SYNTHETIC_SEED_TIDE_A&variable=water_level&start=2026-07-01T19:12:00Z&end=2026-07-01T19:30:00Z&include_synthetic=true`
(SYNTHETIC seed; the first of three items):

```json
{"station_id": "SYNTHETIC_SEED_TIDE_A", "variable": "water_level", "unit": "m", "total": 3, "limit": 1000, … "items": [
    {"timestamp_utc": "2026-07-01T19:12:00Z", "time_basis": "instant_utc", "value": 0.912, "unit": "m",
     "original_value": "0.912", "original_unit": "m", "aggregation": "instantaneous", "dataset": "water_level",
     "source_id": "SYNTHETIC_SEED_tide_met", "vertical_datum": "MLLW", "depth_m": null, "quality_flag": "SYNTHETIC",
     "qualifier": null, "screen_flag": "pass", "data_origin": "synthetic", "run_id": "SYNTHETIC_SEED_RUN_tide_met",
     "raw_sha256": "4ce02d9ce47e302ed29399d141a41b227e1b6361fec1b07edb2fe083918e24cf", "ingested_at_utc": "2026-07-04T00:00:01Z"}, …
]}
```

#### `GET /runs`

What was fetched, copied or loaded, when, and how it ended (`DATA_MODEL.md` §3.3). **Filters:** `run_id`, `source_id` and
`status` (`running`, `succeeded` or `failed`). Newest first. `requests` and `observations` are counts; for
`mode: "scene_load"` they are record files read and scenes written. For `mode: "sqlite_copy"` the run that fetched the rows
from the provider is recorded in the SQLite store, not here.

#### `GET /raw-files`

The recorded answers of the providers (`DATA_MODEL.md` §3.5): which address was asked with which parameters, when, and what
came back. With `/runs` it answers question Q11: which run wrote a row, and which raw file it came from.

**Required:** `sha256`, the `raw_sha256` of an observation, or `run_id`; with both, a file must match both. Newest first.
`observations` counts the rows read from the answer.

The same content received again is one more row with the same `sha256`. A run stores the rows of an answer before it asks
again, so an observation was read from the last one that has the same `source_id`, `observations` above 0 and a
`retrieved_at_utc` at or shortly before its `ingested_at_utc`. In the full store of 2026-12-27 at most 5 seconds lay between
the two. `retrieved_at_utc` has whole seconds, so an answer of the very second of `ingested_at_utc` cannot be told apart from
the one before it. `/app` looks one hour back. It shows the address and the hash in every case, and a time only when one fits:
otherwise it says how many do, or that none is known.

The value of a key or password in `request_url` and `request_params` is `REDACTED`. `archive_path` is not returned, because it
can name folders of the computer, and the API does not serve the file.

`GET /raw-files?sha256=4ce02d9ce47e302ed29399d141a41b227e1b6361fec1b07edb2fe083918e24cf&include_synthetic=true` (SYNTHETIC seed):

```json
{"total": 1, "limit": 50, "offset": 0, "items": [
    {"sha256": "4ce02d9ce47e302ed29399d141a41b227e1b6361fec1b07edb2fe083918e24cf", "source_id": "SYNTHETIC_SEED_tide_met",
     "dataset": "synthetic_seed", "station_id": null, "request_url": "synthetic://seed/SYNTHETIC_SEED_tide_met",
     "request_params": {"synthetic": true}, "http_status": 200, "retrieved_at_utc": "2026-07-04T00:00:00Z", "bytes": 0,
     "observations": 1641, "note": "SYNTHETIC seed: no HTTP request was made and no file was archived",
     "run_id": "SYNTHETIC_SEED_RUN_tide_met", "data_origin": "synthetic"}
]}
```

### 3.7 `GET /` and `GET /openapi.json`

The OpenAPI 3.0.3 description. Needs no database.

### 3.8 `GET /series`

What one station has: one item for each dataset and depth of each variable. **Required:** `station_id`. **Optional:**
`variable`.

`observations` counts the stored rows, those with a `null` value included. To read one series alone, pass its `dataset` to
`/observations`, or its `depth_m`, if it has one, as both `depth_min` and `depth_max`. No pages. An unknown station gives an empty list.

`GET /series?station_id=saturn02&variable=salinity`, from a database that holds one week of the
`cmop_saturn` source (17 to 23 October 2025). **These are real rows**; the first of the six items:

```json
{"station_id": "saturn02", "total": 6, "items": [
    {"source_id": "cmop_saturn", "dataset": "saturn02_100_P_CT", "variable": "salinity", "unit": "PSU",
     "aggregation": "instantaneous", "time_basis": "instant_utc", "depth_m": 1.0, "observations": 169,
     "first_timestamp_utc": "2025-10-17T00:02:00Z", "last_timestamp_utc": "2025-10-23T18:51:04Z", "data_origin": "real"}, …
]}
```

### 3.9 `GET /dungeness-tows`

One row for each tow of the bottom-trawl survey near the river mouth, with its Dungeness crab catch. **Unknown is not zero,
and an average must include the inferred zeros:** `DATA_MODEL.md` §4.5 explains `catch_status`, the `_filled` fields and how to
average; `note` in the answer repeats the rule.

**Filters:** `year` of `tow_date`, and the box `min_lon`, `min_lat`, `max_lon`, `max_lat` in decimal degrees, inclusive; each
bound may be left out. A tow without a position matches no bound.

Ordered by `tow_date`, `trawl_id`. `tow_date` is a local date, not an instant. `tows_by_catch_status` counts every match, not
the page.

`GET /dungeness-tows?year=2025&limit=3`, from a database that holds the `nwfsc_trawl` source. **These are
real survey rows** (NOAA Northwest Fisheries Science Center); the third of the page, with `units`
and `note` cut:

```json
{"total": 42, "limit": 3, "offset": 0,
 "tows_by_catch_status": {"caught": 35, "zero_inferred": 7, "unknown": 0}, … "items": [ …
    {"trawl_id": "202503020009", "tow_date": "2025-05-19", "latitude": 46.42611111, "longitude": -124.5975,
     "depth_m": 771.6377, "performance": "Unsatisfactory", "catch_status": "zero_inferred",
     "crab_count": null, "crab_weight_kg": null, "crab_cpue_kg_per_ha": null,
     "crab_count_filled": 0.0, "crab_weight_kg_filled": 0.0, "crab_cpue_kg_per_ha_filled": 0.0,
     "data_origin": "real"}
]}
```

### 3.10 `GET /sources`

Every source, with the number of its stored rows and stations. `newest_reading_utc` is the latest row that has a value and is
not a prediction; for a source that reports by day or week it is a date label, not an instant. No pages. The counts are made
when asked, so the time grows with the number of rows.

### 3.11 `GET /app`, `GET /app/dashboard` and `GET /app/plume`

HTML pages for a browser, without parameters.

| Route | Serves |
|---|---|
| `/app` | The page that browses the database. It is part of the package |
| `/app/dashboard` | `dashboard/index.html` in the pages folder |
| `/app/plume` | `plume/index.html` in the pages folder |

- A page that was not built is a 404 that names the command to build it.
- The pages folder is `outputs`, or `--pages-dir`. Only those two files are read from it.
- `/app` has four views with an address each: `/app#overview`, `/app#scenes`, `/app#observations` and `/app#crab`. It gets
  everything from the JSON routes of this section and shows the requests it made. A chosen row under Observations shows its run
  and raw file. Synthetic rows appear only when "Include synthetic rows" is ticked, with a label. Its header links to the other two pages only when their file is there.
- `/app/plume` holds its pictures itself and asks `/scenes` which images a person reviewed: when it is opened, and when its tab or
  window comes to the front again. An image that a person rejected is not in its slideshow.
- Every page has a `Content-Security-Policy`: `/app` and `/app/plume` may only call this API, and `/app/dashboard` may call nothing.
- The pages load without a database; `/app` then says that it is not reachable, and `/app/plume` that the reviews are not known.

### 3.12 `GET /app/scene-preview` and `GET /app/scene-mask`

The two pictures that were made with a scene record (`image/png`), for a person who reviews the scene.

| Route | File in the scene's folder | What it shows |
|---|---|---|
| `/app/scene-preview` | `scene_preview.png` | A map of the water index (NDWI, an unvalidated proxy). It is not a photograph |
| `/app/scene-mask` | `quality_mask.png` | Blue: cloud-free water by that index. Tan: cloud-free, not water. Grey: left out by the quality mask. White: outside the study area |

**Required:** `provider` and `provider_scene_id`, as `/scenes` returns them.

The folder is `results/first_scenes`, or `--scenes-dir`. The scene is looked up in the database first, and the file is found by
the id stored there: text from the request is never part of a file name. An unknown scene, or one without the picture, is
`404`.

## 4. Python query module

`src/estuary_intelligence/pg/query.py` has one function for each route that reads data, with the same parameters and the same
answers. Open the connection with `connect_readonly(database_url)` and pass it first. An invalid argument raises
`QueryParameterError`.

## 5. Validation command

`python -m estuary_intelligence.pg validate` reads the database only; with `--records-dir results/first_scenes` it also
compares it with the record files. It prints one line for each check (`PASS`, `FAIL` or `WARN`, and the number of offending
rows). Exit `0`: no check failed; `1`: one did; `2`: it could not run. A line that begins with `NOTE:` names the scenes that
differ from their record file, or have none any more, and says what to do.

`scripts/cei start` runs all of them. It stops if a check of the database fails. If only the last four fail, those against the
record files, it starts and shows the `NOTE:` lines as warnings.

| Check | Offending rows are |
|---|---|
| `scenes_without_features` | scenes with no `scene_feature` row |
| `scenes_missing_expected_conditions` | scenes without a row for `water_level`, `wind_speed`, `discharge` or `discharge_tidally_filtered`, which every record has. `wind_direction` and `wind_gust` are optional |
| `matched_conditions_null_or_beyond_tolerance` | matched conditions without a value, time or offset, or beyond the tolerance |
| `unmatched_conditions_with_value` | unmatched conditions that carry a value |
| `values_outside_hard_ranges` | values outside the CHECK ranges, NaN and Infinity included |
| `condition_unit_conversion_mismatch` | values that are not the original value converted, or copied where the unit is the same; an original value without its unit, or the reverse |
| `usability_flag_disagrees_with_checks` | scenes whose `usable_by_automated_criteria` is not "all recorded checks passed" |
| `fetched_observations_without_raw_file` | readings stored by `ingest` whose `raw_sha256` has no `raw_file` row. Both are written in one transaction, so this is a defect |
| `copied_observations_without_raw_file` | the same for `copy-sqlite`. **A warning:** the SQLite store itself may lack the file |
| `orphan_scene_children`, `orphan_station_references`, `orphan_run_references` | rows whose parent row is missing |
| `synthetic_label_mismatch` | synthetic rows without a `SYNTHETIC_` id, or such an id labelled real |
| `observation_values_outside_plausible_range`, `condition_values_outside_plausible_range` | values outside the plausible range. **A warning by design:** they are flagged, never rejected (`DATA_MODEL.md` §3.2) |
| `record_files_vs_scenes` (with `--records-dir`) | record files without a scene, scenes whose file is not found (there, or where the row says it is) or has another SHA-256, duplicate or unreadable records |
| `record_scene_fields`, `record_feature_values`, `record_condition_values` (with `--records-dir`) | stored values that differ from the record, read here without the scene loader. Numbers are equal when `abs(a − b) ≤ 1e-9 × max(1, abs(a), abs(b))` |
