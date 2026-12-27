# Architecture — Columbia Estuary Intelligence information system (IEE 505)

Written 2026-12-22, brought up to date 2026-12-27. Every statement names the file that supports it. Requirement IDs
(FR, NFR) are those of `REQUIREMENTS.md`.

**What this system is.** A PostgreSQL database (schema `cei`), an ingestion layer that fills it, a read-only HTTP API over
it, and a page in the browser that uses the API. It was added to an existing Python project that already had tested
parsers for public environmental data, a SQLite store, and scene record files from open Sentinel-2 data.

**What it is not.** It stores and serves records. The scene features are **unvalidated reflectance
proxies**; on 2026-12-27 no person had reviewed any of the 30 scenes; no analysis result, pattern or finding
is produced or claimed anywhere in this system. No real PlanetScope scene has been processed. The
status of every part is in section 10.

## 1. System context

![System architecture](architecture.svg)

The source is `architecture.mmd`; it is made into a picture with `@mermaid-js/mermaid-cli`. `scripts/cei start` runs the
new parts in order: database, migrations, scenes, copy, checks, API.

Reading notes:

- Groups 1 and 2 existed before this project. For it, only the removal of credentials from error text was
  added there (`redact_text` in `src/estuary_intelligence/ingest/core.py`); later fixes to the parsers belong
  to the research project and serve both stores. Groups 3 to 5 are new.
- `query.py` reads the view `v_scene_conditions` to filter and page scenes and reads the scene tables
  directly to build each response; `validate.py` reads the tables and, with `--records-dir`, the
  record JSON files themselves.
- The dotted Planet arrow is the only licensed path. It has run on the built-in synthetic session
  only (`docs/FIRST_SCENE.md`).

## 2. Components

All paths are relative to the repository root; `pg/` is `src/estuary_intelligence/pg/`, `ingest/` is
`src/estuary_intelligence/ingest/`.

