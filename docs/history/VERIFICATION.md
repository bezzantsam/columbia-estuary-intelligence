> **Working paper:** the report of an independent check of commit `c80ee9f`, 2026-12-22. It is kept as a record and not updated: its counts, file names and paths are those of its date. Start at `docs/iee505/README.md`.

# Independent verification — IEE 505 information system

> **Note added on 2026-12-26, not by the verifier. Nothing below was changed.** This report describes commit
> `c80ee9f` as run on 2026-12-22. The code and the scene records have changed since, so these numbers no longer
> come out when its commands are run today:
>
> - **Migrations:** 9 instead of 5, because 0006 to 0009 were added. `/health` and the count of
>   `schema_migrations` differ with them. The hashes of 0001 to 0005 are the same.
> - **Scene rows and `/scenes` totals:** there are 30 real records instead of 25, and all of them were rebuilt on
>   2026-12-26 with a corrected pixel rule and an eighth automated check (record schema 1.2). Every count of
>   scenes, features, checks, conditions and tide changes after `load-scenes` is higher, and so are the totals of
>   the example filters.
> - **Usable scenes:** `usable=true` / `usable=false` was 19 / 6. The same 25 scenes now give 14 / 11, because the
>   new check fails when haze, thin cloud or sun glint covers most of the offshore water. All 30 give 18 / 12.
> - **Second copy from SQLite:** it now reads 0 rows, not 11,760 and 9,100, because a repeat skips what an
>   earlier copy covered (0008).
> - **OpenAPI paths:** 10 instead of 8. **Test counts:** see `TEST_RESULTS.md`.
>
> Still the same on 2026-12-26: 0 records rejected, 11,760 and 9,100 rows and 5 and 22 raw files in the first copy,
> 17 of 17 and 13 of 13 validation checks passed. Today's output is in `README.md` §5 to §7. What was added after
> `c80ee9f` has not been independently verified.

| | |
|---|---|
| Date | 2026-12-22 |
| Commit verified | `c80ee9f5478474e8f9f449b400a1a5d26a874440`, branch `feature/iee505-information-system` (4 commits after `1df29c7`) |
| Verifier | An agent that did not build the system. Nothing was fixed. This file is the only file written in the worktree. |
| Overall verdict | **The system runs and its numbers reproduce. No blocker. Seven should-fix defects and nine minor ones (section 10).** Supabase, Docker, PostgreSQL 15/16 and live provider ingest are unverified (section 11). |

The scene features this system stores are **unvalidated reflectance proxies**; manual review is
pending on all 25 scene records. This report checks software and documents only. It reports no
analysis result.

Every number below comes from a command run for this report. Where a number comes from a document
it is quoted with file and line.

## 1. Environment and clean state

| Item | Value |
|---|---|
| Machine | macOS 26.2, `Darwin 25.2.0 arm64` |
| Python | 3.14.7 in a new `.venv` |
| PostgreSQL | 17.12 (Homebrew) |
| Libraries | psycopg 3.3.10, pytest 9.2.0, numpy 2.5.5, rasterio 1.5.2, matplotlib 3.11.2, requests 2.34.2 |

How the clean state was made:

1. `git clone --no-hardlinks` of the worktree into a scratch directory; branch checked out;
   `git rev-parse HEAD` = `c80ee9f…`; `git status --porcelain` empty.
2. `python3 -m venv .venv` and `.venv/bin/python -m pip install -e ".[pg]" -r requirements.txt`
   (the only external network use).
3. `CEI_PG_PORT=55440 scripts/pg_local.sh start` made a new cluster in the clone's `.pgdata/`.
   The builders' cluster on port 55432 was not used, stopped or changed.
4. All mutation checks were made in the clone and reverted with `git checkout --`; the clone's tree
   was clean after each.

The worktree was read only. The branch has no upstream: nothing is pushed.

## 2. Verdict per deliverable

