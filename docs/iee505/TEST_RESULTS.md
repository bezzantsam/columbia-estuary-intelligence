# Test results — recorded runs

IEE 505 deliverable 7. Every number and every output block in this file was produced by the command
printed above it and pasted by a script; nothing is retyped or estimated. Requirement and criterion
IDs are those of `docs/iee505/REQUIREMENTS.md`; the per-criterion verdicts are in
`docs/iee505/VALIDATION_CHECKLIST.md`, the requirement matrix in `docs/iee505/TRACEABILITY.md`.

## 1. Environment

| Item | Value (command output) |
|---|---|
| Date of the runs (UTC) | 2026-12-26T13:31Z |
| Machine | Darwin 25.2.0 arm64 |
| Python | Python 3.14.7 (`.venv/bin/python --version`) |
| Test and driver libraries | psycopg 3.3.11; pytest 9.2.0 |
| PostgreSQL server | PostgreSQL 17.12 (Homebrew) on aarch64-apple-darwin25.6.0, compiled by Apple clang version 21.0.0 (clang-2100.4.1.1), 64-bit |
| Server address | 127.0.0.1:55460; taken from `CEI_TEST_DATABASE_URL` (the connection string is not recorded). On the default address this is the local cluster started by `scripts/pg_local.sh` (trust authentication, no password) |
| Branch | `integrate/2026-12-26` |
| Commit under test (`git rev-parse HEAD`) | `1df3f2d4af5609d060ff5ff28a7b6eb530b65108` |

The runs were made on a clean working tree of that commit: the script that writes this file
(`scripts/iee505_test_results.py`) refuses to run when `git status --short` lists anything other
than this file, and checks again after the runs that the tree and HEAD are unchanged.
`git status --short` before the runs:

```text
(no output: the working tree is clean)
```

Where the tests get a database: `CEI_TEST_DATABASE_URL` names an administrative connection
(default `postgresql://cei@127.0.0.1:55432/postgres`). The tests create uniquely named temporary
databases (`cei_test_…`), apply the migrations, and drop them afterwards. They never write to the
development databases.

