# Test results — recorded runs

Every number and every output block in this file was produced by the command printed above it and pasted by a script
(`scripts/iee505_test_results.py`); nothing is retyped or estimated. Which test checks which requirement is in
`docs/iee505/TRACEABILITY.md`.

## 1. Environment

| Item | Value (command output) |
|---|---|
| Date of the runs (UTC) | 2026-12-27T19:39Z |
| Machine | Darwin 25.2.0 arm64 |
| Python | Python 3.14.7 (`.venv/bin/python --version`) |
| Test and driver libraries | psycopg 3.3.11; pytest 9.2.0 |
| PostgreSQL server | PostgreSQL 17.12 (Homebrew) on aarch64-apple-darwin25.6.0, compiled by Apple clang version 21.0.0 (clang-2100.4.1.1), 64-bit |
| Server address | 127.0.0.1:55479; taken from `CEI_TEST_DATABASE_URL` (the connection string is not recorded). On the default address this is the local cluster started by `scripts/pg_local.sh` (trust authentication, no password) |
| Branch | `integrate/2026-12-27d` |
| Commit under test (`git rev-parse HEAD`) | `138e1024a5f2b0ce8cad5bca4ddf69bd79ce1d98` |

The runs were made on a clean working tree of that commit: the script refuses to run when `git status --short` lists
anything other than this file, and checks again afterwards. `git status --short` before the runs:

```text
(no output: the working tree is clean)
```

`CEI_TEST_DATABASE_URL` names the server for the tests (default `postgresql://cei@127.0.0.1:55432/postgres`). The tests create
databases of their own (`cei_test_…`) there and drop them afterwards. They used the synthetic seed, recorded provider responses and the real scene records in `results/first_scenes/`. No provider
was contacted. The features in the records are unvalidated reflectance proxies: the runs check storage and retrieval, not what
the values mean.

## 2. Full suite

Command, run twice in a row:

```bash
.venv/bin/python -m pytest -q -rs
.venv/bin/python -m pytest -q
```

First run (exit status 0):

```text
........................................................................ [  3%]
........................................................................ [  7%]
........................................................................ [ 11%]
...........................................................s............ [ 14%]
........................................................................ [ 18%]
........................................................................ [ 22%]
........................................................................ [ 25%]
........................................................................ [ 29%]
........................................................................ [ 33%]
........................................................................ [ 36%]
........................................................................ [ 40%]
........................................................................ [ 44%]
........................................................................ [ 47%]
........................................................................ [ 51%]
........................................................................ [ 55%]
.....................s.................................................. [ 58%]
........................................................................ [ 62%]
........................................................................ [ 66%]
........................................................................ [ 70%]
........................................................................ [ 73%]
........................................................................ [ 77%]
........................................................................ [ 81%]
........................................................................ [ 84%]
........................................................................ [ 88%]
........................................................................ [ 92%]
.............................................s.......................... [ 95%]
........................................................................ [ 99%]
.........                                                                [100%]
=========================== short test summary info ============================
SKIPPED [1] tests/ingest/test_odfw_halibut.py:556: set CEI_HALIBUT_CAPTURES to a folder holding the 25 captured season pages
SKIPPED [1] tests/pg/test_repo_hygiene.py:186: none of PLANET_API_KEY, PL_API_KEY, USGS_API_KEY, CEI_DATABASE_URL, CEI_TEST_DATABASE_URL holds a secret in this environment (the local database uses trust authentication), so there is no value to search for; the pattern scan above still ran
SKIPPED [1] tests/test_plume_view.py:202: could not import 'imageio_ffmpeg': No module named 'imageio_ffmpeg'
1950 passed, 3 skipped in 254.09s (0:04:14)
```

Second run (exit status 0):

