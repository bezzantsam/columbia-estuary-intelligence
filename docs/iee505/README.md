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

**What it does not do.** Nothing here is a finding: the scene features are **unvalidated reflectance proxies**. What has been
tried and what has not is in one place, [ARCHITECTURE.md](ARCHITECTURE.md) section 10.

## 0. Start it with one command

```bash
scripts/cei sample    # optional, once: the small public sample of station readings (network, needs zstd)
scripts/cei start     # sections 3 to 7 in one go; run it again to bring the data up to date
scripts/cei status    # exit 0 only when the database and the API are healthy
scripts/cei stop      # stops both; the data stays
```

`start` opens **the page to browse the data, <http://127.0.0.1:8765/app>**, in your browser. Without a store in
`data/processed/cei.sqlite` it loads the scenes alone. The full output is in `outputs/run/`. `CEI_PG_PORT` and
`CEI_API_PORT` choose other ports; `CEI_NO_OPEN=1` keeps the browser closed.

## 1. What needs the network

Installing the packages, `scripts/cei sample`, `python -m estuary_intelligence.pg ingest <source>` (public agencies) and
`python -m estuary_intelligence.first_scene --provider sentinel` (Earth Search, open data) need it. Everything else in sections 4 to 9 does not.

**Do not run `python -m estuary_intelligence.first_scene` without `--dry-run` or `--provider sentinel` unless the owner has
approved it.** It downloads one licensed PlanetScope scene and uses the quota of the account. It needs `PLANET_API_KEY` (or
`PL_API_KEY`) and has never been run against Planet (`docs/FIRST_SCENE.md`).

## 2. Prerequisites

| Need | Version | Check |
|---|---|---|
| Python | 3.11 or newer (`pyproject.toml`) | `python3 --version` |
| PostgreSQL with `initdb`, `pg_ctl`, `psql`, `createdb` on `PATH` | 15 or newer; only 17 was tested | `psql --version` |
| `curl` | any | `curl --version` |
| `zstd`, only for `scripts/cei sample` | any | `zstd --version` |

On a Mac: `brew install postgresql@17 zstd && brew link postgresql@17`. The PostgreSQL service of Homebrew need not run.
Docker is not used.

## 3. Install

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[pg,pdf]" -r requirements.txt
```

`pg` adds `psycopg`, the driver for PostgreSQL. `pdf` adds `pypdf`, which reads the PDF reports of two sources.

## 4. Start the local database

```bash
scripts/pg_local.sh start
export CEI_DATABASE_URL="$(scripts/pg_local.sh url)"
```

The cluster lives in `.pgdata/` (git-ignored) and listens on `127.0.0.1` only, on port 55432 unless `CEI_PG_PORT` says
otherwise. Its address holds no password. For any other database set `CEI_DATABASE_URL` yourself and never write its value
into a file.

## 5. Build and load

Every command is `python -m estuary_intelligence.pg <command>`, reads `CEI_DATABASE_URL` and takes `--help`. The outputs
are from 2026-12-27, on a new database, with the public sample; `…` marks what was cut.

### 5.1 Migrate

```bash
.venv/bin/python -m estuary_intelligence.pg migrate
```

```text
  applied 0001_core_ingest.sql  sha256 b6c5a544…
  …
  applied 0012_decisions_runs_positions_and_units.sql  sha256 fe3a3419…
12 migration(s) applied, 0 already applied; schema is up to date
```

A second run says `nothing to do`. `migrate --status` only lists them. If this step stands still for more than a minute,
another window has the database open: close it, or press Ctrl-C and start again. Nothing is lost.

### 5.2 Synthetic seed (optional)

```bash
.venv/bin/python -m estuary_intelligence.pg migrate --seed
```

Made-up scenes and readings for trying things out (`DATA_MODEL.md` §9). The API hides them unless `include_synthetic=true` is
given.

### 5.3 Load the real Sentinel-2 scene records

```bash
.venv/bin/python -m estuary_intelligence.pg load-scenes
```

```text
run e313b81780fd4892aa5644b33a45ea4c: 30 record file(s) read, 30 scene(s) loaded (0 synthetic), 0 rejected; run status succeeded
```

With no path it reads `results/first_scenes/`. A second run leaves 30 scenes. A record it cannot use is named with the
reason, the others are loaded, and the exit status is 1.

**Record a review** after looking at a scene's preview image. A person does this. `accepted` and `rejected` need a note. The
command asks for it, "What did you see?", and an empty answer records nothing; a script gives it with `--note`. The API returns
the note, so put no name or email address in it.

```bash
.venv/bin/python -m estuary_intelligence.pg review sentinel-2-l2a <provider_scene_id> --status accepted
```

It prints the review as it was and as it is now. If the record file on disk is newer than the loaded one, it stops and asks
for `load-scenes` first. `--status pending` takes a review back. When a record changes, its review lapses, and `load-scenes`
names the scene (`DATA_MODEL.md` §3.8). Under "Scenes" the page lists those that wait for a review: filter "Review", value
"Not yet, or due again".

The page `/app/plume` shows the review as soon as you come back to its tab or window, and leaves a rejected image out of its
slideshow. It does not have to be built again for that. A video that was written before the review still has the image.

**Commit `results/scene_reviews.jsonl` after a review.** `review` also writes it there; without that commit it exists on this
computer only. This repository is public, so the notes are public from then on.

To try the command without touching your own reviews, use a scratch database and give both `load-scenes` and
`review` a file of their own, for example `--reviews-file outputs/trial_reviews.jsonl` (first `mkdir -p outputs`): without
that option a review of any database goes into the file above.

### 5.4 Copy a week of station observations from the SQLite store (optional)

This needs a SQLite store: the public sample, or a full one (`docs/DATA_STORE.md`). The copy opens it read-only.

```bash
.venv/bin/python -m estuary_intelligence.pg copy-sqlite --sqlite data/processed/cei.sqlite \
    --source noaa_coops --start 2026-12-06 --end 2026-12-12
