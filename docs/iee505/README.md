# Columbia Estuary Intelligence — information system (IEE 505): setup and run

How to build the PostgreSQL database, load it, check it and query it from a fresh checkout.

**Read this first.**

- The scene features this system stores are **unvalidated reflectance proxies**. Manual review is
  `pending` on every scene record. Nothing here is an analysis result or a finding.
- **The outputs in sections 5, 6 and 7 were captured on 2026-12-26** on a new, empty scratch database,
  with migrations 0001 to 0009 and the 30 scene records rebuilt that day (record schema 1.2). Section 8
  was run again the same day, with other output folders, and gave the same lines. The outputs of
  `migrate`, `validate` and `/health` are from 2026-12-27, with migrations 0010 and 0011 and without step 5.4.
- `VERIFICATION.md`, `STATUS.md` and section 2 of `HANDOFF.md` are dated records of 2026-12-22, with fewer
  migrations and the earlier scene records, so their counts differ from the ones here.
- **No real PlanetScope scene has been processed.** The only PlanetScope-shaped rows are synthetic.
- Every command in sections 2–8 was first run on 2026-12-22 on the development machine (macOS, Homebrew
  PostgreSQL 17.12, Python 3.14). The output shown is real and trimmed where marked `…`. The runs
  used a scratch database on the local cluster, dropped afterwards, so the one line that names the
  database (`database: host:port/dbname`) is trimmed from the blocks; section 5 says what it reads
  with the setup of section 4. Commands that were **not** re-run for this document are marked
  *(not re-run)* with the reason.

## 0. Start it with one command

```bash
scripts/cei start     # sections 3 to 7 in one go; run it again to bring the data up to date
scripts/cei status    # exit 0 only when the database and the API are healthy
scripts/cei stop      # stops both; the data stays
scripts/cei sample    # optional, before start: the small public sample store (network, needs zstd)
```

Without a store in `data/processed/cei.sqlite` it loads the scenes alone. Python packages and `sample`
need the network. Logs are in `outputs/run/`; `CEI_NO_OPEN=1` keeps the browser closed.

## 1. What needs the network

| Step | Network | Licensed service |
|---|---|---|
| `pip install` (section 3) | yes, the Python package index | no |
| Sections 4–9: local database, migrate, seed, `load-scenes`, `copy-sqlite`, `validate`, `serve`, `curl`, tests | **no** | no |
| `python -m estuary_intelligence.pg ingest <source> …` | **yes**, contacts NOAA, USGS or another public provider | no (public data; `USGS_API_KEY` optional) |
| `python -m estuary_intelligence.first_scene --provider sentinel …` | **yes**, Earth Search and public band files | no (open data) |
| `python -m estuary_intelligence.first_scene …` **without** `--dry-run` | **yes**, Planet | **yes — downloads one PlanetScope scene and uses account quota** |

**Do not run the Planet command without `--dry-run` unless the owner has approved it.** It needs
`PLANET_API_KEY` (or `PL_API_KEY`), which is not set on the development machine, and it has never
been run against Planet (`docs/FIRST_SCENE.md`, `API_ACCESS.md` §2). The live `ingest` command
ran once for all 16 sources on 2026-12-26 (`TRACEABILITY.md`, note 1); the automated tests use
recorded responses only. With
`--mode update` and no dates it also reads the last 60 days again once a week, as a second run, for the
five sources named in `API_ACCESS.md` §3.2.

## 2. Prerequisites

| Need | Version | Check |
|---|---|---|
| Python | 3.11 or newer (`pyproject.toml`) | `python3 --version` |
| PostgreSQL server and client tools: `initdb`, `pg_ctl`, `psql`, `createdb` on `PATH` | 15 or newer; only 17.12 was tested | `psql --version` |
| `curl` | any | for the API examples |

Homebrew note (macOS): the development machine has Homebrew PostgreSQL 17.12 with the tools in
`/opt/homebrew/bin`. `brew install postgresql@17` is the usual way to get it *(not re-run)*; if the
tools are not on `PATH` afterwards, add Homebrew's `postgresql@17/bin` directory to it. The Homebrew
background service does not need to be running: `scripts/pg_local.sh` starts its own cluster on
port 55432.

Docker is **not** required and is **not supported**: it is not installed on the development machine
and no container file exists.

