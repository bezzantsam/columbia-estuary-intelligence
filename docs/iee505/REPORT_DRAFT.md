# DRAFT — Columbia Estuary Intelligence: an information system for satellite scenes and the environmental conditions at their acquisition

**DRAFT for the owner's review. Not submitted. Not a final report.**

| | |
|---|---|
| Course | IEE 505, Information Systems Engineering (ASU) |
| Section, term | `[owner to supply]` |
| Author | `[owner to supply]` |
| Report format, length and rubric | `[owner to supply — course rubric not available to the drafting team]` |
| Submission format | `[owner to supply]` |
| Draft date | 2026-12-22, facts brought up to date 2026-12-27 |

`[owner to supply]` and `[citation needed — owner]` mark what only the owner can provide. Statements labelled *owner's
statement* were supplied by the owner and are not recorded in the repository. For every other fact the draft names the
document that has it in full.

## 1. Problem and motivation

Columbia Estuary Intelligence (CEI) is a noncommercial research prototype that looks at satellite-observable change at the
mouth of the Columbia River alongside river discharge, tide and wind (`docs/PROJECT_CHARTER.md`). Before this project it had
tested pipelines for 16 public data sources, one SQLite file, and 30 record files of open Sentinel-2 scenes.

That is data, not an information system. A user could not ask "which scenes were acquired on a falling tide with river
discharge above a value I choose?" without opening every file and converting units by hand. Nothing enforced that a
scene's conditions referred to a known station, that a unit was the expected one, or that a synthetic row was labelled as
such. There was no documented interface to the data and no statement of requirements to test against. This project builds
that layer.

