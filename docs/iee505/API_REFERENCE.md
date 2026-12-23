# Read API reference — Columbia Estuary Intelligence

This is the reference for the system's **own** read-only HTTP API (FR-21 … FR-26) and the Python
query module behind it. Access to the external providers (PlanetScope, NOAA, USGS) is described in
`API_ACCESS.md`; the tables and views read here are described in `DATA_MODEL.md`.

| | |
|---|---|
| Code | `src/estuary_intelligence/pg/api.py` (WSGI app), `src/estuary_intelligence/pg/query.py` (query module), `src/estuary_intelligence/pg/validate.py` (validation command) |
| Tests | `tests/pg/test_api_contract.py`, `tests/pg/test_query.py`, `tests/pg/test_validate.py` |
| Machine-readable contract | `GET /openapi.json` (OpenAPI 3.0.3, built by `api.openapi_document()`; a test asserts it lists exactly the routed paths and every accepted parameter) |
| Dependencies | Python standard library (`wsgiref`) and `psycopg`; no web framework |

**Every example response below was captured on 2026-12-22 from the local server reading the
SYNTHETIC seed rows (`db/seeds/synthetic_seed.sql`). Every value in them is fabricated: none is
a satellite, tide, wind or river observation and none is a result.** Long responses are trimmed
where marked `…`.

Scene features are **unvalidated reflectance proxies**. The API returns them as stored, labels
them `validation_status: "unvalidated"`, and derives nothing from them.

## 1. Running it

```bash
export CEI_DATABASE_URL="$(scripts/pg_local.sh url)"      # the variable name is all that is ever printed
python -m estuary_intelligence.pg.api                     # http://127.0.0.1:8765
python -m estuary_intelligence.pg.api --port 9000 --host 127.0.0.1
```

- Binds to `127.0.0.1` by default. `wsgiref.simple_server` is single-threaded and intended for
  local use. There is no authentication; do not expose the port.
- If `CEI_DATABASE_URL` is unset the command exits with status 2 and a message that names the
  variable. The connection string is never printed, logged or returned.
- From Python, `create_app(database_url=None)` returns the WSGI callable and
  `serve(host="127.0.0.1", port=8765, database_url=None)` runs it.

## 2. Rules that apply to every endpoint

| Topic | Rule |
|---|---|
| Methods | `GET` and `HEAD` only. Anything else on a routed path is `405` with `Allow: GET, HEAD`. There is no endpoint that writes. |
| Read-only | Each request opens its own connection whose transactions are `READ ONLY` (`query.connect_readonly`), so PostgreSQL itself refuses a write. |
| Content type | `application/json; charset=utf-8` for every response, including errors. |
| Time | Instants are ISO-8601 UTC ending in `Z` (fractional seconds only when present). |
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

| Limit | Value | Constant |
|---|---|---|
| Scenes or stations per page | default 50 (scenes) / 200 (stations), maximum 200 | `query.DEFAULT_LIMIT`, `query.MAX_LIMIT` |
| Observations per page | default 1000, maximum 5000 | `query.DEFAULT_OBSERVATION_LIMIT`, `query.MAX_OBSERVATION_LIMIT` |
| Observation window | at most 366 days | `query.MAX_OBSERVATION_WINDOW_DAYS` |
| Text parameter length | 200 characters, no control characters | `query.MAX_TEXT_LENGTH` |
| `offset` | 0 to 1,000,000,000 | `query.MAX_OFFSET` |
| `start`, `end` | an instant from `0001-01-01T00:00:00Z` to `9999-12-31T00:00:00Z` after conversion to UTC. A date-only `end` means the start of the following day, so the latest date-only `end` is `9999-12-30` | `query.MIN_INSTANT`, `query.MAX_INSTANT` |
| Numeric range filters (`water_level_*`, `discharge_*`, `discharge_tidally_filtered_*`, `wind_speed_*`) | a finite number from -1e15 to 1e15 (`nan` and `inf` are refused) | `query.MAX_ABS_NUMBER` |
| `max_cloud_cover_fraction` | 0 to 1 | |

A `limit` above the maximum is **refused** with 400, not capped, and so is every other value outside
the limits above; the error names the parameter. The API applies no rate limit.