| Deliverable | Present | Runs | Matches its description |
|---|---|---|---|
| Schema and migrations (`db/migrations/0001…0005`) | yes | yes, twice, exit 0 | yes: 13 tables, 3 views, 4 functions, 17 foreign keys, RLS on 13/13 tables |
| Synthetic seed (`db/seeds/synthetic_seed.sql`) | yes | yes, twice, same counts | yes |
| Scene loader (`pg load-scenes`) | yes | yes, twice, 25 loaded, 0 rejected | yes |
| SQLite copy (`pg copy-sqlite`) | yes | yes, twice | yes; see minor defect M-3 |
| Validation command (`pg validate`) | yes | yes, 17/17 and 13/13 | yes |
| Read API (`pg serve`) | yes | yes | **no** in one respect: four out-of-range inputs give HTTP 500, not 400 (S-3) |
| Tests | yes | 971 passed, 14 skipped | yes; counts equal `TEST_RESULTS.md` |
| `README.md` (docs/iee505) | yes | steps work as written | stale test count; other defects in section 9 |
| `REQUIREMENTS.md`, `TRACEABILITY.md` | yes | n/a | yes: 45 requirements, one matrix row each, 141 cited tests all exist |
| `DATA_MODEL.md`, `er_diagram.mmd` | yes | n/a | dictionary equals the database (180 of 180 columns); one false claim on RLS (S-4) |
| `ARCHITECTURE.md`, `architecture.mmd` | yes | n/a | one stale row contradicts the code (S-7) |
| `API_REFERENCE.md`, OpenAPI | yes | served | yes except the 400 claim (S-3) |
| `API_ACCESS.md` | yes | n/a | code constants checked and equal; provider statements not checked by me |
| `TEST_RESULTS.md` | yes | n/a | numbers reproduce; recorded at another commit with a dirty tree (S-2) |
| `VALIDATION_CHECKLIST.md` | yes | n/a | four manual checks were pending; done here (section 5) |
| `REPORT_DRAFT.md` | yes | n/a | section 7 counts reproduce; stale test count; two unsupported statements (section 7) |
| `HANDOFF.md` | **no** | – | referenced in three documents, does not exist (S-5) |

## 3. Commands and output

All commands ran in the clone with `CEI_DATABASE_URL` set from `CEI_PG_PORT=55440 scripts/pg_local.sh url`.

### 3.1 Migrations, seed, scene load, validation

```text
$ .venv/bin/python -m estuary_intelligence.pg migrate
5 migration(s) applied, 0 already applied; schema is up to date          exit 0
$ .venv/bin/python -m estuary_intelligence.pg migrate
nothing to do: all 5 migration(s) already applied                         exit 0
$ .venv/bin/python -m estuary_intelligence.pg migrate --status
5 applied, 0 pending                                                      exit 0
```

File hash prefixes printed: `b6c5a544 1e5ad517 197e246d ddd4a7be 8eb310d3` (equal to the README).

Seed, run twice, same counts both times: `schema_migrations` 5, `variable` 88, `source` 20,
`season` 4, `station` 3, `ingest_run` 3, `observation` 2004, `raw_file` 2, `scene` 4,
`scene_feature` 4, `scene_check` 25, `scene_condition` 24, `scene_tide_change` 2.

```text
$ .venv/bin/python -m estuary_intelligence.pg load-scenes results/first_scenes      (run twice)
run 3170bb82…: 25 record file(s) read, 25 scene(s) loaded (0 synthetic), 0 rejected; run status succeeded
run e24d6307…: 25 record file(s) read, 25 scene(s) loaded (0 synthetic), 0 rejected; run status succeeded
```

After each load: `station` 6, `scene` 29, `scene_feature` 29, `scene_check` 200,
`scene_condition` 174, `scene_tide_change` 52; `ingest_run` 4, then 5. Scenes by origin: 25 real
Sentinel-2 L2A, 3 synthetic PlanetScope, 1 synthetic Sentinel.

```text
$ .venv/bin/python -m estuary_intelligence.pg validate --records-dir results/first_scenes
PASS  record_files_vs_scenes   offending=0   … (25 record file(s) read, 25 scene row(s) loaded from a record)
17 checks: 17 passed, 0 warning(s), 0 failed                              exit 0
$ .venv/bin/python -m estuary_intelligence.pg validate
13 checks: 13 passed, 0 warning(s), 0 failed                              exit 0
```

### 3.2 SQLite copy (optional step), run twice