Background (*owner's statement*): the project grew out of an ASU–Planet Incubator idea and an
earlier IEE 520 salmon-forecast project. No result of that project is a result of this estuary
system. The instructor confirmed on 2026-12-21 that the term project is the student's choice and
that this application fits (*owner's statement*).

`[citation needed — owner]` Course concepts this project applies (requirements engineering,
entity-relationship modelling, normalization, API design) should be cited to the course text or
lecture material.

## 2. Stakeholders

The owner, the course instructor as faculty client, a research user, a developer, an independent verifier or grader, and the
providers of the data. `REQUIREMENTS.md` section 2 says what each needs.

## 3. Requirements summary

`REQUIREMENTS.md` defines 39 functional requirements, 12 non-functional requirements and 37 acceptance criteria. They cover
the data model, ingestion, the query module and API, data quality, and lineage: every row leads back to a run and a file. The
last six (FR-34 to FR-39) were written after those parts were built and wait for the owner's approval.

They come from twelve questions that the system must answer (section 3 there). The same section says what it cannot answer by
design: what the features mean physically and how they relate to the conditions.

## 4. System design

### 4.1 Architecture

Two existing paths bring data in: one fetches and stores time series, the other writes one record file for each scene. New
code loads both into PostgreSQL, and a query module, an API and a page read from it.

![System architecture](architecture.png)

Three decisions shape it; `ARCHITECTURE.md` section 5 has the reasons and what was rejected. PostgreSQL is the primary
database, and the SQLite store stays as it was. The API uses the standard library of Python. It is read-only at three levels.

### 4.2 Data model

Fifteen tables in the schema `cei`: reference data, station readings with their runs and files, and scenes with their checks,
features and matched conditions.

![Entity-relationship diagram: station observations](er_observations.png)

![Entity-relationship diagram: scenes and their conditions](er_scenes.png)

`DATA_MODEL.md` section 5 has every design decision. The ones that matter most:

- A reading has a natural key, so a repeated load changes nothing (5.1).
- A value can only be stored in the unit of its variable (5.3).
- A condition without a reading near enough is stored as not matched, never filled (3.11).
- Synthetic rows are labelled, and constraints enforce the label (5.8).
- `observation` is less normalized than it could be, on purpose. A more normalized design stands beside it, with five
  reasons for not using it (5.11).

### 4.3 Access to external sources

The older code reads 16 public sources (`docs/SOURCE_INVENTORY.md`), Sentinel-2 scenes and, so far only with synthetic
answers, PlanetScope. `docs/history/API_ACCESS.md` has notes on endpoints, limits and licences, as read on 2026-12-22.

| Source | Authentication | Environment variable (name only) |
|---|---|---|
| NOAA CO-OPS, NDBC, NCEI, CoastWatch ERDDAP, CMOP ERDDAP | none | none |
| USGS Water Data | optional key | `USGS_API_KEY` |
| Sentinel-2 L2A through Earth Search | none | none |
| PlanetScope through the Planet Data API | account key | `PLANET_API_KEY`, then `PL_API_KEY` |

### 4.4 The system's own API

Read-only JSON routes give scenes, stations, variables, series, observations, runs, sources and survey tows, with a health
check and an OpenAPI description (`API_REFERENCE.md`). Every scene carries its automated checks, its review status, its
origin label, the attribution and the caveat. A page at `/app` shows the same data in a browser and names the requests it made.

## 5. Implementation

The new code is a PostgreSQL store, a scene loader, a copy from SQLite, a migration runner, a validation command, a query
module, an API with a page, and two scripts; `ARCHITECTURE.md` section 2 has the file of each. The schema is a series of SQL
migrations. The work reused the existing fetcher, parsers, unit conversions and scene records. In that older code only the
removal of credentials from error text was changed for this system.

`README.md` has the commands with captured output, and `DEMO.md` a demonstration of ten minutes.

## 6. Verification and validation

In this report "verification" means checking the software against its requirements. It does not mean scientific validation
of the features, which has not been done.

- **Automated tests** of schema, ingestion, loader, API, page and validation command. `TEST_RESULTS.md` has the counts, the
  commit and the exact commands, and no other document repeats them.
- **Data validation.** `validate` counts offending rows for 15 database rules, and compares the database with the scene
  records in four ways, read independently of the loader (`API_REFERENCE.md` section 5).
- **Requirement coverage.** `TRACEABILITY.md` maps each requirement to its design element and test, and lists the gaps.
- **Independent re-run of an early version, 2026-12-22.** An AI agent that had not built the system cloned commit `c80ee9f` and
  followed the README; it also passed with the network denied. It judged 42 of the 45 requirements met and three partly met,
  and reported no blocker, seven should-fix defects and nine minor ones (`docs/history/VERIFICATION.md`). All but two
  minor items were then fixed. What was built since has tests but no such check. This was not a review by a person.

## 7. Results

Only facts about the system. Measured on 2026-12-27 on a fresh copy of the repository, with the 30 scene records and the public
sample of station readings.

| Fact | Value |
|---|---|
| Migrations applied from empty; second run | 11; "nothing to do" |
| Scene record files loaded / rejected | 30 / 0; a second load left 30 scenes |
| Station readings copied from the public sample | 65,728 from 3 sources; 0 skipped; a second copy read 0 |
| Scene condition rows | 180: 161 matched, 19 not matched and stored without a value |
| Validation with the record files | 19 checks, 19 passed, 0 warnings |
| Scenes that pass all automated checks / do not | 18 / 12 (this is not a review) |
| Reasons of the 12 | 6 only haze or sun glint, 3 only no wind reading, 3 both |
| Scenes reviewed by a person, on 2026-12-27 | 0 of 30 `[update after your first review — owner]` |

**No scientific result.** The stored features are unvalidated reflectance proxies. No relationship between a feature and an
environmental condition is stated, tested or implied. No result of the earlier forecast project is evidence for this system.

## 8. Limitations

`ARCHITECTURE.md` section 10 lists what has been done and what has not. The ones that matter most to a reader: no real
PlanetScope scene was processed, no person had reviewed a scene on 2026-12-27 `[update after your first review — owner]`,
nothing is hosted, and the full store was tried by one user only.

`[owner to supply]` Which of these limits matter most for the use you have in mind, and why.

## 9. Ethics, licensing and data terms

- **Planet.** Access is through an institutional education and research programme, for noncommercial use, with attribution to
  Planet Labs PBC; the exact limits of the account are still to be verified (`docs/ACCESS_AND_ETHICS.md`). No Planet data was
  downloaded for this project.
- **Sentinel-2.** Free, full and open access; the required notice for modified data is stored with each scene and returned by
  the API.
- **NOAA and USGS.** Public-domain data with requested attribution; recent values are provisional and may be revised, and the
  provider's quality flag is stored with each row.
- **Credentials.** None is stored or printed (`ARCHITECTURE.md` section 7).
- **Honest labels.** Synthetic rows are labelled and left out of answers by default. The project does not predict where fish
  are and is not a commercial service.
- **Use of AI assistance.** The code, tests and documents added on this branch, including this draft
  and the independent re-run in section 6, were produced by AI agents (Claude, through Claude Code)
  working from the owner's written brief. `[owner to supply]` The owner's own contribution and
  review, and any wording the course requires.

## 10. Future work

1. A person's review of each of the 30 scenes that has none yet, with the `review` command.
2. With the owner's approval: verify the Planet account's entitlements and process one real
   PlanetScope scene through the existing bounded command, then load its record.
3. If PostgreSQL becomes the main store, run the daily job against it.
4. If a hosted instance is wanted: a Supabase project, the migrations applied there, and
   authentication in front of the API (`ARCHITECTURE.md` §8).
5. A decision on the season rule (`REQUIREMENTS.md` §9, question 1).
6. Any statistical work only after a validation target is accepted
   (`docs/VALIDATION_TARGET.md`, `docs/MODELING_ROADMAP.md`).

## 11. References

The documents of the project are listed in `README.md`; outside this folder, `docs/PROJECT_CHARTER.md`,
`docs/ACCESS_AND_ETHICS.md`, `docs/FIRST_SCENE.md`, `docs/VALIDATION_TARGET.md` and `results/first_scenes/README.md`.

Official provider pages (read on 2026-12-22; listed in `docs/history/API_ACCESS.md` §14.1):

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
