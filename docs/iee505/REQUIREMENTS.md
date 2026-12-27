# Requirements — Columbia Estuary Intelligence information system (IEE 505)

Status: draft for the owner to approve. Written 2026-12-22; FR-34 to FR-39 and AC-31 to AC-37 were added on 2026-12-27 for parts built after the first version.
IDs in this document (FR, NFR, US, AC) are stable; the traceability matrix and tests refer to them.

## 1. Purpose and context

Columbia Estuary Intelligence (CEI) is a noncommercial research prototype. It records satellite scene metadata and derived optical features for the Columbia River mouth, together with public environmental observations, so that a scene can be read alongside the tide, river flow, wind and season at the moment it was acquired (`README.md`, `docs/PROJECT_CHARTER.md`).

What exists before this work (each item cites its evidence):

- A Python package with ingestion pipelines for public agency sources, writing to one SQLite store with run lineage and a raw-file archive (`docs/DATA_DICTIONARY.md` §1, `docs/SOURCE_INVENTORY.md`).
- 30 scene records from open Sentinel-2 L2A data, one JSON file per scene, each holding catalog metadata, a quality mask summary, four optical features and the matched NOAA and USGS observations (`results/first_scenes/README.md`, `results/first_scenes/*/first_scene_record.json`).
- A PlanetScope path that has run on synthetic data only. No real PlanetScope scene has been processed (`docs/FIRST_SCENE.md`, `README.md` "What has not happened yet").

This project adds what an information system needs on top of that: a relational data model in PostgreSQL, versioned migrations, ingestion into the database with idempotent loads and lineage, a read API, tests, and documentation. It is the owner's term project for IEE 505 (Information Systems Engineering), a course on information systems with database and API access.

**Validation status, stated once and binding on every requirement below.** The optical features are unvalidated reflectance proxies. On 2026-12-27 manual review was pending on every scene record. The validation plan is a proposal that has not been run (`docs/VALIDATION_TARGET.md`). This system stores and serves records; it does not produce, and must not present, any scientific finding.

## 2. Stakeholders and users

| Stakeholder | Role | What they need from the system |
|---|---|---|
| Owner / product owner | Graduate student; owns scope, approvals and the term-project submission | A working, documented system they can run from a clean machine, explain, and submit; no action taken on Planet data, publication or deployment without their approval |
| Faculty client | IEE 505 instructor; confirmed on 2026-12-21 that the term project is the student's choice and that this application fits (owner's report; no document in the repository records this) | Evidence of information-systems engineering: requirements, a data model, a database, documented API access, tests, and traceability between them; honest statement of what is and is not validated |
| Research user (analyst) | Anyone asking which scenes exist under which conditions; today this is the owner | Filter scenes by date, provider, usability and environmental conditions; see units, stations, match offsets and review status with every value |
| Developer / maintainer | Extends pipelines, schema or API; today the owner and AI engineering agents | Versioned migrations, idempotent loads, offline tests, a local database that starts with one command |
| Independent verifier / grader | Re-runs the system and checks claims against evidence | Exact commands, expected results, a requirement-to-test matrix, file hashes |
| Data providers (not users) | NOAA CO-OPS, NDBC, NCEI, USGS, CMOP, Copernicus/Element 84 Earth Search, Planet Labs PBC | Use within their terms; attribution; no redistribution of licensed imagery (`docs/ACCESS_AND_ETHICS.md`, `docs/SOURCE_INVENTORY.md`) |
| Institutional data-access program | Grants the Planet education and research access | Noncommercial use, Planet attribution, no public release of licensed imagery (`docs/ACCESS_AND_ETHICS.md` items 3–6) |

## 3. Questions the system answers

Each question is answerable from the data model alone. `X`, `Y` and dates are parameters supplied by the user; no threshold is implied.

- Q1. Which scenes were acquired between two dates, from which provider and platform, and with what catalog cloud cover?
- Q2. Which scenes were acquired on a falling (or rising, or steady) tide at a given tide station, where direction is the sign of the observed three-hour water-level change?
- Q3. Which scenes were acquired with tidally filtered discharge above `X` (or between `X` and `Y`) at the discharge station?
- Q4. Which scenes were acquired on a falling tide **and** with tidally filtered discharge above `X`?
- Q5. Which scenes have a matched wind observation, and what was the wind speed? Which scenes have no matched wind?
- Q6. Which scenes fall in a given season?
- Q7. Which scenes pass the automated usability checks, which fail, and on which named check?
- Q8. What is the manual review status of each scene?
- Q9. For one scene: what are its stored features, quality-mask pixel counts, and every matched observation with station, observation time, offset from the overpass, tolerance, unit and provider quality flag?
- Q10. For one station and variable: what observations are stored in a time window?
- Q11. For any stored row: which ingest run wrote it, and which raw file or record file (by SHA-256) did it come from?
- Q12. Which rows are synthetic?