The command reads `data/processed/cei.sqlite` of the main checkout read-only.

| | first run | second run |
|---|---|---|
| `noaa_coops` rows read / new | 11760 / 11760 | 11760 / 0 |
| `usgs_waterdata` rows read / new | 9100 / 9100 | 9100 / 0 |
| raw files copied | 5 and 22 | 0 and 0 (5 and 22 already present) |
| rows skipped | 0 | 0 |

After: `observation` 22864 (20860 real, 2004 synthetic), `raw_file` 29, `station` 9. `validate
--records-dir` again 17/17, exit 0. Real-scene conditions: 131 matched, 19 unmatched.
SQLite file before and after: size 3270283264 bytes, mtime 1797960863, both unchanged.

### 3.3 API (my server on 127.0.0.1:8793, then stopped)

| Request | Result |
|---|---|
| `/health` | 200, `migrations_applied` 5 |
| `/`, `/openapi.json` | 200; OpenAPI 3.0.3, 8 paths |
| `/scenes` | 200, total 25; with `include_synthetic=true` 29 |
| `usable=true` / `usable=false` | 19 / 6 |
| `manual_review_status=pending` | 25 |
| `provider=planetscope` | 0; 3 with `include_synthetic=true` |
| `season=summer` | 7 |
| `start=2025-08-01&end=2025-09-30&tide_direction=rising` | 2 |
| `/stations`, `/variables` | 3 real stations before the copy; 88 variables |
| `/scenes/{provider}/{id}` | 200; unknown id 404; synthetic id without the flag 404; provider `landsat` 400 |
| unknown, repeated, empty, malformed parameter; `limit=201` | 400, body names the parameter |
| POST, PUT, PATCH, DELETE, OPTIONS on `/scenes` | 405, `Allow: GET, HEAD`; scene count unchanged (29) |
| HEAD | 200, no body |
| SQL metacharacters in values | 400, 404 or an empty 200; no error text from the database |
| Database unreachable (URL with a made-up password) | `/health` 503 `"reachable": false`; others 503; the password appears 0 times in responses and log |

**Defect (S-3).** These return HTTP 500 `internal_error`:

```text
GET /scenes?offset=99999999999999999999999              -> 500
GET /scenes?end=9999-12-31                              -> 500
GET /scenes?start=0001-01-01T00:00:00%2B14:00           -> 500
GET /observations?station_id=…&variable=…&end=9999-12-31 -> 500
```

`API_REFERENCE.md:58` says out-of-range input gives 400. The 500 body leaks nothing.

### 3.4 Tests

`CEI_TEST_DATABASE_URL` pointed at the `postgres` database of my cluster.

```text
$ .venv/bin/python -m pytest -q                 971 passed, 14 skipped in 33.39s     exit 0
$ .venv/bin/python -m pytest tests/pg -q        478 passed, 1 skipped                exit 0
$ CEI_TEST_DATABASE_URL=<port 1> … pytest -q    553 passed, 432 skipped              exit 0, 0 FAILED, 0 ERROR
$ CEI_TEST_DATABASE_URL=<port 1> … pytest tests/pg -q   60 passed, 419 skipped
$ … pytest --collect-only -q | tail -1          984 tests collected
```

The 14 skips: 12 for missing optional modules, 1 opt-in capture test, 1 hygiene test. No
`cei_test_*` database was left behind. Baseline: a second scratch clone at `1df29c7` gave
`488 passed, 13 skipped`, as `STATUS.md:14` says.

All of these equal `TEST_RESULTS.md` sections 2 to 4, including the per-file skip counts.

### 3.5 Counts in documents compared with observation

| Claim | Where | Observed |
|---|---|---|
| Row counts after seed, load, copy | `README.md` §5.5, §6, §7 | all equal |
| 20,860 copied rows (11,760 + 9,100), 0 skipped | `REPORT_DRAFT.md:190`, `ARCHITECTURE.md:345` | equal |
| 17 checks passed | `REPORT_DRAFT.md:192`, `README.md:203` | equal |
| 16 sources, 88 variables, 57 ranges | `DATA_MODEL.md:9`, `:821` | equal (registry 16; 88 rows, 57 with a range) |
| 971 passed, 14 skipped | `TEST_RESULTS.md` | equal |
| **772 passed, 13 skipped** at `84eca6f` | `docs/iee505/README.md:332`, root `README.md:17`, `REPORT_DRAFT.md:172` | **stale**: 971 / 14 at the commit verified (S-1) |
| 488 passed, 13 skipped baseline | same lines, `STATUS.md:14` | equal |
| 7,328,776 rows in the SQLite store; 3,583 rows with 2,450 hashes | `DATA_MODEL.md:357`, `:236` | not checked |

