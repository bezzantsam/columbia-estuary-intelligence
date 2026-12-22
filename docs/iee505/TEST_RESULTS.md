# Test results — recorded runs

IEE 505 deliverable 7. Every number and every output block in this file was produced by the command
printed above it and pasted by a script; nothing is retyped or estimated. Requirement and criterion
IDs are those of `docs/iee505/REQUIREMENTS.md`; the per-criterion verdicts are in
`docs/iee505/VALIDATION_CHECKLIST.md`, the requirement matrix in `docs/iee505/TRACEABILITY.md`.

## 1. Environment

| Item | Value (command output) |
|---|---|
| Date of the runs (UTC) | 2026-12-22T18:44Z |
| Machine | Darwin 25.2.0 arm64 |
| Python | Python 3.14.7 (`.venv/bin/python --version`) |
| Test and driver libraries | psycopg 3.3.10; pytest 9.2.0 |
| PostgreSQL server | PostgreSQL 17.12 (Homebrew) on aarch64-apple-darwin25.6.0, compiled by Apple clang version 21.0.0 (clang-2100.4.1.1), 64-bit |
| Server address | 127.0.0.1:55432, local cluster started by `scripts/pg_local.sh`, trust authentication, no password |
| Branch | `feature/iee505-information-system` |
| Git HEAD | `84eca6f34da1df394028aab7e9587edcf8c681ae` |

The runs were made in the working tree, which held changes on top of that commit. `git status --short`:

```text
 M README.md
 M docs/NEXT_STEPS.md
 M docs/iee505/API_ACCESS.md
 M docs/iee505/DATA_MODEL.md
 M docs/iee505/REQUIREMENTS.md
 M src/estuary_intelligence/pg/cli.py
 M tests/pg/conftest.py
?? docs/iee505/ARCHITECTURE.md
?? docs/iee505/README.md
?? docs/iee505/REPORT_DRAFT.md
?? docs/iee505/TEST_RESULTS.md
?? docs/iee505/TRACEABILITY.md
?? docs/iee505/VALIDATION_CHECKLIST.md
?? docs/iee505/architecture.mmd
?? docs/iee505/architecture.png
?? docs/iee505/architecture.svg
?? tests/pg/test_copy_lineage.py
?? tests/pg/test_repo_hygiene.py
?? tests/pg/test_schema_constraints.py
?? tests/pg/test_seed_and_end_to_end.py
```

Where the tests get a database: `CEI_TEST_DATABASE_URL` names an administrative connection
(default `postgresql://cei@127.0.0.1:55432/postgres`). The tests create uniquely named temporary
databases (`cei_test_…`), apply the migrations, and drop them afterwards. They never write to the
development databases.

What the runs used as data: the synthetic seed (`db/seeds/synthetic_seed.sql`), recorded provider
responses in `tests/ingest/fixtures`, and the 25 real Sentinel-2 L2A record files in
`results/first_scenes/`. No request was made to NOAA, USGS, Planet or any other provider. The
features in the scene records are unvalidated reflectance proxies; these runs check storage and
retrieval, not what the values mean.

## 2. Full suite

Command, run twice in a row:

```bash
.venv/bin/python -m pytest -q -rs
.venv/bin/python -m pytest -q
```

First run (exit status 0):

```text
........................................................................ [  7%]
..................sss.................................s................. [ 14%]
.s......s...........................s................................... [ 21%]
..............................................................s......... [ 29%]
..........sss........................................................... [ 36%]
........................................................................ [ 43%]
................................................................s....... [ 51%]
........................................................................ [ 58%]
........................................................................ [ 65%]
........................................................................ [ 73%]
........................................................................ [ 80%]
........................................................................ [ 87%]
......................s................................................. [ 95%]
..............................................                           [100%]
=========================== short test summary info ============================
SKIPPED [1] tests/ingest/test_odfw_ocean_sport.py:22: could not import 'pypdf': No module named 'pypdf'
SKIPPED [1] tests/ingest/test_odfw_buoy10.py:142: could not import 'pypdf': No module named 'pypdf'
SKIPPED [1] tests/ingest/test_odfw_buoy10.py:160: could not import 'pypdf': No module named 'pypdf'
SKIPPED [1] tests/ingest/test_odfw_buoy10.py:174: could not import 'pypdf': No module named 'pypdf'
SKIPPED [1] tests/ingest/test_odfw_halibut.py:556: set CEI_HALIBUT_CAPTURES to a folder holding the 25 captured season pages
SKIPPED [1] tests/ingest/test_odfw_lcr_summary.py:260: could not import 'pypdf': No module named 'pypdf'
SKIPPED [1] tests/ingest/test_odfw_lcr_summary.py:357: could not import 'pypdf': No module named 'pypdf'
SKIPPED [1] tests/ingest/test_odfw_ocean_salmon.py:210: could not import 'pypdf': No module named 'pypdf'
SKIPPED [1] tests/ingest/test_wdfw_crc.py:282: could not import 'pypdf': No module named 'pypdf'
SKIPPED [3] tests/ingest/test_wdfw_crc.py:568: could not import 'pypdf': No module named 'pypdf'
SKIPPED [1] tests/pg/test_repo_hygiene.py:185: none of PLANET_API_KEY, PL_API_KEY, USGS_API_KEY, CEI_DATABASE_URL, CEI_TEST_DATABASE_URL holds a secret in this environment (the local database uses trust authentication), so there is no value to search for; the pattern scan above still ran
SKIPPED [1] tests/test_plume_view.py:86: could not import 'imageio_ffmpeg': No module named 'imageio_ffmpeg'
969 passed, 14 skipped in 21.69s
```

