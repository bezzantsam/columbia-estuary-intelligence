# Data dictionary — `estuary_intelligence.ingest`

Schema version `1.3` (`core.SCHEMA_VERSION`). This file describes only what the code in
`src/estuary_intelligence/ingest/` does. Registered sources: `noaa_coops`, `usgs_waterdata`,
`ndbc`, `ncei_ghcnd`, `erddap_oisst`, `wdfw_creel`, `cmop_saturn`, `nwfsc_trawl`, `odfw_buoy10`, `wdfw_ocean_creel`,
`odfw_lcr_summary`.
`ndbc`, `ncei_ghcnd`, `erddap_oisst`, `wdfw_creel`, `cmop_saturn`, `nwfsc_trawl`, `odfw_buoy10`, `wdfw_ocean_creel`, `wdfw_crc`.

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
  `.pdf` if Content-Type contains `pdf` or the URL ends `.pdf`; then `.json`,
  `.csv`, `.html`, `.xml` by Content-Type (checked in that order); else `.txt`. The WDFW
  creel page is archived as `.html`; ODFW Buoy 10 PDFs as `.pdf` and the ODFW index page
  (fetched in `plan()` to discover PDF links) under `odfw_buoy10/index_page/` (not in `raw_files`);
  `odfw_lcr_summary` likewise (PDFs `.pdf`, index page under `odfw_lcr_summary/index_page/`).
  Likewise the WDFW Sport Catch Report PDF is archived as `.pdf` under `wdfw_crc/sport_catch_report_pdf/`
  and its publication page (fetched in `plan()`) under `wdfw_crc/publication_page/` (not in `raw_files`).
- Written for every response with HTTP 200 or an allowed status (NDBC and CMOP 404s are archived too).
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
| `time_basis` | TEXT | NOT NULL | `instant_utc` / `utc_day` / `local_standard_day` / `local_day` / `local_stat_week` / `local_period` / `local_season` (§2.1) |
| `time_basis` | TEXT | NOT NULL | `instant_utc` / `utc_day` / `local_standard_day` / `local_day` / `local_stat_week` / `local_period` / `local_stat_month` / `local_month` (§2.1) |
| `variable` | TEXT | NOT NULL | canonical variable name (§3) |
| `aggregation` | TEXT | NOT NULL | e.g. `instantaneous`, `daily_mean` (§3) |
| `value` | REAL | yes | value in canonical `unit`; NULL = provider missing/blank |
| `unit` | TEXT | NOT NULL | canonical unit from `units.CANONICAL_UNITS` |
| `original_value` | TEXT | yes | provider's value text, verbatim |
| `original_unit` | TEXT | yes | provider's unit as written |
| `latitude`, `longitude` | REAL | yes | WGS84 decimal degrees (§2.2) |
| `vertical_datum` | TEXT | yes | `MLLW` for CO-OPS water level rows; otherwise NULL |
| `depth_m` | REAL | yes | `0.0` for OISST; CMOP nominal depth below surface (`depth2` cm ÷ 100); NWFSC haul bottom depth (`depth_hi_prec_m`); NULL elsewhere |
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
| `horizontal_datum` | TEXT | yes | `WGS84`; NULL for `wdfw_creel` (no coordinates) |
| `extra_json` | TEXT | yes | JSON: NCEI `elevation_m`; NDBC `coordinates_from`; OISST `grid`, `dataset`; WDFW `page` (ocean: `pages`); CMOP `network`, `erddap`; NWFSC `project`, `vessel`, `date`, `pass`, `leg`, `depth_m`, `performance`, `area_swept_ha`, `gear_start`, `gear_end` |
| `updated_at_utc` | TEXT | NOT NULL | last write |

**`raw_files`** — one row per fetched page (no primary key; re-fetches append rows).

| column | type | null? | meaning |
|---|---|---|---|
| `sha256` | TEXT | NOT NULL | body hash; joins to `observations.raw_sha256` |
| `source_id`, `dataset` | TEXT | NOT NULL | |
| `station_id` | TEXT | yes | |
| `request_url` | TEXT | NOT NULL | |
| `request_params_json` | TEXT | yes | sorted JSON of query params |
| `http_status` | INTEGER | NOT NULL | 200, or 404 for unpublished NDBC files / CMOP empty windows |
| `retrieved_at_utc` | TEXT | NOT NULL | |
| `archive_path` | TEXT | yes | path of the raw file |
| `bytes` | INTEGER | NOT NULL | |
| `run_id` | TEXT | NOT NULL | |
| `observations` | INTEGER | NOT NULL | rows parsed from this page |
| `note` | TEXT | yes | e.g. `provider reported no data: …`, `not published by NDBC (HTTP 404): …`, `provider reported no data for this window (HTTP 404 no matching results)` (CMOP), `page has no creel rows in this window …` (WDFW) |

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
| `schema_version` | TEXT | NOT NULL | code's `SCHEMA_VERSION` when the run started (now `1.3`) |

**`bathymetry_assets`** — catalog of bathymetry files (metadata only), written by
`bathymetry-catalog` (`ingest/bathymetry_catalog.py`). PK `asset_id`; `INSERT OR REPLACE` on each
refresh; assets that vanish upstream are kept (`retrieved_at_utc` = last seen). Runs log to
`ingest_runs` as `bathymetry_catalog:<provider>` (mode `catalog`; `observations` = assets) and
pages to `raw_files`.