## 4. Requirements, decided independently

Status is mine. "Mutation" refers to section 6.

| ID | Status | Evidence I observed |
|---|---|---|
| FR-01 | Met | 13 tables in schema `cei` after `migrate`; the nine named tables exist |
| FR-02 | Met | unique key on the six columns in the catalog; second copy run added 0 rows |
| FR-03 | Met | columns present and nullable as stated (scripted dictionary comparison); cited test read and run |
| FR-04 | Met | provider `landsat` refused by the API (400); unique key and CHECK present in the catalog |
| FR-05 | Met | columns match the dictionary; mutations 01 and 42 (cloud cover) detected |
| FR-06 | Met | `scene_feature` separate, 29 rows for 29 scenes; pixel-count columns present |
| FR-07 | Met | 174 condition rows; `validate` checks on expected conditions pass |
| FR-08 | Met | generated season column; real scenes: spring 8, summer 7, autumn 7, winter 3; mutation 15 detected |
| FR-09 | Met | 17 foreign keys; mutations 01, 02, 25 detected |
| FR-10 | Met | five files applied once; second run "nothing to do"; mutation 20 detected |
| FR-11 | **Partly met** | the store accepts parser output without parser changes, but the tests exercise 2 of the 16 parsers and no live ingest into PostgreSQL has run (the documents say so) |
| FR-12 | Met | mutation 07 detected, by one test only |
| FR-13 | Met | 25 records loaded from the directory |
| FR-14 | Met | counts identical after the second load; mutation 11 detected |
| FR-15 | Met | by tests read and run, and mutation 26; I did not feed a malformed file by hand |
| FR-16 | Met | 19 unmatched conditions stored without a value; mutations 21 and 22 detected |
| FR-17 | Met | dry-run record stored as synthetic; mutations 05, 24, 28, 29 detected |
| FR-18 | Met | mutation 44 detected; cited test read and run |
| FR-19 | Met | filters exercised through the API (section 3.3) |
| FR-20 | Met, with a test gap | filters work and combine; the documented rule for `tide_direction` without `tide_station_id` is not tested (mutation 33 survived) |
| FR-21 | Met | section 3.3 |
| FR-22 | Met | 405 on five methods; read-only transactions; mutations 08 and 09 detected |
| FR-23 | **Partly met** | 400 and 404 as required for the listed cases; four out-of-range inputs give 500 (S-3) |
| FR-24 | Met | total reported; `limit=201` refused; mutations 12 and 48 detected |
| FR-25 | Met | fields present in a scene response; mutation 46 detected |
| FR-26 | Met | `/stations`, `/variables`, `/observations` answered |
| FR-27 | Met | 13 database checks listed with `offending=` counts |
| FR-28 | Met | `record_files_vs_scenes` passed at 25/25 and failed at 25/26 after the dry-run load, as the README says; mutation 30 detected |
| FR-29 | Met | unit beside each value in API responses |
| FR-30 | Met | cited tests read and run |
| FR-31 | Met | run rows carry the fields; see M-3 for the copy mode |
| FR-32 | Met | 29 raw-file rows; 0 with an unredacted key parameter, 0 with an absolute path |
| FR-33 | Met | mutation 16 detected |
| NFR-01 | Met | every step run twice with equal counts |
| NFR-02 | Met | whole README path plus `pytest` passed inside a network-denying sandbox (section 5, AC-23); README defects in section 9 |
| NFR-03 | Met | scans in section 8; no leak with a made-up password or an unset variable |
| NFR-04 | Met | no raster or archive tracked; `tests/pg` and `pg/` make no HTTP call; nothing called Planet |
| NFR-05 | **Partly met** | plain SQL, no extension, no object outside `cei`, RLS on all tables: true locally. Supabase itself is not verifiable. One written guarantee is false (S-4) |
| NFR-06 | Met | timing test passes; data is 4 or 29 scenes, so it says nothing about size |
| NFR-07 | Met for `docs/iee505/`, with a weak guard | my reading and a keyword search found no affirmative claim and no stated relationship; the automated scan cannot see a relationship sentence (mutation 18 survived) |
| NFR-08 | Met | `query.py` read in full: only fixed fragments are interpolated; hostile values harmless |
| NFR-09 | Met | 553 passed, 432 skipped with reasons, 0 failed, with no database |
| NFR-10 | Met | 488 / 13 reproduced at `1df29c7`; full suite passes at the commit verified; SQLite file untouched. One behaviour change noted (M-4) |
| NFR-11 | Met | 45 rows, each with a test or manual check; all 141 cited tests exist |
| NFR-12 | Met | timestamptz columns; mutations 15 and 42 detected |