Second run (exit status 0):

```text
........................................................................ [  7%]
..................sss.................................s................. [ 14%]
.s......s...........................s................................... [ 21%]
..............................................................s......... [ 29%]
..........sss........................................................... [ 36%]
........................................................................ [ 43%]
................................................................s....... [ 51%]
........................................................................ [ 58%]
........................................................................ [ 65%]
........................................................................ [ 73%]
........................................................................ [ 80%]
........................................................................ [ 87%]
......................s................................................. [ 95%]
..............................................                           [100%]
969 passed, 14 skipped in 21.52s
```

`.venv/bin/python -m pytest --collect-only -q | tail -1` prints:

```text
982 tests collected in 0.46s
```

The run reports one more result than the number of collected tests because
`tests/ingest/test_odfw_ocean_sport.py` is skipped as a whole module at import time (first line of
the skip list above), which counts as a skip but not as a collected test.

Baseline for NFR-10, from `docs/iee505/STATUS.md`: 488 passed, 13 skipped before this project. The
14th skip is new and belongs to this project; it is explained in §6.

## 3. PostgreSQL tests only

```bash
.venv/bin/python -m pytest tests/pg -q -rs
```

Exit status 0:

```text
........................................................................ [ 15%]
........................................................................ [ 30%]
.................................s...................................... [ 45%]
........................................................................ [ 60%]
........................................................................ [ 75%]
........................................................................ [ 90%]
...............................................                          [100%]
=========================== short test summary info ============================
SKIPPED [1] tests/pg/test_repo_hygiene.py:185: none of PLANET_API_KEY, PL_API_KEY, USGS_API_KEY, CEI_DATABASE_URL, CEI_TEST_DATABASE_URL holds a secret in this environment (the local database uses trust authentication), so there is no value to search for; the pattern scan above still ran
478 passed, 1 skipped in 17.59s
```

## 4. No database reachable (NFR-09)

The same tests with the database URL pointing at a closed port:

```bash
CEI_TEST_DATABASE_URL="postgresql://cei@127.0.0.1:1/postgres" .venv/bin/python -m pytest tests/pg -q -rs | tail -1
```

```text
60 passed, 419 skipped in 7.91s
```

Lines of that run beginning `FAILED` or `ERROR` (`… | grep -cE '^(FAILED|ERROR)'`):

```text
0
```

Skip reasons of that run, grouped by file. The command is the one above with `tail -1` replaced by
an `awk` that sums the bracketed counts of the `SKIPPED [n] file:line: reason` lines per file and
reason; columns are count, file, reason:

```text
1 | tests/pg/conftest.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
99 | tests/pg/test_api_contract.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
6 | tests/pg/test_copy_lineage.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
57 | tests/pg/test_query.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
1 | tests/pg/test_repo_hygiene.py | none of PLANET_API_KEY, PL_API_KEY, USGS_API_KEY, CEI_DATABASE_URL, CEI_TEST_DATABASE_URL holds a secret in this environment (the local database uses trust authentication), so there is no value to search for; the pattern scan above still ran
39 | tests/pg/test_scene_loader.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
131 | tests/pg/test_schema_constraints.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
26 | tests/pg/test_seed_and_end_to_end.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
25 | tests/pg/test_store.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
34 | tests/pg/test_validate.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
```