Not answerable, by design: anything about what the features mean physically, how they relate to the conditions, or where fish are (see §8).

## 4. Functional requirements

Priority: **M** = must (in scope for the term project), **S** = should (build if time allows; absence must be stated in the README).

### 4.1 Data model

| ID | Requirement | Pri |
|---|---|---|
| FR-01 | The database shall have a schema named `cei` with separate tables for sources, stations, variables, ingest runs, raw files, observations, scenes, scene features and scene conditions. Supporting tables (scene checks, scene tide changes, the season lookup, the per-dataset screening ranges and the migration record) are allowed; the full list is in `docs/iee505/DATA_MODEL.md`. | M |
| FR-02 | The observations table shall enforce uniqueness on source, dataset, station, variable, aggregation and timestamp — the same key the SQLite store uses (`src/estuary_intelligence/ingest/core.py` `KEY_COLUMNS`). | M |
| FR-03 | Each observation shall store its value in a canonical unit together with the unit, the provider's original value and unit, and the provider's quality flag; the value shall be nullable so a provider blank is stored as NULL. | M |
| FR-04 | A scene shall be uniquely identified by provider and provider scene ID, and the provider shall be restricted to a controlled list that includes Sentinel-2 L2A and PlanetScope PSScene. | M |
| FR-05 | Each scene shall store its acquisition time as a UTC timestamp, platform, catalog cloud cover as a 0–1 fraction with the provider's original value and unit kept beside it, record mode (live or synthetic), the automated usability result with the names of failed checks, and the manual review status. | M |
| FR-06 | Each scene's features shall be stored in a table separate from scene metadata, linked by foreign key, and shall include the quality-mask pixel counts needed to interpret them. | M |
| FR-07 | Each scene condition (water level, three-hour water-level change and direction per tide station, wind, tidally filtered discharge, instantaneous discharge) shall store the station, observation timestamp, value, unit, offset from the overpass in minutes, match tolerance and a matched/unmatched flag. | M |
| FR-08 | Each scene shall have a season derived from its acquisition timestamp by a single rule that is written in `DATA_MODEL.md` section 5.5. | M |
| FR-09 | The schema shall reject invalid rows through constraints: foreign keys between all related tables, NOT NULL on identifying columns, and CHECK constraints on bounded or enumerated values (percentages, fractions, tide direction, record mode, review status, run status). | M |
| FR-10 | Schema changes shall be delivered as ordered SQL migration files, and the database shall record which migrations have been applied so each is applied exactly once. | M |

### 4.2 Ingestion

| ID | Requirement | Pri |
|---|---|---|
| FR-11 | A PostgreSQL store shall accept the standardized observation, station and raw-file records that the existing parsers produce, without changes to the parsers. | M |
| FR-12 | Writing an observation whose key already exists shall replace the stored row (latest ingest wins) and shall not create a second row, matching the SQLite semantics in `docs/DATA_DICTIONARY.md` §1.3. | M |
| FR-13 | A scene loader shall read `first_scene_record.json` files from a directory and write the scene, its features and its conditions. | M |
| FR-14 | Loading the same scene record again shall leave exactly one scene, one feature set and one set of conditions for it. | M |
| FR-15 | A record that is malformed or missing required fields shall be rejected as a whole (no partial rows), reported with its file path and reason, and shall not stop the remaining records from loading; the loader shall exit non-zero if any record was rejected. | M |
| FR-16 | A condition with no observation inside its tolerance shall be stored as unmatched with a NULL value; the loader shall never fill, interpolate or substitute a value. | M |
| FR-17 | Synthetic rows (the seed data, and any record whose mode is `dry_run_synthetic`) shall carry an explicit synthetic marker in the database. | M |
| FR-18 | An ingestion failure shall roll back the current unit of work and leave the run recorded as failed with an error message. | M |

### 4.3 Query and API

