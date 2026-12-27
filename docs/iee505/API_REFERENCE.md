# Read API reference — Columbia Estuary Intelligence

This is the reference for the system's **own** read-only HTTP API (FR-21 … FR-26, FR-34, FR-35 and FR-37), with the page
that browses it and the validation command. It is for looking things up and is not part of the demonstration. **Every
parameter with its type and allowed values is in `GET /openapi.json`**; this file has what a reader needs beyond that. The tables and views are described in `DATA_MODEL.md`. How the external providers are read is in
[working-papers/API_ACCESS.md](working-papers/API_ACCESS.md).

| | |
|---|---|
| Code | `src/estuary_intelligence/pg/api.py` (WSGI app), `src/estuary_intelligence/pg/explorer_template.html` (the page at `/app`), `src/estuary_intelligence/pg/query.py` (query module), `src/estuary_intelligence/pg/validate.py` (validation command) |
| Version | `1.3.0` (`api.API_VERSION`, returned by `/health`). Since 1.0.0 routes and fields were added; nothing was removed or renamed |
| Tests | `tests/pg/test_api_contract.py`, `tests/pg/test_query.py`, `tests/pg/test_depth_and_series.py`, `tests/pg/test_dungeness_tows.py`, `tests/pg/test_explorer_page.py`, `tests/pg/test_validate.py` |
| Machine-readable contract | `GET /openapi.json` (OpenAPI 3.0.3, built by `api.openapi_document()`; a test asserts it lists exactly the routed paths and every accepted parameter) |
| Dependencies | Python standard library (`wsgiref`) and `psycopg`; no web framework |

**Every example response below was captured on 2026-12-22 or 2026-12-26 from the local server reading
the SYNTHETIC seed rows (`db/seeds/synthetic_seed.sql`), except those in §3.8 and §3.9 that say they
show real rows. Every value in the others is fabricated: none is a satellite, tide, wind or river
observation and none is a result.** Long responses are trimmed where marked `…`.

Scene features are **unvalidated reflectance proxies**. The API returns them as stored, labels
them `validation_status: "unvalidated"`, and derives nothing from them.

## 1. Running it

```bash
export CEI_DATABASE_URL="$(scripts/pg_local.sh url)"      # the variable name is all that is ever printed
python -m estuary_intelligence.pg.api                     # http://127.0.0.1:8765
python -m estuary_intelligence.pg.api --port 9000 --host 127.0.0.1
python -m estuary_intelligence.pg.api --pages-dir outputs --scenes-dir results/first_scenes   # the defaults; see §3.11 and §3.12
```

Then open `http://127.0.0.1:8765/app` in a browser (§3.11).

- Binds to `127.0.0.1` by default. `wsgiref.simple_server` is intended for local use: one thread for each connection, and
  no authentication. Do not expose the port.
- If `CEI_DATABASE_URL` is unset the command exits with status 2 and a message that names the variable. The connection
  string is never printed, logged or returned.
- From Python, `create_app(…)` returns the WSGI callable and `serve(…)` runs it.

## 2. Rules that apply to every endpoint

| Topic | Rule |
|---|---|
| Methods | `GET` and `HEAD` only. Anything else on a routed path is `405` with `Allow: GET, HEAD`. There is no endpoint that writes. |
| Read-only | Each request opens its own connection whose transactions are `READ ONLY` (`query.connect_readonly`), so PostgreSQL itself refuses a write. |
| Content type | `application/json; charset=utf-8` for every response, including errors, except the HTML pages of §3.11 and the pictures of §3.12. |
| Time | Instants are ISO-8601 UTC ending in `Z` (fractional seconds only when present). |
| Depth | `depth_m` is in metres, positive down. `null` means the provider states no depth; it does not mean the surface. The zero level differs by mounting: the water surface for floating sensors, mean sea level for fixed ones (`docs/DATA_DICTIONARY.md`, table of `cmop_saturn` stations). |
| Missing | `null` is unknown or not recorded, never 0. The one zero the API infers is marked as inferred (`zero_inferred`, §3.9). |
| Units | Every value has its unit beside it. Canonical units: discharge `m3/s`, water level `m` (datum in `vertical_datum`), wind speed and gust `m/s`, wind direction `deg_true`, cloud cover a 0–1 `fraction`. Where the source used another unit, `original_value` and `original_unit` are returned too (scene records hold discharge in `ft^3/s`; factor 0.028316846592, `DATA_MODEL.md` §3.11). |
| Synthetic rows | Excluded unless `include_synthetic=true`. Every scene, station and observation carries `data_origin` (`real` or `synthetic`). A database holding only the seed therefore returns empty lists by default. |
| Parameters | An unknown parameter, a repeated parameter, an empty value or a malformed value is `400`; nothing is silently ignored. Booleans are `true`/`false` (`1`/`0` accepted). Write `Z` for UTC; a `+` in an offset must be percent-encoded (`%2B`). |
| SQL | All SQL uses bound parameters. No column, sort key or identifier comes from a request. |

