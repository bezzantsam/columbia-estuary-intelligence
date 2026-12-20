# Data dictionary — `estuary_intelligence.ingest`

Schema version `1.0` (`core.SCHEMA_VERSION`). This file describes only what the code in
`src/estuary_intelligence/ingest/` does. Registered sources: `noaa_coops`, `usgs_waterdata`,
`ndbc`, `ncei_ghcnd`, `erddap_oisst`.

> **Pending:** a `wdfw_creel` source (WDFW recreational creel/catch, count variables) may be
> added. It did not exist when this was written; its variables and canonical units must be
> added to `units.CANONICAL_UNITS` and to sections 3–4 below when it lands.

## 1. Storage layout

All paths are relative to `--data-dir` (default `data/`, git-ignored).

### 1.1 Raw archive — `data/raw/`

```
data/raw/<source_id>/<dataset>/<YYYY-MM-DD>/<sha256>.<ext>
data/raw/<source_id>/<dataset>/<YYYY-MM-DD>/<sha256>.meta.json
```

- `<YYYY-MM-DD>` is the UTC **retrieval** date, not the data date. `<dataset>` is sanitized
  (characters other than alphanumerics and `-_.` become `_`).
- The body is the HTTP response bytes, unchanged (gzip stays gzipped). `<sha256>` is the
  SHA-256 of those bytes. An identical body retrieved the same day is stored once.
- `<ext>`: `.gz` if the URL ends in `.gz` or Content-Type contains `gzip`; else `.json`,
  `.csv`, `.xml` by Content-Type; else `.txt`.
- Written for every response with HTTP 200 or an allowed status (NDBC 404s are archived too).
  Files stay on disk even if the run later fails and the database rolls back.
- The ERDDAP `info/<dataset>/index.csv` lookup is archived under `erddap_oisst/info/` but
  is not listed in `raw_files`.

`.meta.json` sidecar (written once, on first retrieval of that body that day; keys sorted):

| key | meaning |
|---|---|
| `schema_version` | `"1.0"` |
| `source_id`, `dataset`, `station_id` | from the request (`station_id` may be null) |
| `request_url`, `request_params` | URL and query parameters as sent (params null when embedded in URL) |
| `final_url` | URL after redirects |
| `http_status` | integer status |
| `content_type` | response Content-Type header |
| `bytes` | body length |
| `sha256` | body hash (= file stem) |
| `retrieved_at_utc` | ISO-8601 UTC `Z` |

### 1.2 SQLite store — `data/processed/cei.sqlite`

**`observations`** — one standardized value per row.

| column | type | null? | meaning |
|---|---|---|---|
| `source_id` | TEXT | NOT NULL | pipeline id (e.g. `usgs_waterdata`) |
| `dataset` | TEXT | NOT NULL | provider product/collection (see §4) |
| `station_id` | TEXT | NOT NULL | provider station id, or OISST cell id |
| `timestamp_utc` | TEXT | NOT NULL | `YYYY-MM-DDTHH:MM:SSZ`; interpret with `time_basis` |
| `time_basis` | TEXT | NOT NULL | `instant_utc` / `utc_day` / `local_standard_day` (§2.1) |
| `variable` | TEXT | NOT NULL | canonical variable name (§3) |
| `aggregation` | TEXT | NOT NULL | e.g. `instantaneous`, `daily_mean` (§3) |
| `value` | REAL | yes | value in canonical `unit`; NULL = provider missing/blank |
| `unit` | TEXT | NOT NULL | canonical unit from `units.CANONICAL_UNITS` |
| `original_value` | TEXT | yes | provider's value text, verbatim |
| `original_unit` | TEXT | yes | provider's unit as written |
| `latitude`, `longitude` | REAL | yes | WGS84 decimal degrees (§2.2) |
| `vertical_datum` | TEXT | yes | `MLLW` for CO-OPS water level rows; otherwise NULL |
| `depth_m` | REAL | yes | `0.0` for OISST; NULL elsewhere |
| `quality_flag` | TEXT | yes | provider quality/approval code (§2.5) |
| `qualifier` | TEXT | yes | provider qualifier/attribute text (§2.5) |
| `raw_sha256` | TEXT | yes | SHA-256 of the raw file this row was parsed from |
| `ingested_at_utc` | TEXT | NOT NULL | when this row was written |
| `run_id` | TEXT | NOT NULL | `ingest_runs.run_id` that wrote it |