Traceability sample: the cited tests of 18 requirements (FR-01, 02, 03, 11, 15, 16, 18, 22, 25,
29, 30, 31, 32, 33; NFR-01, 06, 08, 09, 12) were opened and run. Each asserts the behaviour its
requirement names (values, constraint names, row counts), not something adjacent.

## 5. Manual checks left pending in `VALIDATION_CHECKLIST.md`

| Check | Result | How |
|---|---|---|
| AC-23 offline reproduction | **Pass** | `migrate`, seed, `load-scenes`, `validate` (17/17), the README §8 dry run (`1 scene(s) loaded (1 synthetic)`), `serve` with `curl`, and `pytest -q` (`971 passed, 14 skipped in 21.98s`) all ran under a `sandbox-exec` profile that denies non-loopback network. A probe to `192.0.2.1:443` got `PermissionError`. A socket logger recorded no outbound attempt by project code. Limits: name resolution was not blocked; the logger covers Python only; `pip install` had run earlier with network. |
| AC-27 honesty | **Pass** for `docs/iee505/` | every document read; keyword search for the four NFR-07 words and for relationship wording. All hits are negations, sensor variable names or quoted caveats. |
| AC-28 migration review | **Pass, one caveat** | no `CREATE EXTENSION`, no `SECURITY DEFINER`, no superuser-only statement, no object outside `cei`; views are `security_invoker`. Caveat: S-4. The `anon` / `authenticated` grants never executed here. |
| AC-29 traceability | **Pass** | scripted: one row per requirement, every cited test id exists. |

## 6. Mutation checks

Each mutation was one text change in the clone, followed by the relevant tests, then reverted.
**41 run, 39 detected, 2 not detected.**

Detected (a test failed): cloud-cover CHECK widened; a second `validation_status` value allowed;
season filter ignored; `tide_station_id` ignored; synthetic scenes visible by default (list, single
scene, stations, observations); both `redact_text` functions made no-ops; redaction removed from
`insitu`; upsert changed to do nothing; read connection made writable; method check removed; 503
body echoing the URL; reload keeping old condition rows; ordering changed; observation end made
inclusive; start made exclusive; season computed in UTC; wrong record hash; changed-migration check
skipped; matched-with-NULL check disabled; numeric comparison in `validate` always true; range
filter returning unmatched rows; unknown parameter ignored; unit foreign key dropped; rejected load
recorded as succeeded; failed run recorded as succeeded; placeholder station not upgraded; caveat
dropped from responses; cloud and review-status filters ignored; HEAD returning a body; cloud
percent stored unconverted; RLS policy widened to all commands; limit capped instead of refused; an
affirmative sentence with a scanned word added to a document; a key-like string added to a document.

Not detected:

| # | Mutation | Tests run | Meaning |
|---|---|---|---|
| 18 | A sentence stating a feature–condition relationship, without any scanned word, appended to `REPORT_DRAFT.md` | hygiene tests pass | NFR-07's second half rests on manual reading only (`TRACEABILITY.md` gap 5 says so) |
| 33 | `tide_direction` without `tide_station_id` changed to match the direction at any station | 196 tests pass | the documented default-station rule is untested |

