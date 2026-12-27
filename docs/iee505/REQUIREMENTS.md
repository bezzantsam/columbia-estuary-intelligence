# Requirements — Columbia Estuary Intelligence information system (IEE 505)

Status: draft for the owner to approve. Written 2026-12-22; FR-34 to FR-39 and AC-31 to AC-37 were added on 2026-12-27 for parts built after the first version.
The IDs (FR, NFR, AC) are stable: the traceability matrix and the tests use them.

## 1. Purpose and context

Columbia Estuary Intelligence (CEI) is a noncommercial research prototype about the mouth of the Columbia River. It brings satellite scenes together with the tide, river flow, wind and season at the moment each was taken (`docs/PROJECT_CHARTER.md`). Before this work there were:

- pipelines in Python for 16 public sources, writing to one SQLite store with a record of each run and an archive of raw files (`docs/SOURCE_INVENTORY.md`);
- 30 records of open Sentinel-2 L2A scenes, one JSON file each, with catalog metadata, a summary of the quality mask, four optical features and the matched NOAA and USGS readings (`results/first_scenes/README.md`);
- a path for PlanetScope scenes that has run on synthetic data only (`docs/FIRST_SCENE.md`).

This project adds the information system: a relational model in PostgreSQL with migrations, loads that can be repeated and traced, a read API, a page, tests and documents. It is the owner's term project for IEE 505, Information Systems Engineering.

**Binding on every requirement below: the optical features are unvalidated reflectance proxies.** The plan to validate them is a proposal that has not been run (`docs/VALIDATION_TARGET.md`). The system stores and serves records. It does not produce, and must not present, a scientific finding.

## 2. Stakeholders and users

