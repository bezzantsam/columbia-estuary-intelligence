# Architecture — Columbia Estuary Intelligence information system (IEE 505)

Written 2026-12-22, brought up to date 2026-12-27. Requirement IDs (FR, NFR) are those of `REQUIREMENTS.md`.

A PostgreSQL database (schema `cei`), programs that fill and check it, a read-only HTTP API over it, and a page in the browser
that uses the API. All this was added to an existing Python project with tested parsers for public environmental data, a
SQLite store and record files of open Sentinel-2 scenes. The system stores and serves records; it produces no finding.
**Section 10 says what has been done and tried, and what has not.**

## 1. System context

![System architecture](architecture.svg)

Groups 1 and 2 existed before this project. For it, only the removal of credentials from error text was added there; later
fixes to the parsers belong to the research project and serve both stores. Groups 3 to 5 are new. The dotted Planet arrow is
the only licensed path, and it has run on synthetic data only. The source of the picture is `architecture.mmd`.

## 2. Components

`pg/` is `src/estuary_intelligence/pg/`, `ingest/` is `src/estuary_intelligence/ingest/`. The commands are
`python -m estuary_intelligence.pg <command>`.

| Component | What it does | Where |
|---|---|---|
| **Existing** | | |
| Fetcher, raw archive | Gets an address with timeout, retries and pauses; stores each answer unchanged | `ingest/core.py` |
| Source parsers | One module for each of 16 providers: plans the requests, turns an answer into standard rows | `ingest/sources/` |
| Units | Canonical unit, conversions and plausible range of each variable | `ingest/units.py` |
| Run driver | Splits a period into windows; fetches, parses, stores and commits each | `ingest/core.py` (`run_source`) |
| SQLite store | The project's first store, still filled by the daily job | `ingest/core.py` (`Store`) |
| Scene producers | Choose a scene, read the stations at the overpass, compute the features, write one record file | `first_scene.py`, `first_scene_sentinel.py`, `insitu.py` in `src/estuary_intelligence/` |
| **New** | | |
| PostgreSQL store | The same methods as `Store`, writing to `cei` | `pg/store.py` (`PgStore`) |
| Scene loader, review | `load-scenes`, `review`: a record file into the scene tables; a person's decision on a scene | `pg/scenes.py` |
| SQLite copy | `copy-sqlite`: from a SQLite store, opened read-only, into `cei` | `pg/cli.py` |
| Migration runner | `migrate`: applies the SQL files in order, once each | `pg/migrate.py`, `db/migrations/`, `db/seeds/` |
| Validation | `validate`: counts the rows that break a rule; compares the database with the record files | `pg/validate.py` |
| Query module | Filtered, paged, read-only queries that return plain dictionaries | `pg/query.py` |
| HTTP API | `serve`: checks parameters, calls the query module, answers in JSON | `pg/api.py` |
| Page | Scenes, observations with the origin of each row, survey tows and sources, with the requests behind each view | `pg/explorer_template.html` |
| Database script | Makes, starts, stops and resets a PostgreSQL cluster of its own in `.pgdata/` | `scripts/pg_local.sh` |
| Start script | Installs what is missing, then runs database, migrations, scenes, copy, checks and API in this order; stops them again | `scripts/cei` |

## 3. Data flow

### 3.1 Station readings

1. `run_source` starts a run. The run row is committed at once, so it survives a later rollback.
2. For each window the source plans its requests. The fetcher retries 429 and 5xx, and writes each answer unchanged to
   `data/raw/<source_id>/<dataset>/<date>/<sha256>.<ext>`, with a `.meta.json` beside it.
3. The parser turns the answer into rows in canonical units and keeps the provider's value and unit.
4. The store writes observations, stations and one `raw_file` row for each answer, and commits the window. A failure
   rolls the window back and marks the run `failed` with the error.

`run_source` works with either store, because `PgStore` has the methods of `Store`. Two ways lead into PostgreSQL:
`ingest <source>` contacts the provider, and `copy-sqlite` reads an existing SQLite store (`DATA_MODEL.md` section 5.10).
`ingest <source> --mode update` also reads the last 60 days again once a week for the five sources whose values can change
or arrive late.

### 3.2 Scenes

