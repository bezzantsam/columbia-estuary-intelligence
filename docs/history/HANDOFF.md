> **Working paper:** the handoff of the first version, with the hash of each file, 2026-12-22 (notes added to 2026-12-27). It is kept as a record and not updated: its counts, file names and paths are those of its date. Start at `docs/iee505/README.md`.

# HANDOFF — Columbia Estuary Intelligence information system (IEE 505 term project)

Date: 2026-12-22. Branch: `feature/iee505-information-system`, based on `feature/dashboard` at
`1df29c7`. Code and tests are at commit `47095eb`; this file and the regenerated
`TEST_RESULTS.md` are in the commit after it. The branch was pushed to
GitHub on 2026-12-22 with the owner's approval, and the owner then asked for it to be merged:
`feature/dashboard` first, then this branch, each by pull request into `main` (GitHub holds the
merge record). **Nothing has been deployed.** Before the merge the branch took in
`feature/dashboard` at `30e17ee`, which has 30 scene records instead of 25; the tests now count the
record files, and `TEST_RESULTS.md` was regenerated. The table in section 2 is the earlier run.

**Added after the merge** on branch `feature/pg-dataset-screening-ranges`: migration `0007`, which gives
the PostgreSQL screen the SATURN-02 salinity bounds SQLite already had (`DATA_MODEL.md` §4.1). It was
not part of the independent verification.

**Added on 2026-12-26** on branch `feature/api-depth-crab`: migration `0008`. The API returns the depth of
each observation and has two more routes, `/series` and `/dungeness-tows` (`API_REFERENCE.md` §3.8, §3.9);
`copy-sqlite` can be repeated as a refresh that never replaces a newer value (`DATA_MODEL.md` §5.10). An
existing database needs `pg migrate` once, and then one copy from the newest SQLite store, which also
corrects what earlier copies left wrong. It was not part of the independent verification either.

**Also added on 2026-12-26:** migration `0009`, which lets a Sentinel-2 scene have a median red at or just below 0
(`DATA_MODEL.md` §3.10), and the weekly 60-day re-read in `pg ingest --mode update` (`ARCHITECTURE.md` §3.1). All
30 scene records were rebuilt that day (record schema 1.2) with a corrected pixel rule and an eighth automated
check; 18 are now usable by the automated minimums and 12 are not. A database loaded earlier needs `pg migrate`
and then `load-scenes` again. Not independently verified either.

## 1. What was built

| # | Deliverable | Where |
|---|---|---|
| 1 | Requirements: stakeholders, questions, 33 functional and 12 non-functional requirements, user stories, 30 acceptance criteria, scope, risks | `docs/iee505/REQUIREMENTS.md` |
| 2 | Data model: ER diagram (Mermaid source and rendered images) and data dictionary | `docs/iee505/DATA_MODEL.md`, `er_diagram.mmd`, `er_diagram.svg`, `er_diagram.png` |
| 3 | Database: nine PostgreSQL migrations for schema `cei`, a seed whose rows are all labelled synthetic, a migration runner and a local cluster script | `db/migrations/`, `db/seeds/synthetic_seed.sql`, `src/estuary_intelligence/pg/migrate.py`, `scripts/pg_local.sh` |
| 4 | External API access: Planet, Sentinel-2 STAC, NOAA CO-OPS, USGS, NDBC, NCEI, OISST, CMOP; mapping into the model | `docs/iee505/API_ACCESS.md` |
| 5 | Ingestion: a PostgreSQL store the existing parsers write to unchanged, a scene-record loader, a bounded copy from the existing SQLite store | `src/estuary_intelligence/pg/store.py`, `scenes.py`, `cli.py` |
| 6 | Read layer: query module, read-only JSON API, validation command | `src/estuary_intelligence/pg/query.py`, `api.py`, `validate.py`; `docs/iee505/API_REFERENCE.md` |
| 7 | Tests and recorded results | `tests/pg/`, `tests/ingest/test_fetcher_redaction.py`; `docs/iee505/TEST_RESULTS.md` |
| 8 | Validation checklist and traceability matrix | `docs/iee505/VALIDATION_CHECKLIST.md`, `docs/iee505/TRACEABILITY.md` |
| 9 | Architecture, setup README, report draft | `docs/iee505/ARCHITECTURE.md` (+ `architecture.mmd/.svg/.png`), `docs/iee505/README.md`, `docs/iee505/REPORT_DRAFT.md` |
| 10 | This handoff, the status log and the independent verifier's report | `docs/iee505/HANDOFF.md`, `STATUS.md`, `VERIFICATION.md` |

