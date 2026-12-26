# Durable data store

The ingestion store (`data/processed/cei.sqlite`) is git-ignored and workflow artifacts expire
after 14 days. There are two durable copies, both kept as GitHub Release files:

- **Public, a small sample:** the rolling pre-release
  [`data-store`](https://github.com/bezzantsam/columbia-estuary-intelligence/releases/tag/data-store)
  of this repository, filled by the backfill workflow. Most of this page is about it.
- **Private, everything:** a weekly backup of the full store and all raw files from the Mac that
  runs the daily update. See [Weekly private backup](#weekly-private-backup).

Why release assets: free, no new account or secret (the workflow's own `GITHUB_TOKEN` with
`contents: write`), up to 2 GiB per file, no stated total or bandwidth cap, and downloadable
with `gh` or a plain URL. The repository is public, so the release is public.

**Not every source may be republished.** Anyone can read the agencies' pages, but two agencies
limit passing their documents on:

- **WDFW** allows it only for non-commercial use, and each copy must carry a set notice
  ([privacy notice, section H](https://wdfw.wa.gov/privacy), read on 2026-12-26).
- **ODFW** pages say "All rights reserved".

So the raw files of every WDFW and ODFW source are left out of the public release and of the
public workflow artifacts. A source counts as one of theirs if its id or title names the agency,
so a new one is left out without being listed anywhere. `raw-info.json`, and `raw_archive` in the
manifest, list what was withheld and why. The capture workflow (`capture.yml`) commits what it
saves to a public branch, so `scripts/ci_capture.py` refuses these agencies' jobs and web
addresses when it runs on GitHub; capture their files on your own machine and keep them out of git.
This covers the code from 2026-12-26 on. It does not remove files that older branches, artifacts
or test fixtures already hold.

This covers the agencies' files. The store holds numbers read out of those files, and whether the
same limits cover the numbers has **not been settled**. The public store has none of them today
(it holds NOAA, NDBC and USGS rows only, see below), but a workflow run with `all`, or with a WDFW
or ODFW source, would add them. Do not start such a run before the owner has decided. The small
test store that `live-ingest.yml` keeps as a public artifact for 14 days does hold some.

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
The raw files of WDFW and ODFW are not in the public release either (see above).

**Raw responses.** They are shipped, but separately and per run: each run uploads only what it
fetched, as its own asset, so the store asset stays small and nothing has to be re-downloaded
to add to it. `pack-raw` only takes folders under `data/raw` named after a registered source
(so `data/raw/bathymetry` and anything else is left out), leaves out WDFW and ODFW files unless
`--include-restricted` is given (for private storage only), skips `.tif`, `.tiff`, `.jp2`, `.zip`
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

## Weekly private backup

The full store and all raw files exist on one Mac. `scripts/offsite_backup.py` copies them to the
private repository `bezzantsam/columbia-estuary-data`, one release per backup, named
`store-YYYY-MM-DD` (UTC date). `scripts/daily_update.sh` runs it every day after the dashboard; it
does something only when the newest backup is at least 7 days old. Each backup holds
`cei-store.sqlite.zst`, `store-manifest.json`, `raw-<date>-full.tar.zst` and `raw-info.json`. WDFW
and ODFW files are included, which is why the repository must stay private.

```bash
python scripts/offsite_backup.py           # back up if one is due
python scripts/offsite_backup.py --now     # back up today anyway (one backup per day at most)
python scripts/offsite_backup.py --check   # prove the newest backup can be restored
```

What it does, in order:

1. Asks GitHub whether the repository is private, and stops if the answer is anything else.
2. Checks the free disk space. It needs room for a temporary copy, about 4.4 GB at the current
   size, and prints the number.
3. Packs a snapshot of the store, then the raw files, so every row's raw file is in the archive
   even if an ingest is running. It stops if any source or table has fewer rows than in the newest
   backup. If rows were removed on purpose, run it once by hand with `--allow-shrink`. Raw folders
   that were not packed, or that hold fewer files than in the newest backup, are named in the
   output but do not stop it.
4. Uploads to an unpublished draft named `incomplete-store-...`, then compares the size and
   SHA-256 that GitHub reports for each file with the files on the Mac.
5. Only if all of them match, gives the draft its real name and publishes it.

The temporary copy is deleted when the backup is done, when it fails and when it is stopped
normally. A forced stop (`kill -9`) or a power cut leaves it behind: a folder of up to about 4 GB
named `cei-offsite-backup-...` or `cei-offsite-check-...` in the temporary folder (`$TMPDIR`, or
`/tmp`). It can be deleted by hand; the next backup does not need it and does not mention it.

A failure is one line starting with `[fail]` in the day's log (`outputs/logs/update_*.log`) and
makes the daily run end with an error, but does not stop the ingest or the dashboard. The next
daily run tries again.

**When something fails, the Mac shows one notification** at the end of the daily run, for example
"1 source failed: erddap_oisst. Dashboard rebuilt. Backup not due." The same sentence is the last
line of the log. It needs notifications to be allowed for Script Editor (System Settings >
Notifications), because macOS shows them under that name. There is no notification if the run
never starts or is stopped halfway, so look at the date of the newest release now and then.

**Sleep.** A backup takes about 15 minutes. `daily_update.sh` asks macOS not to go to sleep for
lack of use while it runs (`caffeinate -i`), and the request ends with the script. It does not
cover a closed lid, a low battery, or a Mac that was already asleep at 06:15 and only woke briefly
for the job: macOS ignores the request then, and the run continues when somebody wakes the Mac. A
backup that is cut off this way is not published and is tried again the next day.

The script never deletes anything on GitHub. A failed upload leaves its draft behind; it is not a
backup, does not get in the way, and can be deleted by hand on the repository's Releases page. Old
backups are kept until somebody deletes them.

`--check` downloads the newest backup to a temporary folder, compares it with what GitHub reports,
restores the store with the same checks as below, counts the raw files in the archive and prints
the row counts. It does not touch the real store. Run it after the first backup and every month
or so: matching checksums prove the upload, but only a restore proves the backup.

### Restore from the private backup

`gh` must be signed in to an account that can read the private repository.

```bash
gh release list -R bezzantsam/columbia-estuary-data      # find the newest store-YYYY-MM-DD
gh release download store-2026-12-25 -R bezzantsam/columbia-estuary-data -D restore
python scripts/store_release.py restore --archive restore/cei-store.sqlite.zst --manifest restore/store-manifest.json --store data/processed/cei.sqlite
tar --zstd -xf restore/raw-20261225-full.tar.zst -C data # puts the raw files back under data/raw
```

`restore` refuses to replace an existing store; move the old one away first, or pass `--force`.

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
guard, the raw archive's folder allowlist and size bound, and that WDFW and ODFW files are withheld.

`tests/test_offsite_backup.py` (offline, against a stand-in for `gh`): the weekly backup and its
check, including a public repository, wrong checksums, failed uploads, drafts left behind, a store
that lost rows, too little disk space and being stopped halfway. `tests/test_daily_update_script.py`:
the daily job runs the backup last, reports a failure in one notification and keeps the Mac awake
only while it runs. `tests/ingest/test_ci_capture.py`: the capture script refuses WDFW and ODFW on
a GitHub runner.