| Stakeholder | What they need |
|---|---|
| Owner: graduate student and product owner | A system they can run from a clean machine, explain and submit; nothing done with Planet data, publication or deployment without their approval |
| Faculty client: the IEE 505 instructor. On 2026-12-21 the instructor confirmed that this application fits (the owner's report; not recorded in the repository) | Requirements, a data model, a database, API access, tests and the links between them; an honest statement of what has not been validated |
| Research user; today the owner | Scenes by date, provider, usability and conditions, each value with unit, station, distance in time and review status |
| Developer; today the owner and AI agents | Versioned migrations, repeatable loads, offline tests, a local database that starts with one command |
| Verifier or grader | Exact commands, expected results, a matrix from requirement to test |
| Data providers and the program that grants Planet access | Use within their terms, attribution, no publication of licensed imagery (`docs/ACCESS_AND_ETHICS.md`) |

## 3. Questions the system answers

The user supplies `X`, `Y` and the dates; no threshold is implied.

- Q1. Which scenes were acquired between two dates, from which provider and platform, with what catalog cloud cover?
- Q2. Which were acquired on a falling, rising or steady tide at a given station?
- Q3. Which were acquired with tidally filtered discharge above `X`, or between `X` and `Y`?
- Q4. Which were acquired on a falling tide **and** with tidally filtered discharge above `X`?
- Q5. Which have a matched wind reading, and what was it? Which have none?
- Q6. Which fall in a given season?
- Q7. Which pass the automated checks, which fail, and on which check?
- Q8. What is the manual review status of each scene?
- Q9. For one scene: what are its features, its pixel counts and every matched reading with station, time, offset, tolerance, unit and quality flag?
- Q10. For one station and variable: what is stored in a time window?
- Q11. For any row: which run wrote it, and from which file (SHA-256)?
- Q12. Which rows are synthetic?

Not answerable, by design: what the features mean physically, how they relate to the conditions, or where fish are.

## 4. Functional requirements

Priority: **M** = must; **S** = should, and the README must say so if it is absent.

### 4.1 Data model

| ID | Requirement | Pri |
|---|---|---|
| FR-01 | The database shall have a schema `cei` with separate tables for sources, stations, variables, ingest runs, raw files, observations, scenes, scene features and scene conditions. Supporting tables are allowed; `DATA_MODEL.md` lists all. | M |
| FR-02 | An observation shall be unique by source, dataset, station, variable, aggregation and timestamp, the key of the SQLite store. | M |
| FR-03 | Each observation shall store its value in a canonical unit, the unit, the provider's original value and unit, and the provider's quality flag. A provider's blank is stored as NULL. | M |
| FR-04 | A scene shall be unique by provider and provider scene ID. The provider shall come from a controlled list that includes Sentinel-2 L2A and PlanetScope PSScene. | M |
| FR-05 | Each scene shall store its acquisition time in UTC, its platform, the catalog cloud cover as a 0–1 fraction beside the provider's value and unit, the record mode (live or synthetic), the automated usability result with the failed checks, and the manual review status. | M |
| FR-06 | The features of a scene shall be in a table of their own, linked by foreign key, with the pixel counts of the quality mask that are needed to interpret them. | M |
| FR-07 | Each scene condition (water level, its three-hour change and direction per tide station, wind, tidally filtered and instantaneous discharge) shall store station, time, value, unit, offset from the overpass in minutes, tolerance and whether it matched. | M |
| FR-08 | Each scene shall have a season, derived from its acquisition time by the one rule in `DATA_MODEL.md` section 5.5. | M |
| FR-09 | The schema shall refuse invalid rows: foreign keys between related tables, NOT NULL on identifying columns, and CHECK constraints on bounded or enumerated values. | M |
| FR-10 | Schema changes shall be ordered SQL migration files. The database shall record which are applied, so that each is applied exactly once. | M |

### 4.2 Ingestion

| ID | Requirement | Pri |
|---|---|---|
| FR-11 | A PostgreSQL store shall accept the observation, station and raw-file records of the existing parsers, without changes to the parsers. | M |
| FR-12 | Writing an observation whose key exists shall replace the row (the latest ingest wins) and shall not add a second one. | M |
| FR-13 | A loader shall read the `first_scene_record.json` files of a folder and write each scene, its features and its conditions. | M |
| FR-14 | Loading the same record again shall leave exactly one scene, one feature set and one set of conditions. | M |
| FR-15 | A record that is malformed or incomplete shall be rejected as a whole and reported with path and reason. The others shall still load, and the loader shall exit non-zero. | M |
| FR-16 | A condition with no observation inside its tolerance shall be stored as unmatched with a NULL value. The loader shall never fill, interpolate or substitute a value. | M |
| FR-17 | Synthetic rows (the seed, and any record whose mode is `dry_run_synthetic`) shall carry an explicit marker. | M |
| FR-18 | A failed ingestion shall roll back its current unit of work and leave the run recorded as failed, with an error message. | M |

### 4.3 Query and API

| ID | Requirement | Pri |
|---|---|---|
| FR-19 | A Python query module shall return scenes with their matched conditions, filtered by date range, provider, automated usability and manual review status. | M |
| FR-20 | It shall also filter by tide direction, water-level range, tidally filtered discharge range, wind-speed range and season. Filters combine with AND. | M |
| FR-21 | An HTTP API shall offer the query module as JSON through GET: a filtered list of scenes, one scene with features and conditions, and a health check. | M |
| FR-22 | The API shall be read-only: no endpoint writes, and POST, PUT, PATCH and DELETE are answered with 405. | M |
| FR-23 | An invalid parameter (bad date, unknown provider, minimum above maximum, text for a number) shall be answered with 400 and a JSON error that names it; an unknown scene with 404. | M |
| FR-24 | Lists shall have a fixed order (acquisition time, scene ID, provider), pages by limit and offset with a documented maximum, and the total number of matches. | M |
| FR-25 | Every scene returned shall include its usability result, failed checks, manual review status, synthetic marker, attribution and the scientific caveat. | M |
| FR-26 | The API shall list stations and variables, and the observations of a station and variable in a time window. | S |

### 4.4 Data quality

| ID | Requirement | Pri |
|---|---|---|
| FR-27 | A validation command shall report, for each check, the number of offending rows: scenes without features or without the expected conditions, matched conditions with a NULL value or beyond tolerance, unmatched conditions with a value, values outside their CHECK ranges, and orphan rows. It shall exit non-zero if one of these fails. Values outside a variable's plausible range are warnings that do not fail it. | M |
| FR-28 | The command shall compare the database with its input files: the number of scenes, and each stored feature and condition value. | M |
| FR-29 | A unit shall be stored with every observation and condition value, and the API shall return it beside the value. | M |

### 4.5 Lineage

| ID | Requirement | Pri |
|---|---|---|
| FR-30 | Every observation shall name the run that wrote it and, where the parser supplies it, the SHA-256 of its raw file. | M |
| FR-31 | Every run shall record source, mode, window, start and finish, status, numbers of requests and rows, the error text if it failed, and the schema version. | M |
| FR-32 | Every raw-file row shall record SHA-256, source, request URL and parameters, HTTP status, retrieval time and number of bytes. | M |
| FR-33 | Every scene shall record the path and SHA-256 of its record file, the version of the record, and the run that loaded it. | M |

### 4.6 Added after the first version

Built on 2026-12-26 and 2026-12-27; the requirements were written afterwards, from what was built. The owner has not approved them yet.

| ID | Requirement | Pri |
|---|---|---|
| FR-34 | Each observation shall store the depth the provider states, in metres, or NULL. The API shall filter by depth and dataset, and list each stored series of a station with its depth, number of rows and first and last time. | S |
| FR-35 | The database and API shall give one row for each tow of the NOAA bottom-trawl survey near the river mouth, with its Dungeness crab catch marked `caught`, `zero_inferred` or `unknown`. A catch that is not known shall never be given as zero. | S |
| FR-36 | Copying from the SQLite store shall be repeatable: the later ingest wins, a repeat reads only runs that no earlier copy covered, and the database records which runs a copy covered. | S |
| FR-37 | A page at `/app` shall let a person browse scenes, observations, survey tows and sources. It shall get its data only from the documented read-only routes of the same server and shall show the requests it made. | S |
| FR-38 | A command shall record a person's review of a scene (status, note and time). The review shall survive loading the same record again and rebuilding the database, and shall no longer count when the record changes. | S |
| FR-39 | One command shall set up, fill, check and start the system on a computer with Python and PostgreSQL. It shall be safe to repeat and stop at the first failure with one line that says what to do. A second command shall stop the system and keep the data. | S |

## 5. Non-functional requirements

| ID | Requirement | How it is judged |
|---|---|---|
| NFR-01 | **Idempotency.** The complete load (migrations, seed, observations from fixtures, scenes), run twice, leaves the number and content of rows unchanged, apart from ingest times and run rows. | Test |
| NFR-02 | **Reproducibility.** From a fresh checkout and an empty database, the commands of the README create the schema, load seed and fixtures and pass the tests, without a network. | Re-run by a verifier, with recorded output |
| NFR-03 | **Secrets.** Credentials come only from environment variables (`ARCHITECTURE.md` section 7 names them). No value appears in code, migrations, seed, fixtures, documents, logs, error messages or responses. | Scan; test |
| NFR-04 | **Licensing.** No licensed imagery, signed download URL or Planet-derived file is stored in the repository or database, and no test or script of this project downloads from Planet. Attribution is stored with each scene and returned. | Scan; test |
| NFR-05 | **Portability to Supabase.** Migrations are plain SQL for stock PostgreSQL: no extension, no superuser-only statement, everything inside `cei`. | Clean local PostgreSQL; review |
| NFR-06 | **Speed on fixtures.** A filtered scene list takes under 1 second on the fixture data. This guards against regressions; it is not a capacity claim. | Test with a timer |
| NFR-07 | **Honesty about validation.** No document, seed row, API field or test name describes a feature as turbidity, sediment, plume extent or a validated product, or states a relationship between features and conditions. Every document that mentions features says that they are unvalidated proxies. | Review; text scan |
| NFR-08 | **Safe queries.** All SQL of the query module and API uses bound parameters; no request value is joined into SQL. | Code review; test with hostile input |
| NFR-09 | **Offline tests.** The tests run with one command, without a network or a credential other than a local database URL. Database tests skip with a reason when there is no database. | Recorded run |
| NFR-10 | **No harm to the existing system.** The SQLite store and its pipelines keep working, the older tests still pass (488 passed and 13 skipped before this work), and SQLite is the documented fallback. | Recorded run |
| NFR-11 | **Traceability.** Every FR and NFR has a design element and a test or a documented manual check. | Review of the matrix |
| NFR-12 | **Time and units.** Instants are stored in UTC with their zone and returned as ISO-8601 UTC. Values are in the canonical unit of their variable. Where a source uses another unit, the value is converted with the factor in `DATA_MODEL.md` and the original is kept beside it. | Test |

## 6. Assumptions and constraints

- A1. PostgreSQL runs from a local cluster that a script starts. Docker is not installed on the development machine.
- A2. The scene records have the layout of `results/first_scenes/`. The loader reads only the versions it has a mapping for (1.1 and 1.2 for Sentinel-2, 1.0 for PlanetScope) and rejects any other. A field renamed without a new version number would not be caught.
- A3. The deliverable is the documented system and its evidence, not a hosted service (question 7 below).
- A4. Everything loaded is public agency data or open Copernicus metadata; nothing licensed (`docs/DATA_STORE.md`).
- C1. The repository is public: no secret and no licensed imagery may be committed.
- C2. Planet access is noncommercial, under an institutional agreement whose limits are still to be verified. Any download needs the owner's approval (`docs/ACCESS_AND_ETHICS.md`).
- C3. A scheduled job keeps the SQLite store up to date. This system may read that store and must not change it.
- C4. Nothing is pushed, merged, deployed, published or sent without the owner's approval.

## 7. Acceptance criteria

Each is decided by an automated test unless marked *manual*.

| ID | Criterion | Covers |
|---|---|---|
| AC-01 | Given an empty database, when all migrations are applied, then `cei` holds at least the nine tables of FR-01 and lists every migration once. | FR-01, FR-10 |
| AC-02 | When the migrations are applied again, then there is no error and none is recorded twice. | FR-10, NFR-01 |
| AC-03 | Given a stored observation, when the same key is written with another value, then one row exists and holds the new value. | FR-02, FR-12 |
| AC-04 | When a row has an unknown provider, a cloud fraction outside 0–1, an unknown tide direction or a feature for a missing scene, then the database rejects it. | FR-04, FR-09 |
| AC-05 | When a provider's blank is ingested, then the value is NULL and the original text is kept. | FR-03 |
| AC-06 | When the record fixtures are loaded, then each gives one scene, one feature row and its conditions, and time, features and conditions equal the JSON. | FR-05, FR-06, FR-07, FR-13, FR-28 |
| AC-07 | When the same files are loaded again, then the numbers of scenes, feature rows and conditions do not change. | FR-14, NFR-01 |
| AC-08 | Given one malformed record among valid ones, when they are loaded, then the valid ones are stored, the malformed one leaves no row, its path and reason are reported and the exit status is not zero. | FR-15 |
| AC-09 | Given a record without a wind match, when it is loaded, then the wind is stored as unmatched and NULL. | FR-16 |
| AC-10 | Given the seed is loaded, then every seed row is marked synthetic and no row from `results/first_scenes/` is. | FR-17 |
| AC-11 | Given an ingest that fails part-way, then no row of the failed unit is stored and the run is `failed` with a message. | FR-18, FR-31 |
| AC-12 | When scenes are asked for by date range and provider, then exactly the matching fixtures come back, in order of acquisition. | FR-19, FR-24 |
| AC-13 | When scenes are asked for with a falling tide and a minimum tidally filtered discharge, then all scenes that meet both come back, and no other. | FR-20 |
| AC-14 | When scenes are filtered by season, then only scenes of that season under the documented rule come back. | FR-08, FR-20 |
| AC-15 | When the scene list and one scene are requested, then the answer is 200, JSON and as documented, with units, usability, failed checks, review status, synthetic marker, attribution and caveat for every scene. | FR-21, FR-25, FR-29, NFR-12 |
| AC-16 | When POST, PUT, PATCH or DELETE is sent to any path, then the answer is 405 and the database is unchanged. | FR-22 |
| AC-17 | When a date cannot be read, a provider is unknown or a minimum is above its maximum, then the answer is 400 and names the parameter; for an unknown scene it is 404. | FR-23 |
| AC-18 | Given more matches than the limit, then the pages do not overlap, hold every match once and report the same total; a limit above the maximum is refused. | FR-24 |
| AC-19 | When a value contains SQL metacharacters, then the answer is 400 or empty and the database is unchanged. | NFR-08 |
| AC-20 | When the validation command runs on the loaded fixtures, then it exits zero; with one broken row it exits non-zero and names the check. | FR-27, FR-28 |
| AC-21 | Given any observation, then its run exists and its raw hash, if it has one, leads to a raw-file row with URL, status and time. Given any scene, then its stored path and SHA-256 are those of the file. | FR-30, FR-31, FR-32, FR-33 |
| AC-22 | When the complete load runs twice on an empty database, then the count and content digest of every table are the same after both, leaving out ingest times and run rows. | NFR-01 |
| AC-23 | *Manual, by a verifier who did not build the system.* Given a fresh checkout, an empty database and no network, when the README is followed, then the schema is created, seed and fixtures load and the tests give the recorded result. | NFR-02, NFR-09, NFR-10 |
| AC-24 | When the repository is scanned for credential patterns and for the values of the variables of NFR-03, then nothing is found; when the database URL is missing or wrong, then the error names the variable and not its value. | NFR-03 |
| AC-25 | When repository and database are scanned, then there is no imagery raster and no signed URL, and no test or script calls a Planet download. | NFR-04 |
| AC-26 | When the filtered scene list runs on the fixtures, then it takes under 1 second on the development machine. | NFR-06 |
| AC-27 | *Manual, with a text scan.* When documents, seed and API contract are read, then NFR-07 holds for each. | NFR-07 |
| AC-28 | *Manual.* When the migration files are read, then NFR-05 holds for each. | NFR-05 |
| AC-29 | *Manual.* When the matrix is compared with sections 4 and 5, then NFR-11 holds and every cited test exists. | NFR-11 |
| AC-30 | When observations are requested for a station, variable and window, then only those rows come back, with units. | FR-26 |
| AC-31 | Given recorded responses of NOAA CO-OPS and USGS, when the parsers write them to both stores, then both hold the same rows. | FR-11 |
| AC-32 | Given a variable at two depths of a station, then each depth is a series of its own, a filter on one depth returns only that depth, and a row without a stated depth has NULL, not zero. | FR-34 |
| AC-33 | Given tows with and without a recorded catch, then each has the status the SQLite store gives it; where the catches of a day were never copied, its tows are `unknown` and their numbers NULL. | FR-35 |
| AC-34 | When a store is copied again, then no observation is read or changed; when an older store is copied, then no newer value is replaced; when a copy fails part-way, then the next one completes it. | FR-36 |
| AC-35 | When `/app` is opened, then it loads without a database, sends no request to another host and shows text from the API as text, never as markup; methods other than GET and HEAD are refused. | FR-37 |
| AC-36 | Given a reviewed scene, when the record is loaded again or the database rebuilt, then the review is still there; when the record changed, then the scene is `pending` and the earlier review stays in the note. | FR-38 |
| AC-37 | Given a fresh copy of the repository, when the start command runs, then every step runs in order and the address of the page is printed; when it runs again, then a healthy server is left alone; when a step fails, then it stops there with one line that says what to do. | FR-39 |

## 8. Scope

**In scope:** what sections 4 and 5 require, and the documents listed in `README.md`.

**Out of scope**

- Machine learning, forecasting, or any statistical comparison of features with conditions (`docs/MODELING_ROADMAP.md`).
- Downloading or processing PlanetScope data. The schema and loader could take such a record later.
- A validated turbidity, sediment or plume product, or any statement in physical water-quality units.
- Fisheries analytics: no catch rate, trend, abundance, fish location or prediction. The survey tows of FR-35 are listed as recorded; they are not linked to scenes, and nothing is concluded from them.
- Hosted deployment, authentication and access for several users.
- Writing through the API.
- New processing of scenes, new sources and changes to the parsers: they belong to the research project around this one.
- The review of the scenes itself. The system records it (FR-38); a person has to do it.
- Commercial use.

## 9. Risks and open questions

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | A reader takes features or example queries for scientific results | Medium | High | FR-25, NFR-07, AC-27 |
| R2 | Synthetic rows are mistaken for real observations | Medium | High | FR-17, AC-10 |
| R3 | A secret or licensed file is committed to the public repository | Low | High | NFR-03, NFR-04, `.gitignore` |
| R4 | SQL that works locally fails on Supabase | Medium | Medium | NFR-05; untested there, and said so |
| R5 | The two stores drift apart in key or upsert rule | Medium | Medium | FR-02, FR-12, AC-31 |
| R6 | The layout of the records changes and wrong data is stored | Low | High | A2, FR-15, FR-28 |
| R7 | Missing station data is silently filled | Low | High | FR-16, FR-27 |
| R8 | A "matched" reading was taken far from the scene | Certain | Medium | FR-07 names the station; `DATA_MODEL.md` section 3.11 |
| R9 | Only synthetic data exercises the PlanetScope path | Certain | Medium | Out of scope, and said so |
| R10 | The tests cannot run without PostgreSQL | Medium | Medium | NFR-09, NFR-10 |
| R11 | The course expects something else, for example a hosted demo | Unknown | Medium | Questions 6 and 7 |

**Open questions for the owner**

1. Season rule (FR-08): meteorological seasons, as built, or a hydrological or fishery-based definition?
2. Should the API leave synthetic rows out unless asked? *Working decision of 2026-12-22: yes; `include_synthetic=true` returns them with the marker. The owner may reverse it.*
3. Is a hosted Supabase project wanted for the submission?
4. Should a review be recordable in the database? *Answered: yes (FR-38).*
5. Do FR-34 to FR-39 belong in the graded project? They were built after the first version was checked.

**Open questions for the instructor,** to be asked by the owner; nobody has been contacted:

6. Is there a rubric, a report format or a required artefact, such as a live demonstration, a diagram notation or a minimum number of tables?
7. Is a local database and API acceptable, or is a hosted one expected?

## 10. Glossary

| Term | Meaning here |
|---|---|
| AOI | Area of interest: the rectangle at the river mouth in `config/aoi.geojson` |
| Scene | One satellite acquisition over the AOI |
| Scene record | The JSON file that the existing pipeline writes for a scene (`first_scene_record.json`) |
| Feature | A number computed from the scene's water pixels: median red and green reflectance, median NDWI (a water index), median red/green ratio. An unvalidated reflectance proxy |
| Condition | An environmental reading matched to the time of a scene |
| Matched | A reading was found within the tolerance. The nearest one is used; nothing is interpolated |
| Tide direction | The sign of the change in water level over the three hours before the overpass |
| Tidally filtered discharge | The river flow with the tidal signal removed, at Port Westward. The instantaneous discharge can be negative on a flood tide |
| MLLW | Mean lower low water, the zero level of the water levels |
| Automated usability | The result of the record's automated checks. Passing is necessary, not sufficient |
| Series | The readings of one dataset, station, variable, aggregation and depth, in order of time |
| Tow | One haul of the survey net at one place and time |
| Synthetic | Made up for a test or demonstration; never an observation |
| Lineage | The stored link from a row to the run that wrote it and the file it came from |
