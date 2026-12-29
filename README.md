# Columbia Estuary Intelligence (CEI)

**Status on 2026-12-26: research prototype. Open-data pipeline working end to end on real scenes; Planet access approved but not yet exercised; no validation run.**

A noncommercial research portfolio project initiated by an ASU online Engineering Management graduate student. It studies satellite-observable spatial and temporal changes in the Columbia River estuary and surrounding coastal waters, and asks whether those changes covary with river discharge, tides, and wind.

> This project does **not** predict where fish are, claim to directly measure turbidity in NTU, or infer water quality without calibration. Results from the image-analysis code are **unvalidated reflectance proxies** until independently tested against in-situ observations.

## Status

What has been run on real data, with dates:

- **Real satellite scenes, end to end (first run 2026-12-21, all processed again 2026-12-26).** 30 open Sentinel-2 L2A scenes of the river mouth went through `python -m estuary_intelligence.first_scene --provider sentinel`: AOI window, scene-classification quality mask, optical proxies and matched NOAA CO-OPS and USGS observations. 25 of the dates are every date from 2025-01-01 to 2026-12-20 with 10% catalog cloud or less, listed before any pixel was read; five more were added for late summer. The second run followed two corrections: very dark water is no longer thrown away, and a scene whose offshore water is under haze, thin cloud or sun glint is rejected. **18 of the 30 meet all the automated criteria.** Nine are rejected for haze or glint, all of them between 11 May and 2 August, and three lack only a wind reading. The haze limit is a published value and the scenes have no gap around it, so a handful could fall either way ([docs/FIRST_SCENE.md](docs/FIRST_SCENE.md)). Records, previews and mask images are in [`results/first_scenes/`](results/first_scenes/README.md). No person has reviewed any scene; every record's `manual_review` field says pending.
- **Public data ingestion (2026-12-20).** 14 pipelines and a bathymetry catalog. A GitHub-hosted run (`live-ingest.yml`, run 50660401163, commit 5959f6c) returned real rows from every source, 39,534 in all, plus 3,691 USACE survey and 17 NOAA elevation-tile catalog entries. Per-source windows and counts are in `docs/NEXT_STEPS.md`. Those rows lived in a 14-day workflow artifact.
- **More catch and in-situ data (2026-12-21).** A 15th pipeline reads ODFW's weekly ocean sport salmon estimates by port (2026 season). WDFW Sport Catch Reports 2018–2021 and the 1971–2020 annual salmon table were added, along with ODFW halibut 2002–2004 summaries and the SATURN-04 6.2 m salinity and oxygen series. Each USACE channel survey's stated datum offset to NAVD88 is now parsed and stored; no depth is converted. Each was checked against the rendered provider page or a live query before merging. These are agency harvest estimates by port or catch area, not fish locations. Only SATURN-04 (about 12 km east of the study area) still reports estuary salinity or oxygen; nothing inside the study rectangle has reported since 2025-11-14.
- **Public sample of the store (2026-12-21).** The public pre-release `data-store` of this repository ([docs/DATA_STORE.md](docs/DATA_STORE.md)) holds a small sample, under 1% of the full store; the full store of about 7.3 million rows is not public. Two runs of `store-backfill.yml` proved restore-then-add: the sample holds 65,728 rows (NOAA CO-OPS 23,520, USGS 18,198, NDBC 24,010) for 2026-12-06 to 12-19, and a local restore matched the manifest's checksums. Only public agency observations go in, never imagery.
- **Tests.** The counts, the commit they were measured at and the commands (`python -m pytest -q`) are recorded in one place, [`docs/iee505/TEST_RESULTS.md`](docs/iee505/TEST_RESULTS.md), and are not repeated here. Before that branch's work the suite gave 488 passed, 13 skipped (commit `1df29c7`). The tests use no network: trimmed real provider responses for ingestion, synthetic data for the imagery code, and a local PostgreSQL server for the database tests (skipped with a reason when none is reachable). They test software behaviour, not scientific validity.

What has not happened yet:

- **Planet.** ASU access was approved on 2026-11-11. No Planet key has been used from this repository, so account entitlements and quota are unverified and no PlanetScope scene has been processed. The Planet first-scene path has run only on synthetic data (`--dry-run`).
- **Validation.** `docs/VALIDATION_TARGET.md` is a proposal awaiting the owner's decision. Nothing has been fitted or compared, and the optical numbers stay unvalidated reflectance proxies.