The work was done inside the existing repository rather than a new folder, because the
repository already held tested parsers, 16 registered sources and a SQLite store
(`src/estuary_intelligence/ingest/`). The SQLite store still works and is the documented fallback.

Changes to pre-existing code are limited to credential redaction in error text
(`ingest/core.py`, `ingest/cli.py`, `insitu.py`), an optional `pg` dependency group in
`pyproject.toml`, and corrections to stale statements in `README.md` and `docs/NEXT_STEPS.md`.

## 2. What was verified, and by whom

Run by the lead at commit `47095eb` (commands and full output in `TEST_RESULTS.md`):

| Command | Result |
|---|---|
| `.venv/bin/python -m pytest -q` | 1049 passed, 14 skipped |
| `python -m estuary_intelligence.pg migrate` (twice, empty database) | 6 applied, then nothing to do |
| `python -m estuary_intelligence.pg migrate --seed` | seed loaded |
| `python -m estuary_intelligence.pg load-scenes` (twice) | 25 record files read, 25 scenes loaded, 0 rejected, both times |
| `python -m estuary_intelligence.pg copy-sqlite … --source noaa_coops --source usgs_waterdata --start 2026-10-18 --end 2026-10-24` (twice) | 20,860 observations and 27 raw-file rows on the first run; 0 new on the second |
| `python -m estuary_intelligence.pg validate --records-dir results/first_scenes` | 17 checks passed, exit 0 |
| `python -m estuary_intelligence.pg serve` then `curl` | `/scenes` 200; `/scenes?end=9999-12-31` 400; `POST /scenes` 405; `/health` reports 6 migrations |

The baseline before this work was 488 passed, 13 skipped at `1df29c7`.

Run by an independent verifier on a fresh clone at the earlier commit `c80ee9f`, with its own
database (`VERIFICATION.md`): the documented numbers reproduced; the README path and the test suite
passed with non-loopback network denied; no blocker; 7 should-fix and 9 minor defects.

Disposition of the verifier's defects (fixed at `47095eb`; **these fixes have not been independently
re-verified**):

| Defect | Disposition |
|---|---|
| S-1 stale test count in three documents | Fixed: the documents point to `TEST_RESULTS.md` |
| S-2 results recorded at the wrong commit | Fixed: regenerated at `47095eb`; the generator refuses a changed tree |
| S-3 API returned 500 for out-of-range input | Fixed, with tests in `tests/pg/test_api_contract.py` |
| S-4 read-only guarantee did not cover TRUNCATE | Fixed by migration `0006` and corrected wording; tests in `tests/pg/test_schema_constraints.py` |
| S-5 this file was referenced but missing | Fixed by this file |
| S-6 README omitted `CEI_TEST_DATABASE_URL` for a non-default port | Fixed |
| S-7 architecture document listed a fixed gap as open | Fixed |
| M-1, M-2, M-3, M-4, M-5, M-7, M-8 | Fixed |
| M-6 no automated guard against a stated relationship between features and conditions | Open: a text scan cannot detect it; manual review remains necessary |
| M-9 two statements rest on the owner's word | Open: labelled as the owner's statement in `REPORT_DRAFT.md` and `REQUIREMENTS.md` |

## 3. What is not done and not verified

- **No real PlanetScope scene has been processed.** The Planet path has only run against the
  synthetic session. No Planet key was present, no Planet request was made, and nothing was downloaded.
- **Scene features are unvalidated reflectance proxies.** The 30 Sentinel-2 records are real, manual
  review is pending on all of them, and no analysis result, pattern or finding is claimed anywhere.