```text
........................................................................ [  3%]
........................................................................ [  7%]
........................................................................ [ 11%]
...........................................................s............ [ 14%]
........................................................................ [ 18%]
........................................................................ [ 22%]
........................................................................ [ 25%]
........................................................................ [ 29%]
........................................................................ [ 33%]
........................................................................ [ 36%]
........................................................................ [ 40%]
........................................................................ [ 44%]
........................................................................ [ 47%]
........................................................................ [ 51%]
........................................................................ [ 55%]
.....................s.................................................. [ 58%]
........................................................................ [ 62%]
........................................................................ [ 66%]
........................................................................ [ 70%]
........................................................................ [ 73%]
........................................................................ [ 77%]
........................................................................ [ 81%]
........................................................................ [ 84%]
........................................................................ [ 88%]
........................................................................ [ 92%]
.............................................s.......................... [ 95%]
........................................................................ [ 99%]
.........                                                                [100%]
1950 passed, 3 skipped in 239.00s (0:03:59)
```

`.venv/bin/python -m pytest --collect-only -q | tail -1` prints:

```text
1953 tests collected in 3.41s
```

A test file that is skipped as a whole, because it needs a package that is not installed, counts as one
skip and as no collected test. Then the run reports more results than were collected.

Baseline for NFR-10, from `docs/history/STATUS.md`: 488 passed, 13 skipped before this
project.

## 3. PostgreSQL tests only

```bash
.venv/bin/python -m pytest tests/pg -q -rs
```

Exit status 0:

```text
........................................................................ [  6%]
........................................................................ [ 13%]
........................................................................ [ 20%]
........................................................................ [ 27%]
........................................................................ [ 33%]
........................................................................ [ 40%]
........................................................................ [ 47%]
.....................................................s.................. [ 54%]
........................................................................ [ 60%]
........................................................................ [ 67%]
........................................................................ [ 74%]
........................................................................ [ 81%]
........................................................................ [ 88%]
........................................................................ [ 94%]
.......................................................                  [100%]
=========================== short test summary info ============================
SKIPPED [1] tests/pg/test_repo_hygiene.py:186: none of PLANET_API_KEY, PL_API_KEY, USGS_API_KEY, CEI_DATABASE_URL, CEI_TEST_DATABASE_URL holds a secret in this environment (the local database uses trust authentication), so there is no value to search for; the pattern scan above still ran
1062 passed, 1 skipped in 109.75s (0:01:49)
```

## 4. No database reachable (NFR-09)

The same tests with the database URL pointing at a closed port:

```bash
CEI_TEST_DATABASE_URL="postgresql://cei@127.0.0.1:1/postgres" .venv/bin/python -m pytest tests/pg -q -rs | tail -1
```

```text
188 passed, 875 skipped in 39.57s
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
189 | tests/pg/test_api_contract.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
7 | tests/pg/test_copy_lineage.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
68 | tests/pg/test_copy_refresh.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
25 | tests/pg/test_depth_and_series.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
32 | tests/pg/test_dungeness_tows.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
4 | tests/pg/test_er_diagrams.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
16 | tests/pg/test_every_source.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
1 | tests/pg/test_explorer_page.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
44 | tests/pg/test_explorer_page.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
58 | tests/pg/test_query.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
1 | tests/pg/test_repo_hygiene.py | none of PLANET_API_KEY, PL_API_KEY, USGS_API_KEY, CEI_DATABASE_URL, CEI_TEST_DATABASE_URL holds a secret in this environment (the local database uses trust authentication), so there is no value to search for; the pattern scan above still ran
43 | tests/pg/test_scene_loader.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
70 | tests/pg/test_scene_review.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
190 | tests/pg/test_schema_constraints.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
27 | tests/pg/test_seed_and_end_to_end.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
26 | tests/pg/test_store.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
55 | tests/pg/test_validate.py | no PostgreSQL server reachable through CEI_TEST_DATABASE_URL or the local default (OperationalError); start one with scripts/pg_local.sh start
18 | tests/pg/test_weekly_reread.py | no PostgreSQL server reachable at 127.0.0.1:1 (OperationalError); start one with scripts/pg_local.sh start or set CEI_TEST_DATABASE_URL
```