### Errors

```json
{"error":{"code":"invalid_parameter","message":"expected one of: planetscope, sentinel-2-l2a","parameter":"provider"}}
```

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_parameter` | A parameter is unknown, repeated, empty, malformed, out of range (the limits below), or a minimum exceeds its maximum. `parameter` names it. A well-formed value that is merely too large, too early or too late is a 400, never a 500. |
| 404 | `not_found` | Unknown path, or no such scene (a synthetic scene without `include_synthetic=true` is "no such scene"). |
| 405 | `method_not_allowed` | Any method other than `GET`/`HEAD`. |
| 500 | `internal_error` | Unexpected failure. The message is always `The request could not be completed.`; no SQL, driver text or connection detail is returned. The server log names the error class only. |
| 503 | `database_unavailable` | The database cannot be reached (`/health` answers 503 with `"reachable": false` instead). |

### Limits

- A page holds 50 scenes, runs or raw files, 200 stations or tows, or 1,000 observations, unless `limit` says otherwise. The most is
  200, and 5,000 for observations. `offset` goes up to 1,000,000,000. `/sources`, `/variables` and `/series` have no pages.
- A window of observations is at most 366 days. Dates run from year 1 to `9999-12-30`.
- A number in a filter lies between -1e15 and 1e15, a cloud fraction between 0 and 1, longitude and latitude within
  ±180 and ±90, a year between 1 and 9999. `nan` and `inf` are refused. A text has at most 200 characters.

A value outside a limit is **refused** with 400, not capped; the error names the parameter. The API applies no rate
limit. The constants are at the top of `src/estuary_intelligence/pg/query.py`.

## 3. Endpoints

### 3.1 `GET /health`

No parameters. Reports whether the database answers and how many migrations are applied.

```json
{"status":"ok","api_version":"1.3.0","read_only":true,"database":{"reachable":true,"migrations_applied":11,"latest_migration":"0011_observation_series_index.sql"}}
```

### 3.2 `GET /scenes`

Scenes with the station conditions recorded for them. Filters combine with AND. Ordered by
`acquired_utc`, then `provider_scene_id`, then `provider`.

**Filters:** `start`, `end`, `provider`, `usable`, `manual_review_status`, `season`, `tide_direction`, `tide_station_id`,
`max_cloud_cover_fraction`, and a `…_min` and `…_max` for `water_level` (m), `discharge`, `discharge_tidally_filtered`
(both m3/s) and `wind_speed` (m/s). Ranges are inclusive; `end` is exclusive, but a date alone includes that whole UTC day.

- `usable` is the result of the automated minimums, not a review. A scene with no recorded result matches neither value.
- `season` is a calendar convention (`DATA_MODEL.md` §5.5), not a hydrological or fisheries season.
- `tide_direction` is the recorded change of the water level before the overpass, at the station of the scene's
  water-level condition. `tide_station_id` tests it at another station of `scene_tide_change`. It needs `tide_direction`;
  alone it is a 400.
- `discharge` can be negative: the tide reverses the flow.

**A range filter matches only scenes where that condition is matched.** A scene whose record has
no value within tolerance for the variable is not returned by a range filter on it, however wide
the range. Scenes are never matched to interpolated or filled values.

Response: `{"total", "limit", "offset", "items"}`. `total` counts every match, not the page.
Each item has the fields of §3.3 except `checks`, `usability_thresholds`, `catalog`,
`aoi_geojson` and `provenance`.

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
| `usable_by_automated_criteria`, `failed_checks`, `checks` | The automated minimums stated by the scene record (`scene_check`). They are not a review: see `manual_review_status`. `offshore_haze_measure_within_limit` also fails for sun glint and thin cloud, so its name is not a diagnosis. The API returns the check, not the value it judged; that is in the record file. |
| `manual_review_status`, `manual_review_note`, `manual_reviewed_at_utc` | What a person decided after looking at the image (`pg review`), in their words, and when; the time is `null` when nobody has. If the scene record changed after the review, the status is `pending` again and the note holds the earlier review (`DATA_MODEL.md` §3.8). Who reviewed is not stored. |
| `conditions[]` | One entry per recorded variable (`scene_condition`). `matched: false` means no non-null observation lay within `tolerance_minutes`; `value`, `original_value` and `matched_timestamp_utc` are then `null`. `offset_minutes` is the distance from `acquired_utc`. Nothing is interpolated. |
| `tide_changes[]` | Difference of two observed water levels (`at_overpass` minus `before`) at one station; `change.value` is `null` when either reading is missing. |
| `features.values` | The stored columns of `scene_feature`, each `{value, unit}`. Unvalidated proxies; the two providers' numbers are not interchangeable (`feature_extent`, `DATA_MODEL.md` §3.10). |
| `attribution`, `scientific_caveat` | Text of the scene record, returned verbatim. |
| `provenance.record_path` | Path of the record file relative to the repository root; `record_sha256` is the SHA-256 of that file. |

### 3.4 `GET /stations`

**Filter:** `source_id`. Ordered by `source_id`, `station_id`. `GET /stations?include_synthetic=true` (SYNTHETIC rows shown; first item):

```json
{"source_id": "SYNTHETIC_SEED_river", "station_id": "SYNTHETIC_SEED_RIVER_A",
 "name": "SYNTHETIC seed river station A (not a real station)", "latitude": 46.1, "longitude": -123.2,
 "coordinate_unit": "degrees", "horizontal_datum": "WGS84", "metadata_status": "provider", "data_origin": "synthetic"}