Primary key: `(source_id, dataset, station_id, variable, aggregation, timestamp_utc)`.
Index `obs_var_time (variable, timestamp_utc)`.

**`stations`** — PK `(source_id, station_id)`; `INSERT OR REPLACE` on every parse.

| column | type | null? | meaning |
|---|---|---|---|
| `source_id`, `station_id` | TEXT | NOT NULL | key |
| `name` | TEXT | yes | provider name (NULL for USGS — not in the response used) |
| `latitude`, `longitude` | REAL | yes | WGS84 decimal degrees |
| `horizontal_datum` | TEXT | yes | always `WGS84` as written by current sources |
| `extra_json` | TEXT | yes | JSON: NCEI `elevation_m`; NDBC `coordinates_from`; OISST `grid`, `dataset` |
| `updated_at_utc` | TEXT | NOT NULL | last write |

**`raw_files`** — one row per fetched page (no primary key; re-fetches append rows).

| column | type | null? | meaning |
|---|---|---|---|
| `sha256` | TEXT | NOT NULL | body hash; joins to `observations.raw_sha256` |
| `source_id`, `dataset` | TEXT | NOT NULL | |
| `station_id` | TEXT | yes | |
| `request_url` | TEXT | NOT NULL | |
| `request_params_json` | TEXT | yes | sorted JSON of query params |
| `http_status` | INTEGER | NOT NULL | 200, or 404 for unpublished NDBC files |
| `retrieved_at_utc` | TEXT | NOT NULL | |
| `archive_path` | TEXT | yes | path of the raw file |
| `bytes` | INTEGER | NOT NULL | |
| `run_id` | TEXT | NOT NULL | |
| `observations` | INTEGER | NOT NULL | rows parsed from this page |
| `note` | TEXT | yes | e.g. `provider reported no data: …`, `not published by NDBC (HTTP 404): …` |

**`ingest_runs`** — one row per source per CLI run.

| column | type | null? | meaning |
|---|---|---|---|
| `run_id` | TEXT | PK | uuid4 hex |
| `source_id` | TEXT | NOT NULL | |
| `mode` | TEXT | NOT NULL | `backfill` or `update` |
| `window_start`, `window_end` | TEXT | NOT NULL | inclusive dates `YYYY-MM-DD` |
| `started_at_utc` | TEXT | NOT NULL | |
| `finished_at_utc` | TEXT | yes | NULL while running / if killed |
| `status` | TEXT | NOT NULL | `running`, `succeeded`, `failed` |
| `requests`, `observations` | INTEGER | default 0 | counts |
| `error` | TEXT | yes | `ExceptionType: message` on failure |
| `schema_version` | TEXT | NOT NULL | `1.0` |

### 1.3 Upsert / replace semantics

- Observations are written with `INSERT OR REPLACE`: for the same key, the **latest ingest wins**
  and the whole row (value, flags, `raw_sha256`, `run_id`) is replaced. A later NULL replaces an
  earlier value. Rows the provider no longer returns are never deleted.
- Each date chunk (`max_chunk_days`) commits on success; a failure rolls back the current
  chunk only. Re-running the same command is safe and resumes an interrupted backfill.
- **Provisional → approved:** `update` re-reads from (newest stored date for the source −
  `update_overlap_days`) to today (UTC): CO-OPS 3 d, USGS 7 d, NDBC 2 d, NCEI 10 d, OISST 14 d.
  Revisions older than the overlap are picked up only by re-running `backfill` over that window.
  The newest date is taken across all stations/datasets of the source.