| ID | Requirement | Pri |
|---|---|---|
| FR-19 | A Python query module shall return scenes with their matched conditions, filtered by acquisition date range, provider, automated usability and manual review status. | M |
| FR-20 | The same query shall accept condition filters: tide direction, water-level range, tidally filtered discharge range, wind-speed range and season; filters combine with AND. | M |
| FR-21 | An HTTP API shall expose the query module as JSON through GET endpoints for: a filtered scene list, one scene by identifier with features and conditions, and a health check. | M |
| FR-22 | The API shall be read-only: it shall offer no endpoint that writes, and shall answer POST, PUT, PATCH and DELETE with HTTP 405. | M |
| FR-23 | The API shall answer an invalid parameter (bad date, unknown provider, minimum above maximum, non-numeric range) with HTTP 400 and a JSON error naming the parameter, and an unknown scene with HTTP 404. | M |
| FR-24 | List responses shall be ordered deterministically (acquisition time, then scene ID, then provider), paginated by limit and offset with a documented maximum limit, and shall report the total number of matches. | M |
| FR-25 | Every scene returned by the query module or API shall include its usability result, failed checks, manual review status, synthetic marker, attribution text and the scientific caveat. | M |
| FR-26 | The API shall expose station and variable lists and observations for a station, variable and time window. | S |

### 4.4 Data quality

| ID | Requirement | Pri |
|---|---|---|
| FR-27 | A data-validation command shall check the loaded database and report, per check, the number of offending rows: scenes without features, scenes without the expected condition rows, matched conditions with a NULL value or an offset beyond tolerance, unmatched conditions with a non-NULL value, values outside their CHECK ranges, and orphan rows. It shall exit non-zero if any of these checks fails. Values outside a variable's plausible range shall be reported as warnings that do not fail the command: the store screens such values, it does not reject them. | M |
| FR-28 | The validation command shall compare the database with its inputs: the number of scenes equals the number of record files loaded, and each stored feature and condition value equals the value in the source JSON. | M |
| FR-29 | Units shall be stored with every observation and condition value, and the API shall return the unit next to every value. | M |

### 4.5 Lineage

| ID | Requirement | Pri |
|---|---|---|
| FR-30 | Every observation shall reference the ingest run that wrote it and, where the parser supplies it, the SHA-256 of the raw file it was parsed from. | M |
| FR-31 | Every ingest run shall record its source, mode, window, start and finish times, status, request and row counts, error text if failed, and the schema version in force. | M |
| FR-32 | Every raw-file row shall record the SHA-256, source, request URL and parameters, HTTP status, retrieval time and byte count. | M |
| FR-33 | Every scene shall record the path and SHA-256 of the record file it was loaded from, the record's own schema version, and the run that loaded it. | M |

### 4.6 Added after the first version

These were built on 2026-12-26 and 2026-12-27, and the requirements were written afterwards, from what was built. The owner has not approved them yet.

| ID | Requirement | Pri |
|---|---|---|
| FR-34 | Each observation shall store the depth the provider states, in metres, or NULL where it states none. The query module and API shall filter on depth and dataset, and shall list each stored series (dataset, aggregation and depth) of a station with its number of rows and first and last time. | S |
| FR-35 | The database and API shall give one row for each tow of the NOAA bottom-trawl survey near the river mouth, with its Dungeness crab catch marked `caught`, `zero_inferred` (the catches of that day are stored and name no crab for the tow) or `unknown`. A catch that is not known shall never be given as zero. | S |
| FR-36 | Copying from the SQLite store shall be repeatable: the row that was ingested later wins, a repeat reads only the SQLite runs that no earlier copy covered, and the database shall record which runs a copy covered. | S |
| FR-37 | A page at `/app` shall let a person browse the scenes, observations, survey tows and data sources in a web browser. It shall get its data only from the documented read-only routes of the same server and shall show the requests it made. | S |
| FR-38 | A command shall record a person's review of a scene (status, note and time). The review shall survive loading the same record again and rebuilding the database, and shall no longer count when the record changes. | S |
| FR-39 | One command shall set up, fill, check and start the system on a computer that has Python and PostgreSQL. It shall be safe to repeat and shall stop at the first failure with one line that says what to do next. A second command shall stop the system and keep the data. | S |

## 5. Non-functional requirements