| Component | Responsibility | File | Interface |
|---|---|---|---|
| Fetcher | HTTP GET with timeout, bounded retries, pacing, credential redaction; hands each response to the raw archive | `ingest/core.py` (`Fetcher`, `RawArchive`) | `Fetcher.get(Request) -> RawPayload` |
| Source parsers | One module per provider: plan requests for a window, parse a response into standard rows | `ingest/sources/*.py`, registry `ingest/sources/__init__.py` (16 sources) | `Source.plan(start, end, fetch)`, `Source.parse(payload) -> ParseResult` |
| Units | Canonical unit per variable, conversions, plausible ranges | `ingest/units.py` | `to_canonical(variable, value, unit)`, `CANONICAL_UNITS`, `PLAUSIBLE_RANGES` |
| Run driver | Chunk a window, fetch, parse, store, record lineage, commit per window | `ingest/core.py` (`run_source`, `update_window`, `reread_window`) | `run_source(source, start, end, store, fetcher)` |
| SQLite store (existing) | The project's original store; still the default of `python -m estuary_intelligence.ingest` | `ingest/core.py` (`Store`) | `start_run`, `upsert_observations`, `upsert_stations`, `record_raw`, `finish_run`, `latest_timestamp`, `last_reread` |
| PostgreSQL store (new) | Same methods as `Store`, writing to schema `cei` | `pg/store.py` (`PgStore`) | the same methods, plus those for stations without details and for copies |
| Scene producers (existing) | Select one scene, read station values at the overpass, compute masked features, write one record file | `src/estuary_intelligence/first_scene.py`, `first_scene_sentinel.py`, `insitu.py` | CLI `python -m estuary_intelligence.first_scene`; output `first_scene_record.json` |
| Scene loader (new) | Parse a record file, convert to canonical units, write scene, checks, features, conditions, tide changes | `pg/scenes.py` | `load_scene_records(paths, store) -> SceneLoadReport`; CLI `load-scenes` |
| Review command (new) | Record a person's decision on a scene, in the database and in `results/scene_reviews.jsonl` | `pg/scenes.py` (`review_scene`) | CLI `review PROVIDER SCENE_ID --status … --note …` |
| SQLite copy (new) | Copy stations, a window of observations and their raw-file rows from a SQLite store opened read-only; a repeat reads only the SQLite runs no earlier copy covered | `pg/cli.py` (`copy_sqlite`) | CLI `copy-sqlite --sqlite PATH --source ID --start D --end D` |
| Migration runner (new) | Apply `db/migrations/*.sql` in name order, once each, recording file hashes; optional synthetic seed | `pg/migrate.py`, `db/migrations/0001…0011`, `db/seeds/synthetic_seed.sql` | CLI `migrate [--status] [--seed]` |
| Query module (new) | Filtered, paged, read-only queries returning JSON-ready dictionaries | `pg/query.py` | `list_scenes`, `get_scene`, `list_stations`, `list_variables`, `list_series`, `list_observations`, `list_dungeness_tows`, `list_sources`, `list_runs`, `migration_status` |
| HTTP API (new) | Route GET/HEAD requests to the query module; validate parameters; JSON errors | `pg/api.py` | `GET /health`, `/scenes`, `/scenes/{provider}/{provider_scene_id}`, `/stations`, `/variables`, `/series`, `/observations`, `/runs`, `/sources`, `/dungeness-tows`, `/openapi.json` (`API_REFERENCE.md`) |
| Page in the browser (new) | Show scenes, observations, survey tows and sources, with the requests behind each view | `pg/explorer_template.html`, served by `pg/api.py` | `GET /app`; the pictures of a scene; two built pages if they exist |
| Validation command (new) | Count offending rows per data-quality rule; compare the database with the record files | `pg/validate.py` | CLI `validate [--records-dir DIR]`; exit 0, 1 or 2 |
| Command line (new) | One entry point for the commands above | `pg/cli.py`, `pg/__main__.py` | `python -m estuary_intelligence.pg <command>` |
| Local database script (new) | Create, start, stop, reset a loopback-only PostgreSQL cluster in `.pgdata/` | `scripts/pg_local.sh` | `start`, `stop`, `status`, `reset`, `url` |
| Start script (new) | Set up what is missing, fill, check and start everything; stop it again | `scripts/cei` | `start`, `stop`, `status`, `sample` |

The tables, views and functions are described in `DATA_MODEL.md`.

## 3. Data flow

### 3.1 Bulk observation path (time series over date windows)

1. `run_source` asks the store to start a run. The run row is committed at once with status
   `running`, so it survives a later rollback (`PgStore.start_run`).
2. The window is split by the source's `max_chunk_days`. For each chunk the source plans its
   requests; `Fetcher.get` fetches each one, retrying 429 and 5xx with backoff, and writes the response body unchanged to
   `data/raw/<source_id>/<dataset>/<date>/<sha256>.<ext>` with a `.meta.json` sidecar.
3. The source parses the body into `Observation` and `Station` rows in canonical units, keeping the
   provider's original value and unit (`ingest/units.py`).
4. The store upserts the observations on the six-column key, upserts the stations, and appends one
   `raw_file` row per response.
5. The chunk is committed. A failure rolls back the current chunk, marks the run `failed` with the
   error text, and re-raises (`run_source`).

The same `run_source` runs against either store because `PgStore` implements the methods of the
SQLite `Store`. The 16 parsers were not changed for it (FR-11).

Two ways reach PostgreSQL: `python -m estuary_intelligence.pg ingest <source>` (live, contacts the
provider) and `python -m estuary_intelligence.pg copy-sqlite` (offline, from an existing SQLite
store). A copy can be repeated as a refresh: it keeps the ingest time of each row and never replaces a row
that was ingested later (`DATA_MODEL.md` §5.10). Live ingest into PostgreSQL was run by hand once (section 10); the
automated tests use recorded provider responses (`tests/pg/test_store.py`, fixtures in `tests/ingest/fixtures/`).