| column | type | null? | meaning |
|---|---|---|---|
| `asset_id` | TEXT | PK | `usace_ehydro:<surveyjobidpk>` or `ncei_cudem19:<tile file stem>` |
| `provider` | TEXT | NOT NULL | `usace_ehydro` / `ncei_cudem` |
| `kind` | TEXT | NOT NULL | `survey` / `dem_tile` |
| `title` | TEXT | yes | eHydro `sdsfeaturename`; CUDEM descriptive title |
| `survey_date`, `survey_date_end` | TEXT | yes | `YYYY-MM-DD` (UTC date of eHydro epoch-ms start/end); NULL for tiles |
| `version` | TEXT | yes | CUDEM version from file name (`2024v1`); NULL for surveys |
| `district`, `channel_area`, `survey_type` | TEXT | yes | eHydro `usacedistrictcode`, `channelareaidfk`, `surveytype` (CS condition, PA pre-dredge, AD after-dredge, BD before-dredge, OT other) |
| `minlon`, `minlat`, `maxlon`, `maxlat` | REAL | yes | extent, decimal degrees. eHydro: from outline served in EPSG:4326, generalised ≤0.0001° (~10 m). CUDEM: NAD83 from the VRT (incl. half-pixel edge); NULL if the tile is not in the VRT — never derived from the name |
| `download_url` | TEXT | NOT NULL | survey ZIP or GeoTIFF |
| `bytes` | INTEGER | yes | CUDEM: S3 object size; eHydro: NULL (not published) |
| `horizontal_datum` | TEXT | yes | as stated by provider: eHydro `sourceprojection` from the index (CRS of the files in the ZIP; not changed by `fetch-asset`); CUDEM `NAD83` |
| `vertical_datum` | TEXT | yes | as written by the provider. CUDEM: `NAVD88 height` (metres) from the VRT. eHydro: NULL until the survey's metadata XML is read (`fetch-asset` or `bathymetry-datum`), then the text the survey's metadata XML states (e.g. `SD (Columbia River Datum: CRD)` for the two Nov 2026 CENWP surveys checked); stays NULL if the XML does not state one |
| `vertical_units` | TEXT | yes | eHydro only, read with the datum (e.g. `usSurveyFoot`); NULL otherwise. Added in schema 1.2 |
| `outline_json` | TEXT | yes | eHydro Esri polygon rings `[[[lon,lat],…],…]` (generalised); NULL for tiles |
| `source_record_json` | TEXT | yes | provider record verbatim (eHydro attributes; CUDEM S3 entry + VRT bounds) |
| `raw_sha256` | TEXT | yes | raw page the row came from (CUDEM: index page) |
| `retrieved_at_utc` | TEXT | NOT NULL | when that page was fetched |
| `datum_metadata_json` | TEXT | yes | eHydro only, set by `fetch-asset` or `bathymetry-datum` (schema 1.2): `rule`, `member` (ZIP member read), `selected_by` (`job_named_root_xml` / `sole_root_xml`), `member_bytes`, `member_sha256`, `read_at_utc`, and `extracted` (below) or `error` (why no datum was read). `fetch-asset` adds `zip_sha256`; `bathymetry-datum` adds `read_via` = `http_range`, `url`, `zip_bytes`, `range_requests`, `range_bytes` instead (it never sees the whole ZIP). Once set, catalog refreshes keep this column and the five datum columns |
| `datum_name` | TEXT | yes | eHydro only (schema 1.3): `MLLW`, `CRD`, `other` or `unknown` — the datum the abstract says the soundings are below. NULL = metadata XML not read. If the abstract names no datum the parser recognises, the survey's own `vertical_datum` value is classified instead and `datum_parsed_json.datum_name_source` says `elevationDatum` |
| `datum_parse_status` | TEXT | yes | eHydro only (schema 1.3): `exact`, `stated_with_issues`, `no_offset_stated`, `offset_unparsed`, `unparsed`, `no_note` (see below). NULL = metadata XML not read |
| `datum_parsed_json` | TEXT | yes | eHydro only (schema 1.3): the abstract's "Vertical Datum:" passage as fields (below). Stated values only; the passage itself stays verbatim in `datum_metadata_json.extracted.vertical_datum_note` |

eHydro datum read (`bathymetry_catalog.parse_ehydro_metadata`, run by `fetch-asset` after the
download is complete and size-checked). The XML read is the root-level ZIP member named
`<surveyjobidpk>.XML` (case-insensitive), else the only root-level `*.xml`, else none; files in
sub-folders (such as `<job>_tin/metadata.xml`, ArcGIS geoprocessing history) are never used.
The surveys are FGDC-STD-001-1998 records. Vertical datum and units come from FGDC
`spref/vertdef/depthsys` (`depthdn`/`depthdu`), else `altsys` (`altdatum`/`altunits`), else the
eHydro attribute domains `elevationDatum`/`elevationUOM` when each holds exactly one value; the
two CENWP surveys checked have no `vertdef` and use the attribute domains. `extracted` also keeps,
verbatim and NULL when absent: `vertical_datum_note` (the abstract's "Vertical Datum:" passage;
for CENWP it gives the CRD offset above NAVD 88 at named river miles), `horizontal_datum`
(`horizdn`), `ellipsoid`, `grid_system`, `grid_zone`, `map_projection`, `planar_units`,
`publication_date`, `time_period_date`, `survey_date_stamp`, `metadata_date`,
`metadata_standard(_version)`, `title`, and `attribute_ranges` (each range-domain attribute's
definition, min, max, unit). Cautions from the captured XML: `time_period_date` is `20140515`
in both 2026 surveys (template text; use `survey_date`); `Z_depth`, `Z_use` and
`surveyPointElev` all hold positive values (20.28–73.26 and 20.60–95.87 US survey ft), i.e.
depths below CRD, positive down, even for the field named "Elev". No conversion to NAVD88 or
MLLW is done: the offset varies by river mile and is only stated in the note.

**Stated datum and NAVD 88 offsets** (`ingest/vertical_datum.py`, schema 1.3). These depths are
survey soundings on the survey date; the surveys' own purpose line reads "Channel Depth Status,
not intended for Navigation". Nothing here is navigation advice, and no depth is ever converted.

`parse_vertical_datum_note` reads the passage with a fixed grammar: a sounding sentence
("Soundings are shown in feet and indicate depths below *datum*."), then one offset sentence
("*MLLW/CRD* is *N* feet *above/below* the North American Vertical Datum [of 1988] (NAVD 88
Geoid 09) at Columbia River Mile *M*", optionally followed by ", *N* feet *above/below* at
[Columbia] River Mile *M*" once or twice). `datum_parsed_json` holds:

| key | meaning |
|---|---|
| `datum_name`, `datum_text`, `sounding_units_text` | class, and the provider's words ("Columbia River Datum", "feet") |
| `offset_subject` | the datum the offset sentence is about (`MLLW` / `CRD` / `other`) |
| `reference_text`, `geoid` | as written, e.g. `the North American Vertical Datum of 1988 (NAVD 88 Geoid 09)`, `Geoid 09` |
| `offsets` | one entry per stated river mile: `value` (number, **no sign applied**), `value_text`, `unit` (the provider's word, `feet`; null if left out), `direction` (`above` / `below`, the provider's word), `river_mile`, `river_mile_text`, `text` (the fragment matched) |
| `parse_status`, `issues`, `parser_version`, `sign_convention`, `datum_name_source` | see below |

Sign convention, exactly as stated: `offset_subject` is `value` `unit` `direction` NAVD 88 at
`river_mile`. "CRD is 1.49 feet above … at Columbia River Mile 44.6" is stored as value 1.49,
unit feet, direction above, river mile 44.6.

| `parse_status` | meaning |
|---|---|
| `exact` | the whole passage matched; every point has value, unit, direction and river mile; one direction; the offset sentence is about the sounding datum; `vertical_datum` names the same datum |
| `stated_with_issues` | the whole passage matched and the points are stored as stated, but `issues` lists `unit_missing` ("CRD is 0.82 above …"), `direction_mixed` ("… 1.15 feet above … River Mile 28.9, 1.30 feet below at River Mile 32.2"), `offset_subject_differs_from_sounding_datum` ("depths below Mean Lower Low Water. CRD is 1.40 feet above …") and/or `attribute_datum_differs` |
| `no_offset_stated` | sounding sentence only |
| `offset_unparsed` | sounding sentence read; what follows is not covered by the grammar, so no number is extracted |
| `unparsed` | a passage exists but does not start with the sounding sentence |
| `no_note` | the abstract has no "Vertical Datum:" passage |