| ID | Requirement | How it is judged |
|---|---|---|
| NFR-01 | **Idempotency.** Running the complete load (migrations, seed, observation ingest from fixtures, scene load) twice in succession leaves row counts and row contents unchanged, apart from ingest timestamps and run rows. | Automated test |
| NFR-02 | **Reproducibility from a clean state.** Starting from an empty database and a fresh checkout, the commands in the README create the schema, load the seed and fixtures, and pass the test suite, with no network access. | Verifier re-run; commands and output recorded |
| NFR-03 | **Secrets.** Credentials are read only from environment variables (`CEI_DATABASE_URL`; `PLANET_API_KEY` or `PL_API_KEY`; optional `USGS_API_KEY`). No value appears in code, migrations, seed, fixtures, documentation, logs, error messages or API responses. | Repository scan; test that an error path does not echo the database URL |
| NFR-04 | **Licensing and terms.** No licensed imagery, signed download URL or Planet-derived file is stored in the repository or database. No Planet download is made by any code path in this project's tests or scripts. Provider attribution text is stored with each scene and returned by the API. | Scan; test; `docs/ACCESS_AND_ETHICS.md` |
| NFR-05 | **Portability to Supabase.** Migrations are plain SQL that runs on stock PostgreSQL with no extension that the local cluster lacks (no PostGIS; geometry is GeoJSON in `jsonb` plus bounding-box numerics), no superuser-only statement, and all objects inside the `cei` schema. | Migrations apply on a clean local PostgreSQL; review. Not tested on a hosted Supabase project (see §8) |
| NFR-06 | **Performance on fixtures.** On the fixture dataset on the development machine, a filtered scene-list query through the query module completes in under 1 second. This is a regression guard on fixtures, not a capacity claim. | Automated test with a timer |
| NFR-07 | **Honesty about validation.** No document, seed row, API field or test name describes a feature as turbidity, sediment, plume extent or a validated product, or states a relationship between features and conditions. Every document that mentions features states that they are unvalidated proxies. | Manual review; text scan for prohibited claims |
| NFR-08 | **Safe queries.** All SQL issued by the query module and API uses bound parameters; no request value is concatenated into SQL. | Code review; test with a hostile parameter value |
| NFR-09 | **Offline tests.** The test suite runs with one command, needs no network and no credential other than a local database URL, and skips database tests with a stated reason when no database is reachable. | Recorded test run |
| NFR-10 | **No regression of the existing system.** The SQLite store and existing pipelines keep working; the pre-existing test suite still passes (baseline before this work: 488 passed, 13 skipped, `docs/iee505/working-papers/STATUS.md`). SQLite is the documented fallback when PostgreSQL is unavailable. | Recorded test run |
| NFR-11 | **Traceability.** Every FR and NFR maps to a design element and to a test or a documented manual check in the traceability matrix. | Matrix review |
| NFR-12 | **Time and unit conventions.** All instants are stored as timezone-aware UTC; the API returns ISO-8601 UTC. Stored values use the canonical unit of the variable vocabulary (discharge in m³/s, water level in metres above MLLW, wind speed in m/s). Where a source record holds another unit (scene records hold discharge in ft³/s), the value is converted with the factor stated in `docs/iee505/DATA_MODEL.md` and the original value and unit are kept beside it. | Schema test; API contract test |

## 6. User stories