The November pilot notes in [`docs/PILOT_STATUS.md`](docs/PILOT_STATUS.md) are kept as a dated record.

New here, or taking over? Start with [`HANDOFF.md`](HANDOFF.md).

## Quick start

### Start it

```bash
scripts/cei start     # sets up what is missing, loads the data, starts the API; safe to repeat
scripts/cei status    # what runs, what is stored, how old the newest reading is
scripts/cei stop      # stops the API and the database; the data stays
scripts/cei sample    # optional, before start: a small public sample of station readings
```

It needs Python 3.11+ and PostgreSQL (`brew install postgresql@17`), and `sample` needs `zstd`. If a port is taken, the message names the variable to set (`CEI_API_PORT` or `CEI_PG_PORT`). The steps one by one are in [`docs/iee505/README.md`](docs/iee505/README.md).

`start` opens the page to look at the data, <http://127.0.0.1:8765/app>: the satellite scenes with their checks and reviews, the stored readings as charts and rows, and the crab survey. It links to the dashboard and to the satellite images; the page with the images is built by a command of its own (see below).

The project's Python is `.venv/bin/python`, which `start` sets up. Where a command below begins with `python`, type `.venv/bin/python` instead, in the project folder. A Mac has no `python` of its own.

### Python only

This is the way without the database, in an environment of your own; `.venv/bin/python` below is then your own `python`. Install Python 3.11+ and dependencies:

```bash
python -m pip install -r requirements.txt
python -m pip install -e .
python -m pytest -q
```

### First real scene in one command

`python -m estuary_intelligence.first_scene --start 2026-07-01 --end 2026-08-01 --dry-run` rehearses the complete path (account check, catalog search, scene choice, station observations, download, masked features, one record) on synthetic data without credentials. Without `--dry-run` and with `PLANET_API_KEY` set (the older `PL_API_KEY` is read if `PLANET_API_KEY` is not), it downloads one real scene and uses Planet quota. See [docs/FIRST_SCENE.md](docs/FIRST_SCENE.md).

### 1. Start the bounded pilot

See [the pilot runbook](docs/PILOT_RUNBOOK.md) for account verification, a hidden local credential prompt, and the first-scene workflow. See the Status section above for what has and has not been verified.

First write the plan without credentials or network calls:

```bash
python -m estuary_intelligence.pilot --start 2026-07-01 --end 2026-08-01 --limit 10 --dry-run --output outputs/planet_pilot_plan.json
```

Once the ASU account and local `PL_API_KEY` are ready (the `pilot` and `search` commands read `PL_API_KEY` only; `first_scene` reads `PLANET_API_KEY`, then `PL_API_KEY`), omit `--dry-run` to inspect up to ten catalog scenes and their asset permissions. The manifest distinguishes catalog visibility, download permission, and whether assets are active. It does not activate, order, or download imagery, and it does not infer plan expiry, quota, price, or scientific validity.

### 2. Catalog search only

Set the API key **locally** (never in this repository or chat):

```bash
export PL_API_KEY='YOUR_PLANET_API_KEY'
python -m estuary_intelligence.search --start 2026-07-01 --end 2026-08-01 --max-cloud 0.25 --output outputs/planet_catalog.json
```

If your access only supports the Planet web interface, browse/download there and skip automated search. This project does not assume API entitlements until verified.

### 3. Analyze a downloaded PlanetScope surface-reflectance scene

Request **surface reflectance** (4-band or 8-band) and its aligned **UDM2** quality mask. Clip every scene and mask to the same fixed study area before comparing dates: catalog intersection alone does not ensure equal coverage. The extractor currently operates over the full input raster. Never commit licensed raw imagery. Use individual scene assets, not the distinct Analysis-Ready PlanetScope product, which Planet identifies as unsuitable for open-water studies.

Replace both shell variables below with the exact scene ID and full acquisition timestamp from Planet metadata. The timestamp must include a timezone; a date alone cannot be matched to tides.

```bash
python -m estuary_intelligence.analyze \
    --surface-reflectance data/raw/SCENE_AnalyticMS_SR_8b.tif \
    --udm2 data/raw/SCENE_udm2.tif \
    --scene-id "$SCENE_ID" \
    --acquired "$ACQUIRED_TIMESTAMP"
```