- **Live provider ingest into PostgreSQL has run only once, by hand**, on 2026-12-26: all 16 sources
  (`TRACEABILITY.md`, note 1). The automated tests use recorded responses, for NOAA CO-OPS and USGS only.
- **Supabase is untested.** No project was created or connected. The migrations were run on local
  PostgreSQL 17.12 only; PostgreSQL 15 and 16 were not tried; the guarded grants for the `anon` and
  `authenticated` roles have run only in a local test that creates those roles.
- **Docker is not installed**, so there is no container path.
- **The full SQLite store was copied once, on 2026-12-26**, into a throwaway local database (7,344,345
  rows, 10 minutes 20 seconds; `ARCHITECTURE.md` §10). No lasting PostgreSQL database holds it, and
  load from many users is unmeasured.
- **Performance of the scene routes** was timed on 34 scenes only (30 real, 4 synthetic).
- **The API is local**: one thread per request, unauthenticated, no rate limit.
- **Provider statements** in `API_ACCESS.md` that could not be confirmed from official pages are
  marked "not verified" there; the verifier did not re-fetch the cited pages.
- **The offline run did not block DNS**, and was done at `c80ee9f`, not at the final commit.

## 4. Decisions needed from the owner

1. **SATURN-02 salinity bounds.** Decided: the owner asked for the gap to be closed, and migration
   `0007` does it (`DATA_MODEL.md` §4.1). An existing database needs `pg migrate` once.
2. **Planet.** Whether to run one real PlanetScope scene (uses quota; licensed, noncommercial terms).
   The account's quota, expiry, download and publication terms are not recorded in the repository.
3. **Supabase.** Whether a hosted project is wanted for the submission.
4. **Season rule.** Meteorological seasons on the Pacific local date are used as a calendar
   convention. A hydrological or fishery definition would be one more function.
5. **Synthetic rows in the API.** Hidden unless `include_synthetic=true`; reversible.
6. **Manual review vocabulary.** `pending`, `accepted`, `rejected` are proposed; the code has only
   ever written `pending`.
7. **Raw-file rows on re-fetch.** A second fetch appends a raw-file row by design, as in the SQLite
   store; the idempotency test treats those as run rows.
8. **Root `README.md` lines 100 and 110–112** (pre-existing, unchanged here) use wording that the
   claim scan for `docs/iee505/` would flag. Reword or leave.
9. **Existing daily job.** Fixed on 2026-12-25 (`fix/daily-job`): the script assigned to `status`, which
   zsh reserves, so it stopped before the dashboard rebuild. Confirmed by a real run started through launchd.
10. **Report draft placeholders**: course section, rubric and format, AI-assistance statement,
    literature citations, author details.

## 5. Questions for the faculty client (via the owner; nobody was contacted)

1. Is there a rubric, required report format, diagram notation, or minimum number of tables or endpoints?
2. Is a locally run database and API acceptable, or is a hosted instance expected?

## 6. How to reproduce

Follow `docs/iee505/README.md`. In short: create the venv and install with the `pg` extra,
`scripts/pg_local.sh start`, export `CEI_DATABASE_URL` from `scripts/pg_local.sh url`, then
`python -m estuary_intelligence.pg migrate`, `migrate --seed`, `load-scenes`, `validate`, `serve`,
and `python -m pytest -q`.

## 7. SHA-256 of the deliverables as merged on 2026-12-22 (`dac466d`)

A record of that commit, not of the current tree: later changes are in `git log`. Computed with
`shasum -a 256` in the working tree that this file was committed from. This file
cannot contain its own hash; take it from `git` (`git rev-parse HEAD:docs/iee505/HANDOFF.md` gives
the blob id) or run `shasum -a 256 docs/iee505/HANDOFF.md`.