`ingest <source> --mode update` without dates runs the usual short window first. For the five sources with
`reread_days` it then reads the last 60 days again as a run of its own, if no successful fetch of those days
was recorded in the past week (`reread_window`, the rule of the SQLite command; a copy does not count as a
fetch). If the usual run fails there is no re-read (`tests/pg/test_weekly_reread.py`).

### 3.2 Scene path (one record per satellite scene)

1. `first_scene.py --provider sentinel` searches the Earth Search STAC catalog, picks a scene,
   reads CO-OPS and USGS values for the acquisition time through `insitu.py`, reads the AOI window
   of the public band files, computes masked features and writes
   `first_scene_record.json` (`docs/FIRST_SCENE.md`). The 30 records in `results/first_scenes/`
   were produced this way (record schema 1.2, `results/first_scenes/README.md`).
   The Planet branch of the same command has run only with `--dry-run` on synthetic data.
2. `load-scenes` finds every record file below the given paths, validates each in Python, and
   writes each in its own transaction: the `scene` row (updated in place if it exists, so
   `scene_id` is stable), then its checks, features, conditions and tide changes, which are
   deleted and written again (`pg/scenes.py`, `write_scene`). A person's review stays as long as the record is the
   same file (`DATA_MODEL.md` §3.8).
3. Discharge in the record is ft³/s; it is stored in m³/s with the original value and unit beside
   it. Sentinel cloud cover in percent is stored as a 0–1 fraction with the catalog number kept
   (`DATA_MODEL.md` §3.8, §3.11).
4. A record that is malformed, or that the database refuses, is rejected whole and reported with
   its path and reason; the other records still load and the command exits 1 (FR-15).
5. The load is one `ingest_run` (source `scene_records`, mode `scene_load`); each scene stores the
   path and SHA-256 of its record file and the run that loaded it (FR-33).

The loader does not process imagery and does not call any provider.

## 4. Ingest sequence

Bulk path against PostgreSQL. Names are those in `ingest/core.py` and `pg/store.py`.

```mermaid
sequenceDiagram
    participant CLI as pg ingest / test
    participant RUN as run_source
    participant SRC as Source parser
    participant F as Fetcher
    participant ST as PgStore
    participant DB as PostgreSQL (cei)

    CLI->>RUN: source, start, end, store, fetcher
    RUN->>ST: start_run(source_id, mode, start, end)
    ST->>DB: INSERT source ON CONFLICT DO NOTHING
    ST->>DB: INSERT ingest_run (status running)
    ST->>DB: COMMIT
    loop each window of max_chunk_days
        RUN->>SRC: plan(window)
        loop each request and page
            RUN->>F: get(request)
            F-->>RUN: RawPayload (sha256, archived body)
            RUN->>SRC: parse(payload)
            SRC-->>RUN: observations, stations, note, next request
            RUN->>ST: upsert_observations(rows, run_id)
            ST->>DB: INSERT station placeholder ON CONFLICT DO NOTHING
            ST->>DB: INSERT observation ON CONFLICT (6-column key) DO UPDATE
            Note over DB: FK observation to station is DEFERRED
            RUN->>ST: upsert_stations(stations)
            ST->>DB: INSERT station ON CONFLICT DO UPDATE (metadata_status provider)
            RUN->>ST: record_raw(payload, run_id, n, note)
            ST->>DB: INSERT raw_file (URL and params redacted)
        end
        RUN->>ST: commit()
        ST->>DB: COMMIT (deferred FK checked here)
    end
    alt all windows succeeded
        RUN->>ST: finish_run(run_id, succeeded, counts)
        ST->>DB: UPDATE ingest_run status, finished_at_utc and COMMIT
    else any exception
        RUN->>DB: ROLLBACK current window
        RUN->>ST: finish_run(run_id, failed, counts, error)
        ST->>DB: UPDATE ingest_run with redacted error and COMMIT
        RUN-->>CLI: exception re-raised, non-zero exit
    end
```

Three points the diagram encodes:

- **Run lineage.** The run row exists before any data row and is finished in every outcome, so a
  failed load leaves a `failed` run with an error and no partial window (FR-18, FR-31). Every
  observation and raw-file row carries the `run_id` (FR-30, FR-32).