What is never done: no interpolation between river miles, no value carried from one survey to
another, no default, no correction of what looks like a provider slip (the "below" at river mile
32.2 and the missing "feet" are kept and flagged, not fixed). The stated river miles are the
provider's reference points. The text does not say the survey lies at or between them: every
lower-estuary reach from the entrance to Upper Sands (`CL_00_*` to `CL_04_USN`) quotes river mile
2.0. So a stated offset is a fact about that river mile, not a correction for each sounding.

Wordings found in 202 abstracts read on 2026-12-21: for each survey-name prefix in the estuary
box (`CL_05_TNG_`, `CL_05_TNGX`, `CP_05_TNG_` …) the newest and the earliest survey, for `CL_*`
also the one nearest June 2018, plus the earliest `CENWP_DIS_*` survey per reach. Survey dates
run from 1981-10-21 to 2026-11-24. Within the sample, every survey of a reach carries the same
passage, old or new (48 reaches, one wording each):

| wording (N = a number) | surveys | status |
|---|---:|---|
| depths below Mean Lower Low Water. MLLW is N feet below … (NAVD 88 Geoid 09) at Columbia River Mile N. | 101 | `exact` |
| depths below Columbia River Datum. CRD is N feet above … at Columbia River Mile N, N feet above at River Mile N. | 36 | `exact` |
| … CRD is N feet above … at Columbia River Mile N. | 20 | `exact` |
| … CRD is N feet above … at Columbia River Mile N, N feet above at River Mile N, N feet above at River Mile N. | 20 | `exact` |
| … CRD is N above … at Columbia River Mile N, N feet above at Columbia River Mile N. (Miller Sands, `*_06_MLN*`) | 10 | `stated_with_issues` (`unit_missing`) |
| … CRD is N feet above … at Columbia River Mile N, N feet below at River Mile N.. (Brookfield-Welch Island, `*_08_BKW*`) | 10 | `stated_with_issues` (`direction_mixed`) |
| two river miles, ending ".." (Elochoman Slough, `CM_13_ELO`) | 2 | `exact` |
| three river miles, ending ".." (Skamokawa Creek, `CM_15_SKC`) | 2 | `exact` |
| depths below Mean Lower Low Water. CRD is N feet above … (`CM_14_CC1_20170210_CS`) | 1 | `stated_with_issues` (`offset_subject_differs_from_sounding_datum`) |