- **NDBC realtime vs archive:** realtime2, annual and monthly files are all stored under
  dataset `stdmet`, so they share keys. `plan` requests realtime2 first, then archive files,
  so within one run archive values (`ndbc_archive_qc`) overwrite realtime ones
  (`realtime_unqc`). Realtime is requested only when the window end is within 45 days of today;
  monthly files only for completed months of the current year; annual files for past years. A
  later `update` touching only recent days re-writes those days from realtime; to promote them
  to QC values, re-run `backfill` after NDBC publishes the archive (check `quality_flag`).

## 2. Conventions

### 2.1 Timestamps and `time_basis`

`timestamp_utc` is always `YYYY-MM-DDTHH:MM:SSZ` (UTC, seconds, no microseconds).

| time_basis | meaning of `timestamp_utc` | used by |
|---|---|---|
| `instant_utc` | the measurement instant in UTC | CO-OPS (requested `time_zone=gmt`), USGS `continuous` (tz-aware ISO times converted), NDBC (files are UTC) |
| `utc_day` | start (00:00Z) of the UTC day the statistic covers | OISST (ERDDAP stamps days at 12:00Z; truncated to 00:00Z) |
| `local_standard_day` | **a date label**, written as `<date>T00:00:00Z`; the value covers the station's local standard-time day, not the UTC day starting then | USGS `daily` (agency daily statistics), NCEI GHCN-Daily |

Do not join `local_standard_day` rows to instants by timestamp arithmetic; compare dates.

### 2.2 Coordinates (WGS84 decimal degrees, negative = west)

| source | origin of lat/lon |
|---|---|
| noaa_coops | response `metadata.lat/lon`; `predictions` responses carry none, so coordinates cached from an earlier response for that station in the same process are used (else NULL) |
| usgs_waterdata | GeoJSON `geometry` Point of each feature |
| ndbc | constants in `ndbc.py` taken from NDBC `activestations.xml` |
| ncei_ghcnd | record `LATITUDE`/`LONGITUDE` |
| erddap_oisst | grid cell centre from the CSV |

### 2.3 Units

Stored `value` is always in the canonical unit; `original_value`/`original_unit` keep the
provider's text. Unknown unit combinations raise an error (no mixed units are stored).

| variable | unit | variable | unit |
|---|---|---|---|
| water_level, water_level_predicted, gage_height | m | wind_speed, wind_gust | m/s |
| water_temperature, sea_surface_temperature | degC | wind_direction, wave_direction_mean | deg_true |
| air_temperature, air_temperature_max/min, dewpoint_temperature | degC | air_pressure | hPa |
| discharge, discharge_tidally_filtered | m3/s | turbidity | FNU |
| wave_height_significant | m | wave_period_dominant, wave_period_average | s |
| precipitation | mm | | |

Conversions applied: `ft^3/s`/`ft3/s` → m3/s × 0.028316846592 (exact, from 1 ft = 0.3048 m);
`ft` → m × 0.3048; `degF` → degC (v − 32) × 5/9; `_FNU` → FNU (identity, USGS label).
Aliases treated as identical: `deg C`/`C`→degC, `mb`→hPa, `sec`→s, `degT`→deg_true.

### 2.4 Nulls

Nothing is interpolated or gap-filled. Blank, `-`, `MM`, `null`, `None`, `NaN`, non-finite and
source sentinels (NDBC `99`/`999`/`9999` variants per column) become NULL, with the raw text kept
in `original_value`. **NDBC exception:** within each parsed file and window, a variable that is
NULL on every row is dropped, because it means the buoy has no such sensor (e.g. CDIP wave buoy
46243 reports no wind), not a data gap. Partial gaps remain NULL rows.

### 2.5 `quality_flag` / `qualifier` by source

