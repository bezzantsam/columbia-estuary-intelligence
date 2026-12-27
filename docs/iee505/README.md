# Columbia Estuary Intelligence — an information system (IEE 505)

**Start here.** The system stores satellite scenes of the Columbia River mouth beside the tide, river flow, wind and
season at the moment each was taken, and public station readings with the origin of every value. It is a PostgreSQL
database, the programs that fill and check it, a read-only API, and a page to look at it all.

| If you want to | Read |
|---|---|
| see it work in ten minutes | [DEMO.md](DEMO.md) |
| know what it must do, and how that is judged | [REQUIREMENTS.md](REQUIREMENTS.md) |
| understand the tables and why they are so | [DATA_MODEL.md](DATA_MODEL.md) |
| understand the parts and the decisions | [ARCHITECTURE.md](ARCHITECTURE.md) |
| use the API | [API_REFERENCE.md](API_REFERENCE.md) |
| check that each requirement has a test | [TRACEABILITY.md](TRACEABILITY.md) |
| see the last full test run | [TEST_RESULTS.md](TEST_RESULTS.md) |
| read the report, a draft for the owner | [REPORT_DRAFT.md](REPORT_DRAFT.md) |

**What it does not do.** The scene features are **unvalidated reflectance proxies**, no person has reviewed a scene yet,
and nothing here is a finding. No real PlanetScope scene has been processed; the only rows of that kind are synthetic.

## 0. Start it with one command

```bash
scripts/cei sample    # optional, once: the small public sample of station readings (network, needs zstd)
scripts/cei start     # sections 3 to 7 in one go; run it again to bring the data up to date
scripts/cei status    # exit 0 only when the database and the API are healthy
scripts/cei stop      # stops both; the data stays
```

`start` opens **the page to browse the data, <http://127.0.0.1:8765/app>**, in your browser. Without a store in
`data/processed/cei.sqlite` it loads the scenes alone. The full output is in `outputs/run/`. `CEI_PG_PORT` and
`CEI_API_PORT` choose other ports; `CEI_NO_OPEN=1` keeps the browser closed. Sections 3 to 7 do the same step by step.

## 1. What needs the network

| Step | Network | Licensed service |
|---|---|---|
| installing the packages (section 3), `scripts/cei sample` | yes | no |
| everything else in sections 4 to 9 | **no** | no |
| `python -m estuary_intelligence.pg ingest <source> …` | yes: NOAA, USGS or another public provider | no |
| `python -m estuary_intelligence.first_scene --provider sentinel …` | yes: Earth Search, open data | no |
| `python -m estuary_intelligence.first_scene …` **without** `--dry-run` | yes: Planet | **yes: it downloads one PlanetScope scene and uses the quota of the account** |

**Do not run the last one unless the owner has approved it.** It needs `PLANET_API_KEY` (or `PL_API_KEY`) and has never
been run against Planet (`docs/FIRST_SCENE.md`).

## 2. Prerequisites

| Need | Version | Check |
|---|---|---|
| Python | 3.11 or newer (`pyproject.toml`) | `python3 --version` |
| PostgreSQL with `initdb`, `pg_ctl`, `psql`, `createdb` on `PATH` | 15 or newer; only 17 was tested | `psql --version` |
| `curl` | any | `curl --version` |
| `zstd`, only for `scripts/cei sample` | any | `zstd --version` |

On a Mac: `brew install postgresql@17 zstd && brew link postgresql@17`. The PostgreSQL service of Homebrew need not run:
`scripts/pg_local.sh` starts a cluster of its own. Docker is not used, and there is no container file.

## 3. Install

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[pg,pdf]" -r requirements.txt
```

`pg` adds `psycopg`, the only package this project needs beyond the older ones. `pdf` adds `pypdf`, which reads the PDF
reports of ODFW and WDFW. `scripts/cei start` installs the same.

## 4. Start the local database

```bash
scripts/pg_local.sh start
export CEI_DATABASE_URL="$(scripts/pg_local.sh url)"
```

The cluster lives in `.pgdata/` (git-ignored) and listens on `127.0.0.1` only, on port 55432 unless `CEI_PG_PORT` says
otherwise. Its address holds no password. For any other database set `CEI_DATABASE_URL` yourself and never write its value
into a file.

## 5. Build and load

Every command is `python -m estuary_intelligence.pg <command>` and takes `--help`. Each reads `CEI_DATABASE_URL` and
prints at most `host:port/dbname` of it. The outputs below are from 2026-12-27, on a new database, with the public
sample; `…` marks what was cut.

### 5.1 Migrate

```bash
.venv/bin/python -m estuary_intelligence.pg migrate
```

```text
  applied 0001_core_ingest.sql  sha256 b6c5a544…
  …
  applied 0011_observation_series_index.sql  sha256 bd147f29…