## 3. Install

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[pg]" -r requirements.txt
```

*(Not re-run for this document: it needs the package index, and the existing `.venv` was used.
`.venv/bin/python -m pip show psycopg` reports version 3.3.10 there. The independent verifier ran
these two lines in a new clone, `VERIFICATION.md` §1.)* The extra `pg` adds `psycopg[binary]`; it is the
only dependency this project added (`pyproject.toml`).

## 4. Start the local database

```bash
scripts/pg_local.sh start
export CEI_DATABASE_URL="$(scripts/pg_local.sh url)"
```

```text
pg_local: already running
postgresql://cei@127.0.0.1:55432/cei
```

On first use it prints `creating cluster in …/.pgdata`, `started on 127.0.0.1:55432` and
`created database cei` instead. The cluster lives in `.pgdata/` (git-ignored), listens on
`127.0.0.1` only and uses trust authentication: the URL has **no password and nothing secret in
it**. For any other database, set `CEI_DATABASE_URL` yourself and never put its value in a file.
`CEI_PG_PORT` changes the port.

## 5. Build and load

All commands are `python -m estuary_intelligence.pg <command>`; `--help` on each lists its options.
They read the connection from `CEI_DATABASE_URL` and print only `host:port/dbname`.

### 5.1 Migrate

```bash
.venv/bin/python -m estuary_intelligence.pg migrate
```

```text
…
  applied 0001_core_ingest.sql  sha256 b6c5a544…
  applied 0002_seed_vocabulary.sql  sha256 1e5ad517…
  applied 0003_scenes.sql  sha256 197e246d…
  applied 0004_views_functions.sql  sha256 ddd4a7be…
  applied 0005_row_level_security.sql  sha256 8eb310d3…
  applied 0006_revoke_truncate_and_sqlite_copy_mode.sql  sha256 c2b78b4d…
  applied 0007_dataset_screening_ranges.sql  sha256 0ae51326…
  applied 0008_crab_per_tow_and_copy_record.sql  sha256 c7e57f7d…
  applied 0009_sentinel_medians_at_or_below_zero.sql  sha256 287e288b…
  applied 0010_review_time_finite_numbers_and_origins.sql  sha256 e5cd3273…
  applied 0011_observation_series_index.sql  sha256 bd147f29…
11 migration(s) applied, 0 already applied; schema is up to date
```

The trimmed first line is `database: host:port/dbname`, naming the database of `CEI_DATABASE_URL`
and nothing else of the URL: `database: 127.0.0.1:55432/cei` with the setup of section 4. `migrate`,
`load-scenes` and `copy-sqlite` print it. Each hash is printed in full (64 characters).

Run it again and it changes nothing:

```text
…
nothing to do: all 11 migration(s) already applied
```

`migrate --status` lists applied and pending files without changing anything.

### 5.2 Synthetic seed (optional)

```bash
.venv/bin/python -m estuary_intelligence.pg migrate --seed
```

```text
…
nothing to do: all 11 migration(s) already applied
seed loaded: synthetic_seed.sql
```

Every seed row is fabricated and labelled `data_origin = 'synthetic'` with ids starting
`SYNTHETIC_SEED_` (`DATA_MODEL.md` §9). Loading it again replaces its own rows. The API hides
synthetic rows unless `include_synthetic=true` is given.

### 5.3 Load the real Sentinel-2 scene records

```bash
.venv/bin/python -m estuary_intelligence.pg load-scenes
```

```text
…
run e60dce6a68ef472a932c2bb5f8640a74: 30 record file(s) read, 30 scene(s) loaded (0 synthetic), 0 rejected; run status succeeded
```

With no path it reads `results/first_scenes/`. A second run printed the same line with a new run id
and left 30 scenes. It exits 1 if any record is rejected and prints `REJECTED <path>: <reason>`.

**A database loaded with the earlier records needs `load-scenes` again**: all 30 files were rebuilt on
2026-12-26. Tried on a scratch database that held the 30 records of schema 1.1: `validate --records-dir`
failed 3 of its 17 checks, `load-scenes` updated the 30 scenes in place, and all 17 passed.

**Record a review** after looking at a scene's preview image. A person does this; no scene of this
repository has been reviewed. A note is required for `accepted` and `rejected`. The API returns it, so
put no name or email address in it.

```bash
.venv/bin/python -m estuary_intelligence.pg review sentinel-2-l2a <provider_scene_id> \
    --status accepted --note "what you saw"