## 7. Claims audit

Scripted comparisons:

- `DATA_MODEL.md` data dictionary against `information_schema.columns`: 13 tables, 180 columns
  documented, 180 in the database; types and nullability all equal. View column lists equal.
- `er_diagram.mmd`: every entity and column exists with the stated type; identical to the block in
  `DATA_MODEL.md`. It abridges four tables, not three (M-1). The `.svg` and `.png` were not re-rendered.
- `architecture.mmd`: identical to the block in `ARCHITECTURE.md`; every component file named in
  `ARCHITECTURE.md` §2 exists.
- OpenAPI served by the API against `API_REFERENCE.md`: 8 paths; every parameter (20 on `/scenes`,
  3, 4 and 8 on the others) is documented; no documented parameter is missing from the API.
- `API_ACCESS.md` against code: base URLs, `RETRY_STATUSES`, retry count 5, backoff 2.0, 900 s cap,
  user agent, `max_chunk_days` / `min_request_interval` / `update_overlap_days` for the seven
  sources, Planet constants, key variable order, `FT3S_TO_M3S` — all equal. Fixture counts in §1
  equal the files (5 `coops_*` water/predictions/wind/nodata files plus 1 currents file; 16 `cmop_*`;
  4 `erddap_*`; 3 `ndbc_*`; 1 `ncei_*`).

Findings, by file and line:

| File:line | Statement | Finding |
|---|---|---|
| `docs/iee505/README.md:332`; root `README.md:17`; `REPORT_DRAFT.md:172` | 772 passed, 13 skipped at `84eca6f` | Contradicted at the commit verified: 971 / 14 |
| `TEST_RESULTS.md:19–25` | run recorded at `fd45bc1` with `M tests/pg/test_repo_hygiene.py` | Not the commit delivered, and a dirty tree. The numbers do reproduce at `c80ee9f` |
| `TEST_RESULTS.md:261–262`; `README.md:404–406`; `REPORT_DRAFT.md:179` | refer to `HANDOFF.md` | File does not exist |
| `0005_row_level_security.sql:5–6`; `DATA_MODEL.md:761` | a non-owner role can never write, even if granted write privileges by mistake | **False for TRUNCATE.** RLS does not apply to it. Reproduction in S-4 |
| `REPORT_DRAFT.md:122–123`; `ARCHITECTURE.md:247` | RLS "makes the schema safe to host on Supabase" | Overstated: never run on Supabase, and see the line above. Both lines do say it was checked locally only |
| `API_REFERENCE.md:58` | out-of-range input gives 400 | Contradicted (S-3) |
| `ARCHITECTURE.md:283` | "Known gap": `python -m estuary_intelligence.insitu` does not sanitize a `requests` error | Contradicted by the code (`insitu.py` `_request_json` redacts) and by `API_ACCESS.md:993` ("Fixed on this branch"). Mutation 27 confirms a test guards it |
| `README.md:11–14` | commands were run against a scratch database `cei_docs_check`; install "Not re-run"; `stop` and `reset` not re-run | Honest but unfinished; install and `stop` work (I ran them). `reset` not run by me either |
| `README.md:161–163` | `raw_files_*` values "come from the working tree … while this was written" | Hedge is obsolete: 5 and 22 reproduce from the commit |
| `README.md` §12 row 3 | one message and exit 2 when the database is unreachable | `migrate` exits **1** ("MIGRATION FAILED: could not connect…"); `validate` prints "VALIDATION NOT RUN…" |
| `DATA_MODEL.md:26` | "main columns of the three widest tables" | Four tables are abridged |
| `REPORT_DRAFT.md:39–44` | earlier project "about 9% lower error … 11 held-out seasons"; instructor confirmation on 2026-12-21 | No file in the repository supports either. Both are labelled as the owner's statement. Not verifiable |
| `REQUIREMENTS.md:25` | same instructor confirmation | Same; the line says no document records it |
| `DATA_MODEL.md:236`, `:357`, §10 | 3,583 rows / 2,450 hashes; 7,328,776 rows; 22 refused statements checked by hand | Not checked by me |
| `API_ACCESS.md` §4.5(b), §6.5(b), §7.5(b), §14.1 | provider rate limits and quoted provider text, "read on 2026-12-22" | The 13 URLs are plausible official pages; I did not fetch them. Not verified |
| root `README.md:100`, `:110–112` | pre-existing text uses two of the NFR-07 words affirmatively (a viewer command, the research question) | Outside `docs/iee505/` and outside the hygiene scan; not changed on this branch. The owner should decide whether NFR-07 covers the root README |