| ID | Story | FRs |
|---|---|---|
| US-01 | As a research user, I want to list scenes in a date range by provider, so that I know what has been recorded. | FR-19, FR-21, FR-24 |
| US-02 | As a research user, I want to find scenes acquired on a falling tide with tidally filtered discharge above a value I choose, so that I can select scenes by physical conditions. | FR-07, FR-20 |
| US-03 | As a research user, I want every condition value to come with its station, observation time, offset, unit and matched flag, so that I can judge how well it represents the overpass. | FR-07, FR-16, FR-29 |
| US-04 | As a research user, I want to filter on automated usability and manual review status, so that I do not mistake an unreviewed scene for a usable one. | FR-05, FR-19, FR-25 |
| US-05 | As a research user, I want to filter scenes by season, so that I can see how the record is distributed over the year. | FR-08, FR-20 |
| US-06 | As a research user, I want one scene's full record through the API, so that I can inspect its features and pixel counts next to its conditions. | FR-06, FR-21, FR-25 |
| US-07 | As a developer, I want to re-run any load without creating duplicates, so that an interrupted or repeated run is safe. | FR-12, FR-14, FR-18 |
| US-08 | As a developer, I want a bad record rejected with a clear reason while the rest load, so that one faulty file does not block or corrupt the database. | FR-15, FR-09 |
| US-09 | As a verifier, I want to trace any stored row to its run and source file hash, so that I can check it against the original. | FR-30, FR-31, FR-32, FR-33 |
| US-10 | As a verifier, I want a validation command that compares the database with its input files, so that I can confirm nothing was altered or invented in loading. | FR-27, FR-28 |
| US-11 | As the faculty client, I want the data model, migrations, API documentation and tests tied to numbered requirements, so that I can assess the system as an information-systems project. | FR-01, FR-10, FR-21 (and NFR-11) |
| US-12 | As the owner, I want synthetic data marked and every response to carry the validation caveat, so that nothing I submit or show overstates what has been done. | FR-17, FR-25 |
| US-13 | As the owner, I want to start everything with one command and look at the data in a browser, so that I can show the system without typing queries. | FR-37, FR-39 |
| US-14 | As a research user, I want to see at which depths a variable was measured and choose one, so that I do not mix readings from different depths. | FR-34 |
| US-15 | As a research user, I want the tows without crab counted as zero only where that is known, so that an average is not too high or too low. | FR-35 |
| US-16 | As the owner, I want my review of a scene kept with the version of the record I looked at, so that my work is not lost and not applied to something I did not see. | FR-38 |

## 7. Acceptance criteria

Each criterion is decided by an automated test unless marked *manual*.

