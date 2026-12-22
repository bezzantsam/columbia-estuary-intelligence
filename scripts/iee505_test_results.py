"""Run the recorded commands and write docs/iee505/TEST_RESULTS.md from their real output."""
import os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ".venv/bin/python"
NODB = "postgresql://cei@127.0.0.1:1/postgres"

def sh(cmd, env=None):
    e = dict(os.environ); e.update(env or {})
    r = subprocess.run(cmd, shell=True, cwd=ROOT, env=e, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).rstrip("\n")

def block(text):
    return "```text\n" + text + "\n```"

out = {}
out["date"] = sh("date -u +%Y-%m-%dT%H:%MZ")[1]
out["python"] = sh(f"{PY} --version")[1]
out["libs"] = sh(f"{PY} -c \"import psycopg, pytest; print('psycopg', psycopg.__version__); print('pytest', pytest.__version__)\"")[1]
out["pg"] = sh("psql -h 127.0.0.1 -p 55432 -U cei -d postgres -Atc 'select version()'")[1]
out["head"] = sh("git rev-parse HEAD")[1]
out["branch"] = sh("git rev-parse --abbrev-ref HEAD")[1]
out["os"] = sh("uname -srm")[1]
out["status"] = sh("git status --short")[1]
c1, out["full1"] = sh(f"{PY} -m pytest -q -rs")
c2, out["full2"] = sh(f"{PY} -m pytest -q")
c3, out["pg_only"] = sh(f"{PY} -m pytest tests/pg -q -rs")
c4, out["nodb_tail"] = sh(f"{PY} -m pytest tests/pg -q -rs | tail -1", {"CEI_TEST_DATABASE_URL": NODB})
AWK_NODB = r"""awk '/^SKIPPED/ {n=$2; gsub(/[\[\]]/,"",n); split($3,a,":"); r=$0; sub(/^SKIPPED \[[0-9]+\] [^ ]+ /,"",r); c[a[1] " | " r]+=n} END {for (k in c) print c[k] " | " k}' | sort -t'|' -k2"""
c5, out["nodb_grouped"] = sh(f"{PY} -m pytest tests/pg -q -rs | {AWK_NODB}", {"CEI_TEST_DATABASE_URL": NODB})
c5b, out["nodb_bad"] = sh(f"{PY} -m pytest tests/pg -q -rs | grep -cE '^(FAILED|ERROR)' ; true", {"CEI_TEST_DATABASE_URL": NODB})
AWK_FILE = r"""awk '/::/ {split($1,a,"::"); f=a[1]; n[f]++; if ($0 ~ / PASSED/) p[f]++; if ($0 ~ / SKIPPED/) s[f]++; if ($0 ~ / (FAILED|ERROR)/) x[f]++} END {for (f in n) printf "%s %d %d %d %d\n", f, n[f], p[f], s[f], x[f]}' | sort"""
c6, out["perfile"] = sh(f"{PY} -m pytest tests/pg tests/ingest/test_fetcher_redaction.py -v | {AWK_FILE}")
c7, out["collect"] = sh(f"{PY} -m pytest --collect-only -q | tail -1")
c8, out["dbs"] = sh("psql -h 127.0.0.1 -p 55432 -U cei -d postgres -Atc \"select datname from pg_database order by 1\"")
c9, out["roles"] = sh("psql -h 127.0.0.1 -p 55432 -U cei -d postgres -Atc \"select count(*) from pg_roles where rolname like 'cei_test%'\"")
print("exit codes", c1, c2, c3, c4, c5, c6, c7, c8, c9, file=sys.stderr)
assert c1 == c2 == c3 == 0, "a recorded run failed; not writing the file"

rows = []
tot = [0, 0, 0, 0]
for line in out["perfile"].splitlines():
    f, n, p, s, x = line.split()
    rows.append(f"| `{f}` | {n} | {p} | {s} | {x} |")
    for i, v in enumerate((n, p, s, x)): tot[i] += int(v)
table = "\n".join(rows)