## 3. Endpoints

### 3.1 `GET /health`

No parameters. Reports whether the database answers and how many migrations are applied.

```json
{"status":"ok","api_version":"1.0.0","read_only":true,"database":{"reachable":true,"migrations_applied":7,"latest_migration":"0007_dataset_screening_ranges.sql"}}
```

### 3.2 `GET /scenes`

Scenes with the station conditions recorded for them. Filters combine with AND. Ordered by
`acquired_utc`, then `provider_scene_id`, then `provider`.

| Parameter | Type | Meaning |
|---|---|---|
| `start` | date or UTC timestamp | Earliest acquisition instant, inclusive. |
| `end` | date or UTC timestamp | End of the window, **exclusive**. A date-only value (`YYYY-MM-DD`) includes that whole UTC day. |
| `provider` | `planetscope` \| `sentinel-2-l2a` | |
| `usable` | boolean | Value of `usable_by_automated_criteria`. Automated minimums only; it is not a review. A scene with no recorded result matches neither value. |
| `manual_review_status` | `pending` \| `accepted` \| `rejected` | |
| `season` | `winter` \| `spring` \| `summer` \| `autumn` | Meteorological season of the acquisition date in America/Los_Angeles (`DATA_MODEL.md` §5.5). A calendar convention, not a hydrological or fisheries season. |
| `tide_direction` | `rising` \| `falling` \| `steady` | Recorded water-level change over the look-back before the overpass, at the station of the scene's water-level condition. |
| `tide_station_id` | text | Test `tide_direction` at this station of `scene_tide_change` instead. Needs `tide_direction`. |
| `water_level_min`, `water_level_max` | number, m | Inclusive range on the matched water level. |
| `discharge_tidally_filtered_min`, `…_max` | number, m3/s | Inclusive range on the matched tidally filtered discharge. |
| `discharge_min`, `discharge_max` | number, m3/s | Inclusive range on the matched instantaneous discharge (may be negative: tidal reversal). |
| `wind_speed_min`, `wind_speed_max` | number, m/s | Inclusive range on the matched wind speed. |
| `max_cloud_cover_fraction` | number 0–1 | Catalog cloud cover at or below this fraction. |
| `include_synthetic` | boolean | Default `false`. |
| `limit`, `offset` | integer | Page size (1–200, default 50) and rows to skip (default 0). |

**A range filter matches only scenes where that condition is matched.** A scene whose record has
no value within tolerance for the variable is not returned by a range filter on it, however wide
the range. Scenes are never matched to interpolated or filled values.

Response: `{"total", "limit", "offset", "items"}`. `total` counts every match, not the page.
Each item has the fields of §3.3 except `checks`, `usability_thresholds`, `catalog`,
`aoi_geojson` and `provenance`.

`GET /scenes?include_synthetic=true&start=2026-07-03&end=2026-07-03` (SYNTHETIC seed):

```json
{"total":1,"limit":50,"offset":0,"items":[{"provider":"sentinel-2-l2a","provider_scene_id":"SYNTHETIC_SEED_S2_20260703_D","acquired_utc":"2026-07-03T19:21:54Z", … }]}
```

### 3.3 `GET /scenes/{provider}/{provider_scene_id}`

One scene with its features, conditions, tide-change rows and every automated check.
Query parameter: `include_synthetic`. An unknown `provider` is 400; an unknown scene is 404.

`GET /scenes/sentinel-2-l2a/SYNTHETIC_SEED_S2_20260703_D?include_synthetic=true`
(SYNTHETIC seed; four of the six conditions, one of the two tide-change rows and most feature
values are cut at `…`):