| ID | Criterion | Covers |
|---|---|---|
| AC-01 | Given an empty PostgreSQL database, when all migrations are applied in order, then schema `cei` contains at least the nine tables named in FR-01 and the migration record lists every migration once. | FR-01, FR-10 |
| AC-02 | Given a migrated database, when the migrations are applied a second time, then no error occurs and no migration is recorded twice. | FR-10, NFR-01 |
| AC-03 | Given an observation already stored, when an observation with the same six-part key and a different value is written, then one row exists for that key and it holds the new value. | FR-02, FR-12 |
| AC-04 | Given a migrated database, when a row is inserted with an unknown provider, a cloud cover fraction outside 0–1, a tide direction outside the allowed set, or a feature row pointing at a scene that does not exist, then the database rejects it. | FR-04, FR-09 |
| AC-05 | Given a provider observation with a blank value, when it is ingested, then the row is stored with a NULL value and its original text preserved. | FR-03 |
| AC-06 | Given the scene record fixtures, when the scene loader runs, then each record produces one scene, one feature row set and its condition rows, and the stored acquisition time, feature values and condition values equal those in the JSON. | FR-05, FR-06, FR-07, FR-13, FR-28 |
| AC-07 | Given a loaded database, when the scene loader runs again on the same files, then the counts of scenes, feature rows and condition rows are unchanged. | FR-14, NFR-01 |
| AC-08 | Given a directory with one malformed record among valid ones, when the loader runs, then the valid records are loaded, the malformed one leaves no rows, its path and reason are reported, and the exit status is non-zero. | FR-15 |
| AC-09 | Given a record whose wind match is false, when it is loaded, then the wind condition row is stored as unmatched with a NULL value. | FR-16 |
| AC-10 | Given the seed has been loaded, when rows are selected by the synthetic marker, then every seed row is marked synthetic, and no row loaded from `results/first_scenes/` is. | FR-17 |
| AC-11 | Given an ingest that raises an error part-way, when it ends, then no row from the failed unit of work is present and the run row has status failed with an error message. | FR-18, FR-31 |
| AC-12 | Given a loaded database, when the query module is called with a date range and provider, then it returns exactly the fixture scenes inside that range for that provider, in acquisition order. | FR-19, FR-24 |
| AC-13 | Given a loaded database, when the query is called with tide direction "falling" and a minimum tidally filtered discharge, then every returned scene has a falling three-hour change at the named station and a matched discharge at or above the minimum, and no fixture scene meeting both is missing. | FR-20 |
| AC-14 | Given scenes whose acquisition dates fall in different seasons, when filtered by one season, then only scenes whose date maps to that season under the documented rule are returned. | FR-08, FR-20 |
| AC-15 | Given the API is running against the fixture database, when the scene list and single-scene endpoints are requested, then the status is 200, the content type is JSON, and the body matches the documented contract, including units, usability, failed checks, manual review status, synthetic marker, attribution and caveat for every scene. | FR-21, FR-25, FR-29, NFR-12 |
| AC-16 | Given the API is running, when POST, PUT, PATCH or DELETE is sent to any documented path, then the status is 405 and the database is unchanged. | FR-22 |
| AC-17 | Given the API is running, when a request carries an unparseable date, an unknown provider or a minimum greater than its maximum, then the status is 400 with a JSON error naming the parameter; when an unknown scene is requested, the status is 404. | FR-23 |
| AC-18 | Given more matching scenes than the limit, when successive pages are requested, then the pages do not overlap, together contain every match once, and each reports the same total; a limit above the maximum is refused or capped as documented. | FR-24 |
| AC-19 | Given a parameter value containing SQL metacharacters, when it is sent to the API, then the response is 400 or an empty result and the database is unchanged. | NFR-08 |
| AC-20 | Given a loaded fixture database, when the validation command runs, then it exits zero; given the same database with one deliberately broken row (for example a matched condition set to NULL), then it exits non-zero and names the failed check. | FR-27, FR-28 |
| AC-21 | Given any stored observation, when its run and raw-file references are followed, then the run row exists and, where a raw hash is present, the raw-file row exists with a URL, status and retrieval time. Given any scene, then its source file path and SHA-256 are stored and the hash equals that of the file. | FR-30, FR-31, FR-32, FR-33 |
| AC-22 | Given an empty database, when the complete load is run twice, then a count and content digest of every `cei` table (excluding ingest timestamps and run rows) is identical after the first and second run. | NFR-01 |
| AC-23 | *Manual, by the independent verifier.* Given a fresh checkout and an empty local database, when the README commands are followed with networking disabled, then the schema is created, seed and fixtures load, and the test suite reports the recorded result. | NFR-02, NFR-09, NFR-10 |
| AC-24 | Given the repository, when it is scanned for credential patterns and for the values of the named environment variables, then nothing is found; given the database URL is unset or wrong, when the API or loader starts, then the error names the variable and does not print its value. | NFR-03 |
| AC-25 | Given the repository and database, when scanned, then no imagery raster or signed download URL is present, and no test or script in this project invokes a Planet download. | NFR-04 |
| AC-26 | Given the fixture database, when the filtered scene-list query runs, then it completes in under 1 second on the development machine. | NFR-06 |
| AC-27 | *Manual, with a text scan.* Given the deliverable documents, seed and API contract, when reviewed against NFR-07, then no feature is described as a measurement of turbidity, sediment or plume extent, no relationship between features and conditions is stated, and each document that mentions features carries the unvalidated-proxy statement. | NFR-07 |
| AC-28 | *Manual.* Given the migration files, when reviewed, then they use no extension, no superuser-only statement and no object outside `cei`. | NFR-05 |
| AC-29 | *Manual.* Given the traceability matrix, when checked against §4 and §5, then every FR and NFR has a design element and a test or manual check, and every test cited exists. | NFR-11 |
| AC-30 | Given the API is running with the observations endpoint built, when observations are requested for a station, variable and window, then only rows for that station and variable inside the window are returned with units. | FR-26 |
| AC-31 | Given recorded responses of NOAA CO-OPS and USGS, when the existing parsers write them once to the SQLite store and once to the PostgreSQL store, then both stores hold the same rows. | FR-11 |
| AC-32 | Given a variable measured at two depths of one station, when its series are listed, then each depth is a series of its own; when observations are asked for at one depth, then only rows of that depth are returned; and a row without a stated depth has NULL, not zero. | FR-34 |
| AC-33 | Given survey tows with and without a recorded crab catch, when the tows are listed, then each has the status the SQLite store gives it; and where the catches of a day were never copied, its tows are `unknown` and their crab numbers are NULL. | FR-35 |
| AC-34 | Given a completed copy, when the same store is copied again, then no observation is read or changed; when an older store is copied afterwards, then no newer value is replaced; when a copy fails part-way, then the next one completes it. | FR-36 |
| AC-35 | Given the API is running, when `/app` is opened, then the page loads without a database, sends no request to another host, and shows text from the API as text, never as markup; and any method other than GET or HEAD is refused. | FR-37 |
| AC-36 | Given a reviewed scene, when the same record is loaded again or the database is rebuilt, then the review is still there; when the record has changed, then the scene is `pending` again and the earlier review stays in the note. | FR-38 |
| AC-37 | Given a fresh copy of the repository, when the start command runs, then every step runs in order and the address of the page is printed; when it runs again, then a healthy server is left alone; when a step fails, then it stops there with one line that says what to do. | FR-39 |

