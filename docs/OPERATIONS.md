# Columbia Estuary Intelligence operations

## What runs

The GitHub Actions workflow `Columbia estuary public-data operations` runs daily and can be started manually. For the prior 28 completed UTC days it:

1. Queries Sentinel-2 and Landsat public STAC catalogs for the configured pilot AOI.
2. Retrieves the NOAA/USGS station feeds already configured in the pilot.
3. Retrieves NOAA CO-OPS water level at Cape Disappointment (9440581), inside the AOI.
4. Matches catalog overpass times to nearby station observations and records coverage, gaps, source metadata, and errors.
5. Uploads a dated JSON snapshot as a 90-day Actions artifact.

The runner uses public metadata and observations. It does not use Planet credentials, download imagery, run optical feature extraction, write to Supabase, or forecast fish. A scene match is a time join, not evidence that a station measures the satellite pixel.

## After a merge, update the Mac

The daily job on the owner's Mac runs from the project folder there. A merge on GitHub changes nothing
until that folder is updated:

1. In the project folder: `git switch main && git pull --ff-only`. The scheduled job starts the script
   in this folder, so it does not need to be installed again.
2. Allow notifications for Script Editor (System Settings > Notifications), or a failure stays silent.
3. When `results/first_scenes` or the plume code changed, rebuild the plume page and its video, which
   the daily job does not do:

   ```bash
   PYTHONPATH=src .venv/bin/python -m estuary_intelligence.plume_view --video outputs/plume/plume.mp4
   ```

   After a review the page does not need this: `/app/plume` asks the API for the reviews. The video does,
   if a rejected image is to disappear from it.
4. For the database, the API and its page: `scripts/cei start`. It updates the database structure, loads the
   scenes and the new readings, and starts the API again if the code changed. It installs Python packages
   only the first time, so when `requirements.txt` or `pyproject.toml` changed, run this before it:

   ```bash
   .venv/bin/python -m pip install -e ".[pg,pdf]" -r requirements.txt
   ```

The newest `outputs/logs/update_*.log` shows that the new version ran: its last line speaks of the
backup, which the old version did not have.

## Read a run

Open the repository's **Actions** tab, choose **Columbia estuary public-data operations**, and open the latest run. Download its `cei-public-data-<run id>` artifact. The JSON includes:

- `status`: `ok` or `partial`; `partial` means one or more public station feeds failed or returned an error.
- `catalog_complete`: whether both public catalog searches completed without pagination/provider errors. An incomplete catalog makes the job fail after preserving its output artifact.
- `scenes`: public scene metadata and AOI overlap, not processed pixels.
- `station_join` and `cape_disappointment_local_tide`: nearest observation and time offset for each scene, plus station coverage and missing-data summaries.
- `feed_errors`: which feed calls failed.
- `optical_processing.status`: always `not_run` in this operations workflow.

An empty scene list is a valid observation for the date window if both catalogs completed. Do not treat it as evidence that no plume was present.

## Run locally

From the repository root:

```bash
python -m pip install "requests>=2.31,<3"
PYTHONPATH=src python -m estuary_intelligence.ops_run \
  --start 2026-11-01 --end 2026-11-28 \
  --output outputs/live/local-run.json
```

Dates are inclusive UTC dates; a run is limited to 28 days. Do not commit run outputs or licensed imagery to the public repository.

## Daily source update on the Mac

`scripts/daily_update.sh` runs `python -m estuary_intelligence.ingest update --source all` against the local store and writes a log to `outputs/logs/`. It is separate from the GitHub Actions workflow above. Each source prints one JSON line, or two when its weekly re-read is due. The exit code is 1 if any source failed or was skipped, and the other sources still run.

**What makes a source fail.** The run is recorded as `failed` in `ingest_runs` with the reason, the log has a `[fail]` line, and rows already stored for the date chunk that failed are left as they were.

- *A field is gone.* If a provider's record no longer has a field the pipeline reads, the provider changed its format. The error names the source, dataset and field. A field that is there but empty is a normal gap and is stored as null.
- *An index page changed.* The four ODFW salmon sources (`odfw_buoy10`, `odfw_lcr_summary`, `odfw_ocean_salmon`, `odfw_ocean_sport`) find their PDFs through links on a page. If the page has no link of the kind the source knows, the run fails.

In both cases compare the raw response or page with what the source file expects, change the source, and run `update` again. Nothing has to be repaired in the store.

**What is only noted.** Two things do not fail a run but get a `[note]` line in the log.

A run that stores nothing succeeds, but its report carries a note and the log has a line such as:

```
[note] odfw_ocean_sport 2026-12-05..2026-12-26: 0 observations stored; data requests made: 1
```

