# Durable data store

The ingestion store (`data/processed/cei.sqlite`) is git-ignored and workflow artifacts expire
after 14 days. Its durable copy lives as **GitHub Release assets on this repository**, under the
rolling pre-release tag [`data-store`](https://github.com/bezzantsam/columbia-estuary-intelligence/releases/tag/data-store).

Why release assets: free, no new account or secret (the workflow's own `GITHUB_TOKEN` with
`contents: write`), up to 2 GiB per file, no stated total or bandwidth cap, and downloadable
with `gh` or a plain URL. The repository is public, so the release is public. That is
acceptable because every ingested source is a public agency dataset.

## What is in it

| asset | what it is |
|---|---|
| `cei-store.sqlite.zst` | the whole SQLite store, zstd-compressed (replaced on every run) |
| `store-manifest.json` | describes the asset above (replaced on every run) |
| `store-manifest-<UTC stamp>-run<id>.json` | a dated copy of each run's manifest, kept, so the history of row counts survives |
| `raw-<UTC stamp>-run<id>.tar.zst` | the raw provider responses fetched by that one run, kept |

The manifest records: UTC build time, git commit of the code, schema version, compressed and
uncompressed size and SHA-256, rows per table with first and last timestamp, rows per source
with stations, variables, first and last observation time, the request that ran (`run`), and
the build time, checksum and row count of the store it was built on (`previous`).

**In the store:** standardized observations from the registered pipelines
(`docs/SOURCE_INVENTORY.md`), station metadata, run lineage, the list of raw files with their
SHA-256 and source URL, and the bathymetry catalog (survey and tile listings, not the files).

**Not in it, ever:** satellite imagery or anything derived from it, Planet or other licensed
files, anything from `captures/`, downloaded bathymetry survey files, API keys. The values are
public agency observations as ingested, many provisional. They are **not a research result**.

**Raw responses.** They are shipped, but separately and per run: each run uploads only what it
fetched, as its own asset, so the store asset stays small and nothing has to be re-downloaded
to add to it. `pack-raw` only takes folders under `data/raw` named after a registered source
(so `data/raw/bathymetry` and anything else is left out), skips `.tif`, `.tiff`, `.jp2`, `.zip`
and `.sqlite` files, and skips the whole archive if the run's raw files exceed 1 GiB
uncompressed (the manifest then says `"status": "skipped_too_large"`). A skipped raw archive
loses nothing from the store: each stored row keeps the SHA-256 of the response it came from
and `raw_files` keeps the URL and parameters, so the response can be fetched again.

## Restore it locally (two commands)

```bash
gh release download data-store -R bezzantsam/columbia-estuary-intelligence -D dist -p 'cei-store.sqlite.*' -p store-manifest.json
python scripts/store_release.py restore --archive dist/cei-store.sqlite.zst --manifest dist/store-manifest.json --store data/processed/cei.sqlite
```

`restore` checks the archive's SHA-256 and size against the manifest before writing anything,
decompresses next to the target, checks the result (size, SHA-256, `PRAGMA integrity_check`,
row counts per table) and only then moves it into place. It refuses to overwrite an existing
store unless `--force`; a failed restore leaves an existing store untouched. zstd archives need
the `zstd` command (`brew install zstd`, `apt-get install zstd`).

## Run a backfill

Actions > **Store backfill (durable data store)** > Run workflow, or:

```bash
gh workflow run store-backfill.yml -f sources="noaa_coops usgs_waterdata ndbc" -f start=2026-01-01 -f end=2026-03-31
```

`sources` is a space-separated list of source ids or `all`. The run downloads and verifies the
current store, backfills the window through `python -m estuary_intelligence.ingest backfill`,
packs, and uploads. Re-running a window is safe: rows are keyed and replaced, never duplicated.

Rules the workflow follows so data is never lost:

- One run at a time (`concurrency: data-store-release`). Start runs one after another: GitHub
  keeps only one waiting run per group.
- If the release cannot be read for any reason other than "it does not exist yet", the run
  stops. If the store fails verification on restore, the run stops. Nothing is uploaded.
- `pack` refuses to produce a store in which any source or table has fewer rows than the
  manifest of the store it was built on (override by hand with `--allow-shrink`).
- Upload order is dated manifest, raw archive, store, rolling manifest; then the release is
  read back and compared. If a run dies between the last two uploads, the next restore
  matches the store against the dated manifests instead.
- If some sources fail, the windows that did complete are still published and the job then
  ends red. Re-run the same window to fill the rest.

A job can run for at most about 5.5 hours here (GitHub's limit is 6). For long histories, run
several windows (for example a year at a time for the 6-minute and 5-minute sources).

To do the same by hand on any machine: restore (above), run the backfill, then
`python scripts/store_release.py pack --store data/processed/cei.sqlite --out dist --previous-manifest dist/store-manifest.json`
and `gh release upload data-store dist/cei-store.sqlite.zst dist/store-manifest.json --clobber`
(use a fresh `--out` folder if `dist` still holds the downloaded copy).

## Size limits and the plan near 2 GiB

- One release asset must be under 2 GiB. A release can hold 1000 assets.
- `pack` fails if the compressed store reaches 2 GiB and writes a warning into the manifest
  (shown in the run summary) from 75% of that, about 1.5 GiB.
- The workflow warns once the release holds more than 800 assets. Each run adds two (a dated
  manifest and a raw archive).

Plan when a warning appears, in this order:

1. **Asset count:** move old `raw-*` archives and dated manifests to a second release
   (`data-store-archive-<year>`). Nothing depends on them being in the rolling release.
2. **Store size:** split `observations` by year into one asset per year
   (`cei-store-<year>.sqlite.zst`) plus a small core file (stations, runs, catalog), each with
   its own manifest entry; restore then takes the years asked for. The high-rate sources
   (`noaa_coops`, `usgs_waterdata`, `ndbc`, `cmop_saturn`) are what grows.
3. If one year of one source ever nears the limit, move that source to its own asset.

The raw archive is already outside the store, so it does not count toward the store's size.

## Recovery

- **Restore fails with a checksum mismatch in the workflow.** The store asset and every
  manifest disagree. Download the assets, find which dated manifest matches
  (`shasum -a 256 cei-store.sqlite.zst`), and upload that manifest as `store-manifest.json`.
  If none matches, the asset is damaged: rebuild from the most recent workflow artifact or by
  re-running the backfills (dated manifests list every window that ran, under `run`).
- **Store asset present but no `store-manifest.json`.** The workflow refuses to run. Upload the
  matching dated manifest as `store-manifest.json`.
- **Starting over on purpose.** Delete the `cei-store.sqlite.*` and `store-manifest.json`
  assets by hand; the next run starts an empty store.

## Proven live (2026-12-21)

Two runs on GitHub-hosted runners, the second restoring the first run's store from the
release and adding to it. Rows are observation rows in the store after each run.

| source | after run 1 (window 2026-12-06..12) | after run 2 (adds 2026-12-13..19) |
|---|---:|---:|
| noaa_coops | 11,760 | 23,520 |
| usgs_waterdata | 9,100 | 18,198 |
| ndbc | 11,992 | 24,010 |
| total | 32,852 | 65,728 |

Run 1: Actions run 50853946377, store 705,077 bytes compressed. Run 2: Actions run
50854334537, store 1,397,395 bytes compressed (30,134,272 uncompressed); its manifest's
`previous` block names run 1's archive checksum. The published asset was then downloaded and
restored on a separate machine: checksums matched the manifest, integrity check `ok`, and the
rows before 2026-12-13 equal run 1's counts exactly (11,760 / 9,100 / 11,992).

At roughly 0.7 MB compressed per week for these three sources, a year is about 36 MB and
twenty years about 0.7 GB, so the 2 GiB limit is far off for them; the other sources are small.

## Tests

`tests/ingest/test_store_release.py` (offline): round trip, checksum mismatch refused, overwrite
refused, a failed forced restore keeps the existing store, manifest row counts, the row-loss
guard, and the raw archive's folder allowlist and size bound.