```text
b6c5a54439c8c550d02a15a419e1491d11b2d5d794ab51e5d42090e656d3ada3  db/migrations/0001_core_ingest.sql
1e5ad517428245afdc7febd3c2cbb6678326353d19b3bcbf2d08803b4985e066  db/migrations/0002_seed_vocabulary.sql
197e246d2bbd8e065638dea92627562372b55f3949b3164a30a388b48e99a818  db/migrations/0003_scenes.sql
ddd4a7beeb3dc52aef87d780f2aecd698da195b329fc951c1bcd07c59355b791  db/migrations/0004_views_functions.sql
8eb310d3226cafeb9b655bd799a71bc7db8e0f03adf2fbc42980acc82e00596b  db/migrations/0005_row_level_security.sql
c2b78b4dcb75e90cc4fb70ccbf766c441807748cd3a23646e46a90305b423933  db/migrations/0006_revoke_truncate_and_sqlite_copy_mode.sql
0ae513266ae52282d58113997c1bf98cc8497c8de02f6c0f4967f7c899b1503e  db/migrations/0007_dataset_screening_ranges.sql
10ce14225305dda0207ca7361f96ada70153e6f7e224a26b1d6c31b95053c08a  db/seeds/synthetic_seed.sql
625973e63b17b56f156bb7d0c21bed16b07fa4a0d387c855363109bdfaf90430  docs/iee505/API_ACCESS.md
4087a4e6198c48add888b66fcf86d8b41463ae478673e042e8744bea1fd8206f  docs/iee505/API_REFERENCE.md
508b2109ba62886268f9bc57c00fb22034ad9fa36551b66262267ed4215e8221  docs/iee505/ARCHITECTURE.md
1889170fd3c326d75ce7e7d780ef7acd9551ca6b01e35573e4aa7dee604d30f9  docs/iee505/architecture.mmd
af021d275f7418e0a577c38381a7c69d4cf3c4b6cd2397d2de69beeb18d2dfd9  docs/iee505/architecture.png
cc916cd4da39e67159a9ef8996db9b9b3f9d9755d25fc3abbe08fb2422afbfe3  docs/iee505/architecture.svg
4ee9e6b49ca8c152aa730eac6b53c8c0427c243fd3eb386c9d3227eaf7b0e664  docs/iee505/DATA_MODEL.md
da6fa45357aa78cda871f60267cd92dcb0af97ae335a8a5d6e172be0c4d61fbf  docs/iee505/er_diagram.mmd
e82b4de5c236e98483249e76a8511b0c25cd4406b24d1bc01611c5bdd2831104  docs/iee505/er_diagram.png
699d16ae74e5f70fb5d5fabf696fde298fd1ae326776240114eab1513d7da7b8  docs/iee505/er_diagram.svg
b0be84557fb6fc66f6beff517dbedddf2e9286dee72d959edcb55cdee6c3c69a  docs/iee505/README.md
60fec2e23cab53fa83b72cc7ed1dddb946e35d603af9ab4670f511689fefdff3  docs/iee505/REPORT_DRAFT.md
d77f10e6108f9a6e517c500177d60ed644872b345233a5239bcd82ea2ee0f0d8  docs/iee505/REQUIREMENTS.md
fe58f308ff7c322eab3c8585e9fe5a9cc5811fff498b5a7a6bd1e538249d0cd7  docs/iee505/STATUS.md
da876027b79d109990572bad9cb71c96ffe0169dc13fd09f8bd9106a4564439f  docs/iee505/TEST_RESULTS.md
340987cc0a28992ff885cf7544ba75be016c6c8ba2a3fe49df22eb8c51b98d18  docs/iee505/TRACEABILITY.md
7e5b764ef688b62ee5f228ceadfba9bca68bbbd2777d4a5a8c256fd2f6c8390e  docs/iee505/VALIDATION_CHECKLIST.md
292d42127e4d7c3d7ed32ff58746a166af8757dc34b9901c492bb137c927eae2  docs/iee505/VERIFICATION.md
40da808cba29e52c50ac0861d633ea8036c32c2d46f916f62ed6f02a581e8030  docs/NEXT_STEPS.md
e9b939f92e098e3193f4f28d373e3071178b31810ff4382ccdf85a47852a116c  pyproject.toml
52eb438417b008414092f1e75da9d6a76f96fe8312db1e7b53a4fe55a51fea89  README.md
545698348b40d58596df235bb8ed5a0632b902d5ea232757fac10bd8f19ce47d  scripts/iee505_test_results.py
3067325376c49b7834a5d1c0aa422befb77eae23ef7aa70bc4393264fce70aa1  scripts/pg_local.sh
b363834034840434bf7499c1cc01cdfec84adc429885dcd1b21e6497067aa7f3  src/estuary_intelligence/ingest/cli.py
9b4b9e9793de1cd5b440244c7fb61eed1b28aa8979c50e598b0817130c27d78b  src/estuary_intelligence/ingest/core.py
0d78cace9016596a207ebabe1cee373c45a6d07702d4c82240b9f3b1252c073c  src/estuary_intelligence/insitu.py
9700ef5702fc4292fbbae850d22b288ee82ae9b2564a59be096b492a03fcb22f  src/estuary_intelligence/pg/__init__.py
13a1a5b340cdcfc1902b62be90e508c7c71886000d5bf087e7854aadf09fb35e  src/estuary_intelligence/pg/__main__.py
13241550aab2b2cb567b6a7c5ad4a259671adc5716025741fe0fd94ac935a030  src/estuary_intelligence/pg/api.py
226beea8bd9105de5ff6125b7f6a9c5e93dbff2293f3a0ecb9c5bc792f9e795f  src/estuary_intelligence/pg/cli.py
17f0bb668e74b2712bc789bed2db0f804cfdbf0d81bf7fd0a74880f85671aa7c  src/estuary_intelligence/pg/migrate.py
901bd1d362d1a23da7c203830c773dcbf9f9a58116fecbddd7a9d9322790f449  src/estuary_intelligence/pg/query.py
0a8837a9687c891028e19104ce4f00586cabe3e104d6feaa6fdd7b2913a3cb74  src/estuary_intelligence/pg/scenes.py
1c46704db051793a7b184e5a7ea072623187e956267dd6780f9463f99da93d22  src/estuary_intelligence/pg/store.py
3900a5f9cb7fc28b8c138388e0175efdb5c3d8666a85e12a4bd934ba76d90306  src/estuary_intelligence/pg/validate.py
ab97943a8e275044ff34b5b0981073b443d18abc8f757e1dffedc09c0bb9a5b2  tests/ingest/test_fetcher_redaction.py
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  tests/pg/__init__.py
7bdc0e5bfdba8032f826d935e9bae7853097ee422b743e2aadbee8c9fd7e2d07  tests/pg/_readlayer_fixtures.py
86ef5b0bf3a181e2ba971819956ffcd5b0d45da631b00b1ded985a14ebc583d7  tests/pg/conftest.py
7bb5289c1953600e6863c3cba0da169772c14924b82ebcc2ca529d79f2c69fa6  tests/pg/test_api_contract.py
d46f5466bd444e1568ac48f22320388fefb311fc2c81234a476aa755355a1da8  tests/pg/test_copy_lineage.py
ac5b7f4f7133206138f6c5b4cef0928375054f4fdc8e41f9cf0efbf68f42a217  tests/pg/test_query.py
2b5349281c135d9923f62ffc6f26b6c17a8cc3bf68cc615bd646ab0d3fde5baa  tests/pg/test_repo_hygiene.py
149630fff253acbb53169abb2cceebd9edb30692a8fae377cc2c2008e466cdb2  tests/pg/test_results_script.py
807c86d898187188fe555c057b9e70a7a2f2c5551459a100536bb2a46c3a5903  tests/pg/test_scene_loader.py
9fb0cc1c797600d6eb4ced930e9af3825ce5ec4d63182d8436e2e5c8e90f177d  tests/pg/test_schema_constraints.py
c558887feb6a94fd17ceb38e0372ef7a23bb16495d17cb35fb42a50650e60c2e  tests/pg/test_seed_and_end_to_end.py
138081bbf621287ad3429266a36b54f1cff08d1c34619fb0c03efc95c47a0b66  tests/pg/test_store.py
9416a2db43ba13a5326a046f041d551cc585d36390e989e6cc9e5b9c08e70ae7  tests/pg/test_validate.py
```
