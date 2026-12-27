> **Working paper:** how each outside data source is reached and mapped into the database, 2026-12-22 (notes added to 2026-12-26). It is kept as a record and not updated: its counts, file names and paths are those of its date. Start at `docs/iee505/README.md`.

# API_ACCESS — external data sources of Columbia Estuary Intelligence

IEE 505 deliverable 4. Written 2026-12-22 against branch `feature/iee505-information-system`.

**Evidence rule.** Every statement below points to a file in this repository or to an official provider page. Provider pages were read on **2026-12-22** and are listed in §14. Where a provider statement could not be confirmed it is marked **not verified**. No data API was called to write this document, and the Planet API was not called at all.

**Scope.** The satellite catalogues and the seven environmental pipelines named in the project brief. The other nine registered pipelines (`wdfw_*`, `odfw_*`, `nwfsc_trawl`; `src/estuary_intelligence/ingest/sources/__init__.py`, `_SOURCES`) are fishery and survey sources and are documented in `docs/SOURCE_INVENTORY.md` and `docs/DATA_DICTIONARY.md`, not here.

**Validation status.** The scene features that §4.8 and §5.8 map into `cei.scene_feature` are **unvalidated reflectance proxies**. This document describes how fields are fetched and stored; it reports no analysis result, and no real PlanetScope scene has been processed.

**Data model names.** The mapping tables (§4.8, §5.8, §6.8, §7.8, §8.8, §9.8, §10.8, §11, §12) were reconciled on 2026-12-22 with the schema in `db/migrations/0001_core_ingest.sql` and `0003_scenes.sql`, as described in `docs/iee505/DATA_MODEL.md` §3. Every `cei.<table>.<column>` below is a real column. The code that performs each mapping is `src/estuary_intelligence/pg/store.py` (bulk path) and `src/estuary_intelligence/pg/scenes.py` (scene records).

---

## 1. Summary of sources

| # | Source (`source_id`) | Provider | Base URL (constant, file) | Auth | Environment variables (names only) | Format | Client module | Real fixture or record in repo |
|---|---|---|---|---|---|---|---|---|
| 1 | PlanetScope scenes (no `source_id`; scene path) | Planet Labs PBC, Data API v1 | `https://api.planet.com/data/v1/quick-search` (`API_URL`, `search.py`) | HTTP Basic, key as user name, empty password | `PLANET_API_KEY`, then `PL_API_KEY` (`first_scene.py`); `PL_API_KEY` only (`search.py`, `pilot.py`) | GeoJSON, GeoTIFF | `search.py`, `pilot.py`, `first_scene.py` | **None.** Synthetic only (`synthetic.py`) |
| 2 | Sentinel-2 L2A scenes (scene path) | Element 84 Earth Search STAC v1 | `https://earth-search.aws.element84.com/v1/search` (`STAC_SEARCH`, `sentinel.py`) | none | none | STAC GeoJSON, COG | `sentinel.py`, `first_scene_sentinel.py`, `public_acquisitions.py` | 30 real records, `results/first_scenes/` |
| 3 | Landsat C2 L2 metadata (catalogue only) | USGS LandsatLook STAC | `https://landsatlook.usgs.gov/stac-server` (`CATALOGS["landsat"]`, `public_acquisitions.py`) | none | none | STAC GeoJSON | `public_acquisitions.py` | none |
| 4 | `noaa_coops` | NOAA CO-OPS | `https://api.tidesandcurrents.noaa.gov/api/prod/datagetter` (`URL`, `ingest/sources/noaa_coops.py`; `NOAA_URL`, `insitu.py`) | none | none | JSON | `ingest/sources/noaa_coops.py`, `insitu.py` | 5 files `coops_*` |
| 5 | `noaa_currents` | NOAA CO-OPS | same URL (`URL`, `ingest/sources/noaa_currents.py`) | none | none | JSON | `ingest/sources/noaa_currents.py` | `coops_currents_predictions_PCT1106_20261201.json` |
| 6 | `usgs_waterdata` | USGS Water Data OGC API | `https://api.waterdata.usgs.gov/ogcapi/v1/collections/` (`BASE`, `ingest/sources/usgs_waterdata.py`; `USGS_URL`, `insitu.py`) | optional key | `USGS_API_KEY` (optional) | GeoJSON | `ingest/sources/usgs_waterdata.py`, `insitu.py` | 2 files `usgs_continuous_*`, `usgs_daily_*` |
| 7 | `ndbc` | NOAA NDBC | `https://www.ndbc.noaa.gov/data/…` (URLs built in `Ndbc.plan`, `ingest/sources/ndbc.py`) | none | none | text, gzip | `ingest/sources/ndbc.py` | 3 files `ndbc_*` |
| 8 | `ncei_ghcnd` | NOAA NCEI | `https://www.ncei.noaa.gov/access/services/data/v1` (`URL`, `ingest/sources/ncei_ghcnd.py`) | none | none | JSON | `ingest/sources/ncei_ghcnd.py` | `ncei_ghcnd_USW00094224_20261101.json` |
| 9 | `erddap_oisst` | NOAA CoastWatch ERDDAP | `https://coastwatch.pfeg.noaa.gov/erddap` (`SERVER`, `ingest/sources/erddap_oisst.py`) | none | none | CSV | `ingest/sources/erddap_oisst.py` | 4 files `erddap_oisst_*` |
| 10 | `cmop_saturn` | OHSU / CRITFC ERDDAP (CMOP SATURN) | `https://critfcweb.ohsu.edu/erddap` (`SERVER`, `ingest/sources/cmop_saturn.py`) | none | none | CSV | `ingest/sources/cmop_saturn.py` | 16 files `cmop_*` |

Fixtures are in `tests/ingest/fixtures/`. Their README states that each is a real provider response, saved whole or trimmed, and that "Nothing here is simulated" (`tests/ingest/fixtures/README.md`).

---

## 2. What has and has not been exercised live

| Path | Status | Evidence |
|---|---|---|
| **Planet Data API** (quick-search, item assets, subscriptions, activation, download) | **Never run against Planet.** Only the synthetic session has answered these requests. No real PlanetScope scene has been processed. | `docs/FIRST_SCENE.md` line 5: "Exercised on synthetic data only; no real PlanetScope scene has been processed." `synthetic.py` (`SyntheticSession`). Tests `tests/test_first_scene.py`, `tests/test_pilot.py`, `tests/test_search_pagination.py` use fakes. |
| Planet key on this machine | **Absent.** `PLANET_API_KEY` and `PL_API_KEY` were both unset in the shell used to write this document (2026-12-22; names checked, no value read). | shell check, this session |
| Planet response field tables in §4 | From the parser and the synthetic session only. **Not checked against a real Planet response.** | `search.py`, `pilot.py`, `first_scene.py`, `synthetic.py` |
| **Sentinel-2 L2A via Earth Search** | Real. 30 scene records, first processed on 2026-12-21 and 2026-12-22 and all processed again on 2026-12-26 (record schema 1.2), each with `mode: "live"`. | `results/first_scenes/README.md`; 30 folders `results/first_scenes/S2*_T10TDS_*_L2A/first_scene_record.json` |
| Scene-time station reads (`insitu.py`: CO-OPS 9439040 and 9440581, USGS 14246900) | Real values are inside the 30 Sentinel records (`station_context`, `tide_context`). | same records; `results/first_scenes/candidate_dates_2025-01-01_2026-12-20.csv` |
| Landsat STAC | Catalogue search reported complete from the project Mac; no Landsat pixel path in the IEE 505 scope. | `docs/INSITU_DATA.md` lines 70–72 |
| `noaa_coops`, `noaa_currents`, `usgs_waterdata`, `ndbc`, `ncei_ghcnd`, `erddap_oisst`, `cmop_saturn` | Real captured responses are committed as fixtures (table in §1). Module docstrings and the fixtures README record live checks in December 2026. **None was re-run for this document.** | `tests/ingest/fixtures/README.md`; docstrings of each `ingest/sources/*.py` |
| `USGS_API_KEY` | Unset on this machine (name checked only). The keyed path has an offline test for redaction only. | `tests/ingest/test_core.py::test_api_key_never_reaches_archive_or_store` |
| PostgreSQL loading | Built (`src/estuary_intelligence/pg/`). Real rows have reached PostgreSQL three ways: the 30 Sentinel-2 record files (`pg load-scenes`), the full SQLite store (`pg copy-sqlite`), and one live fetch of all 16 sources by hand on 2026-12-26 (`pg ingest`; `TRACEABILITY.md`, note 1). The automated tests use recorded responses. The Planet path has loaded a synthetic dry-run record only. | `tests/pg/test_store.py`, `tests/pg/test_scene_loader.py`; `docs/iee505/README.md` §5 |

---

## 3. Two client paths, and behaviour shared by all sources

The repository reaches station data through two separate code paths. Both are in use.

| | Scene-time path | Bulk ingestion path |
|---|---|---|
| Purpose | station values at one satellite overpass | time series over date windows |
| Code | `src/estuary_intelligence/insitu.py`, called by `first_scene.py` and `first_scene_sentinel.py` | `src/estuary_intelligence/ingest/` (`core.py` plus one module per source) |
| Sources | CO-OPS, USGS | all seven environmental sources |
| HTTP | `requests.get`, timeout 45 s, no retry (`_request_json`) | `Fetcher.get` (below) |
| Window limit | 28 days per call (`_dates`, `max_days=28`) | `Source.max_chunk_days`, split by `chunk_windows` |
| Output | list of dicts, provider units kept | `Observation` rows, canonical units (`ingest/units.py`) |
| Stored today | JSON record per scene | SQLite `data/processed/cei.sqlite` and raw archive `data/raw/` |

### 3.1 `Fetcher` (`ingest/core.py`), used by every `ingest/` source

| Behaviour | Value in code | Where |
|---|---|---|
| Method, header | GET, `User-Agent: ColumbiaEstuaryIntelligence-ingest/0.1 (research data pipeline)` | `USER_AGENT`, `Fetcher.get` |
| Timeout | 60 s per request (30 s for `check`) | `Fetcher.__init__`; `ingest/cli.py::_check` |
| Retries | 5 retries after the first attempt (0 for `check`) | `retries=5` |
| Retried statuses | 429, 500, 502, 503, 504 | `RETRY_STATUSES` |
| Retried 404 | only when the body contains `Currently unknown datasetID` (ERDDAP reloading a dataset) | `TRANSIENT_404_MARKERS` and its comment |
| Not retried | every other status, including **403**; the run fails with `SourceUnavailable` | `Fetcher.get` (`break` when not transient) |
| Backoff | `2.0 × 2^attempt` s (2, 4, 8, 16, 32) | `_retry_delay` |
| `Retry-After` | honoured when given in seconds (the larger of it and the backoff). An HTTP-date value is ignored. | `_retry_delay` |
| 429 and transient 404 | wait at least `60 × (attempt + 1)` s. Comment: "Rate limits and ERDDAP dataset reloads both take minutes." | `_retry_delay` |
| Cap | 900 s per wait | `max_wait` |
| Pacing | at least `min_interval` s between requests; set from the source's `min_request_interval` (0 if absent) | `_pace`; `ingest/cli.py` |
| Accepted non-200 | a request may list `allow_status` (used for 404 "not published") | `Request.allow_status` |
| Raw archive | body written unchanged to `data/raw/<source_id>/<dataset>/<YYYY-MM-DD>/<sha256>.<ext>` with a `.meta.json` sidecar | `RawArchive.write` |
| Secret redaction | query parameters named `api_key`, `apikey`, `token`, `key` are replaced by `REDACTED` in the sidecar, in `raw_files.request_url` and `request_params_json` (PostgreSQL: `cei.raw_file.request_url`, `request_params`), in `final_url`, and in the error text of a failed fetch (§14.4) | `SECRET_PARAMS`, `redact_params`, `redact_url`, `redact_text`, `Store.record_raw`, `PgStore.record_raw` |
| Pagination cap | 200 pages per planned request | `run_source(max_pages=200)` |
| Idempotent load | SQLite: `INSERT OR REPLACE` on key `(source_id, dataset, station_id, variable, aggregation, timestamp_utc)`. PostgreSQL: `INSERT … ON CONFLICT (same key) DO UPDATE` into `cei.observation` | `KEY_COLUMNS`, `Store.upsert_observations`; `PgStore.upsert_observations` (`pg/store.py`) |
| Failure record | run row set to `failed` with the error text, then the exception is re-raised | `run_source` |