```

`metadata_status: "placeholder"` marks a station row created only so that conditions can
reference it; its name and coordinates are unknown.

### 3.5 `GET /variables`

No parameters. The vocabulary of `cei.variable`, ordered by name:
`{"total": 88, "items": [{"variable", "canonical_unit", "plausible_min", "plausible_max"}, …]}`.
The plausible bounds only flag values (`screen_flag`); they never reject or change one. These are the
general bounds: six SATURN-02 salinity datasets have their own (`DATA_MODEL.md` §3.2), which
`screen_flag` uses and this route does not list.

### 3.6 `GET /observations`

Stored observations of one variable at one station in a bounded window (FR-26).

**Required:** `station_id`, `variable`, `start` and `end` (at most 366 days). **Optional:** `source_id`, `dataset`,
`depth_min`, `depth_max`. For one depth give the same number twice; a row whose depth is unknown matches no depth filter.

**One station can report a variable at several depths at the same instant.** Without a `dataset` or
depth filter all of them come back together, several rows per `timestamp_utc`: the SATURN-02 buoy has
six. Do not draw or average them as one series. `/series` (§3.8) says what a station has.

Ordered by `timestamp_utc`, `source_id`, `dataset`, `aggregation`. Those are the parts of the key the
request leaves open, so the order is complete: pages never overlap and never miss a row, also when
several depths share an instant. An unknown station gives an empty list. A value that the provider left blank is `null`
with `screen_flag: "null_value"`. Only rows with `time_basis: "instant_utc"` are instants; any other
basis is a date label stored at 00:00:00Z.

Each row says where it comes from: `run_id` is the run that stored it (`/runs`, below), `ingested_at_utc` when
this version of the value was ingested (a copy keeps the time of the original fetch), and `raw_sha256` the SHA-256 of
the archived provider response it was read from (`/raw-files`, below; `null` when none was named).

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

The ingest runs (`cei.ingest_run`, `DATA_MODEL.md` §3.3): what was fetched, copied or loaded, when, and how it
ended.

**Filters:** `run_id`, `source_id` and `status` (`running`, `succeeded` or `failed`).

Newest first: ordered by `started_at_utc` descending, then `run_id`. `window_start` and `window_end` are
inclusive dates. `requests` and `observations` are counts; for `mode: "scene_load"` they are record files read
and scenes written. A run of `mode: "sqlite_copy"` copied rows from the SQLite store: the run that fetched
them from the provider is recorded there, not here. `error` had its secrets removed before it was stored.

#### `GET /raw-files`

The archived provider responses (`cei.raw_file`, `DATA_MODEL.md` §3.5): which address was asked with which parameters,
when, and what came back. With `/runs` this answers Q11: which run wrote a row, and which raw file did it come from.

**Required:** `sha256`, the `raw_sha256` of an observation, or `run_id`; with both, a file must match both.

Newest first: ordered by `retrieved_at_utc` descending. The same content received again is one more row with the same
`sha256`; an observation was read from the last one at or before its `ingested_at_utc`. `observations` counts the rows read
from the response. The value of a key or password in `request_url` and `request_params` is `REDACTED`, in the table and
again here. `archive_path` is not returned, because it can name folders of the computer. The API does not serve the file.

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

The OpenAPI 3.0.3 description of exactly the endpoints of this section. Needs no database.

### 3.8 `GET /series`

What one station has: one item for each dataset and depth of each variable.

**Required:** `station_id`. **Optional:** `variable`.

Ordered by `variable`, `source_id`, `dataset`, `aggregation`, `depth_m`. `observations` counts the
stored rows, those with a `null` value included. Pass an item's `dataset` to
`/observations` to read that series alone, or its `depth_m`, when it is not `null`, as both `depth_min`
and `depth_max`. No paging: a station has at
most a few dozen series. An unknown station gives an empty list.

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

One row for each NWFSC bottom-trawl survey tow in the Columbia-mouth box, with its Dungeness crab catch
(`cei.nwfsc_dungeness_per_tow`, `DATA_MODEL.md` §4.5). The provider's catch table lists only the tows that caught crab,
so `/observations` alone does not show the empty ones.

**Filters:** `year` of `tow_date`, and the box `min_lon`, `min_lat`, `max_lon`, `max_lat` in decimal degrees, inclusive;
each bound may be left out. A tow without a position matches no bound.

**Unknown is not zero.** `catch_status` says what is known about a tow:

| `catch_status` | Meaning | `crab_*` | `crab_*_filled` |
|---|---|---|---|
| `caught` | A catch is recorded. One of its three numbers can still be `null` where the provider left it blank. | as recorded | as recorded |
| `zero_inferred` | No catch is recorded, although the catches of that day were fetched: the tow caught none. | `null` | `0` |
| `unknown` | The catches of that day are not known to be stored, so nothing can be said. | `null` | `null` |

Each `_filled` field follows its own variable: where only the counts were copied, `crab_count_filled` is `0` and
the other two are `null`.

**An average must include the `zero_inferred` tows, or it is too high.** Take a `_filled` field over the tows where it is
not `null`, over all pages. Never put 0 in place of a `null`.
`performance` is the survey's own rating; tows it rates `Unsatisfactory` are included and can be left
out by the caller. `tow_date` is a local date, not an instant.

Ordered by `tow_date`, `trawl_id`. `total` and `tows_by_catch_status` count every match, not the page.
`note` repeats the averaging rule.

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

Every ingestion source, ordered by `source_id`, with how much of it is stored.

- `observations` counts the stored rows, those with a `null` value included. `stations` counts the stored stations.
- `newest_reading_utc` is the latest row that has a value and is not a prediction, because predictions
  run ahead of today. It is `null` when there is none. For a source that reports by day or week it is
  the date label of that day or week, not an instant.
- No paging. The counts are made when asked, so the time grows with the number of stored rows.

### 3.11 `GET /app`, `GET /app/dashboard` and `GET /app/plume`

HTML pages (`text/html; charset=utf-8`) for a browser. None takes a parameter.

| Route | Serves | If the file is missing |
|---|---|---|
| `/app` | The page that browses the database, `explorer_template.html`. It is part of the package. | |
| `/app/dashboard` | `dashboard/index.html` in the pages folder | 404, a short page that names the command: `.venv/bin/python -m estuary_intelligence.ingest dashboard` |
| `/app/plume` | `plume/index.html` in the pages folder | 404, a short page that names the command: `.venv/bin/python -m estuary_intelligence.plume_view` |

- The pages folder is `outputs` in the folder the server was started from, or `--pages-dir`. Only those
  two files are read; no part of a request path is used as a file name.
- `/app` has four views, each with its own address: `/app#overview`, `/app#scenes`, `/app#observations`
  and `/app#crab`. It gets everything from the JSON routes of this section and shows, in each view, the
  requests it made with a link to the JSON. Synthetic rows appear only when "Include synthetic rows" is
  ticked, and then carry a label. Its header links to the other two pages only when their file is there.
