# Columbia Estuary Intelligence operations

## What runs

The GitHub Actions workflow `Columbia estuary public-data operations` runs daily and can be started manually. For the prior 28 completed UTC days it:

1. Queries Sentinel-2 and Landsat public STAC catalogs for the configured pilot AOI.
2. Retrieves the NOAA/USGS station feeds already configured in the pilot.
3. Retrieves NOAA CO-OPS water level at Cape Disappointment (9440581), inside the AOI.
4. Matches catalog overpass times to nearby station observations and records coverage, gaps, source metadata, and errors.
5. Uploads a dated JSON snapshot as a 90-day Actions artifact.

The runner uses public metadata and observations. It does not use Planet credentials, download imagery, run optical feature extraction, write to Supabase, or forecast fish. A scene match is a time join, not evidence that a station measures the satellite pixel.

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

## Current science/data gates

This is operational as a public-source collection and monitoring pipeline after the workflow is merged and enabled. It is not yet operational as a validated plume or fishing-intelligence product.

- The AOI is still a rectangular pilot boundary. Refine it to water polygons and fixed analysis cells before comparing reflectance across dates.
- Continuous in-AOI turbidity/SSC labels are missing. Port Westward is about 56 km upstream; that is a construct-check driver, not a mouth calibration.
- The pilot has only nine usable independent optical dates in one July–November period; target validation requires at least 30 dates across high- and low-flow conditions. The shared optical water mask also has reduced eastern coverage.
- Cape Disappointment water level is now collected for local tide stage. Add explicit ebb/flood classification and tide-balanced date coverage before Target B inference.
- NDBC wave/wind feeds and direct optical processing are not yet part of this scheduled runner.
- Do not report turbidity in NTU/FNU, water quality, fish location, or fish catch forecasts from these snapshots.
- Planet access and licensing are separate gates. Keep the public-data workflow independent of Planet terms; do not add Planet imagery or credentials unless the account's actual license permits the intended use.