```

It prints the review as it was and as it is now, with the start of the record's hash and the time it was
loaded. If the record file on disk is newer than the loaded one, it stops and asks for `load-scenes` first.
`load-scenes` keeps a review as long as the record file is the same. If the record changed, the scene is
`pending` again, the earlier review stays in the note, and `load-scenes` and `scripts/cei start` name the
scene (`DATA_MODEL.md` §3.8). `--status pending` takes a review back.

**Commit `results/scene_reviews.jsonl` after a review.** A review is a person's work and cannot be made again
from other files, so `review` also writes it there, and `load-scenes` reads it. Without that commit it exists
on this computer only. This repository is public, so the notes are public from then on.

To try the command without touching your own reviews, use a scratch database and give both `load-scenes` and
`review` a file of their own, for example `--reviews-file outputs/trial_reviews.jsonl` (first `mkdir -p outputs`,
which a fresh checkout does not have): without that option a review of any database goes into the file above.

### 5.4 Copy a week of station observations from the SQLite store (optional)

This step needs an existing CEI SQLite store. **A fresh checkout does not have one** (`data/` is
git-ignored); it is produced by the existing ingestion commands or restored from the project's
data-store release (`docs/DATA_STORE.md`), both of which use the network. Skip this step if you have
none: sections 6–8 work without it, except the `/observations` example.

```bash
.venv/bin/python -m estuary_intelligence.pg copy-sqlite --sqlite data/processed/cei.sqlite \
    --source noaa_coops --source usgs_waterdata --start 2026-10-18 --end 2026-10-24 --quiet
```

Run here with `--sqlite` pointing at the store in the owner's main checkout (opened read-only, about
3.3 GB; the command took about 7 seconds). Trimmed report:

```text
[
  {"source_id": "noaa_coops", "status": "succeeded", "window_start": "2026-10-18", "window_end": "2026-10-24",
   "stations_copied": 2, "rows_read": 11760, "rows_written": 11760, "rows_new": 11760, "rows_kept": 0,
   "rows_skipped_unknown_vocabulary": 0, "rows_skipped_invalid": 0, "raw_files_copied": 5, … },
  {"source_id": "usgs_waterdata", "status": "succeeded", "window_start": "2026-10-18", "window_end": "2026-10-24",
   "stations_copied": 3, "rows_read": 9100, "rows_written": 9100, "rows_new": 9100, "rows_kept": 0,
   "rows_skipped_unknown_vocabulary": 0, "rows_skipped_invalid": 0, "raw_files_copied": 22, … }
]
```

11,760 + 9,100 = 20,860 observations. Each copy is recorded as one `cei.ingest_run` row per source
with `mode = 'sqlite_copy'` (migration 0006), so it is told apart from a provider backfill. The full
store was copied into another local database on 2026-12-26: 7,344,345 observations from 16 sources in
10 minutes 20 seconds, and 0.7 seconds to repeat it with nothing new. Every one of the 5,348 series
(source, dataset, station, variable) then had the same row count, minimum, maximum, sum and first and
last time in both stores. The independent verifier got the same
row numbers at commit `c80ee9f` (`VERIFICATION.md` §3.2).

**Run it again to refresh.** The same command took 0.3 seconds the second time and reported, for each
source:

```text
   "stations_copied": 0, "rows_read": 0, "rows_written": 0, "rows_new": 0, "rows_kept": 0, …
   "note": "nothing new: no SQLite run since earlier copies wrote to this selection; observations were not read or compared"