Tests: `tests/ingest/test_fetcher_redaction.py` (error text of a failed fetch), `tests/ingest/test_core.py` (`test_fetcher_retries_transient_errors_then_archives_raw`, `test_fetcher_fails_closed_on_client_error`, `test_rate_limit_honours_retry_after_and_waits_at_least_a_minute`, `test_erddap_dataset_reload_404_is_retried_but_plain_404_is_not`, `test_min_interval_spaces_requests`, `test_api_key_never_reaches_archive_or_store`, `test_rerun_replaces_rows_instead_of_duplicating`).

### 3.2 Chunking and pacing enforced per source

| `source_id` | `max_chunk_days` | `min_request_interval` (s) | `update_overlap_days` | Reason given in the code comment |
|---|---:|---:|---:|---|
| `noaa_coops` | 30 | none | 3 | "6-minute products are limited by the provider to 31 days per request, so windows are 30 days." |
| `noaa_currents` | 31 | 2.0 | 1 | "CO-OPS answered a fast multi-year backfill with HTTP 403 "Forbidden" partway through (2026-12-20), so pace." |
| `usgs_waterdata` | 30 | 4.0 | 7 | "keyless callers hit HTTP 429 at full speed (Dec 2026)"; "provisional values are revised; re-read a week" |
| `ndbc` | 366 | none | 2 | none stated |
| `ncei_ghcnd` | 366 | none | 10 | "NCEI back-fills recent days" |
| `erddap_oisst` | 92 | 5.0 | 14 | "NOAA ERDDAP returned repeated 503s for year-long requests"; "preliminary days are replaced by final values" |
| `cmop_saturn` | 31 | none | 3 | "QC can revise recent values" |

Values are class attributes in each `ingest/sources/<source>.py`.

**Weekly re-read.** Five of these seven also set `reread_days` = 60: `noaa_coops`, `usgs_waterdata`, `ndbc`, `ncei_ghcnd` and `cmop_saturn`. Once a week, an `update` without dates reads their last 60 days again as a second run after the usual one, so that a station that delivers late does not keep its gap (`reread_window` in `ingest/core.py`; `docs/OPERATIONS.md`). The SQLite command and, since 2026-12-26, `pg ingest --mode update` follow the same rule; the PostgreSQL route is tested offline only (`tests/pg/test_weekly_reread.py`).

---

## 4. PlanetScope — Planet Data API v1

**Not exercised against Planet. See §2.** Do not run the live path without the owner's approval: it activates and downloads one surface-reflectance and UDM2 pair and uses account quota (`first_scene.py` module docstring).

### 4.1 Endpoints

| Step | Method and URL | Constant (file) | Used by |
|---|---|---|---|
| Account and quota check | `GET https://api.planet.com/auth/v1/experimental/public/my/subscriptions` | `SUBSCRIPTIONS_URL` (`first_scene.py`) | `check_account` |
| Catalogue search | `POST https://api.planet.com/data/v1/quick-search` | `API_URL` (`search.py`) | `search_catalog` |
| Next page | `GET` the `_links._next` URL of the previous page | `search_catalog` | same |
| Asset list for a scene | `GET https://api.planet.com/data/v1/item-types/PSScene/items/{scene_id}/assets` | `ASSET_ROOT` (`pilot.py`) | `list_scene_assets` |
| Asset activation | `GET` the asset's `_links.activate` URL | `download_asset` (`first_scene.py`) | live `first_scene` only |
| Asset download | `GET` the asset's `location` URL, streamed | `download_asset` | live `first_scene` only |

`search.py` and `pilot.py` never activate, order or download (module docstrings). Only `first_scene.py` does.

### 4.2 Authentication

| Item | Fact | Source |
|---|---|---|
| Method | HTTP Basic: `auth=(api_key, "")` on every Planet request | `search.py`, `pilot.py`, `first_scene.py` |
| Provider statement | key as user name, password empty; Basic is the preferred method | https://docs.planet.com/develop/authentication/ |
| Variables, `first_scene.py` | `PLANET_API_KEY` first, then `PL_API_KEY` (`KEY_VARIABLES`, `resolve_api_key`) | `tests/test_first_scene.py::test_key_variable_precedence` |
| Variables, `search.py` and `pilot.py` | `PL_API_KEY` only | `search.py::main`, `pilot.py::main` |
| GitHub workflow | repository secret `PLANET_API_KEY`, passed only when the manual input `mode` is `live` | `.github/workflows/first-scene.yml` |
| Dry run | uses the constant `SYNTHETIC_API_KEY` and `SyntheticSession`; no environment variable is read | `first_scene.py::run_first_scene`, `synthetic.py` |

Credential safeguards in code: redirects are refused before credentials are sent (`allow_redirects=False`; test `test_redirect_is_stopped_before_following`); the next-page URL must be `https://api.planet.com/data/v1/…` (`search_catalog`; test `test_planet_blocks_untrusted_pagination`); activation and download URLs must be on `api.planet.com` (`_planet_url`; test `test_download_refuses_location_outside_planet`); the scene id must match `[A-Za-z0-9][A-Za-z0-9_-]{0,127}` (`list_scene_assets`); errors carry a status code only, never a URL or body (`PilotRequestError`, `FirstSceneError`); the signed `location` is never stored (`summarize_asset`, `download_asset`).

### 4.3 Request parameters sent

Quick-search (`build_query`, `search_catalog`):

| Where | Name | Example value | Meaning |
|---|---|---|---|
| query | `_page_size` | `10` | page size, `min(page_size, limit)`; code allows 1–250 |
| query | `_sort` | `acquired desc` | newest first |
| body | `item_types` | `["PSScene"]` | PlanetScope scene item type |
| body | `geometry` | polygon from `config/aoi.geojson` | area of interest, GeoJSON |
| body | `filter.type` | `AndFilter` | both conditions must hold |
| body | `DateRangeFilter` on `acquired` | `gte 2026-07-01T00:00:00Z`, `lt 2026-08-01T00:00:00Z` | start inclusive, end exclusive |
| body | `RangeFilter` on `cloud_cover` | `lte 0.25` | scene cloud cover as a fraction 0–1 |

Bounds enforced before any request: total `limit` 1–10000, `max_pages` 1–100 (`search_catalog`); the pilot and first-scene commands allow at most 20 candidates and 3 catalogue pages (`MAX_CANDIDATES`, `MAX_CATALOG_PAGES`, `pilot.py`).

Assets requested: `ortho_analytic_8b_sr`, else `ortho_analytic_4b_sr` (`SR_ASSETS`), and `ortho_udm2` (`MASK_ASSET`), all in `pilot.py`.

### 4.4 Response fields the code reads

No real Planet response is in the repository. Types and units below are what the parser and the synthetic session assume.

| Endpoint | Field | Type | Unit | Meaning | Read in |
|---|---|---|---|---|---|
| quick-search | `features[].id` | string | – | scene id | `search_catalog` |
| quick-search | `features[].geometry` | GeoJSON | WGS84 degrees | scene footprint | `search_catalog` |
| quick-search | `properties.acquired` | string | ISO 8601 with time zone | acquisition instant | `search_catalog`; validated by `provenance.acquisition_timestamp_utc` |
| quick-search | `properties.cloud_cover` | number | fraction 0–1 | scene-wide cloud cover | `search_catalog`; range rule in `build_query` |
| quick-search | `properties.clear_percent` | number | percent (provider definition not verified) | scene-wide clear share | `search_catalog`; ranking in `rank_candidates` |
| quick-search | `properties.instrument` | string | – | sensor generation | `search_catalog` |
| quick-search | `properties.item_type` | string | – | `PSScene` | `search_catalog` |
| quick-search | `properties.quality_category` | string | – | provider quality class | `search_catalog` |
| quick-search | `_links._next` | string | URL | next page | `search_catalog` |
| assets | `<asset>._permissions` | list of strings | – | contains `download` when permitted | `summarize_asset` |
| assets | `<asset>.status` | string | – | `active`, `inactive`, `activating`, `failed` (`KNOWN_STATUSES`) | `summarize_asset` |
| assets | `<asset>._links.activate` | string | URL | activation link | `download_asset` |
| assets | `<asset>.location` | string | signed URL | download link, present when active; never stored | `download_asset` |
| subscriptions | `[].plan.name` | string | – | plan name | `check_account` |
| subscriptions | `[].state` | string | – | `active` counts | `check_account` |
| subscriptions | `[].active_from`, `[].active_to` | string | ISO 8601 | validity period | `check_account` |
| subscriptions | `[].quota_sqkm` | number | km² | quota | `check_account` |
| subscriptions | `[].quota_used` or `[].quota_usage` | number | km² | quota used | `check_account` |

### 4.5 Rate limits, chunking and pacing

**(a) Enforced by the code**

| Control | Value | Where |
|---|---|---|
| Retry or backoff | none. The Planet path does not use `Fetcher`. | `search.py`, `pilot.py`, `first_scene.py` |
| Catalogue requests per run | at most 3 pages | `MAX_CATALOG_PAGES` |
| Asset-list requests per run | at most 20 during selection, sequential | `MAX_CANDIDATES`, `choose_scene` |
| Activation polling | one asset-list request every 10 s, up to 900 s per asset | `download_asset(poll_seconds=10.0, max_wait_seconds=900.0)` |
| Downloads per run | exactly one SR and UDM2 pair | `run_first_scene` |
| Timeouts | search 60 s, assets and account 30 s, download 300 s | same files |

