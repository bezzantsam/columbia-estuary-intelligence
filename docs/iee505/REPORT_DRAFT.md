# DRAFT — Columbia Estuary Intelligence: an information system for satellite scenes and the environmental conditions at their acquisition

**DRAFT for the owner's review. Not submitted. Not a final report.**

| | |
|---|---|
| Course | IEE 505, Information Systems Engineering (ASU) |
| Section, term | `[owner to supply]` |
| Author | `[owner to supply]` |
| Report format, length and rubric | `[owner to supply — course rubric not available to the drafting team]` |
| Submission format | `[owner to supply]` |
| Draft date | 2026-12-22, branch `feature/iee505-information-system` |

Conventions in this draft: every factual statement points to a file in the repository or to an
official provider page listed in the references. `[owner to supply]` and `[citation needed — owner]`
mark what only the owner can provide. Statements labelled *owner's statement* were supplied by the
owner and are not recorded in the repository.

## 1. Problem and motivation

Columbia Estuary Intelligence (CEI) is a noncommercial research prototype that looks at
satellite-observable change at the mouth of the Columbia River alongside river discharge, tide and
wind (`README.md`, `docs/PROJECT_CHARTER.md`). Before this project it had three things: tested
Python pipelines for 16 public data sources writing to one SQLite file; 25 scene record files, one
JSON document per open Sentinel-2 scene, each holding catalog metadata, masked optical features
and the station observations nearest the overpass; and a PlanetScope path that had only ever run on
synthetic data (`docs/iee505/REQUIREMENTS.md` §1).

That is data, not an information system. A user could not ask "which scenes were acquired on a
falling tide with river discharge above a value I choose?" without opening 25 files and converting
units by hand. Nothing enforced that a scene's conditions referred to a known station, that a unit
was the expected one, or that a synthetic row was labelled as such. There was no documented
interface to the data and no statement of requirements to test against.

The project therefore builds the information-system layer: a relational data model in PostgreSQL,
versioned migrations, idempotent ingestion with lineage, a documented read API, tests, and
traceability from requirements to tests.

Background (*owner's statement*): the project grew out of an ASU–Planet Incubator idea and an
earlier IEE 520 salmon-forecast project. That earlier project's write-up reports that its Chinook Ridge
model had about 9% lower error than a seasonal baseline across 11 held-out seasons. That is a
retrospective result for a separate project, chosen after inspecting those same years, and it is
**not** a result of this estuary system. The instructor confirmed on 2026-12-21 that the term
project is the student's choice and that this application fits (*owner's statement*).

`[citation needed — owner]` Course concepts this project applies (requirements engineering,
entity-relationship modelling, normalization, API design) should be cited to the course text or
lecture material.

## 2. Stakeholders

| Stakeholder | Interest |
|---|---|
| Owner (graduate student, product owner) | A system that can be run from a clean machine, explained and submitted |
| Faculty client (course instructor) | Evidence of information-systems engineering and an honest statement of what is established |
| Research user | Find scenes by date, provider, usability and conditions, with units and match quality visible |
| Developer or maintainer | Versioned schema, repeatable loads, offline tests |
| Independent verifier or grader | Exact commands, expected output, a requirement-to-test matrix |
| Data providers and the institutional Planet access programme | Use within terms, attribution, no redistribution of licensed imagery |

Source: `REQUIREMENTS.md` §2.

## 3. Requirements summary

`REQUIREMENTS.md` defines 33 functional requirements (FR-01 to FR-33), 12 non-functional
requirements (NFR-01 to NFR-12), 12 user stories and 30 acceptance criteria. In outline:

| Group | IDs | Essence |
|---|---|---|
| Data model | FR-01 – FR-10 | Schema `cei`; natural key on observations; canonical unit plus original value; provider-neutral scenes; features and conditions in their own tables; constraints; ordered migrations |
| Ingestion | FR-11 – FR-18 | Existing parsers unchanged; latest-write-wins upsert; scene loader; whole-record rejection; no filled values; synthetic marker; rollback with a failed run recorded |
| Query and API | FR-19 – FR-26 | Filter by date, provider, usability, review status, tide direction, water level, discharge, wind, season; read-only JSON over GET; 400/404/405 errors; deterministic paging |
| Data quality | FR-27 – FR-29 | A validation command; database compared with its input files; a unit beside every value |
| Lineage | FR-30 – FR-33 | Every row traceable to a run and a file hash |
| Non-functional | NFR-01 – NFR-12 | Idempotency, reproducibility offline, secrets only in environment variables, licensing, Supabase portability, bound parameters, no regression of the existing system, honesty about what is unvalidated |