```

A repeat reads only what SQLite runs wrote since the earlier copies, and a row that was ingested later
than the one in SQLite stays (`rows_kept`). It compares the lists of runs, not the rows, so it does not
notice a row that someone changed or deleted by hand. `DATA_MODEL.md` §5.10 gives the rules, the limits
and the way out.

**A database that was filled before migration 0008** needs `migrate` once and then one copy from the newest
SQLite store. That copy also corrects what earlier copies left wrong.

### 5.5 Row counts after 5.1–5.4

Counted with `psql "$CEI_DATABASE_URL"` on the scratch database on 2026-12-26, after 5.3 and 5.4 had each
been run twice. Before the copy the counts were `station` 6, `ingest_run` 5, `observation` 2,004 and
`raw_file` 2:

| Table | Rows | Of which |
|---|---:|---|
| `schema_migrations` | 9 | |
| `dataset_range` | 6 | seeded by migration 0007 |
| `variable` | 88 | seeded by migration 0002 |
| `source` | 20 | 16 pipelines + `scene_records` (migrations) + 3 synthetic seed sources |
| `season` | 4 | |
| `station` | 9 | 3 synthetic; 5 with provider metadata; 1 placeholder (`noaa_coops`/`9440581`) |
| `ingest_run` | 9 | 3 seed, 2 scene loads, 4 copies (each run of 5.4 adds one per source) |
| `sqlite_copy` | 2 | one per copy that brought something new |
| `observation` | 22,864 | 2,004 synthetic seed + 20,860 copied |
| `raw_file` | 29 | 2 seed + 27 copied |
| `scene` | 34 | 30 real Sentinel-2 + 4 synthetic seed |
| `scene_feature` | 34 | one per scene |
| `scene_check` | 265 | 240 on the real scenes (8 each) + 25 synthetic seed |
| `scene_condition` | 204 | 180 on the real scenes: 161 matched, 19 unmatched (NULL value); 24 synthetic seed |
| `scene_tide_change` | 62 | 60 on the real scenes (2 each) + 2 synthetic seed |

These are counts of what was loaded. They are not results about the estuary.

## 6. Validate

```bash
.venv/bin/python -m estuary_intelligence.pg validate --records-dir results/first_scenes
```

```text
PASS  scenes_without_features                        offending=0      scenes with no scene_feature row
PASS  scenes_missing_expected_conditions             offending=0      scene x expected variable with no scene_condition row (…)
PASS  matched_conditions_null_or_beyond_tolerance    offending=0      …
…
PASS  record_files_vs_scenes                         offending=0      record files vs scene rows (30 record file(s) read, 30 scene row(s) loaded from a record)
PASS  record_scene_fields                            offending=0      stored scene fields that differ from the record JSON
PASS  record_feature_values                          offending=0      stored feature values that differ from the record JSON
PASS  record_condition_values                        offending=0      stored condition and tide-change values that differ from the record JSON
19 checks: 19 passed, 0 warning(s), 0 failed
```

Exit status 0. On 2026-12-26 the 17 checks of that day passed both before and after step 5.4; the two
raw-file checks added since have not been run after that step. Without `--records-dir` only the 15
database checks run. Exit 1 means a check failed; exit 2 means it could not run. The checks are
listed in `API_REFERENCE.md` §5. "Passed" here means the stored rows are consistent with the
schema's rules and equal to the record files; it says nothing about the scientific meaning of the
values.

## 7. Serve and query

```bash
.venv/bin/python -m estuary_intelligence.pg serve          # http://127.0.0.1:8765, Ctrl-C to stop
```

```text
CEI read API on http://127.0.0.1:8765/ (read-only; Ctrl-C to stop)
```

(Run here with `--port 8797`; the default is 8765.) The server is local, uses one thread per request and is
**unauthenticated**; do not expose the port. In a second terminal:

**Health**

```bash
curl -s http://127.0.0.1:8765/health
```

```json
{"status":"ok","api_version":"1.2.0","read_only":true,"database":{"reachable":true,"migrations_applied":11,"latest_migration":"0011_observation_series_index.sql"}}
```

**Scenes in a date range, filtered by a recorded condition**

```bash
curl -s "http://127.0.0.1:8765/scenes?start=2025-08-01&end=2025-09-30&tide_direction=rising&limit=5"
```

```json
{"total":3,"limit":5,"offset":0,"items":[
 {"provider":"sentinel-2-l2a","provider_scene_id":"S2B_T10TDS_20250807T191540_L2A",
  "acquired_utc":"2025-08-07T19:21:43.503Z","season":"summer","data_origin":"real","record_mode":"live",
  "cloud_cover":{"value":0.7053598200000001,"unit":"fraction","original_value":70.535982,"original_unit":"percent"},
  "usable_by_automated_criteria":true,"failed_checks":[],"manual_review_status":"pending",
  "attribution":"Contains modified Copernicus Sentinel data 2025. Station data: NOAA CO-OPS and USGS.",
  "scientific_caveat":"Unvalidated reflectance proxies over AOI pixels that pass the scene-classification mask and NDWI > 0. Not turbidity, not plume extent. …",
  "conditions_recorded":6,"conditions_matched":6,
  "conditions":[
   …,
   {"variable":"discharge_tidally_filtered","matched":true,"value":3426.338437632,"unit":"m3/s",
    "original_value":121000.0,"original_unit":"ft^3/s","source_id":"usgs_waterdata","station_id":"USGS-14246900",
    "matched_timestamp_utc":"2025-08-07T19:00:00Z","offset_minutes":21.73,"tolerance_minutes":60.0,"quality_flag":"Provisional", …},
   {"variable":"water_level","matched":true,"value":1.7,"unit":"m","vertical_datum":"MLLW",
    "source_id":"noaa_coops","station_id":"9439040","matched_timestamp_utc":"2025-08-07T19:24:00Z",
    "offset_minutes":2.27,"tolerance_minutes":10.0,"quality_flag":"v", …}, …],
  "tide_changes":[
   {"station_id":"9439040","lookback_hours":3.0,"at_overpass":{"timestamp_utc":"2025-08-07T19:24:00Z","value":1.7,"unit":"m"},
    "before":{"timestamp_utc":"2025-08-07T16:24:00Z","value":0.269,"unit":"m"},
    "change":{"value":1.431,"unit":"m"},"direction":"rising", …}, …],
  "features":{"validation_status":"unvalidated","note":"Unvalidated reflectance proxies, returned as stored. …", …}},
 …]}