By default, each scene's CSV, preview and provenance go in its own `outputs/<scene-id>/` directory. Existing destination files are rejected instead of overwritten. Explicit output paths remain available for a new processing version.

The initial workflow records: eligible clear-pixel fraction, approximate water-pixel fraction (NDWI), median green and red surface reflectance over the detected water mask, and red/green reflectance ratio. They are exploratory features, **not calibrated sediment concentration**. The PNG is an optical-feature visualization, not proof of sediment extent.

**Important:** UDM2 and surface reflectance must have identical pixel shape, CRS, and transforms. Misalignment raises an error instead of silently combining incompatible datasets.

## Environmental and fisheries data ingestion (platform foundation)

`estuary_intelligence.ingest` is the shared data layer for future apps such as Crab.AI and CHROME.AI. It uses public sources only, needs no keys, and does not use Planet data. Each pipeline:
- archives every original response byte for byte in `data/raw/` with a `.meta.json` sidecar,
- standardizes records to UTC timestamps, WGS84 coordinates and canonical units, keeping the original value and unit,
- upserts the records into `data/processed/cei.sqlite`. Re-runs replace rows and never duplicate them.

```bash
.venv/bin/python -m estuary_intelligence.ingest sources                       # list pipelines
.venv/bin/python -m estuary_intelligence.ingest check --source all            # does each source answer from this machine? writes nothing
.venv/bin/python -m estuary_intelligence.ingest backfill --source all --start 2024-01-01 --end 2024-12-31
.venv/bin/python -m estuary_intelligence.ingest update --source all           # newest stored day minus overlap -> today
.venv/bin/python -m estuary_intelligence.ingest export --source usgs_waterdata --output outputs/usgs.csv
```

To see the data, run `.venv/bin/python -m estuary_intelligence.ingest dashboard` and open `outputs/dashboard/index.html`: one self-contained page (no server, no network requests) with latest values, the Astoria tide against its prediction, daily means for flow, temperature, salinity, oxygen, waves, wind and turbidity, the salmon fisheries, and a freshness table for every source. Only values that pass the plausibility screen are plotted, readings CMOP marks as bad are left out, and a day is blank when most of its readings, or most of those from the day before to the day after, were bad. Each chart's note counts what was left out, and gaps are left as gaps. The freshness table judges each station by its own newest reading and names stations and sensors that have gone silent. The daily job rebuilds the page after each update.

To see the plume, run `.venv/bin/python -m estuary_intelligence.plume_view` and open `outputs/plume/index.html`. For each Sentinel-2 pass recorded in `results/first_scenes` it reads the public imagery over a 62 km box around the mouth (two tiles joined, 30 m) and shows a true-colour image beside a water-colour layer (red-band surface reflectance over classified water, one fixed scale for every pass), with the tide, river flow and wind at the overpass. The layer is an uncalibrated optical proxy and the page says so; it is not measured turbidity. The page has a play button that steps through the passes in date order, without the images that the automated checks or a person rejected. Opened at `/app/plume` while the system runs, it also shows each review; opened as a file it says that the reviews are not known there. Add `--video outputs/plume/plume.mp4` to also write them as an MP4 (needs `.venv/bin/python -m pip install -e '.[video]'`); the passes are days to months apart, so the video is a run of separate still pictures with nothing drawn in between.

To keep the data current, run `scripts/install_daily_update.sh`. It installs a per-user launchd job that runs `scripts/daily_update.sh` at 06:15 every day, with logs in `outputs/logs/`; remove it with `--uninstall`. The job updates the SQLite store and the dashboard, not the PostgreSQL database that the page at `/app` reads. Run `scripts/cei start` before you show that page: it copies the new readings. The repo deliberately contains no hosted scheduler. Use the `observations_screened` view to get each value with a `screen_flag` (`pass`, `out_of_plausible_range`, `null_value`, `no_range_defined`). See `docs/SOURCE_INVENTORY.md` for sources and `docs/DATA_DICTIONARY.md` for the schema. Tests in `tests/ingest/` run offline against trimmed real responses.

## Information system (IEE 505 term project)