The tests that still pass in this run need no database (text scans, parsers, error paths). Without the driver `psycopg` the
suite is run by the `tests` job of `.github/workflows/ci.yml`, not here.

## 5. Test counts per file (this project's tests)

```bash
.venv/bin/python -m pytest tests/pg tests/ingest/test_fetcher_redaction.py tests/test_cei_script.py -v
```

counted per file with `awk` over the `PASSED` / `SKIPPED` / `FAILED` / `ERROR` result lines:

| File | Tests | Passed | Skipped | Failed or error |
|---|---|---|---|---|
| `tests/ingest/test_fetcher_redaction.py` | 15 | 15 | 0 | 0 |
| `tests/pg/test_api_contract.py` | 207 | 207 | 0 | 0 |
| `tests/pg/test_copy_lineage.py` | 7 | 7 | 0 | 0 |
| `tests/pg/test_copy_refresh.py` | 69 | 69 | 0 | 0 |
| `tests/pg/test_depth_and_series.py` | 25 | 25 | 0 | 0 |
| `tests/pg/test_dungeness_tows.py` | 33 | 33 | 0 | 0 |
| `tests/pg/test_er_diagrams.py` | 8 | 8 | 0 | 0 |
| `tests/pg/test_every_source.py` | 17 | 17 | 0 | 0 |
| `tests/pg/test_explorer_page_script.py` | 45 | 45 | 0 | 0 |
| `tests/pg/test_explorer_page.py` | 84 | 84 | 0 | 0 |
| `tests/pg/test_query.py` | 59 | 59 | 0 | 0 |
| `tests/pg/test_repo_hygiene.py` | 27 | 26 | 1 | 0 |
| `tests/pg/test_results_script.py` | 18 | 18 | 0 | 0 |
| `tests/pg/test_scene_loader.py` | 46 | 46 | 0 | 0 |
| `tests/pg/test_scene_review.py` | 71 | 71 | 0 | 0 |
| `tests/pg/test_schema_constraints.py` | 207 | 207 | 0 | 0 |
| `tests/pg/test_seed_and_end_to_end.py` | 29 | 29 | 0 | 0 |
| `tests/pg/test_store.py` | 35 | 35 | 0 | 0 |
| `tests/pg/test_validate.py` | 58 | 58 | 0 | 0 |
| `tests/pg/test_weekly_reread.py` | 18 | 18 | 0 | 0 |
| `tests/test_cei_script.py` | 78 | 78 | 0 | 0 |
| **Total** | 1156 | 1155 | 1 | 0 |

No test is marked `xfail`.

## 6. Skips in the full run

All skips are listed with their reasons in the first output block of §2. A skip outside `tests/pg` needs an optional package
or a folder of captured pages, and does not concern the PostgreSQL system.

`test_the_values_of_the_named_environment_variables_appear_in_no_file` searches the project for the values of the secret
variables. Where none of them holds a secret there is nothing to search for, and the test says so instead of passing on
nothing. The scan for credential patterns always runs.

## 7. Nothing left behind

After the runs:

```sql
select datname from pg_database order by 1
```

run on the server above (127.0.0.1:55479) through the same connection the tests use:

```text
cei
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

- **Live ingest, PlanetScope, Supabase, Docker, load from many users:** `docs/iee505/ARCHITECTURE.md` section 10 says what was
  tried by hand and what was not.
- **The manual criteria** (AC-23, AC-27, AC-28 and AC-29): `docs/iee505/TRACEABILITY.md` says when each was last checked, and
  at which commit.
- **Any finding.** No test compares features with conditions, and none says what a person thinks of a scene.

This file is read by the hygiene scans it reports on, so run `tests/pg/test_repo_hygiene.py` once more after
it has been written.
