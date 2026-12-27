# Handoff, 2026-12-27

For the next person or agent who works on this project. Read this page first, then the page that your task needs.

## Where it stands

`main` is a working system and runs every day on the owner's Mac. It reads 16 public data sources into a SQLite store, copies
them into PostgreSQL (schema `cei`), and serves a read-only API with web pages: scenes, observations, crab survey, dashboard, and
the satellite pictures of the river mouth. The owner's copy holds 7,353,113 readings and 30 Sentinel-2 scenes. It is the term project
for IEE 505. It is not on the internet: everything listens on 127.0.0.1.

Not done: no person has reviewed a scene yet, the image numbers are not validated, and no PlanetScope scene has been processed.

## Get it running

You need git, Python 3.11 or newer, PostgreSQL 17 (`brew install postgresql@17`), and `zstd` for the data archives.

```bash
git clone https://github.com/bezzantsam/columbia-estuary-intelligence.git
cd columbia-estuary-intelligence
scripts/cei sample      # small public sample, 65,728 readings
scripts/cei start       # sets everything up and opens http://127.0.0.1:8765/app
```

Done from a new clone on 2026-12-27: 31 seconds. `scripts/cei status` and `scripts/cei stop` do what they say. If the ports are
taken, set `CEI_PG_PORT` and `CEI_API_PORT`.

**With all the data.** The backups are releases of the private repository `bezzantsam/columbia-estuary-data`; `gh` must be signed in
to an account that can read it. In a clone without a store, so instead of `scripts/cei sample`:

```bash
gh release download store-2026-12-26 -R bezzantsam/columbia-estuary-data -D /tmp/cei-full
python3 -m venv .venv && .venv/bin/pip install -e '.[pg]'
.venv/bin/python scripts/store_release.py restore --archive /tmp/cei-full/cei-store.sqlite.zst \
    --manifest /tmp/cei-full/store-manifest.json --store data/processed/cei.sqlite
zstd -dc /tmp/cei-full/raw-20261226-full.tar.zst | tar -xf - -C data
scripts/cei start
```

Tried on 2026-12-27: the store came back with 7,344,345 readings and matching checksums, the archive with 6,555 raw files. The
first `start` then copies everything into PostgreSQL, which took 15 minutes on the owner's Mac. Allow 10 GB of disk.
`scripts/daily_update.sh` fetches what is newer than the backup; `scripts/cei start` then loads it. The daily job on a Mac is set up
with `scripts/install_daily_update.sh`. Only one computer should run it with the backup step.

The two built pages are not in git: `.venv/bin/python -m estuary_intelligence.plume_view` makes `/app/plume` (about 9 minutes, it
downloads the pictures), `.venv/bin/python -m estuary_intelligence.ingest dashboard` makes `/app/dashboard`.

## Work in progress

An agent session on the owner's Mac is finishing these branches. **Leave them to it until this section is gone from `main`, and start
new work from `main`.**

| Branch | What it adds | State |
|---|---|---|
| `fix/database-rules` | Migration 0012: five rules that only Python kept are now kept by the database. One test runs every source through both stores. | Built, not reviewed |
| `feature/page-lineage-filters` | Origin of a reading (run and raw file) on the page and in the API, more scene filters, a count of reviewed scenes, all 19 checks at the start, a review command that asks for the note | Being built |
| `docs/last-round` | Course documents a quarter shorter, unique keys in the diagrams, old notes moved to `docs/history/` | Reviewed; seven wording fixes to come |
| `integrate/2026-12-27d` | The three together. All 1,831 tests ran with `docs/last-round` alone merged: 1,828 passed, 3 skipped | Waits for the other two |

Left after that: draw the diagrams again with migration 0012, update steps 1, 4 and 5 of `docs/iee505/DEMO.md` and the number of
migrations in the documents, record `docs/iee505/TEST_RESULTS.md` again with `scripts/iee505_test_results.py`, merge.