- **Deferred foreign key.** `run_source` writes observations before stations. The key
  `observation → station` is `DEFERRABLE INITIALLY DEFERRED`, so it is checked at COMMIT, and the
  store also inserts a placeholder station first because some responses carry no station metadata
  at all (`DATA_MODEL.md` §5.2).
- **Upsert.** `INSERT … ON CONFLICT (source_id, dataset, station_id, variable, aggregation,
  timestamp_utc) DO UPDATE`: the latest write wins and a key never has two rows (FR-02, FR-12).
  Repeated keys inside one batch are reduced to the last one before the statement runs
  (`PgStore.upsert_observations`). `copy-sqlite` does not take this path: it loads each batch with `COPY`
  and lets the later **ingest** win (`PgStore.copy_observations`, `DATA_MODEL.md` §5.10).

## 5. Key design decisions

| # | Decision | Reason | Alternatives rejected |
|---|---|---|---|
| D1 | PostgreSQL is the primary database of the information system; the SQLite store is kept unchanged as the existing store and the fallback. | The course asks for a database with a real relational model: foreign keys, CHECK constraints and row-level security, which the SQLite schema does not have (`DATA_MODEL.md` §6). Keeping SQLite avoids rebuilding tested code and keeps the existing daily job and dashboard working (NFR-10). | Replace SQLite outright: would break existing commands and tests for no benefit to the term project. SQLite only: no enforced relationships, no Supabase path. |
| D2 | The API is a standard-library WSGI application (`wsgiref`); the only new dependency is `psycopg`, as the optional extra `pg`. | A dozen read-only routes do not need a framework. Fewer dependencies means a grader can install and run it, and the base package still imports without PostgreSQL (`pyproject.toml`, `pg/store.py` docstring). | FastAPI or Flask: adds dependencies and a server process for no requirement in `REQUIREMENTS.md`. PostgREST or the Supabase REST layer: needs a hosted project, which is out of scope until approved. |
| D3 | Values are stored in one canonical unit per variable; the provider's original value and unit are stored beside them. | One unit per variable makes filters meaningful (FR-20) and a composite foreign key `(variable, unit)` makes drift impossible; keeping the original makes every conversion auditable by a CHECK (`DATA_MODEL.md` §5.3). | Store provider units only: every query would have to convert. Store canonical only: the conversion could not be checked against the source. |
| D4 | One provider-neutral `scene` table with `provider` restricted to `planetscope` and `sentinel-2-l2a`. | Both record formats describe the same entity; provider-only attributes are nullable columns; a PlanetScope record can be stored later without a schema change (FR-04, `DATA_MODEL.md` §5.4). | A table per provider: duplicates the conditions model and the read layer. A generic JSON document per scene: no constraints, no typed filters. |
| D5 | Synthetic data is labelled in the row (`data_origin`) and the label is enforced by constraints; the API hides synthetic rows unless `include_synthetic=true`. | The PlanetScope path and the seed are synthetic. A reader must not be able to mistake them for observations (FR-17, risk R2 in `REQUIREMENTS.md`). | A separate schema or database for synthetic rows: the same queries could not be demonstrated on both. A naming convention alone: not enforceable. |
| D6 | Geometry is GeoJSON in `jsonb` plus four bounding-box numbers with range checks. | PostGIS is not installed in the local cluster, every scene uses the same fixed AOI, and no requirement needs a spatial query. | PostGIS `geometry`: an extension the local cluster lacks; it would make the migrations fail locally (NFR-05). |
| D7 | The API is read-only in three layers: no write route, 405 for other methods, and every connection opened with `READ ONLY` transactions. | FR-22. Writes go through the loaders, which record lineage; an HTTP write path would bypass it. The database-level setting holds even though the local role owns the tables (`pg/query.py`, `connect_readonly`). | Rely on route design alone: one bug away from a write. A separate read-only role: also valid, and is the Supabase arrangement (D8), but not needed locally. |
| D8 | Row-level security is enabled on every `cei` table with one `SELECT` policy and no write policy; grants to Supabase's `anon` and `authenticated` roles are made only if those roles exist; every table privilege other than `SELECT` is revoked from `PUBLIC` and from those roles. | The schema is written so that it could run on Supabase, where tables in an exposed schema are reachable through its REST layer; costs nothing on plain PostgreSQL. This was checked on local PostgreSQL 17.12 only and has **not been run on Supabase**, so it is a design intent, not a tested property of a hosted project. Row-level security stops `INSERT`, `UPDATE` and `DELETE` by a non-owner role; it does not apply to `TRUNCATE`, which is prevented only by not granting it (`db/migrations/0005_row_level_security.sql`, `0006_revoke_truncate_and_sqlite_copy_mode.sql`, `DATA_MODEL.md` §7). | No RLS: safe locally, unsafe if the schema is ever exposed. Supabase-specific SQL: would not run on stock PostgreSQL. |
| D9 | Features are typed columns, one row per scene; usability checks are rows. | The feature set is small and fixed by the code, so columns allow range checks; the check set differs by provider and may grow (`DATA_MODEL.md` §5.6). | Entity-attribute-value for features: no type or range checks, and every read needs a pivot. |
| D10 | Scene records stay as files; the loader reads them, it does not replace the producer. | The record files are the tested output of existing code and carry their own hash, so the database can be checked against them (FR-28). | Write scenes straight to the database from `first_scene.py`: changes tested code and removes the independent artefact the validator compares with. |