- Every page has a `Content-Security-Policy`: `/app` may only call this API, and the two built pages may call nothing.
- The pages need no database to load. Without one, `/app` says that the database is not reachable.

### 3.12 `GET /app/scene-preview` and `GET /app/scene-mask`

The two pictures that were made with a scene record (`image/png`), for a person who reviews the scene.

| Route | File in the scene's folder | What it shows |
|---|---|---|
| `/app/scene-preview` | `scene_preview.png` | A map of the water index (NDWI, an unvalidated proxy). It is not a photograph |
| `/app/scene-mask` | `quality_mask.png` | Blue: cloud-free water by that index. Tan: cloud-free, not water. Grey: left out by the quality mask. White: outside the study area |

**Required:** `provider` and `provider_scene_id`, as `/scenes` returns them.

- The folder that holds one folder per scene is `results/first_scenes` in the folder the server was started from, or `--scenes-dir`.
- The scene is looked up in the database first, and the file is found by the id stored there, only if that id
  is one plain folder name. Text from the request is never part of a file name.
- An unknown scene, or a scene without the picture, is `404` with the JSON error of §2; the message says which.

## 4. Python query module

`src/estuary_intelligence/pg/query.py` has one function for each route of section 3 that reads data. Open the
connection with `connect_readonly(database_url)` and pass it first. Each function takes the same parameters and returns the
same dictionaries that the API sends; an invalid argument raises `QueryParameterError`, which names it.