What the runs used as data: the synthetic seed (`db/seeds/synthetic_seed.sql`), recorded provider
responses in `tests/ingest/fixtures`, and the real Sentinel-2 L2A record files in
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
........................................................................ [  4%]
........................................................................ [  9%]
........................................................................ [ 14%]
.................................................s...................... [ 19%]
........................................................................ [ 23%]
........................................................................ [ 28%]
........................................................................ [ 33%]
........................................................................ [ 38%]
........................................................................ [ 42%]
........................................................................ [ 47%]
........................................................................ [ 52%]
........................................................................ [ 57%]
....................s................................................... [ 61%]
........................................................................ [ 66%]
........................................................................ [ 71%]
........................................................................ [ 76%]
........................................................................ [ 80%]
........................................................................ [ 85%]
........................................................................ [ 90%]
....................................s................................... [ 95%]
........................................................................ [100%]
=========================== short test summary info ============================
SKIPPED [1] tests/ingest/test_odfw_halibut.py:556: set CEI_HALIBUT_CAPTURES to a folder holding the 25 captured season pages
SKIPPED [1] tests/pg/test_repo_hygiene.py:185: none of PLANET_API_KEY, PL_API_KEY, USGS_API_KEY, CEI_DATABASE_URL, CEI_TEST_DATABASE_URL holds a secret in this environment (the local database uses trust authentication), so there is no value to search for; the pattern scan above still ran
SKIPPED [1] tests/test_plume_view.py:191: could not import 'imageio_ffmpeg': No module named 'imageio_ffmpeg'
1509 passed, 3 skipped in 109.57s (0:01:49)
```

Second run (exit status 0):

```text
........................................................................ [  4%]
........................................................................ [  9%]
........................................................................ [ 14%]
.................................................s...................... [ 19%]
........................................................................ [ 23%]
........................................................................ [ 28%]
........................................................................ [ 33%]
........................................................................ [ 38%]
........................................................................ [ 42%]
........................................................................ [ 47%]
........................................................................ [ 52%]
........................................................................ [ 57%]
....................s................................................... [ 61%]
........................................................................ [ 66%]
........................................................................ [ 71%]
........................................................................ [ 76%]
........................................................................ [ 80%]
........................................................................ [ 85%]
........................................................................ [ 90%]
....................................s................................... [ 95%]
........................................................................ [100%]
1509 passed, 3 skipped in 105.41s (0:01:45)
```

`.venv/bin/python -m pytest --collect-only -q | tail -1` prints:

```text
1512 tests collected in 1.06s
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
........................................................................ [  9%]
........................................................................ [ 19%]
........................................................................ [ 29%]
........................................................................ [ 39%]
...................................................................s.... [ 49%]
........................................................................ [ 59%]
........................................................................ [ 69%]
........................................................................ [ 79%]
........................................................................ [ 89%]
........................................................................ [ 99%]
......                                                                   [100%]
=========================== short test summary info ============================
SKIPPED [1] tests/pg/test_repo_hygiene.py:185: none of PLANET_API_KEY, PL_API_KEY, USGS_API_KEY, CEI_DATABASE_URL, CEI_TEST_DATABASE_URL holds a secret in this environment (the local database uses trust authentication), so there is no value to search for; the pattern scan above still ran
725 passed, 1 skipped in 47.90s
```

## 4. No database reachable (NFR-09)

The same tests with the database URL pointing at a closed port:

```bash
CEI_TEST_DATABASE_URL="postgresql://cei@127.0.0.1:1/postgres" .venv/bin/python -m pytest tests/pg -q -rs | tail -1
```

```text
84 passed, 642 skipped in 16.94s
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
155 | tests/pg/test_api_contract.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
7 | tests/pg/test_copy_lineage.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
66 | tests/pg/test_copy_refresh.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
23 | tests/pg/test_depth_and_series.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
28 | tests/pg/test_dungeness_tows.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
58 | tests/pg/test_query.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
1 | tests/pg/test_repo_hygiene.py | none of PLANET_API_KEY, PL_API_KEY, USGS_API_KEY, CEI_DATABASE_URL, CEI_TEST_DATABASE_URL holds a secret in this environment (the local database uses trust authentication), so there is no value to search for; the pattern scan above still ran
42 | tests/pg/test_scene_loader.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
156 | tests/pg/test_schema_constraints.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
26 | tests/pg/test_seed_and_end_to_end.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
25 | tests/pg/test_store.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
36 | tests/pg/test_validate.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
18 | tests/pg/test_weekly_reread.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
```

Two fixture modules produce the two wordings: `tests/pg/conftest.py` names the address,
`tests/pg/_readlayer_fixtures.py` names the variable. Both say how to start a server. The tests that
still pass in this run are the ones that need no database (text scans, parsers, error paths, the
nested copy of this same check). The same behaviour is asserted on every normal run by
`tests/pg/test_repo_hygiene.py::test_database_tests_skip_with_a_reason_when_no_server_is_reachable`.

Not covered by this run: the absence of network access is not enforced, and the case "psycopg is
not installed" was not run here. The `tests` job of `.github/workflows/ci.yml` runs the suite without
the driver; its `postgres-tests` job runs `tests/pg` against a PostgreSQL 17 server.

## 5. Test counts per file (this project's tests)

```bash
.venv/bin/python -m pytest tests/pg tests/ingest/test_fetcher_redaction.py -v
```

counted per file with `awk` over the `PASSED` / `SKIPPED` / `FAILED` / `ERROR` result lines:

| File | Tests | Passed | Skipped | Failed or error |
|---|---|---|---|---|
| `tests/ingest/test_fetcher_redaction.py` | 8 | 8 | 0 | 0 |
| `tests/pg/test_api_contract.py` | 168 | 168 | 0 | 0 |
| `tests/pg/test_copy_lineage.py` | 7 | 7 | 0 | 0 |
| `tests/pg/test_copy_refresh.py` | 67 | 67 | 0 | 0 |
| `tests/pg/test_depth_and_series.py` | 23 | 23 | 0 | 0 |
| `tests/pg/test_dungeness_tows.py` | 28 | 28 | 0 | 0 |
| `tests/pg/test_query.py` | 59 | 59 | 0 | 0 |
| `tests/pg/test_repo_hygiene.py` | 24 | 23 | 1 | 0 |
| `tests/pg/test_results_script.py` | 16 | 16 | 0 | 0 |
| `tests/pg/test_scene_loader.py` | 45 | 45 | 0 | 0 |
| `tests/pg/test_schema_constraints.py` | 170 | 170 | 0 | 0 |
| `tests/pg/test_seed_and_end_to_end.py` | 28 | 28 | 0 | 0 |
| `tests/pg/test_store.py` | 34 | 34 | 0 | 0 |
| `tests/pg/test_validate.py` | 39 | 39 | 0 | 0 |
| `tests/pg/test_weekly_reread.py` | 18 | 18 | 0 | 0 |
| **Total** | 734 | 733 | 1 | 0 |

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

```sql
select datname from pg_database order by 1
```

run on the server above (127.0.0.1:55460) through the same connection the tests use:

```text
cei
fullcopy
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

- **Live ingest.** No provider was contacted in these runs. Ingest into PostgreSQL is tested with
  recorded responses for NOAA CO-OPS and USGS Water Data only; one live run of all sources, by hand,
  is described in `docs/iee505/TRACEABILITY.md`, note 1.
- **PlanetScope.** No real PlanetScope scene exists. The PlanetScope path ran only as the existing
  synthetic dry run, and its rows are labelled synthetic.
- **Supabase.** Not connected. Portability was checked on the local PostgreSQL 17.12 only.
- **Docker.** Not installed on the development machine; no container was used.
- **Clean checkout with networking off (AC-23).** Not part of these runs, which were made in the
  working tree with networking available. The independent verifier did it at commit `c80ee9f`;
  see `docs/iee505/VERIFICATION.md`. It has not been repeated at the commit under test.
- **Manual reviews (AC-27, AC-28, AC-29).** The supporting scans ran and passed here. The reviews
  were done by the independent verifier at commit `c80ee9f` (`docs/iee505/VERIFICATION.md`).
- **Any finding.** The 30 scene records are real, their features are unvalidated reflectance
  proxies, and manual review is pending on all of them. No test compares features with conditions.

This file is read by the hygiene scans it reports on. It was written from the outputs above and the
full suite was then run again; that confirming result is given in the handoff, not here.