## 6. Error handling

| Where | Condition | Behaviour | Evidence |
|---|---|---|---|
| Fetcher | 429, 500, 502, 503, 504, or the ERDDAP "unknown datasetID" 404 | Retried up to 5 times with backoff; `Retry-After` honoured | `ingest/core.py` `Fetcher` |
| Fetcher | Any other status, or retries exhausted | `SourceUnavailable`; message passed through `redact_text` | `ingest/core.py`; `tests/ingest/test_fetcher_redaction.py` |
| Parser | Provider error body, wrong station, unexpected columns or units | `ValueError`; the run fails. An empty window is a note, never a zero | `ingest/sources/*.py`; `tests/ingest/` |
| Run driver | Any exception | Roll back the current window, mark the run `failed` with the error, re-raise | `ingest/core.py` `run_source` |
| PgStore | Missing or unreachable database | `PgStoreError` naming `CEI_DATABASE_URL` and the driver's error class only; exit 2 | `pg/store.py` `connect`; `pg/cli.py` `main` |
| PgStore | Timestamp without a time zone | Refused (`ValueError`), not guessed | `pg/store.py` `aware_utc` |
| Scene loader | Malformed record, second record for one scene, or a row the database refuses | That record is rejected whole with path and reason; others load; run marked `failed`; exit 1 | `pg/scenes.py` `load_scene_records` |
| Scene loader | Condition with no observation in tolerance | Stored as `matched = false` with NULL value; nothing filled (FR-16) | `pg/scenes.py`; CHECKs in `db/migrations/0003_scenes.sql` |
| SQLite copy | Row with unknown `(variable, unit)` or one a CHECK would refuse | Counted per reason in the JSON report; the copy continues | `pg/cli.py` `copy_sqlite` |
| SQLite copy | The copy fails or is killed | The batches already committed stay, nothing is recorded as covered, and the next copy reads those rows again | `pg/cli.py` `copy_sqlite`; `tests/pg/test_copy_refresh.py` |
| SQLite copy | Database without migration 0008 | One line that says to run `migrate`; exit 2; nothing written | `pg/store.py` `require_copy_record` |
| Migration runner | Applied file changed or missing; a migration fails | Refuses to continue; the failing file's transaction is rolled back and not recorded | `pg/migrate.py`; `tests/pg/test_schema_constraints.py` |
| API | Unknown, repeated, empty or malformed parameter; minimum above maximum; limit above maximum | 400 with a JSON error naming the parameter | `pg/api.py`; `API_REFERENCE.md` §2 |
| API | Unknown path or scene | 404 | same |
| API | Method other than GET or HEAD | 405 with `Allow: GET, HEAD` | same |
| API | Database unreachable | 503 (`/health` answers 503 with `"reachable": false`) | same |
| API | Unexpected failure | 500 with a fixed message; no SQL, driver text or connection detail | same |
| Validation | Any error-severity check finds rows | Prints `FAIL` lines; exit 1. Plausible-range findings are warnings and do not fail | `pg/validate.py`; `API_REFERENCE.md` §5 |