Checked and found consistent: no document claims a real PlanetScope scene, a live ingest into
PostgreSQL, a Supabase deployment or a Docker file. Each says the opposite, and the database agrees
(0 real PlanetScope scenes; no Dockerfile tracked). No statement of a scientific finding and no
feature-as-measurement wording was found in `docs/iee505/`.

## 8. Security and rules scan

| Check | Result |
|---|---|
| Credential-looking strings, whole tracked tree (key formats, private-key blocks, URLs with a password, key-like assignments) | none real. Hits are labelled synthetic test values and the root README placeholder `YOUR_PLANET_API_KEY` |
| Absolute home-directory paths in the 54 files changed since `1df29c7` | 0 |
| E-mail addresses or phone numbers in those files | 0 |
| Raster or archive files tracked (`tif`, `jp2`, `zip`, `tar`, `sqlite`, …) | 0. Added binaries: `architecture.png`, `er_diagram.png` only |
| Code that prints an environment variable's value | 0 found. `pg/` reads only `CEI_DATABASE_URL` and prints `host:port/dbname` |
| Tests or `pg/` code that call a provider or Planet | 0. `tests/pg` contains no outbound URL |
| API can write | no: 405, and read-only transactions (mutations 08, 09) |
| SQL built from request values | no (code read; hostile values tried) |
| Connection URL in an error path | no, in API and CLI, with a made-up password |
| API authentication | none; binds to 127.0.0.1 by default. Documented |
| Copied `raw_file` rows | 0 unredacted key parameters, 0 absolute paths |

Findings: S-4 (TRUNCATE) and M-4 only.

Diff of pre-existing code (`git diff 1df29c7..HEAD` on `ingest/`, `insitu.py`, `pyproject.toml`,
`README.md`, `docs/NEXT_STEPS.md`): adds `redact_text` and applies it to fetch, pagination and
run-error text; adds the optional `pg` extra; text edits. No behaviour of the SQLite path changed
except error text. One change of exception shape (M-4).

## 9. README defects (`docs/iee505/README.md`, followed literally)

1. Line 332: stale test result (S-1).
2. Lines 11–14 and 345: says install, `stop` and `reset` were not re-run and that outputs came
   from a database named `cei_docs_check`; captured output at lines 89 and 128 shows that name,
   which a reader following the steps will not see.
3. Line 372 tells the reader to move the cluster to another port and "export the URL again". It
   does not say that the tests still default to port 55432 (line 328) unless
   `CEI_TEST_DATABASE_URL` is also set. On a machine with another cluster on 55432 the tests would
   create and drop their temporary databases there; with none, the database tests all skip.
4. §12 row 3: exit code and message are wrong for `migrate` and `validate` (section 7).
5. Lines 404–406: `HANDOFF.md` does not exist.
6. Lines 161–163: obsolete hedge about uncommitted code.

No step failed when followed as written.

## 10. Defects, by priority

### Blocker

None found.

### Should fix