```json
{
  "provider": "sentinel-2-l2a",
  "provider_scene_id": "SYNTHETIC_SEED_S2_20260703_D",
  "acquired_utc": "2026-07-03T19:21:54Z",
  "acquired_local_date": "2026-07-03",
  "local_time_zone": "America/Los_Angeles",
  "season": "summer",
  "season_start_year": 2026,
  "data_origin": "synthetic",
  "record_mode": "dry_run_synthetic",
  "data_origin_note": "SYNTHETIC seed row: fabricated catalog, feature and station values. Not a satellite or station observation.",
  "cloud_cover": {"value": 0.065, "unit": "fraction", "original_value": 6.5, "original_unit": "percent"},
  "clear_fraction": {"value": null, "unit": "fraction"},
  "aoi_bbox": {"min_lon": -124.2, "min_lat": 46.1, "max_lon": -123.9, "max_lat": 46.4, "unit": "degrees", "crs": "EPSG:4326"},
  "usable_by_automated_criteria": true,
  "failed_checks": [],
  "checks_recorded": 7,
  "clear_water_fraction": {"value": 0.5, "unit": "fraction"},
  "manual_review_status": "pending",
  "manual_review_note": "pending: SYNTHETIC seed row, there is no image to review",
  "attribution": "SYNTHETIC seed data; no imagery or station data source.",
  "scientific_caveat": "SYNTHETIC seed values. Not reflectance, not turbidity, not plume extent, not a result.",
  "conditions_recorded": 6,
  "conditions_matched": 6,
  "conditions": [
    {"variable": "discharge", "matched": true, "value": 7079.211648, "unit": "m3/s",
     "original_value": 250000.0, "original_unit": "ft^3/s", "vertical_datum": null,
     "source_id": "SYNTHETIC_SEED_river", "station_id": "SYNTHETIC_SEED_RIVER_A",
     "record_key": "usgs_instantaneous_discharge", "matched_timestamp_utc": "2026-07-03T19:15:00Z",
     "offset_minutes": 6.9, "tolerance_minutes": 60.0, "quality_flag": "SYNTHETIC", "qualifier": null,
     "records_returned": null, "non_null_records": null, "error": null},
    {"variable": "water_level", "matched": true, "value": 0.831, "unit": "m",
     "original_value": 0.831, "original_unit": "m", "vertical_datum": "MLLW",
     "source_id": "SYNTHETIC_SEED_tide_met", "station_id": "SYNTHETIC_SEED_TIDE_A",
     "record_key": "noaa_water_level", "matched_timestamp_utc": "2026-07-03T19:24:00Z",
     "offset_minutes": 2.1, "tolerance_minutes": 10.0, "quality_flag": "SYNTHETIC", "qualifier": null,
     "records_returned": null, "non_null_records": null, "error": null},
    …
  ],
  "tide_changes": [
    {"source_id": "SYNTHETIC_SEED_tide_met", "station_id": "SYNTHETIC_SEED_TIDE_A",
     "record_key": "synthetic_seed_tide_a", "lookback_hours": 3.0, "tolerance_minutes": 10.0,
     "at_overpass": {"timestamp_utc": "2026-07-03T19:24:00Z", "value": 0.831, "unit": "m"},
     "before": {"timestamp_utc": "2026-07-03T16:24:00Z", "value": 2.243, "unit": "m"},
     "change": {"value": -1.412, "unit": "m"}, "direction": "falling", "vertical_datum": "MLLW", "error": null},
    …
  ],
  "features": {
    "validation_status": "unvalidated",
    "note": "Unvalidated reflectance proxies, returned as stored. No physical quantity has been derived or validated from them, and no comparison between scenes is implied.",
    "feature_extent": "aoi",
    "interpretation": "SYNTHETIC seed value; not derived from any image",
    "values": {
      "water_pixel_count": {"value": 500000, "unit": "pixels"},
      "median_ndwi_water": {"value": 0.5, "unit": "unitless"},
      "median_red_reflectance_water": {"value": 0.05, "unit": "reflectance"},
      "median_green_reflectance_water": {"value": 0.1, "unit": "reflectance"},
      "median_red_green_ratio_water": {"value": 0.5, "unit": "ratio"},
      …
    },
    "band_count": null, "water_mask_mode": null,
    "quality_mask_rule": "SYNTHETIC seed: no mask was applied", "quality_mask": null, "features_csv_sha256": null
  },
  "checks": [
    {"check_name": "clear_water_fraction_at_least_minimum", "passed": true},
    {"check_name": "discharge_matched", "passed": true},
    …
  ],
  "usability_thresholds": {"min_clear_water_fraction": {"value": 0.05, "unit": "fraction"}, "min_water_pixels": {"value": 10000, "unit": "pixels"}},
  "catalog": {"collection": "SYNTHETIC", "catalog_endpoint": null, "platform": "SYNTHETIC", "tile": "SYNTHETIC",
              "processing_baseline": null, "sun_elevation": {"value": null, "unit": "degrees"},
              "item_type": null, "instrument": null, "quality_category": null,
              "selection_rule": "SYNTHETIC seed: no selection was made"},
  "aoi_geojson": {"type": "Polygon", "coordinates": [[[-124.2, 46.1], [-123.9, 46.1], [-123.9, 46.4], [-124.2, 46.4], [-124.2, 46.1]]]},
  "provenance": {"record_schema_version": "1.1", "record_created_at_utc": "2026-07-04T00:00:00Z",
                 "record_path": null, "record_sha256": null, "software_git_commit": null,
                 "load_run_id": "SYNTHETIC_SEED_RUN_scenes", "loaded_at_utc": "2026-12-22T17:59:28.606198Z"}
}
```