So 181 of the 202 are `exact`, 21 `stated_with_issues`, none unparsed. In this sample every reach
whose stated river mile is 17.5 or less (through Tongue Point, `*_05_TNG`, and Cathlamet Bay,
`CM_11_CBY`) says its soundings are below MLLW, and every reach whose stated river mile is 23.3
or more (from Miller Sands, `*_06_MLN`) says Columbia River Datum, except `CM_14_CC1` (river mile
36.6), whose passage says MLLW and then gives a CRD offset. No reach states a river mile between
17.5 and 23.3. Two real abstracts from outside the
box are kept as fixtures because the grammar must not read them: Coos Bay (`CB_07_CB7`,
"MLLW is 1.07 feet below … at Coos Bay City, 1.11 feet at Coos Bay Corps Dock …" →
`offset_unparsed`) and Grays Harbor, Seattle District (`GH_04_CHR`, "Vertical Datum: Mean Lower
Low Water (MLLW) 1983-2001." → `unparsed`). A Willamette survey ("at Willamette River Mile 9.7")
is also left `offset_unparsed`: the grammar accepts Columbia river miles only.

Derived view `bathymetry_navd88_offsets_exact` (rebuilt by `ensure_table`; stores nothing): one
row per stated river mile of each survey whose `datum_parse_status` is `exact` and whose unit is
feet — `asset_id`, `channel_area`, `survey_date`, `datum_name`, `river_mile`, `offset_stated`,
`offset_unit`, `direction`, `reference_text`, and `datum_height_above_navd88_ft` (the stated
value, negative where the provider wrote "below"). It is the height of the sounding datum at that
river mile as the provider states it. It is not a height at the survey's position, and turning a
sounding into a NAVD 88 elevation still needs a decision this code does not make (which river
mile applies to a sounding). `stated_with_issues` surveys are not in the view.

Reading the datum without the ZIP: `python -m estuary_intelligence.ingest bathymetry-datum
[--limit N] [--since YYYY-MM-DD] [--asset-id ID] [--redo] [--pause S] [--summary-only]` reads the
metadata XML of catalogued surveys not yet read, newest first (default 25 per run; `--limit 0` =
no bound), with one HEAD and one to four HTTP Range requests per survey (about 70 KB; the ZIPs
are 2–100 MB). The XML is saved unchanged under `data/raw/bathymetry_catalog/usace_ehydro_metadata/`
and the run is logged as `bathymetry_catalog:usace_ehydro_datum`. A server that does not honour
Range is recorded as an error and the survey stays unread; it never falls back to a full
download. The command ends by printing counts by `datum_name` and `datum_parse_status`
(`not_read` = XML not asked for yet; `no_usable_xml` = the ZIP held no metadata XML that could be
parsed, recorded with its `error`). A network or Range failure leaves the survey `not_read`.

Live run of 2026-12-21 (20:43–20:50 UTC, from a workstation into a scratch store): the catalog
listed 3,691 eHydro surveys in the estuary box; `bathymetry-datum --since 2026-01-01 --limit 0`
selected the 236 surveys dated 2026-01-05 to 2026-11-24 and read 235 (1,161 requests, 16.8 MB in
all). One, `CL_13_EUR_20260924_CS`, is listed in the index but its ZIP address answered HTTP 404
and stays `not_read`. Of the 235: `datum_name` CRD 142, MLLW 93; `datum_parse_status` `exact`
206 (CRD 113, MLLW 93), `stated_with_issues` 29 (`unit_missing` 15, `direction_mixed` 14), none
unparsed. The view held 316 stated river-mile rows for the 206 exact surveys. The other 3,455
surveys (1981–2025) were not read in that run and are `not_read`, which is not a statement about
their datum; the 202-abstract sample above is the only evidence for those years.

Point lookup: `bathymetry_catalog.assets_covering(store, lat, lon, kind=None, exact=True)` —
bbox filter, then point-in-polygon on survey outlines; newest first. Download one file:
`python -m estuary_intelligence.ingest fetch-asset <asset_id> [--dest DIR]` (streamed, SHA-256
and size checked, `.meta.json` beside it; default `data/raw/bathymetry/`; nothing extracted to
disk; for eHydro ZIPs the datum is read as above and also written to `.meta.json`).

### 1.2b Schema version and derived views

- `schema_info` (key, value) holds `schema_version` (now **1.3**; 1.1 → 1.2 adds
  `bathymetry_assets.vertical_units` and `.datum_metadata_json`, via a guarded `ALTER TABLE`;
  1.2 → 1.3 adds `.datum_name`, `.datum_parse_status` and `.datum_parsed_json` the same way and
  fills them for surveys whose XML was already read, from the text stored in
  `datum_metadata_json`, without fetching anything or changing any other column). Opening a store runs each
  `MIGRATIONS` step from the stored version up to the code's version; a store made before
  versioning existed is treated as 1.0. A store whose version is newer than the code is refused,
  so older code never writes to it. Bump `SCHEMA_VERSION` with a `MIGRATIONS` entry whenever a
  table changes.
- Views are rebuilt on every open and never change stored values:
  - `observations_screened`: every observation plus `screen_flag` (see §2.4).
  - `nwfsc_dungeness_per_tow`: one row per in-box NWFSC survey tow (`trawl_id`, `tow_date`,
    `latitude`, `longitude`, `depth_m`, `performance`) with Dungeness `crab_count`,
    `crab_weight_kg`, `crab_cpue_kg_per_ha` as published, and `catch_status`: `caught`,
    `zero_inferred` (no catch row for the tow although catch rows exist for that year, so the
    survey recorded no Dungeness) or `unknown` (no catch data for that year in the store). The
    `*_filled` columns equal the published value, 0 for `zero_inferred`, and NULL for `unknown`
    or for a published blank (a weight-only record keeps a NULL count). Use the `_filled`
    columns for CPUE averages that need zero tows; the zeros are inferred, not published.

### 1.3 Upsert / replace semantics

- Observations are written with `INSERT OR REPLACE`: for the same key, the **latest ingest wins**
  and the whole row (value, flags, `raw_sha256`, `run_id`) is replaced. A later NULL replaces an
  earlier value. Rows the provider no longer returns are never deleted.
- Each date chunk (`max_chunk_days`: CO-OPS 30, USGS 30, CMOP 31, OISST 92, NDBC/NCEI/WDFW creel/NWFSC/ODFW (both) 366, WDFW ocean 7320 — both of its pages hold every season, ODFW halibut 36600 — one page per season, so the index is fetched once per run)
  commits on success; a failure rolls back the current
  chunk only. Re-running the same command is safe and resumes an interrupted backfill.
- **Provisional → approved:** `update` re-reads from (newest stored date for the source −
  `update_overlap_days`) to today (UTC): CO-OPS 3 d, USGS 7 d, NDBC 2 d, NCEI 10 d, OISST 14 d,
  WDFW creel 14 d, WDFW ocean 28 d, CMOP 3 d, ODFW Buoy 10 21 d, NWFSC 366 d (survey years are published after the season),
  ODFW LCR summary 366 d (one PDF per finished year; `plan` selects PDFs by calendar year, so an update re-reads the latest linked year),
  ODFW halibut 90 d (season pages are revised in season and after it — 2016's was last updated Feb 2017; `plan` selects pages by season year, so an update re-reads every season the window touches).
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
| `local_day` | **a date label** as above, but the day is a local civil calendar day (America/Los_Angeles, daylight time observed) | WDFW creel sample date; NWFSC trawl haul date (API `datetime_utc_iso` is date-only; tow clock times `sampling_start/end_hhmmss` have no stated zone and go in `qualifier`) |
| `local_stat_week` | **a date label**: first local calendar date of a WDFW statistical week (Mon–Sun) or of the open days of it; the period's first/last dates are in `qualifier` as `stat_week=NN; period=YYYY-MM-DD/YYYY-MM-DD` | WDFW ocean quota report |
| `local_period` | **a date label**: first local calendar day of a printed period (a month, part-month or listed days, e.g. "May 2,3,9 & 16-31"); the value is a total over that period. First/last printed day in `qualifier` as `period=YYYY-MM-DD/YYYY-MM-DD`; the span may include closed days | ODFW LCR summary mainstem rows; `odfw_halibut` rows spanning weeks ("19-23", "26+", two-week Washington cells; `weeks=…; period=…; dates=<printed>`) |
| `local_season` | **a year label** `YYYY-01-01T00:00:00Z`: the value is a season total for that year's fishery, not a Jan 1 value. Season dates are in `qualifier` (`season_printed=…`) only where the PDF prints them on the row | ODFW LCR summary Buoy 10 rows; `odfw_halibut` South Coast season lines and nearshore rows printed only with a start date (`start=…`) |
| `local_stat_week` | **a date label**: first local calendar date of a WDFW statistical week (Mon–Sun) or of the open days of it; the period's first/last dates are in `qualifier` as `stat_week=NN; period=YYYY-MM-DD/YYYY-MM-DD` (`wdfw_crc`: the report prints no week number, so `period=…; week_ending=YYYY-MM-DD`) | WDFW ocean quota report; `wdfw_crc` Area 1 weekly tables ("Week Ending" a Sunday); `odfw_halibut` weeks (ODFW week number, the printed open days in `dates=`; checked to fall in one Mon–Sun week) |
| `local_period` | **a date label**: first local calendar date of a multi-day period the agency printed as one row that is not a single statistical week or month (e.g. "Sep 28-Oct 31"); `period=YYYY-MM-DD/YYYY-MM-DD` in `qualifier` | `wdfw_crc` Buoy 10 weekly table's last row |
| `local_stat_month` | **a date label**: the 1st of the month whose name the agency printed, but the value covers the WDFW **statistical** month — whole Mon–Sun statistical weeks approximating that calendar month; the exact boundaries are not printed, so do not treat it as the calendar month | `wdfw_crc` freshwater salmon by month (Table 23 in 2020) |
| `local_month` | **a date label**: the 1st of the local calendar month the value covers | `wdfw_crc` sturgeon and steelhead by month (report Methods: calendar months) |

CMOP SATURN uses `instant_utc` (ERDDAP `time`, UTC). Do not join `local_standard_day` / `local_day` rows to instants by timestamp arithmetic; compare dates.

### 2.2 Coordinates (WGS84 decimal degrees, negative = west)

| source | origin of lat/lon |
|---|---|
| noaa_coops | response `metadata.lat/lon`; `predictions` responses carry none, so coordinates cached from an earlier response for that station in the same process are used (else NULL) |
| usgs_waterdata | GeoJSON `geometry` Point of each feature |
| ndbc | constants in `ndbc.py` taken from NDBC `activestations.xml` |
| ncei_ghcnd | record `LATITUDE`/`LONGITUDE` |
| erddap_oisst | grid cell centre from the CSV |
| wdfw_creel | none — page gives no coordinates; lat/lon NULL |
| odfw_buoy10 | none — PDFs give no coordinates; lat/lon NULL |
| odfw_lcr_summary | none — fishery areas, not points; lat/lon NULL |
| wdfw_ocean_creel | none — a management area, not a point; lat/lon NULL |
| wdfw_crc | none — WDFW catch areas / river sections, not points; lat/lon NULL |
| odfw_halibut | none — ports and states of landing, not fishing locations; the pages give no coordinates, so lat/lon NULL (none are looked up) |
| cmop_saturn | ERDDAP `latitude`/`longitude` per row (nominal station position); `stations` uses the first row's position, else the constants in `cmop_saturn.py` |
| nwfsc_trawl | haul `latitude_dd`/`longitude_dd`; catch rows take the position of their haul (joined on `trawl_id`) |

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
| precipitation | mm | salinity | PSU |
| dissolved_oxygen | mg/L | dissolved_oxygen_saturation | % |
| boats_sampled, anglers_sampled, chinook_kept, coho_kept | count | | |
| current_velocity_major_predicted | m/s | | |
| bottom_temperature | degC | bottom_salinity | PSU |
| bottom_dissolved_oxygen | mg/L | dungeness_crab_count | count |
| dungeness_crab_weight | kg | dungeness_crab_cpue | kg/ha |
| est_* and sampled_*/reported_* (ODFW Buoy 10 and LCR summary, §3) | count | days_open_chinook | d |
| boats_sampled, anglers_sampled, chinook_kept, coho_kept | count | anglers, chinook_landed, coho_landed, pink_landed, chinook_landed_cumulative, coho_landed_cumulative | count |
| est_halibut_landed_net_weight | kg | | |

Conversions applied: `ft^3/s`/`ft3/s` → m3/s × 0.028316846592 (exact, from 1 ft = 0.3048 m);
`ft` → m × 0.3048; `degF` → degC (v − 32) × 5/9; `_FNU` → FNU (identity, USGS label);
`ml/L` → mg/L × 1.42905 (dissolved O2; 31.9988 g/mol ÷ 22.3916 L/mol, ideal gas at STP);
`lb` → kg × 0.45359237 (exact, international avoirdupois pound; ODFW halibut pounds net weight).
Aliases treated as identical: `deg C`/`C`→degC, `mb`→hPa, `sec`→s, `degT`→deg_true. CMOP ERDDAP
units are mapped before conversion: `degree_C`→degC, `1`→PSU (practical salinity, numerically
identical), `ml/l`→ml/L, `percent`→%; `original_unit` keeps the ERDDAP text.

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
| wdfw_creel | see below | the row's Comments / Retention-allowed text; for `asterisk_footnote` the year's `*` footnote is appended (`; `) |
| nwfsc_trawl | haul `performance` (`Satisfactory` / `Unsatisfactory`); nothing filtered | `sampling_start_hhmmss=…;sampling_end_hhmmss=…;station_invalid=…` |
| odfw_lcr_summary | `closed` (cell "Closed" → NULL); `not_reported` (cell "-" → NULL); `blank` (no Days-for-Chinook cell → NULL); `preliminary` (row labelled "(Prelim)": Washington Buoy 10 2014; a `closed`/`not_reported` cell keeps that flag); NULL otherwise. Never 0 for Closed/- | `<year> <layout>; row=<row label as printed>` (Buoy 10, plus `; season_printed=…` when printed); mainstem `<year> <layout>; period=first/last; row=…` |
| odfw_buoy10 | `blank` (day row printed with no numbers → NULL); `zero_effort` (boats and anglers/trips both 0: effort zeros kept, catch columns NULL with original "0" — no effort is not zero catch); NULL otherwise | `<year> <layout>` (`catch_summary` or `sample_summary`) |
| wdfw_crc | `blank` → value NULL, `original_value` "" for every printed cell left blank (including species blank all season and weeks printed with no numbers); never 0. NULL otherwise | `report=YYYY; table=N` plus `period=…; week_ending=…` (weekly), `period=…` (`local_period` row), `stat_month=Mon; license_year=YYYY-YYYY; crc=NNN` (salmon monthly), `license_year=…` (sturgeon), `license_year=…; crc=NNN` (steelhead) |
| wdfw_ocean_creel | NULL for a plain count; `missing` (blank), `not_reported` (`-`/`—`), `fishery_closed` ("closed") → value NULL, never 0; `zero_effort` on weekly rows whose counts are all literal 0 (0 kept) | `stat_week=NN; period=start/end`; cumulative rows also get the area section's `*` footnotes (e.g. non-retention mortality assessed to the guideline) |
| odfw_halibut | NULL for a plain number; `missing` (blank), `not_sampled` ("." — the 2006 page's legend: "no sampling conducted for this fishery"), `not_reported` ("-"), `not_yet_estimated` ("TBD"), `not_available` ("NA") → value NULL, never 0; `footnote` (number printed with "*", value kept); `row_total_mismatch` / `table_total_mismatch` (a listed misprint: the printed row or table total disagrees with the stored values, which are kept as printed); `erratum_corrected` (a stored cell read through a listed `replace` erratum; none on the 2026-12-20 pages) | `stat_week=NN; period=first/last; dates=<printed>` or `weeks=…; period=…; dates=…` or `start=…; dates=…`, then `table=<printed label>`; plus `footnote=…`, `printed_row_total=…`, `printed_table_total=…` where they apply; South Coast lines `line=<printed line>` (`through=…` when printed) |
| cmop_saturn | `<var>_qc` byte, raw text (NULL if blank): 0 no_qc_performed, 1 good_data, 2 probably_good_data, 3 value_changed, 4 bad_data_that_are_potentially_useful, 5 bad_data, 6 not_used, 7 not_used, 8 interpolated_value, 9 missing_value. Nothing is filtered on it | NULL |

`wdfw_creel` `quality_flag` (missing is never treated as zero):

| flag | meaning | value |
|---|---|---|
| `not_sampled` | comment says no/not sampled, or the cell reads "No sample"/"Not sampled" | NULL for every variable in the row, even where WDFW typed 0 |
| `fishery_closed` | comment starts with "Closed" | NULL for every variable in the row |
| `retention_closed` | cell reads "CLOSED"/"Retention closed" | NULL |
| `missing` | blank, `—` or `-` cell | NULL |
| `zero_effort` | all four counts are literal 0 with no explanatory comment | 0 kept |
| `asterisk_footnote` | count written `2*` / `*1` | number kept |
| NULL | plain integer count | count |

## 3. Variable vocabulary

| variable | unit | aggregations | sources | notes |
|---|---|---|---|---|
| water_level | m | instantaneous | noaa_coops 9439040 | 6-min observed; `vertical_datum`=MLLW |
| water_level_predicted | m | instantaneous | noaa_coops 9439040 | harmonic tide prediction, 6-min; MLLW |
| gage_height | m | instantaneous | usgs 14246900 | from ft; relative to USGS gage datum (`vertical_datum` NULL), not MLLW |
| discharge | m3/s | instantaneous, daily_mean | usgs 14246900, 14144700, 14105700 | Port Westward (14246900) and Vancouver (14144700) are tidal: instantaneous discharge goes **negative on flood tide** — a real tidal reversal, not an error. Use `discharge_tidally_filtered` for net flow |
| discharge_tidally_filtered | m3/s | instantaneous, daily_mean | usgs 14246900 | USGS parameter 72137, tide-filtered net flow |
| turbidity | FNU | instantaneous | usgs 14246900 | |
| current_velocity_major_predicted | m/s | event_max_flood, event_max_ebb, event_slack | noaa_currents | **prediction**, not a measurement. Along the principal axis, positive on flood, negative on ebb (from cm/s ÷ 100). `depth_m` = prediction bin depth; `qualifier` JSON holds bin and mean flood/ebb directions (deg true). Plausible range ±5 m/s |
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
| water_temperature | degC | instantaneous | cmop_saturn (CT `temperature`) | also listed above for CO-OPS/USGS |
| salinity | PSU | instantaneous | cmop_saturn (CT `salinity`) | practical salinity |
| dissolved_oxygen | mg/L | instantaneous | cmop_saturn (Oxygen `oxygen`) | from ml/L × 1.42905; `original_value` keeps ml/l |
| dissolved_oxygen_saturation | % | instantaneous | cmop_saturn (Oxygen `oxygensat`) | percent saturation |
| boats_sampled | count | daily_count | wdfw_creel | boats interviewed by WDFW samplers that day — a sample count, not a fishery-wide estimate |
| anglers_sampled | count | daily_count | wdfw_creel | anglers interviewed |
| chinook_kept | count | daily_count | wdfw_creel | Chinook kept by sampled anglers; released fish not reported |
| coho_kept | count | daily_count | wdfw_creel | coho kept by sampled anglers |
| bottom_temperature | degC | haul_derived | nwfsc_trawl (`temperature_at_gear_c_der`) | near-bottom, at the trawl gear; NWFSC-derived per tow |
| bottom_salinity | PSU | haul_derived | nwfsc_trawl (`salinity_at_gear_psu_der`) | |
| bottom_dissolved_oxygen | mg/L | haul_derived | nwfsc_trawl (`o2_at_gear_ml_per_l_der`) | from ml/L × 1.42905 |
| dungeness_crab_count | count | haul_total | nwfsc_trawl catch (`total_catch_numbers`) | NULL when blank (weight-only record). **No row ≠ zero:** catch_fact lists positive catches only; derive zeros from `haul` rows yourself |
| dungeness_crab_weight | kg | haul_total | nwfsc_trawl catch (`total_catch_wt_kg`) | |
| dungeness_crab_cpue | kg/ha | haul_derived | nwfsc_trawl catch (`cpue_kg_per_ha_der`) | catch weight per hectare swept, NWFSC-derived |
| est_boats, est_angler_trips | count | daily_estimate | odfw_buoy10 (2023, 2025, 2026) | ODFW fishery-wide **estimates** of boats and angler trips. Boats are rounded per day, so they may not sum exactly to ODFW's weekly totals |
| est_{chinook,coho,steelhead,total}_retained | count | daily_estimate | odfw_buoy10 (2023, 2025, 2026) | estimated retained (kept) catch |
| est_{chinook,coho,steelhead}_released | count | daily_estimate | odfw_buoy10 (2023, 2025, 2026) | estimated released catch. Encounters = retained + released; ODFW encounter CPUE ≠ WDFW retained-per-sampled-angler — never pool with `wdfw_creel` |
| sampled_boats, sampled_anglers | count | daily_sample_count | odfw_buoy10 (2024 only) | boats/anglers sampled by ODFW (2024 PDF is a sample summary, not estimates) |
| sampled_{chinook,coho,steelhead,total}_kept | count | daily_sample_count | odfw_buoy10 (2024) | kept fish counted in the ODFW sample |
| reported_{chinook,coho,steelhead}_released | count | daily_sample_count | odfw_buoy10 (2024) | released fish reported by sampled anglers |

ODFW per-angler rate columns are derived (retained ÷ trips/anglers) and not stored. Weekly
`Total` and season `Grand Total` rows are not stored; the parser checks every stored count column
sums exactly to them (estimated boats: within 0.5 per day) and raises otherwise. The season-only
"Clatsop Spit" shore line and "Combined Grand Total" have no daily rows and are only reported in
the run note; the PDF itself is archived.

`odfw_lcr_summary` (season / period totals; aggregation `season_total` for Buoy 10 rows,
`period_total` for mainstem rows). The PDFs never say "estimate", but every figure is a
fishery-wide total (Oregon Buoy 10 2022: 60,041 angler trips; ODFW's 2023 Buoy 10 summary prints
56,648 "Est. Angler Trips"), so the `est_` names are used; names shared with `odfw_buoy10` mean the
same quantity at a coarser resolution:

| variable | unit | aggregations | sources | notes |
|---|---|---|---|---|
| est_angler_trips | count | season_total, period_total | odfw_lcr_summary (all years) | "Salmonid Anglers" (2011 labels the figure "salmonid angler trips") |
| est_adult_chinook_retained, est_adult_chinook_released | count | season_total, period_total | odfw_lcr_summary | "Adult Chin. Kept / Rel'd". Not the same as `est_chinook_*` (odfw_buoy10, Chinook not split by age) |
| est_jack_chinook_retained | count | season_total, period_total | odfw_lcr_summary | "Jack Chin. Kept"; Buoy 10 rows are 0 or Closed every year |
| est_jack_chinook_released | count | season_total, period_total | odfw_lcr_summary (2016–2022) | "Jack Chin. Rel." |
| est_steelhead_retained, est_steelhead_released | count | season_total, period_total | odfw_lcr_summary | "Sthd Kept / Rel'd" (2017: "Total Sthd") |
| est_steelhead_{unclipped,clipped,unknown_origin}_released | count | season_total, period_total | odfw_lcr_summary (2017 only) | released steelhead by clip status; checked to add up to est_steelhead_released |
| est_sockeye_retained, est_sockeye_released | count | season_total, period_total | odfw_lcr_summary | |
| est_adult_coho_retained, est_adult_coho_released | count | season_total, period_total | odfw_lcr_summary (all years but 2011) | "Adult Coho Kept / Rel." (2008/2009/2012 print "Adult"/"Ad." above the coho columns) |
| est_coho_retained, est_coho_released | count | season_total, period_total | odfw_lcr_summary (2011) | 2011 header says only "Coho Kept / Rel." (not split by age), as in odfw_buoy10 |
| est_jack_coho_retained | count | season_total, period_total | odfw_lcr_summary (2010, 2013–2022) | "Coho Jx. Kept" / "Jack Coho Kept". 2012's "Coho Jacks" column does not say kept or released and is not stored |
| est_jack_coho_released | count | season_total, period_total | odfw_lcr_summary (2016–2022) | |
| days_open_chinook | d | season_total, period_total | odfw_lcr_summary (2014–2016, 2018–2022) | "# Days (open) for Chinook" as printed; NULL (`blank`) where the cell is empty. Not checked on Buoy 10 rows (ODFW's Buoy 10 total sometimes adds the states' days, sometimes not) |

Not stored: the derived CPUE columns (2021–2022), group totals (spring/summer/fall), cross
totals, and the Buoy 10 Total when the Oregon and Washington rows are printed. All are used to
check the parse (§4 notes). Plausible ranges (screened view): `est_angler_trips` 0–1,000,000, the
other LCR catch variables (and the shared `est_steelhead_*`, `est_coho_*`) 0–500,000,
`days_open_chinook` 0–366; these also screen the matching `odfw_buoy10` rows.
| est_{chinook,coho,pink,sockeye,chum}_retained, est_salmon_retained, est_angler_trips | count | stat_week_estimate / period_estimate | wdfw_crc (Area 1 ocean and Buoy 10 weekly tables) | WDFW harvest (kept-fish) **estimates** from creel surveys, by species; `est_salmon_retained` is the printed "Total Salmon" (salmon only, no steelhead — unlike ODFW's `est_total_retained`). Salmon-per-trip is derived and only checked |
| est_{chinook,coho,pink,sockeye,chum}_retained, est_jack_chinook_retained, est_jack_coho_retained | count | stat_month_estimate | wdfw_crc (freshwater salmon by month, CRC 519 Buoy 10 and 521 Columbia below Bonneville) | WDFW harvest estimates per statistical month (creel-based for the Columbia below Bonneville per the report). Jacks are separate rows; adult Chinook/Coho exclude jacks. Block and row totals are checked, not stored |
| est_white_sturgeon_retained, est_green_sturgeon_retained | count | calendar_month_estimate | wdfw_crc (sturgeon by area and month) | WDFW sport sturgeon harvest estimates (creel-based for the lower Columbia up to McNary Dam, catch record cards elsewhere). Green retention is prohibited; no Green rows in 2020 |
| est_summer_steelhead_retained, est_winter_steelhead_retained | count | calendar_month_estimate | wdfw_crc (steelhead by area and month, Columbia R. Mainstem sections) | WDFW steelhead harvest estimates from catch record cards, by run as printed ("S" May–Oct, "W" Nov–Apr; above Bonneville all "S") |
| anglers | count | stat_week_total | wdfw_ocean_creel | "Number of anglers" in the week; WDFW's catch-per-angler-trip column divides by it, so it counts angler trips |
| chinook_landed, coho_landed, pink_landed | count | stat_week_total | wdfw_ocean_creel | "Number of Chinook/coho", "Pink Catch" — landed catch WDFW tallies against quotas. The page does not say sampled vs expanded estimate; treat as WDFW's in-season quota figures. Pink absent 2016–2018 |
| chinook_landed_cumulative, coho_landed_cumulative | count | season_cumulative | wdfw_ocean_creel | season total through the period's end, as WDFW printed it (may include non-retention mortality — see qualifier) |
| est_halibut_landed_net_weight | kg | stat_week_total / period_total / season_total | odfw_halibut | ODFW ORBS sport Pacific halibut landings **estimates** (the index's "Estimate Methods": weekly, per port, boat and trip type, expanded from dockside samples) in pounds **net weight** (headed and gutted), converted ×0.45359237; `original_value` keeps the printed pounds. One row per port or state column per printed week or period; row and table totals, quotas, remaining and percent rows are not stored (totals are checked). Dataset = fishery (§4). Fish counts and angler trips are not printed on these pages. Plausible range 0–50,000 kg (largest printed weekly port value 2005–2026: 42,040 lb ≈ 19,069 kg) |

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
| noaa_currents | currents_predictions | PCT1106 … PCT1251 (19) | CO-OPS current-prediction stations, Sand Island Tower to Walker Island; names and coordinates in `noaa_currents.STATIONS` (from CO-OPS mdapi) | current_velocity_major_predicted | one row per flood/ebb/slack event |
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
| wdfw_creel | buoy10_creel | `buoy10` | Buoy 10 salmon fishery, WDFW creel (single page, 2014–current, https://wdfw.wa.gov/fishing/reports/creel/buoy10) | boats_sampled, anglers_sampled, chinook_kept, coho_kept | daily in season (Aug–Oct) |
| wdfw_creel | buoy10_creel | `buoy10_private`, `buoy10_charter`, `buoy10_jetty` | same, days split by stratum (from comment); strata not summed | same | same |
| odfw_buoy10 | buoy10_summary | `buoy10_odfw` | Buoy 10 salmon fishery, ODFW Oregon summary (one PDF per season, linked from the ODFW Columbia sport-fishery page) | est_* (2023, 2025, 2026) or sampled_*/reported_* (2024) | daily in season (~Jul 31–Nov 2) |
| odfw_lcr_summary | lcr_season_summary | `buoy10_oregon`, `buoy10_washington` | Buoy 10 fishery by state, from the ODFW lower Columbia season summary (one single-page PDF per year, 2008–2009 and 2013–2022) | est_*, days_open_chinook | one season total per year |
| odfw_lcr_summary | lcr_season_summary | `buoy10_both_states` | Buoy 10 fishery, both states (2010–2012: only a combined row is printed) | est_* | one season total per year |
| odfw_lcr_summary | lcr_season_summary | `lcr_mainstem` | Lower Columbia mainstem below Bonneville Dam, both states (area per row in `qualifier`; Feb rows 2014+ cover Buoy 10 to I-5) | est_*, days_open_chinook | monthly / part-month periods, Feb–Oct |
| wdfw_ocean_creel | ocean_salmon_quota_report | `ocean_ma1_columbia` | Columbia River Area incl. Oregon (Leadbetter Pt WA – Cape Falcon OR), from https://wdfw.wa.gov/fishing/reports/creel/ocean (current season) and its linked `/archives` page (2016–previous season) | anglers, chinook/coho/pink_landed, *_cumulative | weekly in season (late Jun–Sep) |

`wdfw_crc` (WDFW Washington State Sport Catch Report PDF, discovered from https://wdfw.wa.gov/publications/02326 — the 2020 report, license year Apr 2020–Mar 2021; other years' publication pages not yet verified). No coordinates. Station ids are WDFW catch areas, shared across species where the area is the same:

| station_id | name | datasets |
|---|---|---|
| marine_area_1_ocean | WDFW Marine Area 1 (Ilwaco): ocean west of the Buoy 10 line, north to Leadbetter Point | salmon_area1_weekly |
| columbia_r_01_buoy10 | Buoy 10 line to Rocky Pt.–Tongue Pt. line (salmon CRC 519, "Area 1A"; steelhead section Columbia R 01, CRC 519) | salmon_area1_weekly, freshwater_salmon_monthly, steelhead_monthly |
| columbia_below_bonneville | "Columbia - below Bonneville" as printed (salmon CRC 521; Buoy 10 reported separately) | freshwater_salmon_monthly |
| columbia_r_02 … columbia_r_16 | "Columbia R NN: …" sections as printed (02 Tongue Pt./Rocky Pt.–Longview Br., 03 Longview–I-5 Br., 04 I-5 Br.–Bonneville Dam, …). Note steelhead CRC 521 is section 02, not the salmon CRC 521 area | sturgeon_monthly, steelhead_monthly |
| cowlitz_r_below_mayfield_dam | Cowlitz R. below Mayfield Dam (sturgeon row) | sturgeon_monthly |

Cadence: weekly in season (Area 1 ocean late Jun–Jul, Buoy 10 Aug–Oct) and monthly over the April–March license year; one report a year, published ~2 years later (2020 report: July 2022).

`cmop_saturn` (ERDDAP `https://critfcweb.ohsu.edu/erddap`); dataset = ERDDAP id `<station>_<depth cm>_<sensor>_<CT|Oxygen>`. CT → water_temperature, salinity; Oxygen → dissolved_oxygen, dissolved_oxygen_saturation. Cadence as delivered (CT ~2 min, some 15 s; oxygen ~5–30 min); windows before the listed start are skipped.

| station_id | name (nominal lat, lon) | datasets (start) |
|---|---|---|
| saturn02 | Offshore Buoy (SATURN-02) (46.17345, −124.12717) | saturn02_100_P_CT (2016-05-27), saturn02_100_P_Oxygen (2017-05-30) |
| saturn03 | Saturn Estuary Station 03 (46.19973, −123.94001) | saturn03_240_A_CT, saturn03_1300_R_CT (2020-10-01); saturn03_240_A_Oxygen, saturn03_1300_R_Oxygen (2016-01-01) |
| saturn04 | Mott Basin (SATURN-04) (46.20361, −123.75857) | saturn04_30_B_CT (2020-10-01), saturn04_30_F_Oxygen (2009-09-24) |
| saturn07 | SATURN-07 (46.286, −124.01513) | saturn07_100_F_CT, saturn07_100_F_Oxygen (2022-01-01) |
| saturn09 | SATURN-09 (46.1765, −123.86927) | saturn09_50_F_CT, saturn09_50_F_Oxygen (2020-12-10) |

`nwfsc_trawl` (`https://www.webapps.nwfsc.noaa.gov/trips/api/v1/source`): one station per tow,
`station_id` = `trawl_id`, name `<vessel> <date> tow <n>`. Datasets `haul` (bottom_temperature,
bottom_salinity, bottom_dissolved_oxygen) and `catch` (dungeness_crab_count/_weight/_cpue). Only
project "Groundfish Slope and Shelf Combination Survey" (WCGBTS) hauls inside `nwfsc_trawl.BOX`
(lat 45.8–46.8, lon −125.0 to −123.8) are kept. Cadence: ~35–42 tows a year in the box, May–Oct.

`odfw_lcr_summary` checks and gaps. Each PDF's header block must match one of nine known
layouts exactly. Mainstem rows must add up exactly to their printed spring/summer/fall totals
(days open too); Oregon + Washington Buoy 10 must equal the printed Buoy 10 Total; every other
printed total row must equal a sum of the printed group totals and the Buoy 10 total (two printed
errata are listed in `KNOWN_TOTAL_ERRATA`: the 2021 and 2022 grand totals leave out the mainstem
fall steelhead kept). A mainstem group is not stored, with the reason in the run note, when a row
has the wrong number of cells or its periods do not advance: 2009 fall ("Aug" printed twice) and
2013 summer (a blank cell whose column cannot be told from the text layer). Rows per year over all
15 PDFs (2026-12-20 capture): 2008 120, 2009 90, 2010 121, 2011 120, 2012 130, 2013 121, 2014 144,
2015 144, 2016 168, 2017 208, 2018 196, 2019 168, 2020 168, 2021 168, 2022 168.
`plan` requests every linked PDF whose calendar year overlaps the window; Buoy 10 season rows are
written by any window that overlaps their year, mainstem rows only when their period start is inside it.

`odfw_halibut` (season pages linked from https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp,
one per season; 2005–2026 parsed, 2002–2004 archived but not parsed — a charter/private summary
layout). No coordinates. Station = subarea, plus the printed state or port column:

| station_id | name | datasets |
|---|---|---|
| `columbia_river_subarea_oregon`, `columbia_river_subarea_washington` | **Columbia River subarea** (Leadbetter Pt., WA – Cape Falcon, OR), landings in Oregon / Washington ports as printed; station `extra.columbia_river_subarea` = true | spring_all_depth, summer_all_depth (2006–2014), all_depth (2015–2026), nearshore (2014–2025), all_fisheries (2005: one table) |
| `central_coast_subarea_<port>`: garibaldi, pacific_city, depoe_bay, newport, florence, winchester_bay, charleston, bandon, port_orford | Central Oregon Coast subarea (Cape Falcon – Humbug Mt.), port of landing; columns vary by year (Port Orford to 2012, Florence not every year) | spring_all_depth, summer_all_depth, nearshore (printed "40-Fathom" to 2010) |
| `southern_oregon_subarea` | Southern Oregon / "South Coast" subarea (south of Humbug Mt.), whole subarea: the page prints one "Pounds" column (2014–2026) or one season line (2007–2010) | all_fisheries |

Datasets are the fishery each table is labelled with: `spring_all_depth`, `summer_all_depth`,
`all_depth` (Columbia 2015+: "All-depth halibut", no season split), `nearshore` ("Nearshore",
"40-Fathom", "Nearshore (40-Fathom)"), and `all_fisheries` for a subarea whose only table (or line)
carries no fishery label. The 2006–2013 Columbia "Spring"/"Summer" labels are stored as the all-depth
spring/summer seasons (the label as printed is in `qualifier`). Cadence: weekly in season
(May–Oct; Columbia all-depth 2–5 open days a week), Columbia nearshore as one or a few multi-week
periods. Rows per season over all 22 parsed pages (2026-12-20 capture): 2005 434, 2006 315,
2007 297, 2008 332, 2009 186, 2010 161, 2011 226, 2012 238, 2013 142, 2014 263, 2015 267,
2016 320, 2017 266, 2018 283, 2019 347, 2020 343, 2021 357, 2022 304, 2023 248, 2024 221,
2025 281, 2026 188 (through Aug 30).

`odfw_halibut` checks. Ports/states must add up to the printed row total (two-week Washington
cells checked over their two rows) and every printed total row to the rows above it, per
column, within 0.5 lb per addend + 0.5 (pages note that "some totals may not appear correct due
to rounding"); weeks must fall in one Mon–Sun week and periods advance. `ERRATA` in the module lists
24 misprints found on the 2026-12-20 pages, each with the printed text it must still find: 4
`replace` (2014 nearshore totals "2.682"/"1.123", dates "Oct 20-67"; 2017 Southern "Sept 4-100"),
17 `row_total` and 2 `table_total` mismatches (2007 Columbia summer weeks 31/37 and nearshore,
2011, 2012, 2014, 2016, 2018–2021, 2023 summer weeks 36/37/41 and its "Landed lbs" 37,826, 2024,
2026), and 1 `duplicate_row` (2023 Southern week 36 printed twice). Values in those rows/tables are
stored as printed and flagged. Week rows reading "(Fishery not open this week)" (2010, 2021) print
no dates and no numbers and are skipped; the 2007 nearshore "Post season" row (52 lb, no dates) is
counted in the total check but not stored. Quotas are management figures, not catch, and are not
stored.
`plan` fetches the index and requests every linked season page whose year overlaps the window;
`parse` keeps rows whose printed period overlaps the window (season-total rows: the whole year).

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
