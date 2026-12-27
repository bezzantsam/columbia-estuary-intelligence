> **Working paper:** the build log of the first version, 2026-12-22. It is kept as a record and not updated: its counts, file names and paths are those of its date. Start at `docs/iee505/README.md`.

# STATUS — IEE 505 information-system build

Branch: `feature/iee505-information-system` (worktree `Developer/workspaces/cei-iee505`), based on `origin/feature/dashboard` at `1df29c7`. Pushed to GitHub on 2026-12-22 with the owner's approval. The owner then asked for the merge: `feature/dashboard` first, then this branch, each by pull request into `main` (GitHub holds the merge record).

## Decisions (principal)
- Build inside the existing repo `columbia-estuary-intelligence`; no parallel codebase. Reason: it already has tested parsers, 16 ingestion sources and a SQLite store.
- Base is `feature/dashboard`, not `main`: it holds the 25 real Sentinel-2 scene records and is a strict superset of `main`. Consequence: this branch can only merge after `feature/dashboard` does.
- PostgreSQL 17 (local Homebrew cluster in `.pgdata/`, port 55432) is the primary database. Docker is not installed. SQLite stays as the existing store and documented fallback.
- No PostGIS locally, so geometry is stored as GeoJSON (`jsonb`) plus bounding-box numerics.
- Layout: docs in `docs/iee505/`, SQL in `db/`, code in `src/estuary_intelligence/pg/`, tests in `tests/pg/`.

## Checkpoints
- [x] Discovery (scout report received 2026-12-22)
- [x] Worktree, venv, baseline: `.venv/bin/python -m pytest -q` -> 488 passed, 13 skipped
- [x] Wave 1: requirements, data model + migrations, API access (commit `9292c1b`)
- [x] Wave 2: PostgreSQL store, scene loader, query module, read API, validation command (commit `84eca6f`)
- [x] Wave 3: schema / end-to-end / hygiene tests, traceability, checklist, architecture, README, report draft
- [x] Integration fixes by the lead: credential redaction in fetch, SQLite run errors and the scene-time station reader; validator synthetic-label rule aligned with the schema; raw-file lineage in `copy-sqlite`
- [x] Independent verification on a fresh clone at `c80ee9f`: no blocker, 7 should-fix and 9 minor defects (`VERIFICATION.md`)
- [x] Fixes for the verifier's findings: migration `0006`, API input limits, documentation corrections (not independently re-verified)
- [x] HANDOFF with hashes (`HANDOFF.md`)
- [x] Pre-merge: took in `feature/dashboard` at `30e17ee` (30 scene records, was 25); tests now count the record files instead of expecting 25
- [x] Merged into `main` (pull requests 10 and 11)
- [x] Migration `0007` on `feature/pg-dataset-screening-ranges`: SATURN-02 salinity bounds in the PostgreSQL screen, same flags as SQLite

## Not done (see HANDOFF.md when written)
- No real PlanetScope scene processed; the Planet path has only run on synthetic data.
- Live provider ingest had not been run into PostgreSQL (offline fixtures only). Done once by hand on 2026-12-26: `TRACEABILITY.md`, note 1.
- No Supabase project connected.
- Scene features are unvalidated reflectance proxies; no finding is claimed.