## 5. Validation command

```bash
python -m estuary_intelligence.pg.validate                                   # database checks
python -m estuary_intelligence.pg.validate --records-dir results/first_scenes   # plus database-versus-JSON checks
```

Prints one line per check (`PASS`/`FAIL`/`WARN`, the check name, `offending=<rows>`) and exits
`0` when no check fails, `1` when one does, `2` when it could not run. It reads only.

| Check | Severity | Offending rows are |
|---|---|---|
| `scenes_without_features` | error | scenes with no `scene_feature` row |
| `scenes_missing_expected_conditions` | error | scene × expected variable with no `scene_condition` row. Expected for both providers: `water_level`, `wind_speed`, `discharge`, `discharge_tidally_filtered` — the four `station_context` entries both record writers always produce (`DATA_MODEL.md` §3.11). `wind_direction` and `wind_gust` are optional fields of the wind entry. |
| `matched_conditions_null_or_beyond_tolerance` | error | matched conditions with a NULL value, time or offset, or an offset beyond tolerance |
| `unmatched_conditions_with_value` | error | unmatched conditions that carry a value |
| `values_outside_hard_ranges` | error | values outside the schema's CHECK ranges, NaN and Infinity included (re-tested in SQL) |
| `condition_unit_conversion_mismatch` | error | canonical value ≠ original value converted (ft^3/s × 0.028316846592) or copied (same unit, or `degrees true` as `deg_true`) |
| `usability_flag_disagrees_with_checks` | error | `usable_by_automated_criteria` ≠ "all recorded checks passed", or set where no check is recorded |
| `fetched_observations_without_raw_file` | error | observations stored by `ingest` whose `raw_sha256` has no row in `cei.raw_file`: both are written in one transaction, so this is a defect. Rows that name no raw file (NULL) are not counted |
| `copied_observations_without_raw_file` | **warning** | the same for rows brought by `copy-sqlite`, which can hold a hash the SQLite store itself cannot explain |
| `orphan_scene_children`, `orphan_station_references`, `orphan_run_references` | error | child rows whose parent row is missing |
| `synthetic_label_mismatch` | error | synthetic rows without a `SYNTHETIC_` id, or a `SYNTHETIC_` id labelled real |
| `observation_values_outside_plausible_range`, `condition_values_outside_plausible_range` | **warning** | values outside the plausible bounds: for observations `screen_flag`, so a dataset's own bounds count; for conditions `cei.variable` |
| `record_files_vs_scenes` | error (with `--records-dir`) | record files without a scene row, scene rows naming a record with no file found (there, or where the row says it is), duplicate or unreadable records, `record_sha256` ≠ SHA-256 of the file |
| `record_scene_fields`, `record_feature_values`, `record_condition_values` | error (with `--records-dir`) | stored values that differ from the record JSON |

The two plausible-range checks warn and do not fail **by design**: such values are flagged, never rejected or changed
(`DATA_MODEL.md` §3.2). The raw-file checks read every observation once: 3.3 seconds on 7.35 million generated rows with
30,000 raw files (PostgreSQL 17, on the owner's Mac, 2026-12-27).

The JSON comparison reads each `first_scene_record.json` itself, with the field mapping of
`working-papers/COLUMN_DICTIONARY.md` §3.8–3.12, and does not use the scene loader. Numbers are equal when
`abs(a − b) ≤ 1e-9 × max(1, |a|, |b|)`.