1. `first_scene.py --provider sentinel` searches the Earth Search catalog, picks a scene, reads the NOAA and USGS values for
   its time, reads the window of the study area from the public band files, computes the masked features and writes
   `first_scene_record.json` (`docs/FIRST_SCENE.md`).
2. `load-scenes` checks every record file and writes each in a transaction of its own: the `scene` row is updated in place,
   its checks, features, conditions and tide changes are replaced. It processes no imagery and calls no provider.

## 4. Ingest sequence

Station readings into PostgreSQL, with the names of `ingest/core.py` and `pg/store.py`.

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

- **The run row comes first** and is finished in every outcome, so a failed load leaves a `failed` run and no partial
  window. Every observation and raw-file row carries its `run_id`.
- **The key to `station` is deferred,** because observations are written before stations (`DATA_MODEL.md` section 5.2).
- **A key never has two rows.** `ON CONFLICT … DO UPDATE` replaces the row; repeated keys inside a batch are reduced to the
  last one first.

## 5. Key design decisions

About the system. The decisions about data (units, one scene table, synthetic rows, geometry, features and checks) are in
`DATA_MODEL.md` section 5, each with what was rejected.

| # | Decision | Reason | Rejected |
|---|---|---|---|
| D1 | PostgreSQL is the primary database. The SQLite store stays unchanged, as the existing store and the fallback. | The database itself should enforce the rules: foreign keys, CHECK constraints and row-level security. The SQLite schema has none of them. Keeping SQLite keeps the daily job and the dashboard working (NFR-10). | Replacing SQLite: breaks tested commands for no benefit. SQLite only: no enforced relationships. |
| D2 | The API uses the standard library (`wsgiref`). The only new dependency is `psycopg`. | A dozen read-only routes need no framework, and a grader has less to install. | FastAPI or Flask: dependencies that no requirement asks for. PostgREST or Supabase's REST layer: needs a hosted project. |
| D3 | The API is read-only in three layers: no route that writes, 405 for other methods, and connections whose transactions are `READ ONLY`. | FR-22. Writes go through the loaders, which record where a row came from. The third layer holds although the local role owns the tables. | Trusting the routes alone: one mistake away from a write. A role that may only read: also good, and the arrangement for Supabase; not needed locally. |
| D4 | Every table has row-level security with a policy for reading only, and every other privilege is taken back. | On Supabase a table in an exposed schema can be reached from outside. It costs nothing on plain PostgreSQL. `DATA_MODEL.md` section 7 has the limit about `TRUNCATE`. | No row-level security: unsafe if the schema is ever exposed. |
| D5 | Scene records stay files; the loader reads them. | They are the tested output of existing code and carry their own hash, so the database can be checked against them (FR-28). | Writing scenes straight into the database: changes tested code and removes what `validate` compares with. |

## 6. Error handling

The errors of the API are in `API_REFERENCE.md` section 2.

| Where | What happens | Then |
|---|---|---|
| Fetcher | 429, 500, 502, 503, 504, or ERDDAP's "unknown datasetID" | Tried again up to 5 times, with growing pauses; `Retry-After` is honoured |
| Fetcher | Any other status, or no try left | `SourceUnavailable`, without credentials in the message |
| Parser | An error page, a wrong station, unexpected columns or units | The run fails. An empty window is a note, never a zero |
| Store | No database | The message names `CEI_DATABASE_URL` and the class of the error only; exit 2 |
| Store | A time without a time zone | Refused, not guessed |
| Scene loader | A malformed record, a second one for the same scene, or a row the database refuses | Rejected whole, with path and reason; the others load; exit 1 |
| SQLite copy | A row with an unknown unit, or one that a CHECK refuses | Counted by reason in the report; the copy goes on |
| SQLite copy | It fails or is killed | The batches already committed stay, nothing is recorded as covered, and the next copy reads those rows again |
| Migration runner | An applied file changed or is missing; a migration fails | It stops; the failing file is rolled back and not recorded |
| Validation | A check of severity error finds rows | `FAIL` lines; exit 1. Readings outside the plausible range are warnings |

## 7. Security