| source | quality_flag | qualifier |
|---|---|---|
| noaa_coops | record `q` (CO-OPS quality: `p` preliminary, `v` verified); NULL for predictions | record `f` (CO-OPS data-flag string, verbatim) |
| usgs_waterdata | feature `approval_status` (e.g. Provisional / Approved) | feature `qualifier`; lists stored as JSON text |
| ndbc | `realtime_unqc` (realtime2, not QC'd) or `ndbc_archive_qc` (annual/monthly archive) | NULL |
| ncei_ghcnd | 2nd field of `<ELEMENT>_ATTRIBUTES` (GHCN quality flag); NULL when blank. Non-blank = failed an NCEI check; value kept | full attribute string `measurement,quality,source[,obs time]` |
| erddap_oisst | NULL (none provided) | NULL |

## 3. Variable vocabulary

| variable | unit | aggregations | sources | notes |
|---|---|---|---|---|
| water_level | m | instantaneous | noaa_coops 9439040 | 6-min observed; `vertical_datum`=MLLW |
| water_level_predicted | m | instantaneous | noaa_coops 9439040 | harmonic tide prediction, 6-min; MLLW |
| gage_height | m | instantaneous | usgs 14246900 | from ft; relative to USGS gage datum (`vertical_datum` NULL), not MLLW |
| discharge | m3/s | instantaneous, daily_mean | usgs 14246900, 14144700, 14105700 | Port Westward (14246900) and Vancouver (14144700) are tidal: instantaneous discharge goes **negative on flood tide** — a real tidal reversal, not an error. Use `discharge_tidally_filtered` for net flow |
| discharge_tidally_filtered | m3/s | instantaneous, daily_mean | usgs 14246900 | USGS parameter 72137, tide-filtered net flow |
| turbidity | FNU | instantaneous | usgs 14246900 | |
| water_temperature | degC | instantaneous | noaa_coops 9440422, usgs 14105700 | |
| sea_surface_temperature | degC | instantaneous; daily_mean_gridded | ndbc (WTMP); erddap_oisst | OISST is a 0.25° **gridded daily mean** (cell average), not a point reading; land cells NULL |
| air_temperature | degC | instantaneous | noaa_coops 9439040, ndbc (ATMP) | |
| air_temperature_max / _min | degC | daily_max / daily_min | ncei_ghcnd (TMAX/TMIN) | local standard day |
| dewpoint_temperature | degC | instantaneous | ndbc (DEWP) | |
| wind_speed | m/s | instantaneous; daily_mean; daily_fastest_2min | noaa_coops, ndbc (WSPD); ncei (AWND; WSF2) | |
| wind_gust | m/s | instantaneous | noaa_coops, ndbc (GST) | |
| wind_direction | deg_true | instantaneous; daily_fastest_2min | noaa_coops, ndbc (WDIR/WD); ncei (WDF2) | direction wind blows from |
| air_pressure | hPa | instantaneous | ndbc (PRES/BAR) | |
| wave_height_significant | m | instantaneous | ndbc (WVHT) | |
| wave_period_dominant / _average | s | instantaneous | ndbc (DPD / APD) | |
| wave_direction_mean | deg_true | instantaneous | ndbc (MWD) | |
| precipitation | mm | daily_total | ncei_ghcnd (PRCP) | local standard day |

USGS `aggregation` is mapped from `statistic_id`: 00011 instantaneous, 00003 daily_mean,
00001 daily_max, 00002 daily_min, 00008 daily_median (configured daily series request 00003 only);
unmapped ids are stored as the raw id text.

## 4. Stations and series

| source_id | dataset | station_id | name | variables | cadence |
|---|---|---|---|---|---|
| noaa_coops | water_level | 9439040 | Astoria, OR | water_level | 6 min |
| noaa_coops | predictions | 9439040 | Astoria, OR | water_level_predicted | 6 min (`interval=6`) |
| noaa_coops | air_temperature | 9439040 | Astoria, OR | air_temperature | 6 min |
| noaa_coops | wind | 9439040 | Astoria, OR | wind_speed, wind_direction, wind_gust | 6 min |
| noaa_coops | water_temperature | 9440422 | Longview, WA | water_temperature | 6 min |
| usgs_waterdata | continuous | USGS-14246900 | Columbia R. at Port Westward nr Quincy, OR | discharge, discharge_tidally_filtered, turbidity, gage_height | as published (5-min per code comment) |
| usgs_waterdata | continuous | USGS-14144700 | Columbia R. at Vancouver, WA | discharge | as published |
| usgs_waterdata | continuous | USGS-14105700 | Columbia R. at The Dalles, OR | discharge, water_temperature | as published |
| usgs_waterdata | daily | USGS-14246900 | Port Westward | discharge, discharge_tidally_filtered (daily_mean) | daily |
| usgs_waterdata | daily | USGS-14144700 | Vancouver | discharge (daily_mean) | daily |
| usgs_waterdata | daily | USGS-14105700 | The Dalles | discharge (daily_mean) | daily |
| ndbc | stdmet | 46029 | Columbia River Bar, 20 NM W of mouth (46.148, −124.508) | wind, waves, pressure, air/sea/dew temps (sensors present) | as published in file |
| ndbc | stdmet | 46243 | Clatsop Spit, OR (CDIP 162) (46.215, −124.129) | waves, sea temp (no wind sensor) | as published in file |
| ncei_ghcnd | daily-summaries | USW00094224 | Astoria Regional Airport | TMAX, TMIN, PRCP, AWND, WSF2, WDF2 | daily |
| erddap_oisst | oisst_v21_daily | `oisst_<lat>_<lon>` (3-dp cell centre) | OISST cells, lat 46.125–46.375, lon −124.625 to −124.125 (≤6 cells) | sea_surface_temperature | daily, ~2-week lag; request clipped to `time_coverage_end` |

Cadences other than requested intervals are as delivered by the provider; the code does not
resample. USGS `name` is NULL in `stations` (names above are from module docstrings).

## 5. How to query

Daily mean tidally filtered discharge at Port Westward with Astoria daily max water level
(water level aggregated from 6-min instants by UTC date; USGS daily is a local-day label):

```sql
WITH q AS (
  SELECT substr(timestamp_utc,1,10) AS day, value AS q_net_m3s, quality_flag
  FROM observations
  WHERE source_id='usgs_waterdata' AND dataset='daily' AND station_id='USGS-14246900'
    AND variable='discharge_tidally_filtered' AND aggregation='daily_mean'),
wl AS (
  SELECT substr(timestamp_utc,1,10) AS day, MAX(value) AS wl_max_m_mllw, COUNT(value) AS n
  FROM observations
  WHERE source_id='noaa_coops' AND station_id='9439040' AND variable='water_level'
  GROUP BY day)
SELECT q.day, q.q_net_m3s, q.quality_flag, wl.wl_max_m_mllw, wl.n
FROM q JOIN wl USING (day) ORDER BY q.day;
```

Observed minus predicted water level (surge/residual) at Astoria:

```sql
SELECT o.timestamp_utc, o.value - p.value AS residual_m
FROM observations o JOIN observations p
  ON p.station_id=o.station_id AND p.timestamp_utc=o.timestamp_utc
 AND p.variable='water_level_predicted'
WHERE o.source_id='noaa_coops' AND o.station_id='9439040' AND o.variable='water_level'
  AND o.value IS NOT NULL;
```

Buoy SST vs OISST cell means by day, QC'd buoy data only:

```sql
SELECT substr(b.timestamp_utc,1,10) AS day, AVG(b.value) AS buoy_sst,
       (SELECT AVG(value) FROM observations g WHERE g.source_id='erddap_oisst'
          AND substr(g.timestamp_utc,1,10)=substr(b.timestamp_utc,1,10)) AS oisst_mean
FROM observations b
WHERE b.source_id='ndbc' AND b.station_id='46029' AND b.variable='sea_surface_temperature'
  AND b.quality_flag='ndbc_archive_qc'
GROUP BY day;
```

Lineage: `observations.raw_sha256` → `raw_files.archive_path` → original file and `.meta.json`.