The questions the system must answer are Q1–Q12 in `REQUIREMENTS.md` §3. The same section states
what is deliberately not answerable: what the features mean physically and how they relate to the
conditions.

## 4. System design

### 4.1 Architecture

External providers feed two existing paths: a bulk path (fetch, archive, parse, store) for time
series, and a scene path that writes one record file per scene. New code loads both into
PostgreSQL, and a query module and a WSGI API read from it (`ARCHITECTURE.md` §1–§3).

![System architecture](architecture.png)

Design decisions and the alternatives rejected are in `ARCHITECTURE.md` §5. The main ones:

- PostgreSQL is the primary database; the SQLite store stays as it was. The PostgreSQL store
  implements the same methods as the SQLite store, so the 16 parsers needed no change.
- The API uses the Python standard library; the only new dependency is the PostgreSQL driver.
- The API is read-only at three levels: no write route, HTTP 405 for other methods, and read-only
  database transactions.

### 4.2 Data model

Fifteen tables in schema `cei` (`DATA_MODEL.md` §2). Reference data: `source`, `variable` (88
variables with one canonical unit each), `dataset_range` (tighter screening bounds for single
datasets), `season`. Bulk data: `station`, `ingest_run`, `raw_file`,
`observation`, `sqlite_copy` (what each copy from the SQLite store covered). Scene data: `scene`, `scene_check`, `scene_feature`, `scene_condition`,
`scene_tide_change`. Bookkeeping: `schema_migrations`.

![Entity-relationship diagram](er_diagram.png)

Points of design (`DATA_MODEL.md` §5):

- **Natural key.** An observation is identified by source, dataset, station, variable, aggregation
  and timestamp. Writing the same key again replaces the row, which is what makes a reload
  idempotent.
- **Units cannot drift.** `(variable, unit)` is a foreign key to the variable table, so a stored
  value must be in its canonical unit. Where the source used another unit (scene records hold
  discharge in ft³/s), the original value and unit are stored too, and a CHECK constraint ties
  them together with the exact factor.
- **Matched or not, never filled.** A condition with no observation inside its tolerance is stored
  as unmatched with a NULL value; constraints forbid a value on an unmatched row.
- **Derived season.** Season is a generated column: the meteorological season of the local
  calendar month. It is a calendar convention, not a hydrological or fisheries season.
- **Synthetic data is labelled and the label is enforced** by constraints.
- **Row-level security** with read-only policies: the schema is written to be
  Supabase-compatible. This was checked on local PostgreSQL 17.12 only and has not been run on
  Supabase. Row-level security stops inserts, updates and deletes by a role that does not own the
  tables; it does not apply to `TRUNCATE`, which is prevented only by not granting that privilege
  (migration 0006, `DATA_MODEL.md` §7).

### 4.3 Access to external sources

`API_ACCESS.md` documents ten sources: endpoints, authentication, request parameters, the response
fields the code reads, rate limits (those enforced by the code and those published by the
provider), licensing, error handling, and the mapping of each field into the data model. Items the
team could not confirm on a provider page are listed as "not verified" in its §14.2.

| Source | Authentication | Environment variable (name only) |
|---|---|---|
| NOAA CO-OPS, NDBC, NCEI, CoastWatch ERDDAP, CMOP ERDDAP | none | none |
| USGS Water Data | optional key | `USGS_API_KEY` |
| Sentinel-2 L2A through Earth Search | none | none |
| PlanetScope through the Planet Data API | HTTP Basic with an account key | `PLANET_API_KEY`, then `PL_API_KEY` |

### 4.4 The system's own API

Eight read-only JSON routes: `/health`, `/scenes`, `/scenes/{provider}/{provider_scene_id}`,
`/stations`, `/variables`, `/series`, `/observations`, `/dungeness-tows`, plus an OpenAPI description at `/openapi.json`
(`API_REFERENCE.md`). Every value is returned with its unit; every scene carries its automated
usability result, failed checks, manual review status, origin label, attribution and caveat.

## 5. Implementation

| Part | Where |
|---|---|
| Nine SQL migrations and a synthetic seed | `db/migrations/`, `db/seeds/synthetic_seed.sql` |
| Migration runner | `src/estuary_intelligence/pg/migrate.py` |
| PostgreSQL store | `src/estuary_intelligence/pg/store.py` |
| Scene loader | `src/estuary_intelligence/pg/scenes.py` |
| Copy from the SQLite store, command line | `src/estuary_intelligence/pg/cli.py` |
| Query module, HTTP API | `src/estuary_intelligence/pg/query.py`, `api.py` |
| Validation command | `src/estuary_intelligence/pg/validate.py` |
| Local database script | `scripts/pg_local.sh` |