Two fixture modules produce the two wordings: `tests/pg/conftest.py` names the address,
`tests/pg/_readlayer_fixtures.py` names the variable. Both say how to start a server. The tests that
still pass in this run are the ones that need no database (text scans, parsers, error paths, the
nested copy of this same check). The same behaviour is asserted on every normal run by
`tests/pg/test_repo_hygiene.py::test_database_tests_skip_with_a_reason_when_no_server_is_reachable`.

Not covered by this run: the absence of network access is not enforced, and the case "psycopg is
not installed" was not run (only the import of the package without the driver is tested, by
`tests/pg/test_store.py::test_package_imports_without_psycopg_installed`).

## 5. Test counts per file (this project's tests)

```bash
.venv/bin/python -m pytest tests/pg tests/ingest/test_fetcher_redaction.py -v
```

counted per file with `awk` over the `PASSED` / `SKIPPED` / `FAILED` / `ERROR` result lines:

| File | Tests | Passed | Skipped | Failed or error |
|---|---|---|---|---|
| `tests/ingest/test_fetcher_redaction.py` | 3 | 3 | 0 | 0 |
| `tests/pg/test_api_contract.py` | 110 | 110 | 0 | 0 |
| `tests/pg/test_copy_lineage.py` | 6 | 6 | 0 | 0 |
| `tests/pg/test_query.py` | 58 | 58 | 0 | 0 |
| `tests/pg/test_repo_hygiene.py` | 24 | 23 | 1 | 0 |
| `tests/pg/test_scene_loader.py` | 42 | 42 | 0 | 0 |
| `tests/pg/test_schema_constraints.py` | 140 | 140 | 0 | 0 |
| `tests/pg/test_seed_and_end_to_end.py` | 28 | 28 | 0 | 0 |
| `tests/pg/test_store.py` | 34 | 34 | 0 | 0 |
| `tests/pg/test_validate.py` | 37 | 37 | 0 | 0 |
| **Total** | 482 | 481 | 1 | 0 |

Written for the test deliverable: `tests/pg/test_schema_constraints.py`,
`tests/pg/test_seed_and_end_to_end.py`, `tests/pg/test_repo_hygiene.py`, and new fixtures in
`tests/pg/conftest.py`. The other files were written with the store, loader, read layer and
`copy-sqlite` work.

No test is marked `xfail`.

## 6. Skips in the full run

All skips are listed in the first output block of §2. Thirteen of the fourteen predate this project
(twelve need the optional `pypdf` or `imageio_ffmpeg` packages, one needs a folder of captured pages
named by `CEI_HALIBUT_CAPTURES`); none of those thirteen concerns the PostgreSQL system.

The one skip from this project is
`tests/pg/test_repo_hygiene.py::test_the_values_of_the_named_environment_variables_appear_in_no_file`.
It searches the project files for the value of `PLANET_API_KEY`, `PL_API_KEY`, `USGS_API_KEY` and
for a password inside `CEI_DATABASE_URL` or `CEI_TEST_DATABASE_URL`. In the recorded environment
none of those held a secret, so there was no value to search for and the test says so instead of
passing on nothing. It will run on a machine where one of them is set. The pattern scan for
credentials (`test_no_credential_pattern_in_the_files_added_on_this_branch`) ran and passed.

## 7. Nothing left behind

After the runs:

```bash
psql -h 127.0.0.1 -p 55432 -U cei -d postgres -Atc "select datname from pg_database order by 1"
```

```text
cei
cei_ingest_dev
cei_query_dev
postgres
template0
template1
```

No `cei_test_…` database remains. Roles named `cei_test…` remaining
(`select count(*) from pg_roles where rolname like 'cei_test%'`):

```text
0
```

## 8. What these runs do not show

- **Live ingest.** No provider was contacted. Ingest into PostgreSQL is tested with recorded
  responses for NOAA CO-OPS and USGS Water Data only.
- **PlanetScope.** No real PlanetScope scene exists. The PlanetScope path ran only as the existing
  synthetic dry run, and its rows are labelled synthetic.
- **Supabase.** Not connected. Portability was checked on the local PostgreSQL 17.12 only.
- **Docker.** Not installed on the development machine; no container was used.
- **Clean checkout with networking off (AC-23).** Pending for the independent verifier. These runs
  were made in the working tree with networking available.
- **Manual reviews (AC-27, AC-28, AC-29).** The supporting scans ran and passed; the reviews
  themselves are pending.
- **Any finding.** The 25 scene records are real, their features are unvalidated reflectance
  proxies, and manual review is pending on all of them. No test compares features with conditions.

This file is read by the hygiene scans it reports on. It was written from the outputs above and the
full suite was then run again; that confirming result is given in the handoff, not here.