## Taking it live on the internet

Nobody has done this yet. What is known:

- **The app is a WSGI application**, `estuary_intelligence.pg.api:create_app()`. The built-in server is for one computer only. Behind
  gunicorn (2 workers, 4 threads each, sample data) every route answered, a POST got 405, and 200 requests, 16 at a time, all
  succeeded on 2026-12-27:

  ```bash
  pip install gunicorn && pip install -e '.[pg]'
  CEI_DATABASE_URL=... gunicorn --workers 2 --threads 4 --bind 127.0.0.1:8000 'estuary_intelligence.pg.api:create_app()'
  ```

  Install it with `-e` and start it in the project folder: it reads `outputs/` for the two built pages and `results/first_scenes/`
  for the scene pictures.
- **The database** needs PostgreSQL 17 (15 and 16 are not tested) and about 4 GB for all the data, so check the size limit of the
  plan. Set `CEI_DATABASE_URL`, then run `python -m estuary_intelligence.pg migrate`, `load-scenes` and `copy-sqlite`. Give the web
  app its own login that can only read. The migrations set row-level security; what Supabase would need is in
  `docs/iee505/ARCHITECTURE.md`. No hosted database has been tried.
- **Missing for a public address:** TLS, a rate limit, and a login if it should not be open to everyone. Each request opens its own
  database connection, so keep the app close to the database or put a pooler between them and test it.
- **`/app/plume` is one page of 38 MB.** Split the pictures into files before strangers load it.
- **The scene page shows a review command** for the owner's own computer. Hide it on a public site.
- **Fresh data** needs a daily job on the host: `ingest update`, `pg copy-sqlite`, then the dashboard. See `scripts/daily_update.sh`
  and `docs/OPERATIONS.md`.
- **Never expose** the server of `scripts/pg_local.sh`: it has no password.

Get the owner's yes for the host, its cost, and which data goes public before the first deployment. Then check from outside:
`/health`, `/app`, one scene with its pictures, `/observations` with a filter, a POST to `/scenes` (must be 405), and the date of the newest reading.

## How changes are made

- One branch per change, a pull request, three green checks (`postgres-tests`, `tests (3.11)`, `tests (3.12)`), then merge.
- Tests: `scripts/pg_local.sh start`, then `CEI_TEST_DATABASE_URL="$(scripts/pg_local.sh url)" .venv/bin/python -m pytest -q`. They
  create and drop databases of their own. Without that variable the database tests are skipped or use port 55432.
- Never edit a migration that is on `main` (0001 to 0011). They are applied to the owner's database. Add the next number.
- On the owner's Mac, do not build in the folder that runs the system. Use a clone or a worktree with other ports.
- Real data only. Generated rows are for tests and are never shown as observations.
- Only the owner marks a scene as reviewed (`pg review`).
- Do not compare the image values with measured turbidity or river flow before the owner has settled `docs/VALIDATION_TARGET.md`.
  That comparison is the test and can be made only once.
- No secret goes into a file, a log or a commit.

## Where to read on

| Question | Page |
|---|---|
| What was asked for, and is it met | `docs/iee505/REQUIREMENTS.md`, `docs/iee505/TRACEABILITY.md` |
| How it is built and why | `docs/iee505/ARCHITECTURE.md`, `docs/iee505/DATA_MODEL.md` |
| Every route of the API | `docs/iee505/API_REFERENCE.md`, or `/openapi.json` on the running system |
| How to show it in ten minutes | `docs/iee505/DEMO.md` |
| Sources and variables | `docs/SOURCE_INVENTORY.md`, `docs/DATA_DICTIONARY.md` |
| Daily job, backup, restore | `docs/OPERATIONS.md`, `docs/DATA_STORE.md` |
| What to do next with the data | `docs/NEXT_STEPS.md` |
| Audit, reviews, work log, the owner's open decisions | folder `handoff/` of the private repository `bezzantsam/columbia-estuary-data` |