doc = f"""# Test results — recorded runs

IEE 505 deliverable 7. Every number and every output block in this file was produced by the command
printed above it and pasted by a script; nothing is retyped or estimated. Requirement and criterion
IDs are those of `docs/iee505/REQUIREMENTS.md`; the per-criterion verdicts are in
`docs/iee505/VALIDATION_CHECKLIST.md`, the requirement matrix in `docs/iee505/TRACEABILITY.md`.

## 1. Environment

| Item | Value (command output) |
|---|---|
| Date of the runs (UTC) | {out['date']} |
| Machine | {out['os']} |
| Python | {out['python']} (`.venv/bin/python --version`) |
| Test and driver libraries | {out['libs'].replace(chr(10), '; ')} |
| PostgreSQL server | {out['pg']} |
| Server address | 127.0.0.1:55432, local cluster started by `scripts/pg_local.sh`, trust authentication, no password |
| Branch | `{out['branch']}` |
| Git HEAD | `{out['head']}` |

The runs were made in the working tree, which held changes on top of that commit. `git status --short`:

{block(out['status'])}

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

First run (exit status {c1}):

{block(out['full1'])}

Second run (exit status {c2}):

{block(out['full2'])}

`.venv/bin/python -m pytest --collect-only -q | tail -1` prints:

{block(out['collect'])}

The run reports one more result than the number of collected tests because
`tests/ingest/test_odfw_ocean_sport.py` is skipped as a whole module at import time (first line of
the skip list above), which counts as a skip but not as a collected test.

Baseline for NFR-10, from `docs/iee505/STATUS.md`: 488 passed, 13 skipped before this project. The
14th skip is new and belongs to this project; it is explained in §6.

## 3. PostgreSQL tests only

```bash
.venv/bin/python -m pytest tests/pg -q -rs
```

Exit status {c3}:

{block(out['pg_only'])}

## 4. No database reachable (NFR-09)

The same tests with the database URL pointing at a closed port:

```bash
CEI_TEST_DATABASE_URL="postgresql://cei@127.0.0.1:1/postgres" .venv/bin/python -m pytest tests/pg -q -rs | tail -1
```

{block(out['nodb_tail'])}

Lines of that run beginning `FAILED` or `ERROR` (`… | grep -cE '^(FAILED|ERROR)'`):

{block(out['nodb_bad'])}

Skip reasons of that run, grouped by file. The command is the one above with `tail -1` replaced by
an `awk` that sums the bracketed counts of the `SKIPPED [n] file:line: reason` lines per file and
reason; columns are count, file, reason:

{block(out['nodb_grouped'])}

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
{table}
| **Total** | {tot[0]} | {tot[1]} | {tot[2]} | {tot[3]} |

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

{block(out['dbs'])}

No `cei_test_…` database remains. Roles named `cei_test…` remaining
(`select count(*) from pg_roles where rolname like 'cei_test%'`):

{block(out['roles'])}

## 8. What these runs do not show

- **Live ingest.** No provider was contacted. Ingest into PostgreSQL is tested with recorded
  responses for NOAA CO-OPS and USGS Water Data only.
- **PlanetScope.** No real PlanetScope scene exists. The PlanetScope path ran only as the existing
  synthetic dry run, and its rows are labelled synthetic.
- **Supabase.** Not connected. Portability was checked on the local PostgreSQL {out['pg'].split()[1]} only.
- **Docker.** Not installed on the development machine; no container was used.
- **Clean checkout with networking off (AC-23).** Pending for the independent verifier. These runs
  were made in the working tree with networking available.
- **Manual reviews (AC-27, AC-28, AC-29).** The supporting scans ran and passed; the reviews
  themselves are pending.
- **Any finding.** The 25 scene records are real, their features are unvalidated reflectance
  proxies, and manual review is pending on all of them. No test compares features with conditions.

This file is read by the hygiene scans it reports on. It was written from the outputs above and the
full suite was then run again; that confirming result is given in the handoff, not here.
"""
(ROOT / "docs/iee505/TEST_RESULTS.md").write_text(doc)
print("written", len(doc))