## 8. Scope

**In scope**

- PostgreSQL schema `cei`, migrations, a synthetic seed, and a local run script.
- A PostgreSQL store behind the existing parsers, and a loader for the existing scene record files.
- A Python query module and a read-only HTTP JSON API over scenes and their conditions, station observations, runs and sources.
- A page that browses the database through that API, and one command that starts everything.
- Storing and listing the tows of one public bottom-trawl survey with their Dungeness crab catch, as recorded (FR-35).
- Tests: schema and constraints, ingestion idempotency, API contract on fixtures, data validation.
- Documentation: README, this file, data model with ER diagrams, architecture, API reference, traceability matrix, test results, demonstration script, report draft.

**Out of scope**

- Machine learning, forecasting, or any statistical comparison of features with conditions (`docs/MODELING_ROADMAP.md`; `docs/VALIDATION_TARGET.md` "Before any fitting").
- Downloading or processing PlanetScope data. The schema and loader are provider-neutral so a PlanetScope record can be stored later; only synthetic PlanetScope-shaped data is used here.
- A validated turbidity, sediment or plume product, or any statement in physical water-quality units (`docs/PROJECT_CHARTER.md` "What is out of scope").
- Fisheries analytics: no catch rate, trend, abundance, fish location or catch prediction. The survey tows of FR-35 are stored and listed as recorded; they are not linked to scenes, and nothing is concluded from them.
- Hosted deployment (Supabase project, public API endpoint, DNS), authentication and multi-user access control. The API runs locally.
- Write operations through the API.
- New scene processing, new provider pipelines, and changes to the parsers. That work belongs to the research project around this one and went on beside it.
- The review of the scene previews itself. The system can record a review (FR-38); a person has to do it, and on 2026-12-27 nobody had.
- Commercial use of any kind (`docs/ACCESS_AND_ETHICS.md` item 7).

## 9. Assumptions, constraints and risks

**Assumptions**

- A1. PostgreSQL is available locally through the provided run script. Docker is not installed on the development machine; PostgreSQL 17 runs from a local cluster.
- A2. The scene record JSON layout is the one in `results/first_scenes/*/first_scene_record.json` (record `schema_version` 1.2; 1.1 until 2026-12-26). The loader stores the version (FR-33) and reads only the versions it has a mapping for: 1.1 and 1.2 for Sentinel-2, 1.0 for PlanetScope. Any other version is rejected as a whole record, not guessed at (FR-15).
- A3. The term-project deliverable is the documented system and its evidence, not a hosted service. *Open question for the faculty client — see below.*
- A4. Every source loaded into the database is a public agency dataset or open Copernicus-derived metadata; nothing licensed is loaded (`docs/DATA_STORE.md` "Not in it, ever").

**Constraints**

- C1. The repository is public (`docs/DATA_STORE.md`): no secrets and no licensed raw imagery may be committed.
- C2. Planet access is noncommercial and under an institutional agreement whose exact limits are still to be verified; any Planet download needs the owner's approval (`docs/ACCESS_AND_ETHICS.md` items 1–3).
- C3. No PostGIS in the local cluster; geometry is stored as GeoJSON.
- C4. A scheduled job on the owner's computer keeps the SQLite store up to date. The information system may read that store and must not change it.
- C5. Nothing is pushed, merged, deployed, published or sent to anyone without the owner's approval.