```

The catalog's cloud cover is for the whole tile, not for the area of interest, so a high value and
`usable_by_automated_criteria: true` can stand side by side.

Other totals from the same database: `/scenes` 30; `/scenes?include_synthetic=true` 34;
`/scenes?usable=true` 18 and `?usable=false` 12; `/scenes?manual_review_status=pending` 30;
`/scenes?provider=planetscope` 0 (the only PlanetScope rows are synthetic and hidden by default).
Of the 12, 6 fail only `offshore_haze_measure_within_limit`, 3 fail only `wind_matched` and 3 fail both.

**Observations at one station (needs step 5.4)**

```bash
curl -s "http://127.0.0.1:8765/observations?station_id=9439040&variable=water_level&start=2026-10-20T19:00:00Z&end=2026-10-20T19:18:00Z"
```

```json
{"station_id":"9439040","variable":"water_level","unit":"m","start":"2026-10-20T19:00:00Z","end":"2026-10-20T19:18:00Z",
 "total":3,"limit":1000,"offset":0,"items":[
 {"timestamp_utc":"2026-10-20T19:00:00Z","time_basis":"instant_utc","value":1.84,"unit":"m","original_value":"1.84","original_unit":"m",
  "aggregation":"instantaneous","dataset":"water_level","source_id":"noaa_coops","vertical_datum":"MLLW","depth_m":null,
  "quality_flag":"v","qualifier":"0,0,0,0","screen_flag":"pass","data_origin":"real"}, …]}
```

One station can report a variable at several depths. `/series?station_id=…` lists the datasets and depths
it has, and `/observations` can be limited to one of them (`API_REFERENCE.md` §3.6, §3.8).

**Errors are JSON too**

```bash
curl -s "http://127.0.0.1:8765/scenes?provider=landsat"      # HTTP 400
curl -s -X POST http://127.0.0.1:8765/scenes                 # HTTP 405, Allow: GET, HEAD
```

```json
{"error":{"code":"invalid_parameter","message":"expected one of: planetscope, sentinel-2-l2a","parameter":"provider"}}
{"error":{"code":"method_not_allowed","message":"This API is read-only: use GET or HEAD."}}
```

A well-formed value that is out of range is a 400 as well, for example `/scenes?end=9999-12-31`
(`"parameter":"end"`) and `/scenes?offset=99999999999999999999999` (`"parameter":"offset"`); the
limits are in `API_REFERENCE.md` §2. An unknown scene (`/scenes/sentinel-2-l2a/NOPE`) answered 404.
All endpoints and parameters:
`API_REFERENCE.md`, or `GET /openapi.json`.

## 8. Optional: a synthetic PlanetScope record

This rehearses the PlanetScope path with built-in synthetic responses and rasters: no key, no
network, no real data.

```bash
.venv/bin/python -m estuary_intelligence.first_scene --start 2026-07-01 --end 2026-08-01 --dry-run
.venv/bin/python -m estuary_intelligence.pg load-scenes outputs/first_scene_dry_run
```

```text
SYNTHETIC DRY RUN (no real data): scene SYNTHETIC_20260701_B processed. … Record: outputs/first_scene_dry_run/SYNTHETIC_20260701_B/first_scene_record.json. …
run 329a23cb95d944a68a8509c1c60abc6e: 1 record file(s) read, 1 scene(s) loaded (1 synthetic), 0 rejected; run status succeeded
```

The row is stored as `provider = planetscope`, `data_origin = synthetic`,
`record_mode = dry_run_synthetic`.

**Consequence for section 6.** After this step, `validate --records-dir results/first_scenes` exits
1 on `record_files_vs_scenes` ("SYNTHETIC_20260701_B has a scene row loaded from a record but no
file was found"), because that record file is not under the directory given. This is the check
working as written, not a data fault. Plain `validate` (13 database checks then, 15 now) still passed.

## 9. Run the tests

```bash
.venv/bin/python -m pytest -q
```

The PostgreSQL tests create and drop their own uniquely named database on the server named by
`CEI_TEST_DATABASE_URL` (default: `postgresql://cei@127.0.0.1:55432/postgres`, the local cluster's
`postgres` database on port 55432); they never touch the `cei` database. If `psycopg` is missing or
no server answers, they are skipped with the reason (`tests/pg/conftest.py`). No test uses the
network.