| # | Defect | Reproduction |
|---|---|---|
| S-1 | Stale test count "772 passed, 13 skipped" in three documents | `grep -n "772 passed" README.md docs/iee505/README.md docs/iee505/REPORT_DRAFT.md`; then `pytest -q` gives 971 / 14 |
| S-2 | `TEST_RESULTS.md` was recorded at `fd45bc1` with a modified file, not at the delivered commit | `sed -n 19,25p docs/iee505/TEST_RESULTS.md`. Also `scripts/iee505_test_results.py` hard-codes port 55432 |
| S-3 | API answers 500 instead of 400 for out-of-range `offset`, `start`, `end` | `curl -i "http://127.0.0.1:8765/scenes?end=9999-12-31"`; same with `offset=99999999999999999999999`, `start=0001-01-01T00:00:00%2B14:00`, and `/observations?…&end=9999-12-31` |
| S-4 | The RLS guarantee is false for TRUNCATE | In a scratch database: `CREATE ROLE r LOGIN; GRANT USAGE ON SCHEMA cei TO r; GRANT INSERT, DELETE, TRUNCATE ON cei.scene_check TO r;` As `r`: INSERT is refused, DELETE removes 0 rows, `TRUNCATE cei.scene_check` empties it (206 rows to 0 here). Fix the sentence, or revoke TRUNCATE in the migration |
| S-5 | `HANDOFF.md` is referenced and absent; `STATUS.md:19–20` unchecked | `ls docs/iee505/HANDOFF.md` |
| S-6 | README does not tell a reader on a non-default port to set `CEI_TEST_DATABASE_URL` | `CEI_PG_PORT=55440 scripts/pg_local.sh start`, export `CEI_DATABASE_URL`, run `pytest -q -rs`: database tests skip, or use whatever listens on 55432 |
| S-7 | `ARCHITECTURE.md:283` lists as an open gap something the code and `API_ACCESS.md:993` say is fixed | read the three places |

### Minor

| # | Defect | Reproduction |
|---|---|---|
| M-1 | `DATA_MODEL.md:26` says three tables are abridged in the ER diagram; four are (`scene`, `scene_feature`, `scene_condition`, `scene_tide_change`) | compare `er_diagram.mmd` with the catalog |
| M-2 | README §12 row 3: `migrate` exits 1, not 2, when the database is unreachable | `CEI_DATABASE_URL=<unreachable> … pg migrate; echo $?` |
| M-3 | `copy-sqlite` records its runs with `mode = 'backfill'` and 0 requests; by mode alone a copy cannot be told from a provider backfill, and the original run id is not kept (`TRACEABILITY.md` gap 12 discloses the second part) | `select mode, count(*) from cei.ingest_run group by 1` after a copy |
| M-4 | `insitu._request_json` re-raises with `raise type(exc)(redacted) from None`: the new exception has no `.response` or `.request` and no chained cause. No caller in `src/` reads them today | read `insitu.py` `_request_json` |
| M-5 | Default-station rule of the `tide_direction` filter is untested | mutation 33 |
| M-6 | No automated guard against a stated feature–condition relationship | mutation 18 |
| M-7 | "safe to host on Supabase" wording (`REPORT_DRAFT.md:122`, `ARCHITECTURE.md:247`) is stronger than the evidence | never run on Supabase |
| M-8 | README hedges and the `cei_docs_check` name in captured output (section 9, items 2 and 6) | read lines 11–14, 89, 128, 161–163 |
| M-9 | Unsupported owner's statements in `REPORT_DRAFT.md:39–44` and `REQUIREMENTS.md:25` | no supporting file exists |

## 11. Not verified, and why

| Item | Why |
|---|---|
| Supabase (migrations, grants to `anon` / `authenticated`, pooler) | no project; out of the rules |
| Docker | not installed; no container file exists |
| PostgreSQL 15 and 16 | only 17.12 available |
| Live provider ingest into PostgreSQL; any Planet call | forbidden by the rules |
| Provider statements in `API_ACCESS.md` (rate limits, licence text, the 13 URLs) | pages not fetched |
| `DATA_MODEL.md` §10 hand-run checks; SQLite totals (7,328,776 rows; 3,583 / 2,450) | would need queries on the 3.3 GB store; not done |
| `er_diagram.svg/.png`, `architecture.svg/.png` equal to their `.mmd` sources | renderer not available offline |
| Performance at any real size | data is 29 scenes and one week of observations |
| The owner's statements about the earlier project and the instructor | no document |
| `scripts/pg_local.sh reset` | not run |
| Name resolution during the offline run | the sandbox did not block the system resolver |
| 14 of the 16 parsers against `PgStore` | no test exists; none written (the verifier does not fix) |

## 12. Clean-up

My API servers (ports 8793–8796) were stopped. My cluster on port 55440 was stopped with
`CEI_PG_PORT=55440 scripts/pg_local.sh stop`. The scratch clones remain in the session scratch
directory. The builders' cluster on 55432 was never contacted.