**Risks**

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | A reader takes stored features or example queries as scientific results | Medium | High | FR-25 caveat in every response; NFR-07 and AC-27; no cross-scene comparison anywhere in the deliverables |
| R2 | Synthetic seed rows are mistaken for real observations | Medium | High | FR-17 marker; AC-10; seed file and rows labelled synthetic |
| R3 | A secret or licensed file is committed to the public repository | Low | High | NFR-03, NFR-04; AC-24, AC-25; existing `.gitignore` rules for keys, rasters and data folders |
| R4 | SQL that works locally fails on Supabase (extensions, roles, schema exposure) | Medium | Medium | NFR-05; AC-28; stated as untested on hosted Supabase until the owner approves a project |
| R5 | PostgreSQL and SQLite stores drift apart in key or upsert behaviour | Medium | Medium | FR-02 and FR-12 tie both to one key and one rule; AC-03 |
| R6 | Scene record layout changes and the loader stores wrong or partial data | Low | High | A2; FR-15 whole-record rejection, which includes an unknown `schema_version`; FR-28 value comparison; FR-33 record version stored. A field renamed without a new version number is not caught (A2) |
| R7 | Missing station data (for example no wind for a day) is silently filled | Low | High | FR-16; AC-09; FR-27 checks unmatched rows hold NULL |
| R8 | Station distance weakens the meaning of a "matched" condition (the discharge gauge is about 56 km upstream of the AOI, `results/first_scenes/README.md`) | Certain | Medium | FR-07 stores the station with every condition; documented in `DATA_MODEL.md` section 3.11; no interpretation offered |
| R9 | Only Sentinel-2 records exist, so the PlanetScope path of the model is exercised by synthetic data only | Certain | Medium | Stated in scope and in the README; FR-04 keeps the model provider-neutral; AC-04 tests the provider list |
| R10 | Tests cannot run on a machine without PostgreSQL | Medium | Medium | NFR-09 skip with a stated reason; NFR-10 SQLite fallback; README run script |
| R11 | Course expectations differ from what was built (for example a required hosted demo or a report format) | Unknown | Medium | Open questions below; deliverables kept modular |

**Open questions**

For the owner:

1. Season rule (FR-08): meteorological seasons by UTC month, or a hydrological or fishery-based definition? Until decided, the data architect's documented rule stands.
2. Should the API exclude synthetic rows unless asked, or return them with the marker? FR-17 and FR-25 hold either way. *Working decision (lead, 2026-12-22): excluded by default, returned with the marker when `include_synthetic=true`; the owner may reverse it.*
3. Is a hosted Supabase project wanted for the submission? It is out of scope until approved (NFR-05 is checked locally only).
4. Should a review outcome be recordable in the database? *Answered: yes, with the `review` command (FR-38). On 2026-12-27 the 30 scenes themselves were still waiting for a person's review.*
5. Do FR-34 to FR-39 belong in the graded project, or should some be left out of the submission? They were built after the first version was checked.

For the faculty client (to be raised by the owner; nobody has been contacted):

6. Is there a rubric, required report format or required artefact (for example a live demonstration, a specific diagram notation, a minimum number of tables or endpoints)?
7. Is a locally run database and API acceptable, or is a hosted instance expected?

## 10. Glossary

| Term | Meaning here |
|---|---|
| AOI | Area of interest: the rectangle at the river mouth in `config/aoi.geojson` |
| Scene | One satellite acquisition over the AOI, identified by provider and provider scene ID |
| Provider | The imagery source: Sentinel-2 L2A (open) or PlanetScope PSScene (licensed, not yet used) |
| Scene record | The JSON file written per scene by the existing pipeline (`first_scene_record.json`) |
| Feature | A number computed from masked scene pixels (median red and green reflectance, median NDWI, median red/green ratio). An unvalidated reflectance proxy |
| Condition | An environmental observation matched to a scene's acquisition time: water level, three-hour change, wind, discharge; plus the derived season |
| Matched | An observation was found within the stated tolerance of the overpass. The nearest non-null observation is used; nothing is interpolated (`docs/FIRST_SCENE.md` "Limits") |
| Tide direction | Rising, falling or steady: the sign of the observed water-level change over the three hours before the overpass at a tide station |
| Tidally filtered discharge | The USGS discharge series with the tidal signal removed, at Port Westward; distinct from instantaneous discharge, which can be negative on a flood tide (`results/first_scenes/README.md`) |
| MLLW | Mean lower low water, the datum for the water levels used |
| Automated usability | The pass/fail result of the record's automated checks. Passing is necessary, not sufficient (`docs/FIRST_SCENE.md` "Usable scene") |
| Manual review | A person's inspection of the scene preview. `pending` until a person has done it |
| Series | The readings of one dataset, station, variable, aggregation and depth, in order of time |
| Tow | One haul of the survey net at one place and time |
| Synthetic | Fabricated for testing or demonstration; never an observation |
| Idempotent | Running the same load again changes nothing |
| Lineage | The stored link from a row to the run that wrote it and the file it came from |
| Ingest run | One execution of a pipeline or loader, with its window, status and counts |
| Supabase-compatible | Plain PostgreSQL that needs nothing a Supabase-hosted database does not offer; not tested on a hosted project here |