The work reused the existing fetcher, parsers, unit conversions and scene record files; none was
rebuilt. Changes to existing code were limited to removing credential parameters from error text, in
the fetcher and SQLite store (`src/estuary_intelligence/ingest/core.py`), the ingest command
(`ingest/cli.py`) and the scene-time station reader (`insitu.py`). Setup and run commands, with
captured output, are in `docs/iee505/README.md`.

## 6. Verification and validation

In this report "verification" means checking the software against its requirements. It does not
mean scientific validation of the features, which has not been done (section 8).

- **Automated tests.** Schema and constraint tests, ingestion tests through the real parsers with
  recorded provider responses, scene-loader tests, API contract tests, and tests of the validation
  command (`tests/pg/`, `tests/ingest/`). The counts of the full suite, the commit they were
  measured at and the exact commands are recorded in one place, `TEST_RESULTS.md`, and are not
  repeated here. The baseline before this project was 488 passed and 13 skipped (commit
  `1df29c7`).
- **Data validation.** `python -m estuary_intelligence.pg validate` counts offending rows for 13
  database rules and, given the record directory, four comparisons of the database with the record
  JSON, read independently of the loader (`API_REFERENCE.md` §5).
- **Requirement coverage.** `TRACEABILITY.md` maps each requirement to its design element and its
  test; `VALIDATION_CHECKLIST.md` records each acceptance check.
- **Independent re-run.** A separate AI agent that had not built the system cloned commit `c80ee9f`,
  used its own database and followed the README. The documented numbers reproduced, and the README
  path and test suite also passed with non-loopback network access denied (DNS was not blocked). It
  judged 42 of the 45 requirements met and three partly met (FR-11, FR-23, NFR-05), and reported no
  blocker, seven should-fix defects and nine minor ones (`VERIFICATION.md`). All but two minor items
  were then fixed; the fixes are covered by tests but have not been independently re-verified
  (`HANDOFF.md` §2). This was not a review by a person outside the project.

## 7. Results

Only system-level facts: what loads, how many rows, which checks pass. Measured on 2026-12-26 on
a fresh local PostgreSQL 17.12 database (`docs/iee505/README.md` §5–§7) with the 30 scene records in
`results/first_scenes/`, all processed again that day. Of the 12 scenes that are not usable by the
automated minimums, 6 fail only the haze and sun-glint check, 3 have no matched wind reading, and 3 fail
both. Manual review is pending on all 30.

| Fact | Value |
|---|---|
| Migrations applied from empty; second run | 9; "nothing to do" |
| Scene record files loaded / rejected | 30 / 0; a second load left 30 scenes |
| Station observations copied from the SQLite store, 2026-10-18 to 2026-10-24 | 20,860 rows (NOAA CO-OPS 11,760; USGS 9,100); 0 skipped |
| Scene condition rows on the 30 real scenes | 180: 161 matched, 19 unmatched and stored as NULL |
| Validation with the record directory | 17 checks, 17 passed, 0 warnings, 0 failed |
| `GET /scenes` (real rows only) | 30 scenes, each with `manual_review_status` `pending` |
| `GET /scenes?usable=true` / `?usable=false` | 18 / 12 (automated minimums only; not a review) |
| `GET /scenes?provider=planetscope` | 0 (the only PlanetScope rows are synthetic and hidden by default) |

### What this report does not claim

- **No scientific result.** The stored features are unvalidated reflectance proxies. No relationship
  between any feature and any environmental condition is stated, tested or implied. The counts
  above describe a database.
- **No PlanetScope result.** No real PlanetScope scene has been processed. The PlanetScope path has
  run on synthetic data only.