The term project adds a PostgreSQL database (schema `cei`), loaders for the scene records and station observations, a data-validation command, a read-only JSON API and a page to browse it (`/app`). [`docs/iee505/README.md`](docs/iee505/README.md) is the place to start: it leads to a 10-minute demonstration, the setup, and the requirements, data model, architecture and API documents. No real PlanetScope scene has been processed, and the stored scene features remain unvalidated reflectance proxies.

## Core question

*How do patterns of surface reflectance observed near the Columbia River plume vary over time, and how are those variations associated with river discharge and tidal conditions?*

The primary outcome is a set of reproducible optical features and quality masks. A physically meaningful sediment-plume extent or turbidity estimate requires independent labels/calibration and uncertainty assessment.

## Next milestones

1. Accept, change or reject the validation target in `docs/VALIDATION_TARGET.md` (owner decision), then extend the Sentinel-2 date ledger toward the 30 dates it needs.
2. Verify the ASU Planet account's entitlements and quota, then process one PlanetScope scene inside the bounded pilot.
3. Backfill longer windows into the durable store, a year per run for the high-rate sources.
4. Decide how to treat late spring and early summer: the haze and glint check rejects every scene from 11 May to 13 July. A sun-glint correction could win some back; it would be a new method that needs its own check.
5. Only after a validation target is accepted: a simple baseline with whole dates held out.

## Science limitations

- **Clouds/haze:** Oregon coastal imagery will have substantial coverage gaps.
- **Optics:** Red reflectance and red/green ratio may reflect multiple processes, including suspended sediment, glint, bottom reflectance in shallow water, atmospheric correction artifacts, and sensor differences. They cannot be reported as an NTU measurement without calibration.
- **Water mask:** `(green - NIR)/(green + NIR) > 0` is only an approximate detector and may miss very turbid water. Validate/refine with external shoreline and water-body masks.
- **Sensor differences:** Avoid uncorrected temporal comparisons across 4-band and 8-band products or sensor variants.
- **Study design:** Hold out dates (not random image pixels) when modeling to avoid leakage from near-identical neighboring pixels or times.

## Data credits and reuse

- Estuary sensors: the CMOP SATURN network, Oregon Health & Science University, now served by CRITFC. Supported by NSF through the Science and Technology Center for Coastal Margin Observation and Prediction and by NOAA through NANOOS.
- Buoy 46243: data courtesy of [CDIP](https://cdip.ucsd.edu/), Scripps Institution of Oceanography, read through NOAA NDBC.
- Tides, currents, buoys, climate and sea-surface temperature: NOAA (CO-OPS, NDBC, NCEI, CoastWatch, NWFSC). River flow: USGS. Channel surveys: US Army Corps of Engineers.
- Fishery estimates: Washington Department of Fish and Wildlife (WDFW) and Oregon Department of Fish and Wildlife (ODFW).
- Satellite scenes contain modified Copernicus Sentinel data.

WDFW documents may be copied for **non-commercial** use only and need WDFW's notice; ODFW publishes no reuse terms and marks its pages "All rights reserved". Read [the reuse terms](docs/SOURCE_INVENTORY.md#reuse-terms) before redistributing files or building a product on this data.

## License and publication

No licence has been chosen for this repository's own code yet, so by default nobody else has permission to reuse it.


ASU's Planet Incubator supplies institutional access, but your **actual account agreement** controls. Planet's general Education & Research terms limit use to **noncommercial research**; data may not be sold or used to develop a product/tool that might be sold. Do not commit raw imagery, account keys, thumbnails, or licensed image exports to a public repository. Check allowable derived-figure publication and required attribution before publishing. See `docs/ACCESS_AND_ETHICS.md`.

## Useful sources
- [ASU Planet Incubator](https://newspace.asu.edu/planet-asu/)
- [Planet Education & Research terms](https://www.planet.com/industries/education-and-research/)
- [PlanetScope SR and bands](https://docs.planet.com/data/imagery/planetscope/)
- [Planet UDM2.1 mask](https://docs.planet.com/data/imagery/udm/)
- [Planet quick search documentation](https://docs.planet.com/develop/apis/data/item-search/)
- [USGS modern water APIs](https://api.waterdata.usgs.gov/)
- [NOAA CO-OPS APIs](https://tidesandcurrents.noaa.gov/web_services_info.html)