Field notes:

| Field | Meaning |
|---|---|
| `usable_by_automated_criteria`, `failed_checks`, `checks` | The automated minimums stated by the scene record (`scene_check`). They are not a review: see `manual_review_status`. |
| `conditions[]` | One entry per recorded variable (`scene_condition`). `matched: false` means no non-null observation lay within `tolerance_minutes`; `value`, `original_value` and `matched_timestamp_utc` are then `null`. `offset_minutes` is the distance from `acquired_utc`. Nothing is interpolated. |
| `tide_changes[]` | Difference of two observed water levels (`at_overpass` minus `before`) at one station; `change.value` is `null` when either reading is missing. |
| `features.values` | The stored columns of `scene_feature`, each `{value, unit}`. Unvalidated proxies; the two providers' numbers are not interchangeable (`feature_extent`, `DATA_MODEL.md` §3.10). |
| `attribution`, `scientific_caveat` | Text of the scene record, returned verbatim. |
| `provenance.record_path` | Path of the record file relative to the repository root; `record_sha256` is the SHA-256 of that file. |

### 3.4 `GET /stations`

Parameters: `source_id`, `include_synthetic`, `limit` (1–200), `offset`. Ordered by `source_id`,
`station_id`. `GET /stations?include_synthetic=true` (SYNTHETIC rows shown; first item):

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

| Parameter | Required | Meaning |
|---|---|---|
| `station_id` | yes | |
| `variable` | yes | A name from `/variables`; an unknown name is 400. |
| `start`, `end` | yes | `start <= timestamp_utc < end`; at most 366 days. A date-only `end` includes that UTC day. |
| `source_id` | no | Only this ingestion source. |
| `include_synthetic` | no | Default `false`. |
| `limit`, `offset` | no | 1–5000 (default 1000); default 0. |

Ordered by `timestamp_utc`, `source_id`, `dataset`, `aggregation`. An unknown station gives an
empty list. Values are returned as stored: a provider-missing value is `null` with
`screen_flag: "null_value"`. Only rows with `time_basis: "instant_utc"` are instants; any other
basis is a date label stored at 00:00:00Z.

`GET /observations?station_id=SYNTHETIC_SEED_TIDE_A&variable=water_level&start=2026-07-01T19:12:00Z&end=2026-07-01T19:30:00Z&include_synthetic=true`
(SYNTHETIC seed; the third item is cut):

```json
{
  "station_id": "SYNTHETIC_SEED_TIDE_A", "variable": "water_level", "unit": "m",
  "start": "2026-07-01T19:12:00Z", "end": "2026-07-01T19:30:00Z",
  "total": 3, "limit": 1000, "offset": 0,
  "items": [
    {"timestamp_utc": "2026-07-01T19:12:00Z", "time_basis": "instant_utc", "value": 0.912, "unit": "m",
     "original_value": "0.912", "original_unit": "m", "aggregation": "instantaneous", "dataset": "water_level",
     "source_id": "SYNTHETIC_SEED_tide_met", "vertical_datum": "MLLW", "quality_flag": "SYNTHETIC",
     "qualifier": null, "screen_flag": "pass", "data_origin": "synthetic"},
    {"timestamp_utc": "2026-07-01T19:18:00Z", "time_basis": "instant_utc", "value": null, "unit": "m",
     "original_value": null, "original_unit": "m", "aggregation": "instantaneous", "dataset": "water_level",
     "source_id": "SYNTHETIC_SEED_tide_met", "vertical_datum": "MLLW", "quality_flag": "SYNTHETIC",
     "qualifier": null, "screen_flag": "null_value", "data_origin": "synthetic"},
    …
  ]
}
```