## 7. Security

| Topic | Design | Evidence |
|---|---|---|
| Secrets | Read only from environment variables. Names: `CEI_DATABASE_URL` (database connection), `CEI_TEST_DATABASE_URL` (administrative connection for tests; defaults to the local cluster), `PLANET_API_KEY` then `PL_API_KEY` (`first_scene.py`; `search.py` and `pilot.py` read `PL_API_KEY` only), `USGS_API_KEY` (optional). No value is in the repository. | `pg/__init__.py`, `tests/pg/conftest.py`, `first_scene.py` `KEY_VARIABLES`, `ingest/sources/usgs_waterdata.py` |
| Connection string | Never printed, logged, stored or returned. Messages show `host:port/dbname` only; driver errors are replaced by the error class name. | `pg/store.py` `connect`, `describe`; `pg/migrate.py`; `pg/api.py` `create_app` |
| Provider credentials | Query parameters named `api_key`, `apikey`, `token`, `key` are replaced by `REDACTED` in the raw-archive sidecar, in `raw_file`, in fetch error text and in `ingest_run.error`. | `ingest/core.py` `SECRET_PARAMS`, `redact_params`, `redact_url`, `redact_text`; `pg/store.py` `redact_text`; `tests/ingest/test_fetcher_redaction.py` |
| SQL injection | Every statement in the query module uses bound parameters; no identifier or sort key comes from a request (NFR-08). | `pg/query.py`; `tests/pg/test_api_contract.py` |
| Write protection | Section 5, D7 and D8. Row-level security does not cover `TRUNCATE`: no role other than the owner is granted it (`DATA_MODEL.md` §7). | `pg/query.py`, `db/migrations/0005_row_level_security.sql`, `db/migrations/0006_revoke_truncate_and_sqlite_copy_mode.sql`; `tests/pg/test_schema_constraints.py` |
| Network exposure | The API binds to `127.0.0.1` by default and has **no authentication**. The local cluster listens on loopback only with trust authentication and no password. Neither is meant to be exposed. | `pg/api.py` `DEFAULT_HOST`; `scripts/pg_local.sh` header |
| Licensed data | No imagery raster and no signed download URL is stored in the database or repository; rasters are git-ignored; the loader reads JSON records only. | `docs/ACCESS_AND_ETHICS.md`; `.gitignore`; `pg/scenes.py` |
| Error text of `insitu` | An error of the `requests` library can contain the address with the key. `insitu._request_json` passes the text through `redact_text`. The exception object still holds the address as sent, so code must print the text only. It matters only when `USGS_API_KEY` is set. | `insitu.py`; `tests/ingest/test_fetcher_redaction.py` |

## 8. Deployment view

**Today: local only.**

```mermaid
flowchart LR
    subgraph HOST["Developer machine"]
        direction LR
        CLI["python -m estuary_intelligence.pg<br/>migrate, load-scenes, copy-sqlite,<br/>review, validate"]
        APIP["python -m estuary_intelligence.pg serve<br/>wsgiref, 127.0.0.1:8765, one thread per request"]
        PGL[("PostgreSQL 17.12<br/>scripts/pg_local.sh<br/>.pgdata/, 127.0.0.1:55432, trust auth")]
        FILES[/"results/first_scenes/*.json<br/>data/processed/cei.sqlite (if present)"/]
        CEI["scripts/cei start"] -- "runs" --> CLI
        CEI -- "starts" --> APIP
        CLI --> PGL
        APIP --> PGL
        FILES --> CLI
    end
    C["curl or browser on the same machine"] --> APIP
```