```

```text
noaa_coops: 11760/11760 rows read, 11760 written
[ { "source_id": "noaa_coops", "status": "succeeded", "stations_copied": 2, "rows_read": 11760, "rows_written": 11760,
    "rows_skipped_invalid": 0, "raw_files_copied": 5, … } ]
```

Without `--source` and dates it copies everything, as `scripts/cei start` does. **Run it again to refresh:** it then reads
only what new SQLite runs wrote, and says `nothing new` if there are none. `DATA_MODEL.md` §5.10 gives the rules, the limits
and the way out.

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

15 checks look at the database; the other 4 compare it with the record files and need `--records-dir`. `API_REFERENCE.md` §5
explains each check. "Passed" means that the rows follow the rules and equal the files. It says nothing about what the values
mean.

## 7. Serve and query

```bash
.venv/bin/python -m estuary_intelligence.pg serve
```

```text
CEI read API on http://127.0.0.1:8765/ (read-only; Ctrl-C to stop). Page to browse it: http://127.0.0.1:8765/app
```

The server has **no login**: do not expose the port. In a second terminal:

```bash
curl -s http://127.0.0.1:8765/health
curl -s "http://127.0.0.1:8765/scenes?tide_direction=falling&usable=true&discharge_tidally_filtered_min=5000"
curl -s "http://127.0.0.1:8765/scenes?provider=landsat"      # HTTP 400
```

```json
{"status":"ok","api_version":"1.3.0","read_only":true,"database":{"reachable":true,"migrations_applied":12,"latest_migration":"0012_decisions_runs_positions_and_units.sql"}}
{"total":2, …}
{"error":{"code":"invalid_parameter","message":"expected one of: planetscope, sentinel-2-l2a","parameter":"provider"}}
```

Totals to compare with: `/scenes` 30, `?usable=true` 18, `?usable=false` 12, `?provider=planetscope` 0. All routes are in
`API_REFERENCE.md`.

## 8. Optional: a synthetic PlanetScope record

This rehearses the PlanetScope path with made-up answers and images: no key, no network, no real data.

```bash
.venv/bin/python -m estuary_intelligence.first_scene --start 2026-07-01 --end 2026-08-01 --dry-run
.venv/bin/python -m estuary_intelligence.pg load-scenes outputs/first_scene_dry_run
```

It adds one scene, `SYNTHETIC_20260701_B`. `validate` compares it with its file too. If you delete that folder later, or run
only the first command again, the check `record_files_vs_scenes` fails, because the scene is still in the database.
`scripts/cei start` then starts with a warning that says what to do.

## 9. Run the tests

```bash
.venv/bin/python -m pytest -q -rs          # -rs prints the reason for every skip
```

The database tests make and drop databases of their own on the server named by `CEI_TEST_DATABASE_URL` (default
`postgresql://cei@127.0.0.1:55432/postgres`) and never touch `cei`. If your cluster is on another port, set that variable
too. Without a server they are skipped with the reason. No test uses the network. The counts of the last full run are in
[TEST_RESULTS.md](TEST_RESULTS.md) and nowhere else.

## 10. Stop and reset

```bash
scripts/cei stop               # stops the API and the database; the data stays
scripts/pg_local.sh reset      # DELETES every database of the local cluster and starts an empty one
```

After a reset, `scripts/cei start` fills it again. The reviews come back from `results/scene_reviews.jsonl`. A review
that `load-scenes` called "only in this database" does not, so run `review` for it again before the reset.

## 11. Without PostgreSQL

The SQLite store and its commands (`python -m estuary_intelligence.ingest …`) work as before. The rest needs PostgreSQL.

## 12. Troubleshooting

`scripts/cei start` says in one line what to do. For the single commands:

| Symptom | Cause and fix |
|---|---|
| `No database URL: set CEI_DATABASE_URL …` | Run the `export` line of section 4 in this shell. |
| `could not connect to the database (OperationalError)` | `scripts/pg_local.sh status`, then `start`. |
| `pg_local: server did not start; see …/server.log` | Usually the port is taken. Set `CEI_PG_PORT=55433` for `start` and for `url`, and `CEI_TEST_DATABASE_URL` for the tests. |
| the migration runner says that an applied file changed or is missing | Restore the file; an applied migration is never edited. |
| the migration runner says that what is stored breaks a rule | It names the rows and says how to correct each kind. Nothing was changed. Correct them and run it again. |
| `copy-sqlite` says `nothing new`, but rows are missing | `DATA_MODEL.md` §5.10 has the way out. |
| `validate` fails on `record_files_vs_scenes` | A record file changed or was deleted after loading. The line that begins with `NOTE:` names the scene and says what to do. |

## 13. Map of the code

[ARCHITECTURE.md](ARCHITECTURE.md) section 2 names the file of every part. The tests are in `tests/pg/`, `tests/ingest/` and
`tests/test_cei_script.py`. The diagrams are the `.mmd` files in this folder. The appendix of the data model, a dictionary of
every column, is [working-papers/COLUMN_DICTIONARY.md](working-papers/COLUMN_DICTIONARY.md). The dated notes of the first
version are in `docs/history/`, outside this folder.