### 3.7 `GET /` and `GET /openapi.json`

The OpenAPI 3.0.3 description of exactly the endpoints above. Needs no database.

## 4. Python query module

`estuary_intelligence.pg.query` returns the same JSON-ready dictionaries the API serializes.

```python
from estuary_intelligence.pg import query

conn = query.connect_readonly(database_url)        # every transaction READ ONLY
page = query.list_scenes(conn, start="2026-07-01", end="2026-07-31", provider="sentinel-2-l2a",
                         tide_direction="falling", discharge_tidally_filtered_min=6000)
scene = query.get_scene(conn, "sentinel-2-l2a", page["items"][0]["provider_scene_id"]) if page["items"] else None
```

| Function | Returns |
|---|---|
| `connect_readonly(database_url)` | psycopg connection with `read_only = True`; raises `QueryConnectionError` without the URL |
| `list_scenes(conn, *, start, end, provider, usable, manual_review_status, season, tide_direction, tide_station_id, water_level_min/max, discharge_tidally_filtered_min/max, discharge_min/max, wind_speed_min/max, max_cloud_cover_fraction, include_synthetic=False, limit=50, offset=0)` | `{"total", "limit", "offset", "items"}` |
| `get_scene(conn, provider, provider_scene_id, *, include_synthetic=False)` | scene dictionary or `None` |
| `list_stations(conn, *, source_id=None, include_synthetic=False, limit=200, offset=0)` | page of stations |
| `list_variables(conn)` | `{"total", "items"}` |
| `list_observations(conn, *, station_id, variable, start, end, source_id=None, include_synthetic=False, limit=1000, offset=0)` | page of observations with the window echoed |
| `migration_status(conn)` | `{"migrations_applied", "latest_migration"}` |

An invalid argument raises `QueryParameterError`; its `parameter` attribute names the argument
and `message` says what was expected.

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
| `values_outside_hard_ranges` | error | values outside the schema's CHECK ranges (re-tested in SQL) |
| `condition_unit_conversion_mismatch` | error | canonical value ≠ original value converted (ft^3/s × 0.028316846592) or copied |
| `usability_flag_disagrees_with_checks` | error | `usable_by_automated_criteria` ≠ "all recorded checks passed" |
| `orphan_scene_children`, `orphan_station_references`, `orphan_run_references` | error | child rows whose parent row is missing |
| `synthetic_label_mismatch` | error | synthetic rows without a `SYNTHETIC_` id, or a `SYNTHETIC_` id labelled real |
| `observation_values_outside_plausible_range`, `condition_values_outside_plausible_range` | **warning** | values outside the plausible bounds: for observations `screen_flag`, so a dataset's own bounds count; for conditions `cei.variable` |
| `record_files_vs_scenes` | error (with `--records-dir`) | record files without a scene row, scene rows naming a record with no file found, duplicate or unreadable records, `record_sha256` ≠ SHA-256 of the file |
| `record_scene_fields`, `record_feature_values`, `record_condition_values` | error (with `--records-dir`) | stored values that differ from the record JSON |

The two plausible-range checks warn and do not fail **by design**: the store screens such values
(`cei.observations_screened.screen_flag`) and never rejects or alters what a provider reported
(`DATA_MODEL.md` §3.2), so they are information for the reader rather than a loading defect.

The JSON comparison reads each `first_scene_record.json` itself, with the field mapping of
`DATA_MODEL.md` §3.8–3.12, and does not use the scene loader. Numbers are equal when
`abs(a − b) ≤ 1e-9 × max(1, |a|, |b|)`.