- Checked on one machine: macOS, Homebrew PostgreSQL 17.12, Python 3.14 in `.venv`. PostgreSQL 15
  and 16 are expected to work (the views need 15 for `security_invoker`) but were **not tested**.
- **Docker is not installed and no container file exists**; none was written because it could not
  be tested.
- Nothing is hosted. The source is on GitHub, where the tests also run on Linux with PostgreSQL 17
  (`.github/workflows/ci.yml`).

**What a Supabase deployment would need** (none of this has been done; `DATA_MODEL.md` §7):

1. The owner's approval and a Supabase project.
2. `CEI_DATABASE_URL` set to that project's direct or session-mode connection string for the role
   that owns the tables, kept out of files and browsers.
3. `python -m estuary_intelligence.pg migrate` against it. The migrations use no extension and no
   superuser-only statement, but this has been verified on local PostgreSQL only.
4. A decision on whether to expose schema `cei` through Supabase's REST API. The migrations
   limit `anon` and `authenticated` to `SELECT`. Those statements have run only in a test that
   creates the two roles on a local server, never on Supabase.
5. A host for the read API if the project's own API is wanted rather than Supabase's REST layer:
   a production WSGI server instead of `wsgiref`, TLS, and authentication or a rate limit.
6. A check of the transaction-mode pooler with the migration runner's advisory lock (untested).

## 9. Requirement coverage by component

[TRACEABILITY.md](TRACEABILITY.md) names the design element and the tests of every requirement.

## 10. Limitations and status

| Item | Status on 2026-12-27, or on the date given |
|---|---|
| Real PlanetScope scene | **None processed.** The Planet path has run on the synthetic session only. No Planet key is on the development machine. Any download needs the owner's approval. |
| Live provider ingest into PostgreSQL | Run once by hand, on 2026-12-26: all 16 sources, 58,733 rows, each equal to the SQLite store's value (`TRACEABILITY.md`, gap 1). Automated tests use recorded responses. The daily job writes to SQLite. |
| Real data in PostgreSQL | On a fresh copy of the repository, `scripts/cei sample` and `scripts/cei start` load the 30 Sentinel-2 records (0 rejected) and 65,728 station readings of the small public sample ([DEMO.md](DEMO.md)). |
| Full SQLite store (7,344,345 rows, 16 sources) | Copied once into a local database on 2026-12-26: 10 minutes 20 seconds, 3.9 GB, and 0.7 seconds to repeat it with nothing new. All 5,348 groups by source, dataset, station and variable agree with the SQLite store in count, minimum, maximum, sum and first and last time. `validate` took 8 seconds, with one warning: 3,825 readings outside the plausible range, which are flagged, not removed. Single API requests took 0.2 seconds or less, one user at a time. `/sources` and `/series` were added later and took 2 to 3 seconds until migration 0011 gave them an index. Load from many users is unmeasured. |
| Supabase | **No project connected.** Portability checked on local PostgreSQL 17.12 only. |
| Docker | **Not installed, not tested, no container file.** |
| Scene features | **Unvalidated reflectance proxies.** No analysis result, pattern or finding is claimed. |
| API | Local, one thread per request, unauthenticated, no rate limit. Not a production service. |
| Scene footprints | Not in either record format, so `scene.footprint_geojson` is NULL for every scene. |
| Season | A calendar convention (meteorological season of the local month), not a hydrological or fisheries season (`DATA_MODEL.md` §5.5). Open question for the owner in `REQUIREMENTS.md` §9. |
| Live-versus-recorded wind | `v_scene_nearest_observation` compares an hourly wind product in the record with 6-minute wind in the store; a difference there is a product difference (`DATA_MODEL.md` §4.4). |
| Reviews | The system can record a person's review of a scene. On 2026-12-27 none of the 30 scenes had one; the page at `/app` shows the state of today. |
| Tests | The result of the last full run is in `TEST_RESULTS.md`. |