**If your cluster is not on port 55432** (you started it with `CEI_PG_PORT`, section 12), the tests
do not follow `CEI_DATABASE_URL`: set the test variable too, or they look for a server on the
default port. They would then all be skipped, or would create their temporary databases on whatever
other server listens there.

```bash
export CEI_TEST_DATABASE_URL="postgresql://cei@127.0.0.1:<port>/postgres"
.venv/bin/python -m pytest -q -rs          # -rs prints the reason for every skip
```

Test counts are recorded in one place only, `TEST_RESULTS.md`, with the commit they were measured
at and the exact commands; this file does not repeat them. The baseline before this project was
488 passed, 13 skipped at commit `1df29c7` (`STATUS.md`). The per-requirement checks are in
`VALIDATION_CHECKLIST.md` and `TRACEABILITY.md`.

## 10. Stop and reset

```bash
scripts/pg_local.sh status     # running or stopped
scripts/pg_local.sh stop       # stop the server; data stays in .pgdata/
scripts/pg_local.sh reset      # stop, DELETE .pgdata/, start again with an empty database
```

`status` was run (`pg_local: running on 127.0.0.1:55432 (data: …/.pgdata)`). `stop` and `reset`
*(not re-run here: other work was using the same cluster; the independent verifier ran `start` and
`stop` on a cluster of its own on another port, `VERIFICATION.md` §1 and §12, and did not run
`reset`)*; `reset` is the command the data architect
used for the clean-state checks in `DATA_MODEL.md` §10. `reset` deletes every database in the local
cluster. After a reset, repeat sections 4–5. The scene reviews come back with `load-scenes` from
`results/scene_reviews.jsonl`; a review that `load-scenes` called "only in this database" does not, so run
`review` for it again before the reset.

## 11. Without PostgreSQL: the SQLite fallback

The SQLite store is the project's existing store and is unchanged by this work.

| Works without PostgreSQL | Does not |
|---|---|
| `python -m estuary_intelligence.ingest sources`, `check`, `backfill`, `update`, `export`, `dashboard` (SQLite at `data/processed/cei.sqlite`; the fetching commands use the network) | schema `cei`, its constraints and views |
| `python -m estuary_intelligence.first_scene … --dry-run`, and the scene record files in `results/first_scenes/` | `load-scenes`, `copy-sqlite`, `validate` |
| The pre-existing test suite; the PostgreSQL tests are skipped with a stated reason | the read API (`serve`) and the query module |
| Importing the package without `psycopg` installed (`tests/pg/test_store.py`) | |

There is no SQLite version of the scene tables or the API. The fallback keeps the existing
pipelines usable; it does not provide this information system.