- **No reviewed scenes.** Manual review is pending on all 30 records.
- **Live ingest into PostgreSQL ran once, by hand.** On 2026-12-26 all 16 sources were fetched into a
  throwaway local database (58,733 rows, each equal to the SQLite store's value). The automated tests
  use recorded responses, and nothing runs this on a schedule: the daily job writes to SQLite.
- **No hosted deployment.** No Supabase project is connected; portability was checked on local
  PostgreSQL 17.12 only. Docker is not installed and was not tested.
- **No capacity claim.** The full SQLite store (7,344,345 observations) was copied once into a local
  database, in 10 minutes 20 seconds, and single API requests on it took 0.2 seconds or less. Load
  from many users has not been measured.
- **No result from the earlier forecast project** is evidence for this system.

## 8. Limitations

- The API is local, uses one thread per request and is unauthenticated (`API_REFERENCE.md` §1).
- The discharge station is about 56 km upstream of the area of interest
  (`results/first_scenes/README.md`); the system stores the station with each value and offers no
  interpretation.
- All 30 scenes come from one tile and overpass near the same time of day, so tide and season are
  sampled in a structured way (`results/first_scenes/README.md`, "Known limits").
- Catalog cloud cover is tile-wide, not cloud cover of the area of interest.
- Scene footprints are not in the record files, so that column is empty.
- The record's wind value is an hourly product while the store holds 6-minute wind, so the
  recorded-versus-stored comparison view shows a product difference for wind
  (`DATA_MODEL.md` §4.4).
- Only PostgreSQL 17.12 was available; versions 15 and 16 were not tested.

## 9. Ethics, licensing and data terms

- **Planet.** Access is through an institutional education and research programme, for
  noncommercial use, with attribution to Planet Labs PBC; the exact scope and limits of the account
  are still to be verified (`docs/ACCESS_AND_ETHICS.md`). No Planet data was downloaded for this
  project, no licensed imagery or signed download link is in the repository or database, and any
  download needs the owner's approval.
- **Sentinel-2.** Free, full and open access; the required notice for modified data is stored with
  each scene and returned by the API (Copernicus legal notice; `API_ACCESS.md` §5.6).
- **NOAA and USGS.** Public-domain data with requested attribution; recent values are provisional
  and may be revised, and the provider's quality flag is stored with each row
  (`API_ACCESS.md` §6.6, §7.6).
- **Credentials.** Read only from environment variables; none is stored or printed
  (`ARCHITECTURE.md` §7).
- **Honesty of labelling.** Synthetic rows are labelled in the data and excluded from API responses
  by default. The project does not predict fish location and is not a commercial service
  (`docs/PROJECT_CHARTER.md`).
- **Use of AI assistance.** The code, tests and documents added on this branch, including this draft
  and the independent re-run in section 6, were produced by AI agents (Claude, through Claude Code)
  working from the owner's written brief. `[owner to supply]` The owner's own contribution and
  review, and any wording the course requires.

## 10. Future work

1. Owner review of the 30 scene previews, and a decision on whether review outcomes are recorded in
   the database (`REQUIREMENTS.md` §9, question 4).
2. With the owner's approval: verify the Planet account's entitlements and process one real
   PlanetScope scene through the existing bounded command, then load its record.
3. If PostgreSQL becomes the main store, run the daily job against it.
4. If a hosted instance is wanted: a Supabase project, the migrations applied there, and
   authentication in front of the API (`ARCHITECTURE.md` §8).
5. A decision on the season rule (`REQUIREMENTS.md` §9, question 1).
6. Any statistical work only after a validation target is accepted
   (`docs/VALIDATION_TARGET.md`, `docs/MODELING_ROADMAP.md`).

## 11. References

Repository documents (branch `feature/iee505-information-system`):

- `docs/iee505/REQUIREMENTS.md`, `DATA_MODEL.md`, `API_ACCESS.md`, `API_REFERENCE.md`,
  `ARCHITECTURE.md`, `README.md`, `TEST_RESULTS.md`, `VALIDATION_CHECKLIST.md`, `TRACEABILITY.md`,
  `VERIFICATION.md`, `HANDOFF.md`
- `README.md`, `docs/PROJECT_CHARTER.md`, `docs/ACCESS_AND_ETHICS.md`, `docs/FIRST_SCENE.md`,
  `docs/VALIDATION_TARGET.md`, `docs/MODELING_ROADMAP.md`, `results/first_scenes/README.md`

Official provider pages (read by the team on 2026-12-22; listed in `API_ACCESS.md` §14.1):

- Planet Data API: https://docs.planet.com/develop/apis/data/
- Planet authentication: https://docs.planet.com/develop/authentication/
- NOAA CO-OPS Data API: https://api.tidesandcurrents.noaa.gov/api/prod/
- NOAA CO-OPS and NOS disclaimers: https://tidesandcurrents.noaa.gov/disclaimers.html
- USGS Water Data API keys and rate limiting: https://api.waterdata.usgs.gov/docs/ogcapi/keys/
- USGS copyrights and credits: https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits
- USGS provisional data statement: https://waterdata.usgs.gov/provisional-data-statement/
- Element 84 Earth Search: https://element84.com/earth-search/
- Copernicus Sentinel data legal notice: https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice

`[citation needed — owner]` Course text and lecture material for IEE 505.
`[citation needed — owner]` Literature on estuarine remote sensing, if the course expects a
literature context; none is cited here because none was reviewed for this project.
