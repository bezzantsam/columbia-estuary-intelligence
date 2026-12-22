# STATUS — IEE 505 information-system build

Branch: `feature/iee505-information-system` (worktree `Developer/workspaces/cei-iee505`), based on `origin/feature/dashboard` at `1df29c7`. Nothing pushed.

## Decisions (principal)
- Build inside the existing repo `columbia-estuary-intelligence`; no parallel codebase. Reason: it already has tested parsers, 16 ingestion sources and a SQLite store.
- Base is `feature/dashboard`, not `main`: it holds the 25 real Sentinel-2 scene records and is a strict superset of `main`. Consequence: this branch can only merge after `feature/dashboard` does.
- PostgreSQL 17 (local Homebrew cluster in `.pgdata/`, port 55432) is the primary database. Docker is not installed. SQLite stays as the existing store and documented fallback.
- No PostGIS locally, so geometry is stored as GeoJSON (`jsonb`) plus bounding-box numerics.
- Layout: docs in `docs/iee505/`, SQL in `db/`, code in `src/estuary_intelligence/pg/`, tests in `tests/pg/`.

## Checkpoints
- [x] Discovery (scout report received 2026-12-22)
- [x] Worktree, venv, baseline: `.venv/bin/python -m pytest -q` -> 488 passed, 13 skipped
- [ ] Wave 1: requirements, data model + migrations, API access
- [ ] Wave 2: ingestion store + scene loader, query/API layer
- [ ] Wave 3: tests, docs
- [ ] Independent verification
- [ ] HANDOFF with hashes