## 12. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `No database URL: set CEI_DATABASE_URL or pass --database-url …` (exit 2) | `export CEI_DATABASE_URL="$(scripts/pg_local.sh url)"` in this shell. |
| `API NOT STARTED: no database URL: set the CEI_DATABASE_URL environment variable` (exit 2) | Same. |
| The database is unreachable. `migrate`: `MIGRATION FAILED: could not connect to the database (OperationalError). Check CEI_DATABASE_URL and that the server is running (scripts/pg_local.sh status).` (exit **1**). `load-scenes`: the same text after `ERROR:` (exit 2). `validate`: `VALIDATION NOT RUN: could not connect to the database (OperationalError); check CEI_DATABASE_URL and that the server is running` (exit 2) | `scripts/pg_local.sh status`, then `start`. No message shows the URL. |
| `pg_local: 'initdb' not found on PATH (install PostgreSQL 15+)` | Install PostgreSQL or add its `bin` directory to `PATH` (section 2). |
| `pg_local: server did not start; see …/.pgdata/server.log` | Usually port 55432 is in use: `CEI_PG_PORT=55433 scripts/pg_local.sh start`, export the URL again with the same variable set (`export CEI_DATABASE_URL="$(CEI_PG_PORT=55433 scripts/pg_local.sh url)"`), **and** point the tests at the new port: `export CEI_TEST_DATABASE_URL="postgresql://cei@127.0.0.1:55433/postgres"`. Without the last step the tests still target port 55432 (section 9). |
| Migration runner refuses: an applied file's SHA-256 changed, or an applied file is missing | Applied migrations are never edited; restore the file and add a new migration. On a throwaway local database, `scripts/pg_local.sh reset`. |
| `/scenes` returns `"total": 0` on a seed-only database | Synthetic rows are hidden by default; add `include_synthetic=true`. |
| `copy-sqlite`: `ERROR: this database lacks migration 0008, which copy-sqlite needs; …` (exit 2) | Run `python -m estuary_intelligence.pg migrate`, then the copy again. Nothing was written. |
| `copy-sqlite` reports `nothing new` but rows are missing or differ | Rows were changed or deleted by hand, or an earlier copy came from a trimmed store. Delete the rows of `cei.sqlite_copy` and copy again (`DATA_MODEL.md` §5.10). |
| `load-scenes` exits 1 with `REJECTED <path>: <reason>` | That record was not loaded; the others were. Fix or remove the file and run again. |
| `validate --records-dir …` fails on `record_files_vs_scenes` | A scene was loaded from a record outside that directory (section 8), or a record file changed after loading. |
| PostgreSQL tests all skipped | The reason is printed with `pytest -q -rs`: no server on the test URL, or `psycopg` not installed. On a non-default port, set `CEI_TEST_DATABASE_URL` (section 9). |
| `psycopg is not installed; install the optional extra: pip install 'columbia-estuary-intelligence[pg]'` | Install the `pg` extra (section 3). |

*(The first three rows and the `validate` failure were reproduced; row 3 was run on 2026-12-22 with
`CEI_DATABASE_URL` pointing at a closed port, and its messages and exit codes are copied from that
run. The others are taken from `scripts/pg_local.sh`, `pg/migrate.py` and `pg/store.py`.)*

## 13. Map of the deliverables

| Deliverable | File |
|---|---|
| Requirements, user stories, acceptance criteria | `docs/iee505/REQUIREMENTS.md` |
| Data model, data dictionary | `docs/iee505/DATA_MODEL.md` |
| ER diagram | `docs/iee505/er_diagram.mmd`, `.svg`, `.png` |
| Migrations and synthetic seed | `db/migrations/0001…0011_*.sql`, `db/seeds/synthetic_seed.sql` |
| Local database script | `scripts/pg_local.sh` |
| Access to external providers | `docs/iee505/API_ACCESS.md` |
| Ingestion layer | `src/estuary_intelligence/pg/store.py`, `scenes.py`, `cli.py`, `migrate.py` |
| Query module and read API | `src/estuary_intelligence/pg/query.py`, `api.py`; reference `docs/iee505/API_REFERENCE.md` |
| Data-validation command | `src/estuary_intelligence/pg/validate.py` |
| Tests | `tests/pg/`, `tests/ingest/` (plus the pre-existing suite in `tests/`) |
| Test results | `docs/iee505/TEST_RESULTS.md` |
| Validation checklist | `docs/iee505/VALIDATION_CHECKLIST.md` |
| Traceability matrix | `docs/iee505/TRACEABILITY.md` |
| Architecture | `docs/iee505/ARCHITECTURE.md`, `architecture.mmd`, `.svg`, `.png` |
| This file | `docs/iee505/README.md` |
| Report draft | `docs/iee505/REPORT_DRAFT.md` |
| Progress checkpoints | `docs/iee505/STATUS.md` |
| Handoff with file hashes | `HANDOFF.md` (written by the lead at the end; see `STATUS.md` for where) |

`TEST_RESULTS.md`, `VALIDATION_CHECKLIST.md`, `TRACEABILITY.md` and `HANDOFF.md` are written by
other members of the team; if one is missing from your checkout it had not been written when this
file was.