| Topic | Design |
|---|---|
| Secrets | Only from environment variables: `CEI_DATABASE_URL`, `CEI_TEST_DATABASE_URL` (tests), `PLANET_API_KEY` or `PL_API_KEY`, `USGS_API_KEY` (optional). No value is in the repository |
| Connection string | Never printed, logged, stored or returned. Messages show `host:port/dbname` at most, and a driver error is replaced by its class name |
| Provider credentials | The parameters `api_key`, `apikey`, `token` and `key` become `REDACTED` in the raw archive and in error text (`tests/ingest/test_fetcher_redaction.py`). In `raw_file` and `ingest_run.error` so does every parameter whose name ends in key, token, secret, password, passwd or signature, and the API applies that rule again when it returns a raw file (`tests/pg/test_store.py`, `tests/pg/test_api_contract.py`). An exception object of `requests` in `insitu.py` still holds the address as sent, so code must print its text only; this matters only when `USGS_API_KEY` is set |
| SQL injection | Bound parameters everywhere; no identifier or sort key comes from a request (NFR-08) |
| Write protection | D3 and D4 |
| Network | The API binds to `127.0.0.1` and has **no login**. The local cluster listens on loopback only, with trust authentication and no password. Neither may be exposed |
| Licensed data | No imagery and no signed address is stored in the database or repository; the loader reads JSON only (`docs/ACCESS_AND_ETHICS.md`) |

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

**What a Supabase deployment would need.** None of this has been done.

1. The owner's approval and a project.
2. `CEI_DATABASE_URL` set to its direct or session-mode address, for the role that owns the tables, and kept out of files and
   browsers. The transaction-mode pooler is untested with the lock of the migration runner.
3. `migrate` run against it.
4. A decision whether to expose `cei` through Supabase's REST layer.
5. For this API instead: a production server in place of `wsgiref`, TLS, and a login or a rate limit.

## 9. Requirement coverage by component

[TRACEABILITY.md](TRACEABILITY.md) names the design element and the tests of every requirement.

## 10. Limitations and status

The one place for what has been done and what has not, on 2026-12-27 or on the date given.

| Item | Status |
|---|---|
| Scene features | **Unvalidated reflectance proxies.** No analysis result, pattern or finding is claimed |
| Reviews | On 2026-12-27 no person had reviewed any of the 30 scenes. The page at `/app` shows the state of today |
| PlanetScope | **No real scene processed.** The path has run on synthetic data only. Any download needs the owner's approval |
| Real data in PostgreSQL | On a fresh copy of the repository: the 30 Sentinel-2 records and 65,728 station readings of the public sample (`README.md` section 5) |
| Full SQLite store | Copied once into a local database on 2026-12-26: 7,344,345 rows in 10 minutes 20 seconds, 3.9 GB; 0.7 seconds to repeat it with nothing new. All 5,348 groups by source, dataset, station and variable agree with SQLite in count, minimum, maximum, sum and first and last time. `validate` took 8 seconds, with one warning (`DATA_MODEL.md` section 3.2). A single API request took 0.2 seconds or less. `/sources` and `/series` came later and took 2 to 3 seconds until migration 0011 gave them an index. Load from many users is unmeasured |
| Live ingest into PostgreSQL | Once, by hand, on 2026-12-26: all 16 sources, 58,733 rows, each equal to the SQLite store's value (`TRACEABILITY.md`, gap 1). The daily job writes to SQLite |
| PostgreSQL versions | 17 only: 17.12 on one Mac, and on Linux in the tests on GitHub (`.github/workflows/ci.yml`). The views need 15 or newer; 15 and 16 were not tested |
| Hosting | None. **No Supabase project was connected.** Docker is not installed, and there is no container file, because it could not be tested |
| API | Local, one thread for each request, no login, no rate limit. Not a production service |
| Scenes | All 30 are from one tile and an overpass near the same time of day, so tide and season are sampled unevenly (`results/first_scenes/README.md`). The catalog's cloud cover is for the whole tile, not the study area. No record has a footprint |
| Conditions | The discharge station is 56 km upstream (`DATA_MODEL.md` section 3.11). The season is a calendar convention (section 5.5 there). Recorded and stored wind are two products (section 4.4 there) |
| Tests | The last full run is in `TEST_RESULTS.md` |