In a `backfill` over an off-season window this is normal. When links are on the page but none falls in the window, the `notes` in the JSON line say so. In the daily `update` it is unusual, because the window always includes the newest stored day (or today, if predictions are stored further ahead): the provider returned nothing even for a day it gave before. None of the 103 `update` runs up to 2026-12-25 did that. Look at the provider's site.

A document that was found but not used is `SKIPPED`: an ODFW ocean salmon PDF whose layout the source cannot read with certainty, or a linked PDF the server does not have. It is archived if it arrived, none of its rows are stored, and the run goes on with the other documents. Each one gets its own line:

```
[note] odfw_ocean_salmon 2026-04-20..2026-04-26: ocean_sport_salmon_weekly  2026-04-20..2026-04-26: SKIPPED week 17 of 2026: linked on the index page but not published (HTTP 404): ...
```

"Not published" is a gap at ODFW. With any other reason, someone has to look at the PDF and the source file.

NCEI leaves an element out of a day that has no value for it. If an element is missing from every day of a response, the `notes` in the JSON line name it. If the response also has a field the pipeline does not know, that is taken as a renamed element and the run fails.

**Weekly 60-day re-read.** `update` normally starts a few days before the newest stored day of the source. A single station that was silent for longer and then delivers what it missed would keep its gap. So once a week `cmop_saturn`, `ndbc`, `noaa_coops`, `usgs_waterdata` and `ncei_ghcnd` read their last 60 days again.

The re-read is a second run of the same `update` command, with its own JSON line and its own row in `ingest_runs`. It starts only after every source has had its usual run, so a fault in an old day does not hold back new data. If it fails, the log has a `[fail]` line marked `(weekly re-read)`, the exit code is 1, and the next `update` tries again, every day until it succeeds or the bad day is more than 60 days old. Until then gaps in that source may stay open, so look at the reason. A source whose usual run failed gets no re-read that day.

There is nothing to schedule. `update` looks in `ingest_runs` for a succeeded run that covered the last 60 days, and does the re-read if there is none in the past 7 days. A `backfill` that covered those days counts. The usual short run does not.

Measured on 2026-12-26 with the window 2026-10-27 to 2026-12-26, on a busy Mac, into an empty store. "Usual" is the live `update` of 2026-12-25.

| source | requests | time | usual time | raw files written |
|---|---:|---:|---:|---:|
| `usgs_waterdata` (4 s between requests) | 33 | 156 s | 42 s | 38 MB |
| `cmop_saturn` | 76 | 233 s | 72 s | 2.7 MB |
| `noaa_coops` | 15 | 30 s | 6 s | 4.3 MB |
| `ndbc` | 10 | 27 s | 6 s | 1.4 MB |
| `ncei_ghcnd` | 1 | 6 s | 1 s | under 0.1 MB |

The re-read comes on top of the usual run, so it adds about seven and a half minutes and 47 MB of raw files a week.

Gaps older than 60 days still need a `backfill`. The PostgreSQL route (`python -m estuary_intelligence.pg ingest <source> --mode update`) does the weekly re-read by the same rule, from the fetches recorded in `cei.ingest_run`; a copy from the SQLite store does not count as one.

**Check without writing.** `python -m estuary_intelligence.ingest check --source all` makes one small request per source, after reading its index page if it has one. `reachable` is good. `unreachable` means no usable answer. `format_changed` means the site answered but its index page no longer has the links the source needs. `nothing_planned` means there is nothing to request at this time of year. The exit code is 1 for `unreachable` and `format_changed`.

## Current science/data gates

This is operational as a public-source collection and monitoring pipeline after the workflow is merged and enabled. It is not yet operational as a validated plume or fishing-intelligence product.

- The AOI is still a rectangular pilot boundary. Refine it to water polygons and fixed analysis cells before comparing reflectance across dates.
- Turbidity inside the AOI was measured only until mid-November 2025 (SATURN-03 and SATURN-07); no station inside it reports now. Port Westward is about 56 km upstream; that is a construct-check driver, not a mouth calibration.
- Target validation requires at least 30 dates across high- and low-flow conditions. The pilot counted nine usable dates in one July–November period, before the pixel rule was corrected and the haze check existed, so that count must be redone; 18 of the 30 first-scene records are usable (`docs/VALIDATION_TARGET.md`). The shared optical water mask also has reduced eastern coverage.
- Cape Disappointment water level is now collected for local tide stage. Add explicit ebb/flood classification and tide-balanced date coverage before Target B inference.
- NDBC wave/wind feeds and direct optical processing are not yet part of this scheduled runner.
- Do not report turbidity in NTU/FNU, water quality, fish location, or fish catch forecasts from these snapshots.
- Planet access and licensing are separate gates. Keep the public-data workflow independent of Planet terms; do not add Planet imagery or credentials unless the account's actual license permits the intended use.