**(b) Documented by Planet** (https://docs.planet.com/develop/apis/data/)

| Endpoint class | Limit |
|---|---|
| Search | 5 requests per second |
| Activation | 2 requests per second |
| Download | 5 requests per second |
| Other endpoints | 10 requests per second |

Which class the item-assets request falls in is **not verified** (the page does not name it). The maximum `_page_size` accepted by Planet is **not verified**; 250 is the code's own bound. The sequential, polled request pattern in (a) stays far below every figure in (b).

### 4.6 Licensing, terms and attribution

| Point | Statement | Source |
|---|---|---|
| Access | through the ASU organisational programme; approved 2026-11-11 | `docs/ACCESS_AND_ETHICS.md` item 1 |
| Use | limited noncommercial research under Planet's Education & Research programme as publicly described; the ASU agreement may differ and governs | `docs/ACCESS_AND_ETHICS.md` item 3 |
| Product scope, monthly cap, download and publication limits of this account | **not verified** | `docs/ACCESS_AND_ETHICS.md` item 2; `docs/PILOT_STATUS.md` line 8 |
| Raw imagery | kept out of git and any public release; `*.tif`, `*.tiff`, `/data/raw/*`, `/outputs/*` are git-ignored | `docs/ACCESS_AND_ETHICS.md` items 4, 6; `.gitignore` |
| Download | no paid or restricted Planet data is downloaded without the owner's approval | project rule (IEE 505 brief); `docs/PILOT_RUNBOOK.md` |
| Attribution | publications must identify **Planet Labs PBC** as the source. The code writes "Imagery source: Planet Labs PBC." into each record. | `docs/ACCESS_AND_ETHICS.md` item 5; `first_scene.py` (`attribution`) |
| External AI services | licensed raw imagery is not uploaded by default | `docs/ACCESS_AND_ETHICS.md` item 8 |

### 4.7 Error handling and failure modes

| Condition | Behaviour | Where; test |
|---|---|---|
| No key | stops before any request | `run_first_scene`; `test_missing_key_fails_loudly_before_any_request` |
| HTTP 401 or 403 on account check | stops: "Planet rejected the API key" | `check_account`; `test_rejected_key_stops_the_run` |
| Account response unreadable, or other status | `verified: false`; stops unless `--accept-unverified-quota` | `check_account`; `test_unreadable_quota_stops_before_catalog_unless_accepted` |
| No quota left, or access period ended | stops before the catalogue search | `run_first_scene`; `test_exhausted_or_expired_access_stops_before_download` |
| HTTP error on search, including 429 | not retried; sanitized failure, nothing downloaded | `run_first_scene`, `run_pilot` |
| Redirect on search or assets | refused | `search_catalog`, `list_scene_assets`; `test_http_failures_do_not_follow_redirects_or_leak_response` |
| Asset list HTTP 401 | pilot stops inspecting further scenes; first-scene run stops | `run_pilot`, `choose_scene`; `test_auth_failure_stops_remaining_asset_requests` |
| Asset list other status, including 403 or 429 | that scene is marked `inspection_failed`; the next candidate is tried | `choose_scene`, `run_pilot`; `test_catalog_visibility_with_forbidden_assets_is_recorded` (pilot) |
| Scene visible but no download permission | skipped; if none qualifies: entitlement failure | `choose_scene`; `test_no_permitted_scene_is_an_entitlement_failure` |
| Empty catalogue result | stops with advice to widen dates or cloud limit | `run_first_scene` |
| Pagination loop, foreign host, page cap | stops | `search_catalog`; `tests/test_search_pagination.py` |
| Activation `failed`, refused or timed out | stops; partial file removed | `download_asset`; `test_failed_activation_is_reported` |
| Station outage | stops before any download, so no quota is spent | `run_first_scene`; `test_station_outage_fails_before_any_download` |
| Record already exists | never overwritten (live mode) | `run_first_scene`; `test_existing_live_record_is_never_overwritten` |

### 4.8 Source-to-model mapping

A PlanetScope scene reaches the database only as a record file (`first_scene_record.json`, schema 1.0) read by `pg/scenes.py`. `r` is the parsed record. **Only a synthetic dry-run record has ever been loaded.**

| Provider or pipeline field | CEI column | Conversion |
|---|---|---|
| (the record has no `provider` key) | `cei.scene.provider` = `planetscope` | supplied by the loader |
| `id` → `r.selection.scene.id` | `cei.scene.provider_scene_id` (unique with `provider`) | – |
| `properties.acquired` → `r.selection.scene.acquired` | `cei.scene.acquired_utc`; generated `acquired_local_date`, `season`, `season_start_year` | `acquisition_timestamp_utc`; date-only or zone-free values are rejected |
| `properties.cloud_cover` → `r.selection.scene.cloud_cover` | `cei.scene.cloud_cover_fraction`, `cloud_cover_source_value`, `cloud_cover_source_unit` = `fraction` | none: already a fraction 0–1. Sentinel gives percent (§5.8) |
| `properties.clear_percent` → `r.selection.scene.clear_percent` | `cei.scene.clear_fraction` | ÷ 100; Planet only, NULL for Sentinel |
| `properties.instrument`, `quality_category`, `item_type` | `cei.scene.instrument`, `quality_category`, `item_type` | – |
| `geometry` (scene footprint) | `cei.scene.footprint_geojson` stays NULL | the record does not contain the footprint |
| `r.request.aoi` | `cei.scene.aoi_geojson`, `aoi_min_lon`, `aoi_min_lat`, `aoi_max_lon`, `aoi_max_lat` | bounding box computed from the coordinates |
| `r.selection.rule` | `cei.scene.selection_rule` | – |
| selected asset names and readiness (`r.selection.assets`), `r.selection.considered` | `cei.scene.provider_metadata` (jsonb), verbatim | no dedicated column |
| record `mode` (`dry_run_synthetic` or `live`), `data_origin` (text) | `cei.scene.record_mode`, `data_origin` (`synthetic` for a dry run, else `real`), `data_origin_note` | a dry-run record is always stored as synthetic |
| SHA-256 of the two rasters (`r.scene_provenance.inputs`) | `cei.scene.input_files` (jsonb) | hashes and file names only; rasters are not stored. Not `cei.raw_file`, which holds HTTP responses of the bulk path |
| `r.scene_provenance.software.git_commit` | `cei.scene.software_git_commit` | – |
| `r.usability.*` | `cei.scene.clear_water_fraction`, `min_clear_water_fraction`, `min_water_pixels`, `usable_by_automated_criteria`, `manual_review_status`, `manual_review_note`; one `cei.scene_check` row (`check_name`, `passed`) per entry of `r.usability.checks` | – |
| `r.attribution`, `r.scientific_caveat`, `r.schema_version`, `r.created_at_utc` | `cei.scene.attribution`, `scientific_caveat`, `record_schema_version`, `record_created_at_utc` | – |
| the record file itself | `cei.scene.record_path`, `record_sha256`, `load_run_id` | path relative to the repository root; SHA-256 of the file bytes |
| `r.scene_provenance.features.*` (`pixel_count`, `water_pixel_count`, `clear_valid_fraction`, `water_fraction_of_clear`, `water_pixels_that_ndwi_would_exclude`, `median_ndwi_water`, `median_red_reflectance_water`, `median_green_reflectance_water`, `median_red_green_ratio_water`, `band_count`, `water_mask_mode`, `interpretation`) | `cei.scene_feature` columns of the same names, except `water_pixels_that_ndwi_would_exclude` → `water_pixels_ndwi_would_exclude`; `feature_extent` = `full_raster`; whole dictionary in `provider_features` | reflectance = digital number ÷ 10000 is applied upstream (`provenance.py`, `reflectance_scale_divisor`) |
| `r.station_context.<feed>` (`matched`, `tolerance_minutes`, `nearest_offset_minutes`, `records_returned`, `non_null_records`, `observation`) | `cei.scene_condition`, one row per scene and **variable** | see §12.2 |

---

## 5. Sentinel-2 L2A — Earth Search STAC (and Landsat STAC, brief)

### 5.1 Endpoints

| Use | Method and URL | Constant (file) |
|---|---|---|
| Scene search for processing | `POST https://earth-search.aws.element84.com/v1/search` | `STAC_SEARCH` (`sentinel.py`) |
| Collection | `sentinel-2-c1-l2a` | `COLLECTION` (`sentinel.py`) |
| Band files (AOI window only) | `https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com/…` or `https://sentinel-cogs.s3.us-west-2.amazonaws.com/…` | host allow-list in `_valid_asset_href` (`sentinel.py`) |
| Metadata search, Sentinel-2 | `GET https://earth-search.aws.element84.com/v1/search` | `CATALOGS["sentinel2"]` (`public_acquisitions.py`) |
| Metadata search, Landsat | `GET https://landsatlook.usgs.gov/stac-server/search`, collection `landsat-c2l2-sr` | `CATALOGS["landsat"]` (`public_acquisitions.py`) |

### 5.2 Authentication

None. No header, key or environment variable is sent (`sentinel.py`, `public_acquisitions.py`). An asset URL that carries a query string or credentials is refused as a signed URL (`_valid_asset_href`; `tests/test_sentinel.py::test_sentinel_asset_must_use_expected_public_cog_host`).

### 5.3 Request parameters

`sentinel.search_scenes` (POST body):

| Name | Example | Meaning |
|---|---|---|
| `collections` | `["sentinel-2-c1-l2a"]` | collection |
| `intersects` | AOI polygon | spatial filter |
| `datetime` | `2025-08-22T00:00:00Z/2025-08-22T23:59:59Z` | inclusive day range |
| `limit` | `100` | page size, `min(limit, 100)`; total cap 1–1000 |
| `query.eo:cloud_cover.lte` | `10` | cloud cover limit in **percent** |
| `sortby` | `properties.datetime` descending | newest first |

`first_scene_sentinel.run_sentinel_scene` takes `--max-cloud` as a fraction and passes `max_cloud * 100`.

`public_acquisitions._search_url` (GET): `collections`, `bbox` (AOI bounds), `limit=100`, `datetime` (half-open window from the station report).

### 5.4 Response fields read

Example values are from the real record `results/first_scenes/S2C_T10TDS_20250822T191956_L2A/first_scene_record.json`.

| Field | Type | Unit | Meaning | Read in | Example |
|---|---|---|---|---|---|
| `features[].id` | string | – | scene id | `process_item_with_masks` | `S2C_T10TDS_20250822T191956_L2A` |
| `features[].geometry` | GeoJSON | WGS84 degrees | tile footprint | `select_scene` | – |
| `properties.datetime` | string | ISO 8601 UTC | acquisition instant | `_write_bundle` | `2025-08-22T19:22:01.484000+00:00` |
| `properties.eo:cloud_cover` | number | percent 0–100 | tile cloud cover | `select_scene` | `0.002074` |
| `properties.grid:code` | string | – | MGRS tile | `process_item_with_masks` | `MGRS-10TDS` |
| `properties.platform` | string | – | satellite | `_write_bundle` | `sentinel-2c` |
| `properties.s2:processing_baseline` | string | – | processing baseline | `_write_bundle` | `05.11` |
| `properties.view:sun_elevation` | number | degrees | sun elevation | `_write_bundle` | `53.13…` |
| `assets.{green,red,nir,swir16,scl}.href` | string | URL | band file; `swir16` (1.6 µm) is read only for the haze and sun-glint check | `_valid_asset_href` | not stored |
| `assets.<band>.raster:bands[0].scale`, `.offset` | number | – | reflectance scale and offset per band | `_asset_scale_offset` | – |
| `links[rel=next]` (`href`, `method`, `body`, `merge`) | object | – | next page | `search_scenes` | – |
| `properties.landsat:cloud_cover_land` | number | percent | Landsat land cloud cover | `public_acquisitions._collect_scenes` | no example in repo |
| `numberMatched` or `context.matched` | integer | count | match count, used to detect a truncated result | `_missing_items` | – |

### 5.5 Rate limits, chunking and pacing

**(a) Enforced by the code:** no retry, no pacing. Timeout 60 s (`sentinel.py`), 25 s and no redirects (`public_acquisitions.py`). Page cap 20 (`_fetch_stac`). Pagination must stay on the same host and path; a repeated request is treated as a loop (`search_scenes`, `_fetch_stac`; `tests/test_sentinel.py::test_repeated_identical_request_is_a_loop`). Only the AOI window of each band file is read (`process_item_with_masks`).

**(b) Documented by the provider:** Earth Search is described as "a free-to-use STAC API" (https://element84.com/earth-search/). A rate limit, a terms-of-use page and the maximum `limit` are **not verified**. LandsatLook STAC limits are **not verified**.

### 5.6 Licensing and attribution

| Point | Statement | Source |
|---|---|---|
| Sentinel data | free, full and open access; reproduction, distribution, communication to the public and adaptation are permitted | Copernicus legal notice (§14) |
| Required notice when modified | 'Contains modified Copernicus Sentinel data [Year]' | same |
| What the code writes | `"Contains modified Copernicus Sentinel data <year>. Station data: NOAA CO-OPS and USGS."` in each record and on each figure | `first_scene_sentinel.py` (`attribution`), `sentinel.save_plot` |
| Rasters | not saved; only the feature row, two PNG images and the JSON record | `first_scene_sentinel.py` module docstring |
| Landsat | USGS-produced data are in the U.S. public domain; credit "U.S. Geological Survey" | USGS copyrights page (§14) |
| Earth Search service terms | **not verified** | – |

### 5.7 Error handling

| Condition | Behaviour | Where |
|---|---|---|
| Catalogue request fails | "Earth Search catalog request failed"; nothing read | `run_sentinel_scene` |
| No scenes | stops with advice to widen dates or cloud limit | `run_sentinel_scene` |
| No tile covers the AOI centre | `ValueError`, reported as "No scene could be selected" | `select_scene` |
| Missing band, unexpected host, signed URL | `ValueError` | `process_item_with_masks`, `_valid_asset_href` |
| Record or folder exists | never overwritten; output is staged and renamed when complete | `run_sentinel_scene` |
| Metadata search incomplete or failed | receipt `status` `incomplete` or `error`; manifest `catalog_unverified`; exit code 1 | `public_acquisitions._catalog_result`, `main` |

### 5.8 Source-to-model mapping

A Sentinel-2 scene reaches the database as a record file (schema 1.2) read by `pg/scenes.py`. `r` is the parsed record. The 30 records in `results/first_scenes/` load with 0 rejected (`docs/iee505/README.md` §5.3).

| Provider or pipeline field | CEI column | Conversion |
|---|---|---|
| `r.provider` = `sentinel-2-l2a` | `cei.scene.provider` | – |
| collection `sentinel-2-c1-l2a`, search URL (`r.catalog.collection`, `.endpoint`) | `cei.scene.collection`, `catalog_endpoint` | – |
| `id` → `r.selection.scene.id` | `cei.scene.provider_scene_id` | – |
| `properties.datetime` → `r.selection.scene.acquired` | `cei.scene.acquired_utc`; generated `acquired_local_date`, `season`, `season_start_year` | `acquisition_timestamp_utc` |
| `properties.eo:cloud_cover` → `r.selection.scene.cloud_cover_percent` | `cei.scene.cloud_cover_fraction`; `cloud_cover_source_value` (the percent as written), `cloud_cover_source_unit` = `percent` | **÷ 100.** Planet gives a fraction (§4.8) |
| `properties.platform`, `grid:code`, `s2:processing_baseline`, `view:sun_elevation` | `cei.scene.platform`, `tile`, `processing_baseline`, `sun_elevation_deg` | – |
| `geometry` (tile footprint) | `cei.scene.footprint_geojson` stays NULL | the record does not contain the footprint |
| `r.request.aoi` | `cei.scene.aoi_geojson`, `aoi_min_lon`, `aoi_min_lat`, `aoi_max_lon`, `aoi_max_lat` | bounding box computed from the coordinates |
| `r.mode` = `live`, `r.data_origin` (text) | `cei.scene.record_mode` = `live`, `data_origin` = `real`, `data_origin_note` | – |
| `r.usability.*`, `r.attribution`, `r.scientific_caveat`, `r.schema_version`, the record file | as in §4.8 (`cei.scene` usability, text and `record_*` columns; `cei.scene_check`) | – |
| `r.features.aoi_pixels_full`, `pixel_count_in_aoi` | `cei.scene_feature.pixel_count`, `covered_pixel_count` | – |
| `r.features.tile_coverage_of_aoi`, `clear_valid_pixel_fraction`, `scl_water_pixel_count`, `ndwi_water_pixel_count`, `scl_water_pixels_ndwi_would_exclude` | `cei.scene_feature.tile_coverage_of_aoi`, `clear_valid_fraction`, `scl_water_pixel_count`, `water_pixel_count`, `water_pixels_ndwi_would_exclude` | – |
| `r.features.median_ndwi_ndwi_water`, `median_red_reflectance_ndwi_water`, `median_green_reflectance_ndwi_water`, `median_red_green_ratio_ndwi_water` | `cei.scene_feature.median_ndwi_water`, `median_red_reflectance_water`, `median_green_reflectance_water`, `median_red_green_ratio_water`; `feature_extent` = `aoi`; whole dictionary in `provider_features` | reflectance = raw × scale + offset per band is applied upstream (`sentinel.py`) |
| `r.features.offshore_water_pixel_count`, `median_swir16_reflectance_offshore_water`, `offshore_water_fraction_above_haze_limit` | no column of their own; kept in `cei.scene_feature.provider_features` | the check they decide is the `cei.scene_check` row `offshore_haze_measure_within_limit`; the block `r.usability.haze_check` is not stored |
| `r.quality_mask.*` (`clear_valid_pixels`, `excluded_pixels`, per-class pixel counts), `r.features.quality_mask` (rule text) | `cei.scene_feature.clear_valid_pixel_count`, `excluded_pixel_count`, `quality_mask` (jsonb, whole summary), `quality_mask_rule` | – |
| `r.station_context.<feed>` | `cei.scene_condition`, one row per scene and variable | see §12.2 |
| `r.tide_context.<station>` (`lookback_hours`, `match_tolerance_minutes`, `at_overpass`, `before`, `change_m`, `direction`) | `cei.scene_tide_change`: `lookback_hours`, `tolerance_minutes`, `at_timestamp_utc`, `at_value_m`, `before_timestamp_utc`, `before_value_m`, `change_m`, `direction`, `vertical_datum`, `record_key`; one row per scene and tide station | – |
| `public_acquisitions` catalogue-only scenes (`id`, `acquired`, `collection`, `platform`, `footprint`, `aoi_overlap_fraction`, `cloud_cover_percent`, `land_cloud_cover_percent`, `source_url`) | **not loaded** | no loader writes catalogue-only rows; `cei.scene.provider` does not admit Landsat (`DATA_MODEL.md` §5.4) |

---

## 6. NOAA CO-OPS — datagetter (observations, tide predictions, current predictions)

### 6.1 Endpoint

`GET https://api.tidesandcurrents.noaa.gov/api/prod/datagetter` — `URL` in `ingest/sources/noaa_coops.py` and `ingest/sources/noaa_currents.py`; `NOAA_URL` in `insitu.py`.

### 6.2 Authentication

None. No key is sent. The `application` parameter (`ColumbiaEstuaryIntelligence`) identifies the caller; CO-OPS describes it as an optional identifier for its logs (CO-OPS API page, §14).

### 6.3 Request parameters

| Name | Value sent | Meaning | Path |
|---|---|---|---|
| `station` | `9439040` | station id | both |
| `product` | `water_level`, `predictions`, `air_temperature`, `wind`, `water_temperature`, `currents_predictions` | data product | see table below |
| `begin_date`, `end_date` | `20261101`, `20261130` | inclusive dates, `YYYYMMDD` | both |
| `time_zone` | `gmt` | UTC timestamps | both |
| `units` | `metric` | m, m/s, °C, cm/s | both |
| `format` | `json` | – | both |
| `application` | `ColumbiaEstuaryIntelligence` | caller identifier | both |
| `datum` | `MLLW` | vertical reference, sent for `water_level` and `predictions` | `DATUM` (`noaa_coops.py`); `insitu.fetch_noaa` |
| `interval` | `6` for `predictions` (ingest); `h` for `wind` (`insitu.py` only) | time step | – |

Tide predictions are requested 3 days past the window (`PREDICTION_DAYS_AHEAD`; `test_coops_predictions_reach_three_days_past_the_window`).

Stations and products:

| Station | Name | Products | Path | Constant |
|---|---|---|---|---|
| `9439040` | Astoria | `water_level`, `predictions`, `air_temperature`, `wind` | ingest | `SERIES` (`noaa_coops.py`) |
| `9440422` | Longview | `water_temperature` | ingest | `SERIES` |
| `9439040` | Astoria | `water_level`, `wind` (hourly) | scene-time | `ASTORIA` (`insitu.py`), `STATION_SOURCES` (`first_scene.py`) |
| `9440581` | Cape Disappointment | `water_level` | scene-time, Sentinel path | `CAPE_DISAPPOINTMENT` (`first_scene_sentinel.py`) |
| `PCT1106` … `PCT1251` (19 stations) | current-prediction stations, Sand Island to Walker Island | `currents_predictions` | ingest | `STATIONS` (`noaa_currents.py`) |

### 6.4 Response fields read

| Product | Field | Type | Unit | Meaning | Fixture |
|---|---|---|---|---|---|
| observations | `metadata.id`, `.name`, `.lat`, `.lon` | string | degrees | station identity and position | `coops_water_level_9439040_20261101.json` |
| `water_level` | `data[].t` | string | `YYYY-MM-DD HH:MM`, UTC | time | same |
| `water_level` | `data[].v` | string | m above MLLW | water level | same |
| `water_level` | `data[].q` | string | – | `p` preliminary, `v` verified (`docs/DATA_DICTIONARY.md` §2.5) | same |
| `water_level` | `data[].f` | string | – | data-flag string, kept verbatim | same |
| `water_level` | `data[].s` | string | m | present in the response; **not read** | same |
| `wind` | `data[].s` | string | m/s | wind speed | `coops_wind_9439040_20261101.json` |
| `wind` | `data[].d` | string | degrees true | wind direction | same |
| `wind` | `data[].g` | string | m/s | gust | same |
| `wind` | `data[].f` | string | – | flags | same |
| `wind` | `data[].dr` | string | compass | present; **not read** | same |
| `predictions` | `predictions[].t`, `.v` | string | UTC; m above MLLW | predicted tide | `coops_predictions_9439040_20261101.json` |
| `currents_predictions` | `current_predictions.units` | string | must contain `cm/s` | unit check | `coops_currents_predictions_PCT1106_20261201.json` |
| `currents_predictions` | `cp[].Time` | string | UTC | event time | same |
| `currents_predictions` | `cp[].Type` | string | – | `flood`, `ebb`, `slack` | same |
| `currents_predictions` | `cp[].Velocity_Major` | number | cm/s, flood positive | predicted speed on the principal axis | same |
| `currents_predictions` | `cp[].Depth` | string | m | prediction bin depth | same |
| `currents_predictions` | `cp[].Bin`, `.meanFloodDir`, `.meanEbbDir` | string, number | –, degrees | kept as JSON in `qualifier` | same |
| any | `error.message` | string | – | provider error or "No data was found" | `coops_nodata_salinity_9439040_20261201.json` |

### 6.5 Rate limits, chunking and pacing

**(a) Enforced by the code:** §3.2. Windows of 30 days (`noaa_coops`) and 31 days (`noaa_currents`); 2 s between current-prediction requests; no pacing for `noaa_coops` (5 requests per window). Scene-time path: at most 28 days per call, no retry (`insitu._dates`).

**(b) Documented by CO-OPS** (https://api.tidesandcurrents.noaa.gov/api/prod/):

| Statement | Value |
|---|---|
| 6-minute interval data | "Data length is limited to 1 month" |
| Hourly data | limited to 1 year |
| Tide predictions, intervals other than high/low | limited to 1 year |
| Current predictions | 1 year for `max_slack`, 1 month for other intervals |
| Request rate | no number published. CO-OPS says it may limit query volume from one customer under heavy load and recommends sleep statements between calls. |
| Key | the page does not mention one |

The "31 days" in the code comment is the project's reading of "1 month"; the page gives no day count. The HTTP 403 on a fast backfill is the project's own observation (code comment, 2026-12-20), not a documented limit.

### 6.6 Licensing and attribution

NOS information is "in the public domain, unless specifically annotated otherwise, and may be used freely by the public"; "NOS requests that attribution be given whenever NOS material is reproduced and re-disseminated." Raw data "have not been subjected to the National Ocean Service's quality control or quality assurance procedures" and are "released for limited public use as preliminary data" (https://tidesandcurrents.noaa.gov/disclaimers.html). Credit line used by the code: "Station data: NOAA CO-OPS and USGS." (`first_scene.py`).

### 6.7 Error handling

| Condition | Behaviour | Where; test |
|---|---|---|
| `error` with "No data was found" | no rows; `ParseResult.note` recorded in `raw_files.note`; never a zero | `NoaaCoops.parse`; `test_coops_no_data_is_a_note_not_an_error_or_zero` |
| any other `error` | `ValueError`; run fails and is recorded | `test_coops_other_errors_fail_loudly` |
| **Predictions carry no `metadata`** | coordinates come from an earlier response for the same station in the same run (`self._coords`); if none was seen, latitude and longitude are null and the parser returns no station. SQLite then has no station row; PostgreSQL has a `cei.station` row with `metadata_status` = `placeholder` (`PgStore.upsert_observations`) | `NoaaCoops.parse` comment "predictions responses carry no metadata"; `test_coops_predictions_inherit_coordinates_from_station_metadata` |
| Predictions quality | records have no `q` or `f`, so `quality_flag` and `qualifier` are null | `docs/DATA_DICTIONARY.md` §2.5 |
| Preliminary and verified | `q` kept per row; `update` re-reads 3 days and replaces rows | `update_overlap_days`; `docs/DATA_DICTIONARY.md` §1.3 |
| HTTP 403 | not retried; run fails. Mitigation is pacing (`noaa_currents`). | `Fetcher.RETRY_STATUSES` |
| HTTP 429, 5xx | retried with backoff (§3.1) | `Fetcher` |
| Unknown current event type, wrong units | `ValueError` | `NoaaCurrents.parse`; `test_range_error_fails_loudly_and_unknown_event_rejected` |
| Scene-time path: provider `error` or no `data` array | `ValueError`; the scene record keeps the feed as unmatched with the error type | `insitu._request_json`, `first_scene.collect_station_context` |

### 6.8 Source-to-model mapping (bulk path)

| Provider field | CEI entity · attribute | Conversion |
|---|---|---|
| – | `cei.source.source_id` = `noaa_coops` or `noaa_currents` | – |
| `metadata.id`, `.name`, `.lat`, `.lon` | `cei.station` · `station_id`, `name`, `latitude`, `longitude`, `horizontal_datum` = `WGS84`; `metadata_status` = `provider` | text to number |
| request `product` | `cei.observation.dataset` | – |
| `t` or `Time` | `cei.observation.timestamp_utc`, `time_basis` = `instant_utc` | parsed as UTC |
| `v` (`water_level`) | variable `water_level`, unit `m`, `vertical_datum` = `MLLW` | none |
| `v` (`predictions`) | variable `water_level_predicted`, unit `m`, `vertical_datum` = `MLLW` | none |
| `v` (`air_temperature`, `water_temperature`) | variables `air_temperature`, `water_temperature`, unit `degC` | none |
| `s`, `d`, `g` (`wind`) | three rows: `wind_speed` (m/s), `wind_direction` (deg_true), `wind_gust` (m/s) | none |
| `Velocity_Major` | `cei.observation.variable` = `current_velocity_major_predicted`, `unit` = `m/s`; `aggregation` = `event_max_flood`, `event_max_ebb` or `event_slack` | cm/s ÷ 100 |
| `Depth` | `cei.observation.depth_m` | text to number |
| `q` | `cei.observation.quality_flag` | – |
| `f`; for currents the JSON of `Bin`, `meanFloodDir`, `meanEbbDir` | `cei.observation.qualifier` | – |
| value text as received; provider unit | `cei.observation.original_value`, `original_unit` | – |
| response body hash | `cei.observation.raw_sha256`, which joins `cei.raw_file.sha256` (no foreign key: the hash is not unique in `raw_file`) | – |

---

## 7. USGS — Water Data OGC API

### 7.1 Endpoints

| Collection | URL | Constant (file) |
|---|---|---|
| continuous | `GET https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items` | `BASE` + `continuous/items` (`usgs_waterdata.py`); `USGS_URL` (`insitu.py`) |
| daily | `GET https://api.waterdata.usgs.gov/ogcapi/v1/collections/daily/items` | `BASE` + `daily/items` (`usgs_waterdata.py`) |
| next page | the `links[rel=next].href` of the previous page | `_next` (`usgs_waterdata.py`); `fetch_usgs` (`insitu.py`) |

### 7.2 Authentication

| Item | Fact | Source |
|---|---|---|
| Required | no | requests succeed without a key (fixtures captured keyless) |
| Optional variable | `USGS_API_KEY`; when set it is sent as query parameter `api_key` | `usgs_waterdata.py::plan`, `insitu.py::fetch_usgs` |
| Provider statement | key may be passed as `api_key` or as the `X-Api-Key` header; "Providing your own key means you can make more requests per hour before getting rate limited." | https://api.waterdata.usgs.gov/docs/ogcapi/keys/ |
| Redaction | `api_key` is replaced by `REDACTED` in the archive sidecar and the store | `core.SECRET_PARAMS`; `test_api_key_never_reaches_archive_or_store` |

### 7.3 Request parameters

| Name | Example | Meaning | Path |
|---|---|---|---|
| `monitoring_location_id` | `USGS-14246900` | site | both |
| `parameter_code` | `00060` | measured parameter | both |
| `time` | `2026-11-01T00:00:00Z/2026-11-30T23:59:59Z` (continuous); `2026-11-01/2026-11-30` (daily) | interval | both |
| `statistic_id` | `00003` | daily statistic; daily collection only | ingest |
| `f` | `json` | GeoJSON output | both |
| `limit` | `10000` (ingest, `page_size`); `1000` (scene-time) | page size | both |
| `offset` | `0` | first page | scene-time only |
| `api_key` | not shown | only when `USGS_API_KEY` is set | both |

Sites, parameters and statistics (`SERIES`, `PARAMETERS`, `STATISTICS` in `usgs_waterdata.py`; `USGS_PARAMETERS` in `insitu.py`):

| Site | Name (module docstring) | Continuous parameters | Daily (statistic `00003`, mean) |
|---|---|---|---|
| `USGS-14246900` | Columbia R. at Port Westward near Quincy, OR (tidal) | `00060`, `72137`, `63680`, `00065` | `00060`, `72137` |
| `USGS-14144700` | Columbia R. at Vancouver, WA (tidal) | `00060` | `00060` |
| `USGS-14105700` | Columbia R. at The Dalles, OR | `00060`, `00010` | `00060` |

| Code | Meaning | `ingest/` variable | `insitu.py` variable |
|---|---|---|---|
| `00060` | discharge | `discharge` | `instantaneous_discharge` |
| `72137` | tidally filtered discharge | `discharge_tidally_filtered` | `tidally_filtered_discharge` |
| `63680` | turbidity | `turbidity` | `turbidity` |
| `00065` | gage height | `gage_height` | not used |
| `00010` | water temperature | `water_temperature` | not used |

Statistic codes: `00011` instantaneous, `00003` daily mean, `00001` daily max, `00002` daily min, `00008` daily median.

### 7.4 Response fields read

Fixtures: `usgs_continuous_14246900_00060_page1.json`, `usgs_daily_14105700_00060.json`.

| Field | Type | Unit | Meaning | Example |
|---|---|---|---|---|
| `features[].properties.monitoring_location_id` | string | – | site; must equal the request | `USGS-14246900` |
| `.parameter_code` | string | – | must equal the request | `00060` |
| `.statistic_id` | string | – | statistic | `00011` |
| `.time` | string | ISO 8601 with offset (continuous); date (daily) | time | `2026-11-01T00:00:00+00:00`; `2026-11-02` |
| `.value` | string | see `unit_of_measure` | value | `-118000` |
| `.unit_of_measure` | string | – | provider unit | `ft^3/s` |
| `.approval_status` | string | – | `Provisional` or `Approved` | `Provisional` |
| `.qualifier` | null, string or list | – | provider qualifier | `null` |
| `.time_series_id` | string | – | series id; read by `insitu.py` only | `94e23e3f…` |
| `features[].geometry.coordinates` | [number, number] | degrees, longitude then latitude | site position | `[-123.183…, 46.181…]` |
| `links[rel=next].href` | string | URL | next page (cursor) | present in the continuous fixture |
| `.last_modified`, `numberReturned`, `timeStamp` | – | – | present; **not read** | – |

A negative discharge is the provider's value for upstream flow at a tidal gauge (`units.py`, `PLAUSIBLE_RANGES` comment "negative = tidal reversal (real)").

### 7.5 Rate limits, chunking and pacing

**(a) Enforced by the code:** 30-day windows; 4 s between requests ("keyless callers hit HTTP 429 at full speed (Dec 2026)"); 429 retried with at least 60 s wait (§3.1); page size 10000; at most 200 pages per series per window; next-page URL must be on `api.waterdata.usgs.gov` over https. Scene-time path: at most 28 days, 10 pages of 1000, no retry.

**(b) Documented by USGS** (https://api.waterdata.usgs.gov/docs/ogcapi/keys/): rate-limited requests receive 429 "Too Many Requests"; a key raises the hourly allowance; responses carry `X-RateLimit-Limit` and `X-RateLimit-Remaining`, and limits vary by endpoint. The numeric limit with and without a key is **not verified** (the page shows 1000 only as an example header value). The maximum `limit` is **not verified**. The code does not read the `X-RateLimit-*` headers.

### 7.6 Licensing and attribution

"USGS-authored or produced data and information are considered to be in the U.S. Public Domain"; USGS asks for credit, for example "Credit: U.S. Geological Survey" (https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits). Provisional data: "This information is preliminary or provisional and is subject to revision." (https://waterdata.usgs.gov/provisional-data-statement/).

### 7.7 Error handling

| Condition | Behaviour | Where; test |
|---|---|---|
| HTTP 429 | retried, minimum wait 60, 120, 180 … s, `Retry-After` honoured | `Fetcher._retry_delay`; `test_rate_limit_honours_retry_after_and_waits_at_least_a_minute` |
| **Provisional versus approved** | `approval_status` stored per row; each `update` re-reads 7 days, and a re-run replaces the row under the same key, so an approved value overwrites the provisional one | `update_overlap_days = 7`; `test_rerun_replaces_rows_instead_of_duplicating`; `docs/DATA_DICTIONARY.md` §1.3 |
| Empty window | zero features, zero rows, no error | `UsgsWaterData.parse` |
| Wrong site or parameter in the response | `ValueError` | `test_usgs_rejects_foreign_pagination_host_and_wrong_site` |
| Next link with an empty page; next link on another host | `ValueError` | `_next` |
| Timestamp without time zone | `ValueError` | `UsgsWaterData.parse` |
| Unknown unit for a variable | `ValueError` ("cannot convert …") rather than storing mixed units | `units.to_canonical`; `test_unit_conversion_is_exact_and_refuses_unknown_units` |
| Scene-time path: value ≤ −999900 or blank | stored as null | `insitu._number`; `tests/test_insitu.py::test_usgs_sentinel_is_missing` |

### 7.8 Source-to-model mapping (bulk path)

| Provider field | CEI entity · attribute | Conversion |
|---|---|---|
| – | `cei.source.source_id` = `usgs_waterdata` | – |
| `monitoring_location_id` | `cei.station.station_id`; `cei.station.name` is NULL (not in this response) | – |
| `geometry.coordinates` | `cei.station` and `cei.observation` · `longitude`, `latitude` | order is longitude, latitude |
| collection (`continuous`, `daily`) | `cei.observation.dataset` | – |
| `parameter_code` | `cei.observation.variable` via `PARAMETERS`; must exist in `cei.variable.variable` | – |
| `statistic_id` | `cei.observation.aggregation` via `STATISTICS` | – |
| `time` (continuous) | `timestamp_utc`, `time_basis` = `instant_utc` | to UTC |
| `time` (daily) | `timestamp_utc` = `<date>T00:00:00Z`, `time_basis` = `local_standard_day` | a date label, not an instant |
| `value` with `unit_of_measure` `ft^3/s` | `value` in `m3/s` | **× 0.028316846592** (`FT3S_TO_M3S`, exact) |
| `value` with unit `ft` (`00065`) | `value` in `m` | × 0.3048 (`FT_TO_M`); no fixture for this parameter |
| `value` with unit `_FNU` (`63680`) | `value` in `FNU` | identity (`_CONVERTERS`); no fixture for this parameter |
| `value` for `00010` | `value` in `degC` | provider unit string **not verified** (no fixture); `degC` and `degF` are accepted |
| `value` text, `unit_of_measure` | `original_value`, `original_unit` | verbatim |
| `approval_status` | `quality_flag` | – |
| `qualifier` | `qualifier` (a list is stored as JSON text) | – |
| body hash | `cei.observation.raw_sha256`, which joins `cei.raw_file.sha256` | – |

---

## 8. NOAA NDBC — standard meteorological files

### 8.1 Endpoints

URL patterns are built in `Ndbc.plan` (`ingest/sources/ndbc.py`); there is no single base constant.

| Dataset key on the request | URL pattern | Content |
|---|---|---|
| `realtime2` | `https://www.ndbc.noaa.gov/data/realtime2/{station}.txt` | last 45 days (`REALTIME_DAYS`), not quality-controlled |
| `stdmet_annual` | `https://www.ndbc.noaa.gov/data/historical/stdmet/{station}h{year}.txt.gz` | past years |
| `stdmet_monthly` | `https://www.ndbc.noaa.gov/data/stdmet/{Mon}/{station}{code}{year}.txt.gz` and `…/{Mon}/{station}.txt` | completed months of the current year; `code` = `1`–`9`, `a`, `b`, `c` (`MONTH_CODES`) |

All three are stored under one dataset, `stdmet`, so archive rows replace realtime rows (`Ndbc.parse` comment).

### 8.2 Authentication

None.

### 8.3 Request parameters and stations

No query parameters; station, year and month are in the path.

| Station | Name | Latitude, longitude | Source |
|---|---|---|---|
| `46029` | Columbia River Bar, 20 NM west of the river mouth | 46.148, −124.508 | `STATIONS` (`ndbc.py`) |
| `46243` | Clatsop Spit, OR (CDIP 162) | 46.215, −124.129 | `STATIONS` |

### 8.4 Response fields read

Whitespace text; first header row names the columns, second gives units. Units below are the fixture's own unit row (`ndbc_monthly_46029_nov2026_excerpt.txt`).

| Column (older name) | Type | Unit | Meaning | Missing marker (`COLUMNS`) | Variable |
|---|---|---|---|---|---|
| `YY` or `YYYY`, `MM`, `DD`, `hh`, `mm` | integers | UTC | time; two-digit years are 19xx; `mm` absent in old files | – | `timestamp_utc` |
| `WDIR` (`WD`) | number | degT | wind direction | `999` | `wind_direction` |
| `WSPD` | number | m/s | wind speed | `99` | `wind_speed` |
| `GST` | number | m/s | gust | `99` | `wind_gust` |
| `WVHT` | number | m | significant wave height | `99` | `wave_height_significant` |
| `DPD` | number | s | dominant wave period | `99` | `wave_period_dominant` |
| `APD` | number | s | average wave period | `99` | `wave_period_average` |
| `MWD` | number | deg | mean wave direction | `999` | `wave_direction_mean` |
| `PRES` (`BAR`) | number | hPa | air pressure | `9999` | `air_pressure` |
| `ATMP` | number | degC | air temperature | `999` | `air_temperature` |
| `WTMP` | number | degC | sea-surface temperature | `999` | `sea_surface_temperature` |
| `DEWP` | number | degC | dew point | `999` | `dewpoint_temperature` |
| `VIS`, `TIDE`, `PTDY` | – | – | present; **not read** | – | – |

`MM` marks missing values in realtime files (`ndbc_realtime2_46243_excerpt.txt`; `core.parse_number`). Fixtures: also `ndbc_annual_46029_1995_excerpt.txt` (two-digit year header). NDBC's own column definitions were **not verified** (the NDBC pages returned HTTP 403 to the documentation fetch on 2026-12-22).

### 8.5 Rate limits, chunking and pacing

**(a) Enforced by the code:** windows of 366 days; no pacing; one request per file. Shared retry rules (§3.1).

**(b) Documented by NDBC:** **not verified** (pages not readable on 2026-12-22).

### 8.6 Licensing and attribution

`docs/SOURCE_INVENTORY.md` records NDBC data as public domain and station 46243 as operated by CDIP (Scripps). NDBC's own terms and any CDIP citation request are **not verified**.

### 8.7 Error handling

| Condition | Behaviour | Where; test |
|---|---|---|
| HTTP 404 for an archive or realtime file | accepted (`allow_status=(404,)`); note "not published by NDBC (HTTP 404)"; no rows | `Ndbc.parse`; `test_ndbc_unpublished_archive_is_a_note` |
| Missing markers | value null, original text kept | `test_ndbc_modern_file_parses_missing_markers_as_null` |
| Column missing on every row (no such sensor) | that variable's rows are dropped; partial gaps stay as nulls | `parse_stdmet` comment |
| Realtime versus archive | `quality_flag` = `realtime_unqc` or `ndbc_archive_qc`; the file ingested last wins | `Ndbc.parse`; `test_ndbc_realtime_window_filter_and_unqc_flag` |
| Unrecognised header | `ValueError` | `parse_stdmet` |

### 8.8 Source-to-model mapping

| Provider field | CEI entity · attribute | Conversion |
|---|---|---|
| – | `cei.source.source_id` = `ndbc` | – |
| station id in the URL; `STATIONS` entry | `cei.station` · `station_id`, `name`, `latitude`, `longitude`; `extra.coordinates_from` | coordinates are constants in code, not from the response |
| all file kinds | `cei.observation.dataset` = `stdmet` | – |
| date and time columns | `timestamp_utc`, `time_basis` = `instant_utc` | – |
| each column in §8.4 | one row per column: `variable`, `value`, `unit`; `aggregation` = `instantaneous` | `degT` → `deg_true` (alias); others unchanged |
| column text | `original_value`, `original_unit` | – |
| file kind | `quality_flag` = `realtime_unqc` or `ndbc_archive_qc` | – |

---

## 9. NOAA NCEI — GHCN-Daily (Access Data Service)

### 9.1 Endpoint

`GET https://www.ncei.noaa.gov/access/services/data/v1` — `URL` (`ingest/sources/ncei_ghcnd.py`).

### 9.2 Authentication

None. The provider page does not state that a token is needed (NCEI API page, §14).

### 9.3 Request parameters

| Name | Value sent | Meaning |
|---|---|---|
| `dataset` | `daily-summaries` | GHCN-Daily |
| `stations` | `USW00094224` | Astoria Regional Airport (`STATIONS`) |
| `startDate`, `endDate` | `2026-11-01`, `2026-11-30` | inclusive dates |
| `dataTypes` | `TMAX,TMIN,PRCP,AWND,WSF2,WDF2` | elements (`ELEMENTS`) |
| `format` | `json` | – |
| `units` | `metric` | °C, mm, m/s |
| `includeAttributes` | `true` | return `<ELEMENT>_ATTRIBUTES` |
| `includeStationName` | `true` | return `NAME` |
| `includeStationLocation` | `1` | return `LATITUDE`, `LONGITUDE`, `ELEVATION` |

### 9.4 Response fields read

Fixture: `ncei_ghcnd_USW00094224_20261101.json` (a JSON list, one object per day).

| Field | Type | Unit | Meaning | Variable, aggregation |
|---|---|---|---|---|
| `STATION` | string | – | must equal the request | `station_id` |
| `NAME` | string | – | station name | `cei.station.name` |
| `LATITUDE`, `LONGITUDE` | string | degrees | position | station and row |
| `ELEVATION` | string | m | elevation | `cei.station.extra` key `elevation_m` |
| `DATE` | string | local standard-time day | day label | `timestamp_utc` |
| `TMAX` | string | degC | daily maximum air temperature | `air_temperature_max`, `daily_max` |
| `TMIN` | string | degC | daily minimum air temperature | `air_temperature_min`, `daily_min` |
| `PRCP` | string | mm | daily precipitation | `precipitation`, `daily_total` |
| `AWND` | string | m/s | average daily wind speed | `wind_speed`, `daily_mean` |
| `WSF2` | string | m/s | fastest 2-minute wind speed | `wind_speed`, `daily_fastest_2min` |
| `WDF2` | string | degrees true | direction of fastest 2-minute wind | `wind_direction`, `daily_fastest_2min` |
| `<ELEMENT>_ATTRIBUTES` | string | – | "measurement flag,quality flag,source flag[,obs time]" | `qualifier`; second field → `quality_flag` |

### 9.5 Rate limits, chunking and pacing

**(a) Enforced by the code:** windows of 366 days; one request per station per window; no pacing; shared retry rules.

**(b) Documented by NCEI:** the Access Data Service page states no rate limit and no request-size limit (§14). Whether an unpublished limit applies is **not verified**.

### 9.6 Licensing and attribution

`docs/SOURCE_INVENTORY.md` records the data as public domain. NCEI's metadata record asks users to cite the dataset (Menne et al., 2012, Global Historical Climatology Network - Daily (GHCN-Daily), Version 3, doi:10.7289/V5D21VHZ) and the article J. Atmos. Oceanic Technol., 29, 897-910, doi:10.1175/JTECH-D-11-00103.1; "NOAA and NCEI cannot provide any warranty as to the accuracy, reliability, or completeness of furnished data." (§14).

### 9.7 Error handling

| Condition | Behaviour | Where; test |
|---|---|---|
| Empty list or empty body | note "provider returned no records for this window"; no rows | `NceiGhcnd.parse`; `test_ncei_empty_window_is_a_note` |
| Non-list document | `ValueError` | `NceiGhcnd.parse` |
| Wrong station | `ValueError` | same |
| Element absent for a day | no row for it | same |
| Non-blank quality flag | value kept, flag stored | module docstring; `test_ncei_daily_elements_flags_and_location` |
| Late back-fill | each `update` re-reads 10 days | `update_overlap_days` |

### 9.8 Source-to-model mapping

| Provider field | CEI entity · attribute | Conversion |
|---|---|---|
| – | `cei.source.source_id` = `ncei_ghcnd` | – |
| `STATION`, `NAME`, `LATITUDE`, `LONGITUDE`, `ELEVATION` | `cei.station` · `station_id`, `name`, `latitude`, `longitude`, `extra.elevation_m` | text to number |
| – | `cei.observation.dataset` = `daily-summaries` | – |
| `DATE` | `timestamp_utc` = `<date>T00:00:00Z`, `time_basis` = `local_standard_day` | a date label, not a UTC instant |
| element value | `variable`, `aggregation`, `value`, `unit` per §9.4 | none (metric requested) |
| `<ELEMENT>_ATTRIBUTES` field 2 | `quality_flag` (null when blank) | – |
| `<ELEMENT>_ATTRIBUTES` whole | `qualifier` | – |

---

## 10. NOAA OISST v2.1 — CoastWatch ERDDAP (griddap)

### 10.1 Endpoints

| Use | URL | Constants (`ingest/sources/erddap_oisst.py`) |
|---|---|---|
| Coverage dates, final | `GET https://coastwatch.pfeg.noaa.gov/erddap/info/ncdcOisst21Agg_LonPM180/index.csv` | `SERVER`, `DATASET` |
| Coverage dates, preliminary | `GET …/erddap/info/ncdcOisst21NrtAgg_LonPM180/index.csv` | `PRELIM_DATASET` |
| Data, final | `GET …/erddap/griddap/ncdcOisst21Agg_LonPM180.csv?<query>` | dataset key `oisst_v21_daily` (`FINAL_KEY`) |
| Data, preliminary | `GET …/erddap/griddap/ncdcOisst21NrtAgg_LonPM180.csv?<query>` | dataset key `oisst_v21_daily_preliminary` (`PRELIM_KEY`) |

### 10.2 Authentication

None.

### 10.3 Request parameters

The query is one griddap constraint string (`ErddapOisst.plan`):

`sst[(<start>T12:00:00Z):(<end>T12:00:00Z)][(0.0)][(46.125):(46.375)][(-124.625):(-124.125)]`

| Part | Value | Meaning |
|---|---|---|
| variable | `sst` | sea-surface temperature |
| time | start and end at 12:00 UTC | daily fields; clipped to each product's `time_coverage_end` |
| `zlev` | `0.0` | surface |
| latitude | 46.125 to 46.375 (`LAT_RANGE`) | cell centres |
| longitude | −124.625 to −124.125 (`LON_RANGE`) | cell centres |

Six 0.25° cells west of the river mouth. There are no stations; each cell is given the id `oisst_<lat>_<lon>`.

### 10.4 Response fields read

Fixtures: `erddap_oisst_20261101.csv`, `erddap_oisst_nrt_20261101.csv`, `erddap_oisst_info_excerpt.csv`, `erddap_oisst_nrt_info_excerpt.csv`.

| Column or attribute | Type | Unit (row 2 of the CSV) | Meaning |
|---|---|---|---|
| `time` | string | UTC | daily field time, 12:00Z |
| `zlev` | number | m | level; must be present, value not stored |
| `latitude`, `longitude` | number | degrees_north, degrees_east | cell centre |
| `sst` | number | degree_C | daily mean SST of the cell; `NaN` for land or ice |
| info `NC_GLOBAL,time_coverage_end` | string | ISO 8601 | newest day available |
| info `NC_GLOBAL,time_coverage_start` | string | ISO 8601 | first day (used for the preliminary product) |

### 10.5 Rate limits, chunking and pacing

**(a) Enforced by the code:** windows of 92 days ("NOAA ERDDAP returned repeated 503s for year-long requests"); 5 s between requests; 503 retried; a 404 whose body says `Currently unknown datasetID` is retried (comment in `Fetcher`: seen on CoastWatch for `ncdcOisst21Agg_LonPM180`, 2026-12-20); requests are clipped to coverage so no empty future window is asked for.

**(b) Documented by the provider:** the CoastWatch ERDDAP information page states no request-rate or size limit (§14). Limits are therefore **not verified**.

### 10.6 Licensing and attribution

Dataset `license` attribute: "The data may be used and redistributed for free but is not intended for legal use, since it may contain inaccuracies." Title: "SST, Daily Optimum Interpolation (OI), AVHRR Only, Version 2.1, Final, Global, 0.25°, 1981-present, Lon+/-180"; institution NOAA NCEI; reference "Reynolds, et al.(2007) Daily High-Resolution-Blended Analyses for Sea Surface Temperature" (dataset info page, §14). The preliminary dataset's attributes were **not verified** for this document.

### 10.7 Error handling

| Condition | Behaviour | Where; test |
|---|---|---|
| Window after coverage end | no request planned for that product | `plan`; `test_oisst_plan_reads_coverage_end_and_clips_each_product` |
| Info lacks `time_coverage_end` | `ValueError` | `_read_coverage` |
| Columns or unit differ from `time,zlev,latitude,longitude,sst` / `degree_C` | `ValueError` | `test_oisst_rejects_unexpected_columns` |
| `NaN` cell | value null, original text kept | `core.parse_number` |
| Preliminary versus final | separate dataset keys, so neither overwrites the other; update window follows the final product | `test_oisst_preliminary_and_final_do_not_collide`, `test_oisst_update_window_follows_final_not_preliminary` |

### 10.8 Source-to-model mapping

| Provider field | CEI entity · attribute | Conversion |
|---|---|---|
| – | `cei.source.source_id` = `erddap_oisst` | – |
| `latitude`, `longitude` | `cei.station` · `station_id` = `oisst_<lat>_<lon>`, `name`, position, `extra.grid` = `0.25 degree` | a grid cell stored as a station |
| product | `cei.observation.dataset` = `oisst_v21_daily` or `oisst_v21_daily_preliminary` | – |
| `time` | `timestamp_utc` = 00:00Z of that day, `time_basis` = `utc_day` | 12:00Z → start of UTC day |
| `sst` | variable `sea_surface_temperature`, `aggregation` = `daily_mean_gridded`, unit `degC` | none |
| – | `depth_m` = `0.0` | constant |
| – | `quality_flag`, `qualifier` = null | none provided |

---

## 11. CMOP SATURN — OHSU / CRITFC ERDDAP (tabledap), brief

| Item | Fact | Source |
|---|---|---|
| Endpoint | `GET https://critfcweb.ohsu.edu/erddap/tabledap/<datasetID>.csv?<columns>&time>=<start>T00:00:00Z&time<<end+1 day>T00:00:00Z` | `SERVER`, `CmopSaturn.plan` (`ingest/sources/cmop_saturn.py`) |
| Auth | none; no environment variable | same |
| Datasets | 38 dataset ids, each one instrument at one station and depth (for example `saturn04_30_B_CT`) | `DATASETS` |
| Stations | `saturn02`, `saturn03`, `saturn04`, `saturn07`, `saturn09` with nominal coordinates | `STATIONS` |
| Columns requested | `time`, `latitude`, `longitude`, `depth2`, then per kind: CT `temperature`, `salinity`; Oxygen `oxygen`, `oxygensat`; Turbidity `turbidity`; Fluorometer `chlorophyll`; each with `<name>_qc` | `_BASE`, `_MEASURES`, `columns` |
| Chunking and pacing (code) | 31-day windows; no pacing; windows before a dataset's first day are skipped | §3.2; `plan` |
| Provider limits | **not verified** | – |
| License | dataset `license` attribute as recorded by the project on 2026-12-19: "This data may be redistributed and used without restriction. Data provided as is with no expressed or implied assurance of quality assurance or quality control". Not re-read for this document. | module docstring |
| Fixtures | 16 files `cmop_*`, including three real 404 "no data" answers | `tests/ingest/fixtures/` |

Response fields (fixture `cmop_saturn04_30_B_CT_20250701.csv`; other kinds `cmop_saturn04_30_F_Oxygen_20261219.csv`, `…_Turbidity_20250701.csv`, `…_Fluorometer_20250701.csv`):

| Column | Unit in CSV row 2 | Meaning | CEI variable | Unit stored | Conversion |
|---|---|---|---|---|---|
| `time` | UTC | sample time | `timestamp_utc` (`instant_utc`) | – | – |
| `latitude`, `longitude` | degrees_north, degrees_east | nominal position | row and `cei.station` position | degrees | – |
| `depth2` | cm | nominal depth, positive down | `depth_m` | m | ÷ 100 |
| `temperature` | degree_C | water temperature | `water_temperature` | degC | none |
| `salinity` | 1 | practical salinity | `salinity` | PSU | none |
| `oxygen` | ml/l | dissolved oxygen | `dissolved_oxygen` | mg/L | × 1.42905 (`O2_ML_PER_L_TO_MG_PER_L`) |
| `oxygensat` | percent | oxygen saturation | `dissolved_oxygen_saturation` | % | none |
| `turbidity` | 1 (NTU per the column comment) | turbidity | `turbidity_ntu` | NTU | none; kept apart from USGS `turbidity` in FNU |
| `chlorophyll` | microg/l | chlorophyll fluorescence | `chlorophyll_fluorescence` | ug/L | none |
| `<name>_qc` | – | flag 0–9 (list in `docs/DATA_DICTIONARY.md` §2.5) | `quality_flag` | – | nothing is filtered on it |

Other mapping: `cei.source.source_id` = `cmop_saturn`; `cei.station.station_id` = station name (for example `saturn04`); `cei.observation.dataset` = ERDDAP dataset id; `vertical_datum` null.

Error handling: an empty window comes back as HTTP 404 with "Your query produced no matching results"; it is accepted and recorded as a note (`NO_MATCH`; `test_404_no_matching_results_is_a_note`). Any other 404 fails (`test_other_404_fails_loudly`). Unexpected columns or units fail (`test_unexpected_columns_or_units_raise`). A dataset id outside `DATASETS` is refused (`CmopSaturn.__init__`).

---

## 12. Cross-source mapping

### 12.1 Fields common to every `ingest/` source

| Pipeline object and field (`ingest/core.py`) | CEI entity · attribute | Note |
|---|---|---|
| `Source.source_id`, `Source.title` | `cei.source` · `source_id`, `title`, `data_origin` | one row per pipeline; plus `scene_records`, the lineage source of scene loads |
| `Station.source_id`, `station_id`, `name`, `latitude`, `longitude`, `horizontal_datum`, `extra` | `cei.station` · the same seven columns (`extra` is jsonb), plus `metadata_status`, `data_origin`, `updated_at_utc` set by the store | key `(source_id, station_id)` |
| key of `units.CANONICAL_UNITS`, its unit | `cei.variable` · `variable`, `canonical_unit`, `plausible_min`, `plausible_max` | bounds from `units.PLAUSIBLE_RANGES`; rows are inserted by `db/migrations/0002_seed_vocabulary.sql`, not at ingest time |
| key of `units.SITE_RANGES`, its bounds | `cei.dataset_range` · `source_id`, `dataset`, `variable`, `plausible_min`, `plausible_max`, `reason` | rows are inserted by `db/migrations/0007_dataset_screening_ranges.sql` |
| `Observation.*` (18 fields: `source_id`, `dataset`, `station_id`, `timestamp_utc`, `time_basis`, `variable`, `aggregation`, `value`, `unit`, `original_value`, `original_unit`, `latitude`, `longitude`, `vertical_datum`, `depth_m`, `quality_flag`, `qualifier`, `raw_sha256`) | `cei.observation` · 18 columns of the same names, plus `ingested_at_utc`, `run_id`, `data_origin` set by the store | natural key `(source_id, dataset, station_id, variable, aggregation, timestamp_utc)` (`KEY_COLUMNS`); `(variable, unit)` must be a row of `cei.variable` |
| `RawPayload` and `Request` (`sha256`, `dataset`, `station_id`, redacted URL and parameters, `status`, `retrieved_at_utc`, `archive_path`, byte count), `ParseResult.note` | `cei.raw_file` · `sha256`, `source_id`, `dataset`, `station_id`, `request_url`, `request_params`, `http_status`, `retrieved_at_utc`, `archive_path`, `bytes`, `run_id`, `observations`, `note` (key: identity `raw_file_id`) | written by `PgStore.record_raw` (SQLite: `Store.record_raw`); credentials already redacted |
| run (`run_id`, `source_id`, `mode`, window start and end, start and finish time, `status`, request count, observation count, `error`, schema version) | `cei.ingest_run` · `run_id`, `source_id`, `mode`, `window_start`, `window_end`, `started_at_utc`, `finished_at_utc`, `status`, `requests`, `observations`, `error`, `schema_version`, `data_origin` | written by `PgStore.start_run`, `finish_run` (SQLite: `Store`) |

Timestamps are text `YYYY-MM-DDTHH:MM:SSZ` in the pipeline objects and in SQLite (`core.iso_utc`); every PostgreSQL time column is `timestamptz`, and a timestamp without a time zone is refused (`pg/store.py`, `aware_utc`). For `time_basis` other than `instant_utc` the timestamp is a day label, so it must not be compared with a scene instant without that rule (`docs/DATA_DICTIONARY.md` §2.1).

### 12.2 Variable names in the two station paths

The scene-time path (`insitu.py`) and the bulk path (`ingest/`) name the same measurements differently. The scene loader (`pg/scenes.py`, `CONDITION_KEYS`) translates when it writes `cei.scene_condition`: the canonical name goes to `variable`, the canonical unit to `unit`, the converted number to `value`, and the record's own number and unit to `original_value` and `original_unit`.

| Measurement | `insitu.py` row (in `station_context`) | `ingest/` canonical | Conversion when loading the scene-time value |
|---|---|---|---|
| CO-OPS water level | `variable` = `water_level_mllw`, `units` = `m`, `datum` = `MLLW` | `water_level`, `m`, `vertical_datum` = `MLLW` | rename only |
| CO-OPS wind | one row: `variable` = `wind_speed` (`m/s`), plus columns `wind_direction_degrees`, `wind_gust` | three rows: `wind_speed`, `wind_direction` (`deg_true`), `wind_gust` | split into three |
| CO-OPS wind time step | hourly (`interval=h`) | 6-minute (no `interval`) | different products; do not mix |
| USGS `00060` | `instantaneous_discharge`, `units` as delivered (`ft^3/s`) | `discharge`, `m3/s` | × 0.028316846592 |
| USGS `72137` | `tidally_filtered_discharge`, `ft^3/s` | `discharge_tidally_filtered`, `m3/s` | × 0.028316846592 |
| USGS `63680` | `turbidity`, units as delivered | `turbidity`, `FNU` | identity for `_FNU`. Not part of `station_context`, so no `cei.scene_condition` row is written for it |
| CO-OPS quality `q` | key `quality_level` | `quality_flag` (`cei.scene_condition.quality_flag`) | **the two paths use the word "quality" for different fields** |
| CO-OPS flags `f` | key `quality` | `qualifier` (`cei.scene_condition.qualifier`) | see above |
| USGS `approval_status` | key `quality` | `quality_flag` (`cei.scene_condition.quality_flag`); USGS key `qualifier` → `qualifier` | – |
| USGS series id | key `timeseries_id` | not kept | – |
| Timestamp text | `2025-08-22T19:24:00+00:00` | `2025-08-22T19:24:00Z` | same instant |
| Missing value | null; also USGS values ≤ −999900 | null | – |

Scene-match fields written per feed by `first_scene.match_station`: `matched`, `tolerance_minutes` (10 for water level, 60 for wind and discharge; `STATION_SOURCES`), `records_returned`, `non_null_records`, `nearest_offset_minutes`, `observation`. The Sentinel path adds `tide_context.<station>`: `lookback_hours` (3), `match_tolerance_minutes` (10), `at_overpass`, `before`, `change_m`, `direction` (`first_scene_sentinel.tide_change`). Values are the nearest non-null observation and are never interpolated.

Where the per-feed fields go: `matched` → `cei.scene_condition.matched`; `tolerance_minutes` → `tolerance_minutes`; `nearest_offset_minutes` → `offset_minutes`; `records_returned`, `non_null_records` → the same names; `observation.timestamp_utc` → `matched_timestamp_utc`; `observation.datum` → `vertical_datum`; the feed key → `record_key`; an error class → `error`. The station comes from `r.station_context.stations` (`station_id`) with `source_id` = `noaa_coops` or `usgs_waterdata`. `tide_context` goes to `cei.scene_tide_change` (§5.8). Full column list: `DATA_MODEL.md` §3.11–§3.12.

### 12.3 Cloud cover across scene providers

| Provider | Field | Unit | Rule in code |
|---|---|---|---|
| Planet | `cloud_cover` | fraction 0–1 | `search.build_query`: "Cloud cover must be a fraction from 0 to 1" |
| Planet | `clear_percent` | percent | ranking only (`rank_candidates`) |
| Sentinel-2 | `eo:cloud_cover` → `cloud_cover_percent` | percent 0–100 | `sentinel.search_scenes`: "max_cloud_cover must be 0..100 percent" |
| Landsat | `eo:cloud_cover`, `landsat:cloud_cover_land` → `cloud_cover_percent`, `land_cloud_cover_percent` | percent | `public_acquisitions._collect_scenes` |

All of these are tile-wide or scene-wide catalogue values, not cloud cover of the AOI (`results/first_scenes/README.md`, "Known limits").

---

## 13. How to add a source

1. Write `src/estuary_intelligence/ingest/sources/<name>.py` with a class that satisfies the `Source` protocol in `ingest/core.py`: attributes `source_id`, `title`, `max_chunk_days`, `update_overlap_days`; methods `plan(start, end, fetch) -> list[Request]` and `parse(payload: RawPayload) -> ParseResult`. Optional attributes: `min_request_interval` (pacing) and `update_dataset`.
2. Return standard `Observation` and `Station` objects. Register every new variable in `units.CANONICAL_UNITS` (and a bound in `PLAUSIBLE_RANGES`); `to_canonical` raises on an unknown unit.
3. Report an empty window through `ParseResult.note`, never as zeros. Use `Request.allow_status` for a status that means "not published".
4. Add the class to `_SOURCES` in `ingest/sources/__init__.py`.
5. Capture a real response as a fixture in `tests/ingest/fixtures/`, list it in that folder's README, and add offline tests. `tests/ingest/test_docs_cover_sources.py` fails unless `docs/SOURCE_INVENTORY.md` and `docs/DATA_DICTIONARY.md` name every registered source and variable.
6. Add the source to `docs/SOURCE_INVENTORY.md`, `docs/DATA_DICTIONARY.md` and this file (endpoint, auth, parameters, fields, limits, licence, mapping).
7. A credential, if one is needed, is read from an environment variable inside `plan`, and its parameter name must be in `core.SECRET_PARAMS` so it is redacted.

---

## 14. References, items not verified, and differences found

### 14.1 Official pages read on 2026-12-22

| Topic | URL |
|---|---|
| Planet Data API rate limits | https://docs.planet.com/develop/apis/data/ |
| Planet authentication | https://docs.planet.com/develop/authentication/ |
| CO-OPS Data API (limits, parameters) | https://api.tidesandcurrents.noaa.gov/api/prod/ |
| CO-OPS and NOS disclaimers | https://tidesandcurrents.noaa.gov/disclaimers.html |
| USGS API keys and rate limiting | https://api.waterdata.usgs.gov/docs/ogcapi/keys/ |
| USGS copyrights and credits | https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits |
| USGS provisional data statement | https://waterdata.usgs.gov/provisional-data-statement/ |
| NCEI Access Data Service | https://www.ncei.noaa.gov/support/access-data-service-api-user-documentation |
| NCEI GHCN-Daily metadata record | https://www.ncei.noaa.gov/access/metadata/landing-page/bin/iso?id=gov.noaa.ncdc:C00861 |
| OISST dataset attributes (ERDDAP info page) | https://coastwatch.pfeg.noaa.gov/erddap/info/ncdcOisst21Agg_LonPM180/index.html |
| CoastWatch ERDDAP information | https://coastwatch.pfeg.noaa.gov/erddap/information.html |
| Earth Search | https://element84.com/earth-search/ |
| Copernicus Sentinel legal notice | https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice |

Planet licence statements come from `docs/ACCESS_AND_ETHICS.md`, which lists its own source links; those Planet and ASU pages were not re-read for this document.

### 14.2 Not verified

| # | Item |
|---|---|
| 1 | Every Planet response field, type and unit in §4.4 against a real Planet response |
| 2 | Planet: which rate-limit class the item-assets request belongs to; maximum `_page_size` |
| 3 | Planet: product scope, quota, expiry, download and publication terms of the ASU account |
| 4 | Planet: definition and unit of `clear_percent` |
| 5 | Earth Search: rate limit, terms of use, maximum `limit` |
| 6 | LandsatLook STAC: limits and terms |
| 7 | CO-OPS: any numeric request-rate limit; the cause of the HTTP 403 seen on 2026-12-20 |
| 8 | USGS: numeric hourly limits with and without a key; maximum `limit`; provider unit strings for `00010`, `00065` and `63680` (no fixture) |
| 9 | NDBC: column definitions, request-rate guidance, terms of use, CDIP citation for 46243 (NDBC pages returned HTTP 403) |
| 10 | NCEI: whether an unpublished rate limit applies |
| 11 | CoastWatch ERDDAP: request limits; attributes of the preliminary dataset `ncdcOisst21NrtAgg_LonPM180` |
| 12 | CMOP ERDDAP: request limits; the `license` attribute was not re-read |

### 14.3 Differences between code and existing documents

| # | Difference | Files |
|---|---|---|
| 1 | Planet key variable: `README.md` and `docs/NEXT_STEPS.md` name `PL_API_KEY`; `docs/FIRST_SCENE.md` names `PLANET_API_KEY` (or the older `PL_API_KEY`). The code agrees with both only per command: `first_scene.py` reads both, `search.py` and `pilot.py` read `PL_API_KEY` only. | `README.md` lines 50, 57; `docs/NEXT_STEPS.md` line 57; `docs/FIRST_SCENE.md` line 10 |
| 2 | CO-OPS window: the bulk path uses 30-day windows and cites a 31-day provider limit; the scene-time path caps a call at 28 days; the provider page says "1 month". | `noaa_coops.py`; `insitu.py::_dates`; `docs/OPERATIONS.md` line 39 |
| 3 | "quality" means different CO-OPS fields in the two paths (§12.2). | `insitu.py::fetch_noaa`; `noaa_coops.py::parse` |
| 4 | `docs/DATA_DICTIONARY.md` §1.2 lists the `time_basis` row twice with different value lists; `core.py` defines nine values. | `docs/DATA_DICTIONARY.md` lines 68–69; `ingest/core.py` lines 34–42 |
| 5 | `docs/SOURCE_INVENTORY.md` lists `noaa_coops` wind without saying the bulk path stores 6-minute wind while the scene-time path requests hourly wind. | `docs/SOURCE_INVENTORY.md` line 15; `insitu.py` |
| 6 | The registry docstring says "sources that were verified reachable"; that statement is the earlier team's and was not re-checked here. | `ingest/sources/__init__.py` |

### 14.4 Credential handling: state on this branch (code read 2026-12-22; no keyed request was made)

| # | Path | State | Files; tests |
|---|---|---|---|
| 1 | Bulk path, failed fetch | **Fixed on this branch.** `Fetcher.get` builds its HTTP-status message with `redact_url(request.url)` and passes the final message, including the text of a `requests` exception, through `redact_text`, which replaces the value of any `api_key`, `apikey`, `token` or `key` parameter with `REDACTED`. The "pagination exceeded" message in `run_source` uses `redact_url` too. The message is what reaches the `[fail]` line and the run's `error` column. | `ingest/core.py` (`redact_text`, `Fetcher.get`, `run_source`); `tests/ingest/test_fetcher_redaction.py` |
| 2 | Bulk path into PostgreSQL | A second, wider pass: `PgStore.finish_run` and `PgStore.record_raw` apply `pg/store.py` `redact_text` (URL user-info, credential query parameters, any `…key=`, `…token=`, `…secret=`, `…password=` pair) to `cei.ingest_run.error` and `cei.raw_file.note`, and the `pg ingest` command applies it to its `[fail]` line. | `pg/store.py`, `pg/cli.py`; `tests/pg/test_store.py::test_api_key_never_reaches_ingest_run_error` |
| 3 | Bulk path into SQLite, errors other than a failed fetch | **Fixed on this branch.** `Store.finish_run` passes the error text through `redact_text` before writing `ingest_runs.error`, and both `[fail]` lines of `ingest/cli.py` print the redacted text. This covers parser messages that embed a provider-supplied URL, such as the one in the USGS pagination check. | `ingest/core.py`, `ingest/cli.py`; `tests/ingest/test_fetcher_redaction.py::test_sqlite_store_run_error_is_redacted` |
| 4 | Scene-time path | **Fixed on this branch.** `insitu._request_json` catches a `requests` exception and re-raises the same exception type with the message passed through `redact_text`, so the standalone command `python -m estuary_intelligence.insitu` no longer prints a keyed URL. The new exception is raised without a chained cause and keeps the original's `.response` and `.request`, so a caller can still read the status code; those objects hold the URL as sent and must not be printed. `first_scene.py` still reports its own sanitized `FirstSceneError`. | `insitu.py`; `tests/ingest/test_fetcher_redaction.py::test_insitu_request_error_has_no_key`, `::test_insitu_redacted_error_keeps_response_and_request` |

All four paths are covered by tests that use a labelled synthetic value. No keyed request was made: `USGS_API_KEY` is unset on this machine, and the key is optional.