11 migration(s) applied, 0 already applied; schema is up to date
```

A second run says `nothing to do: all 11 migration(s) already applied`. `migrate --status` only lists them.

### 5.2 Synthetic seed (optional)

```bash
.venv/bin/python -m estuary_intelligence.pg migrate --seed
```

Four made-up scenes and 2,004 made-up readings for trying things out (`DATA_MODEL.md` §9). They are labelled
`synthetic`, and the API hides them unless `include_synthetic=true` is given.

### 5.3 Load the real Sentinel-2 scene records

```bash
.venv/bin/python -m estuary_intelligence.pg load-scenes
```

```text
run e313b81780fd4892aa5644b33a45ea4c: 30 record file(s) read, 30 scene(s) loaded (0 synthetic), 0 rejected; run status succeeded
```

With no path it reads `results/first_scenes/`. A second run leaves 30 scenes. A record it cannot use is named with the
reason (`REJECTED <path>: <reason>`), the others are loaded, and the exit status is 1.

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

This needs a SQLite store: the public sample (`scripts/cei sample`), or a full one made by the ingestion commands or
restored from the data-store release (`docs/DATA_STORE.md`). The copy opens it read-only.

```bash
.venv/bin/python -m estuary_intelligence.pg copy-sqlite --sqlite data/processed/cei.sqlite \
    --source noaa_coops --start 2026-12-06 --end 2026-12-12
```

```text
noaa_coops: 11760/11760 rows read, 11760 written
[ { "source_id": "noaa_coops", "status": "succeeded", "stations_copied": 2, "rows_read": 11760, "rows_written": 11760,
    "rows_skipped_invalid": 0, "raw_files_copied": 5, … } ]
```

Without `--source` and dates it copies everything, which is what `scripts/cei start` does: 65,728 readings from the
sample.

**Run it again to refresh.** It then reads only what new SQLite runs wrote, and a row that was ingested later stays:

```text
noaa_coops: nothing new: no SQLite run since earlier copies wrote to this selection; observations were not read or compared
```

It compares lists of runs, not rows. `DATA_MODEL.md` §5.10 gives the rules, the limits and the way out.

### 5.5 Row counts after `scripts/cei sample` and `scripts/cei start`

| Table | Rows | Of which |
|---|---:|---|
| `scene`, `scene_feature` | 30 each | one record file each |
| `scene_check` | 240 | 8 per scene |
| `scene_condition` | 180 | 161 matched, 19 not matched and stored without a value |
| `scene_tide_change` | 60 | 2 per scene |
| `observation` | 65,728 | `ndbc` 24,010; `noaa_coops` 23,520; `usgs_waterdata` 18,198 |
| `station` | 8 | |
| `raw_file` | 36 | |
| `variable`, `dataset_range` | 88 and 6 | from the migrations |

These are counts of what was loaded. They are not results about the estuary.

## 6. Validate

```bash
.venv/bin/python -m estuary_intelligence.pg validate --records-dir results/first_scenes
```

```text
PASS  scenes_without_features                        offending=0      scenes with no scene_feature row
…
PASS  record_condition_values                        offending=0      stored condition and tide-change values that differ from the record JSON
19 checks: 19 passed, 0 warning(s), 0 failed
```

15 checks look at the database; the other 4 compare it with the record files and need `--records-dir`. Exit 1 means that
a check failed, exit 2 that it could not run. `API_REFERENCE.md` §5 explains each check. "Passed" means that the rows
follow the rules and equal the files. It says nothing about what the values mean.

## 7. Serve and query

```bash
.venv/bin/python -m estuary_intelligence.pg serve
```

```text
CEI read API on http://127.0.0.1:8765/ (read-only; Ctrl-C to stop). Page to browse it: http://127.0.0.1:8765/app
```

**Open <http://127.0.0.1:8765/app> in a browser** to look at the scenes, the readings and the crab survey. The server is for
this computer only: it has **no login**, so do not expose the port. The same data without the page, in a second terminal:

```bash
curl -s http://127.0.0.1:8765/health
curl -s "http://127.0.0.1:8765/scenes?tide_direction=falling&usable=true&discharge_tidally_filtered_min=5000"
curl -s "http://127.0.0.1:8765/observations?station_id=9439040&variable=water_level&start=2026-12-10T19:00:00Z&end=2026-12-10T19:18:00Z"
curl -s "http://127.0.0.1:8765/scenes?provider=landsat"      # HTTP 400
```

```json
{"status":"ok","api_version":"1.2.0","read_only":true,"database":{"reachable":true,"migrations_applied":11,"latest_migration":"0011_observation_series_index.sql"}}
{"total":2, …}
{"station_id":"9439040","variable":"water_level","unit":"m", …,"total":3,"items":[{"timestamp_utc":"2026-12-10T19:00:00Z","value":2.562,"unit":"m",
  "original_value":"2.562","original_unit":"m","vertical_datum":"MLLW","quality_flag":"p","run_id":"afb3…","raw_sha256":"7430…", …}, …]}
{"error":{"code":"invalid_parameter","message":"expected one of: planetscope, sentinel-2-l2a","parameter":"provider"}}
```

Totals to compare with: `/scenes` 30, `?usable=true` 18, `?usable=false` 12, `?manual_review_status=pending` 30,
`?provider=planetscope` 0. All routes and parameters are in `API_REFERENCE.md` and at `/openapi.json`.

## 8. Optional: a synthetic PlanetScope record

This rehearses the PlanetScope path with made-up answers and images: no key, no network, no real data.

```bash
.venv/bin/python -m estuary_intelligence.first_scene --start 2026-07-01 --end 2026-08-01 --dry-run
.venv/bin/python -m estuary_intelligence.pg load-scenes outputs/first_scene_dry_run
```

It adds one scene, `SYNTHETIC_20260701_B`, labelled `synthetic`. After that, `validate --records-dir
results/first_scenes` fails on `record_files_vs_scenes`, because the file of this scene is in another folder. That is the
check doing its work. Plain `validate` passes.

## 9. Run the tests

```bash
.venv/bin/python -m pytest -q -rs          # -rs prints the reason for every skip
```

The database tests make and drop databases of their own on the server named by `CEI_TEST_DATABASE_URL` (default
`postgresql://cei@127.0.0.1:55432/postgres`) and never touch `cei`. If your cluster is on another port, set that variable
too. Without a server or without `psycopg` they are skipped with the reason. No test uses the network. The counts of the
last full run are in [TEST_RESULTS.md](TEST_RESULTS.md) and nowhere else.

## 10. Stop and reset

```bash
scripts/cei stop               # stops the API and the database; the data stays
scripts/pg_local.sh reset      # DELETES every database of the local cluster and starts an empty one
```

After a reset, `scripts/cei start` fills it again. The reviews come back from `results/scene_reviews.jsonl`. A review
that `load-scenes` called "only in this database" does not, so run `review` for it again before the reset.

## 11. Without PostgreSQL: the SQLite fallback

The SQLite store and its commands (`python -m estuary_intelligence.ingest …`) work as before, and so does the older test
suite. The scene tables, their constraints, the API and the page need PostgreSQL; there is no SQLite version of them.

## 12. Troubleshooting

`scripts/cei start` says in one line what to do. For the single commands:

| Symptom | Cause and fix |
|---|---|
| `No database URL: set CEI_DATABASE_URL …` | Run the `export` line of section 4 in this shell. |
| `could not connect to the database (OperationalError)` | `scripts/pg_local.sh status`, then `start`. No message shows the address. |
| `pg_local: 'initdb' not found on PATH` | Install PostgreSQL or add its `bin` folder to `PATH` (section 2). |
| `pg_local: server did not start; see …/server.log` | Usually the port is taken. Set `CEI_PG_PORT=55433` for `start` and for `url`, and set `CEI_TEST_DATABASE_URL` for the tests. |
| the migration runner says that an applied file changed or is missing | Restore the file; an applied migration is never edited. |
| `/scenes` returns 0 on a database with only the seed | Add `include_synthetic=true`. |
| `copy-sqlite` says `nothing new`, but rows are missing | See the way out in `DATA_MODEL.md` §5.10. |
| `validate` fails on `record_files_vs_scenes` | A scene came from another folder (section 8), or a record file changed after loading. |

## 13. Map of the code

| Part | Where |
|---|---|
| Migrations and synthetic seed | `db/migrations/`, `db/seeds/synthetic_seed.sql` |
| Store, scene loader, copy, migrations, checks, query module, API | `src/estuary_intelligence/pg/` |
| The page at `/app` | `src/estuary_intelligence/pg/explorer_template.html` |
| Start script, local database script | `scripts/cei`, `scripts/pg_local.sh` |
| Tests | `tests/pg/`, `tests/ingest/`, `tests/test_cei_script.py` |
| Diagrams | `docs/iee505/er_*.mmd` (made by `scripts/iee505_er_diagrams.py`), `docs/iee505/architecture.mmd` |
| Data dictionary: every column, as of 2026-12-27 | [working-papers/COLUMN_DICTIONARY.md](working-papers/COLUMN_DICTIONARY.md) |
| Older notes, kept as a record and not updated | [working-papers/](working-papers/): access to the providers, first checks, independent verification, handoff |
