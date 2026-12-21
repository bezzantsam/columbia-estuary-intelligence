# First real scene: one command

`estuary_intelligence.first_scene` runs the whole path for one scene. It has two providers:

- `--provider planet` (default): one PlanetScope scene. Needs a Planet key and uses quota. Exercised on synthetic data only; no real PlanetScope scene has been processed.
- `--provider sentinel`: one open Sentinel-2 Level-2A scene from the public Earth Search catalog. No account, no quota. Five real scenes were processed with it on 2026-12-21; see `results/first_scenes/README.md`.

## What it does, in order

1. Reads the key from `PLANET_API_KEY` (or the older `PL_API_KEY`). Without one it stops before any request.
2. Reads plan state, validity dates and quota from Planet's experimental `my/subscriptions` endpoint. If these cannot be read it stops unless `--accept-unverified-quota` is given. It stops on no remaining quota or an ended access period.
3. Searches the catalog for the AOI in `config/aoi.geojson` (at most 20 candidates).
4. Ranks candidates by catalog `clear_percent`, then cloud cover, then recency, and takes the first one whose surface-reflectance and UDM2 assets both have confirmed download permission. `clear_percent` is scene-wide metadata; the measured clear-water fraction is only known after download.
5. Reads NOAA 9439040 water level and wind and USGS 14246900 discharge (tidally filtered and instantaneous) for the acquisition time. This happens before the download, so a station outage costs no quota.
6. Activates and downloads exactly one SR/UDM2 pair to `data/raw/<scene id>/` (ignored by git).
7. Runs the existing masked feature extraction and writes `outputs/first_scene/<scene id>/first_scene_record.json` next to the feature CSV, preview PNG and provenance JSON.

A live run uses Planet quota for one scene. It never overwrites an existing record. Signed download links and the key are never written or printed.

## Commands

Synthetic rehearsal, no key and no network:

```bash
python -m estuary_intelligence.first_scene --start 2026-07-01 --end 2026-08-01 --dry-run
```

Live run, with the key entered at a hidden prompt:

```bash
read -rs -p 'Planet API key (hidden): ' PLANET_API_KEY && export PLANET_API_KEY && echo
python -m estuary_intelligence.first_scene --start 2026-07-01 --end 2026-08-01
```

The same run is available as the manual GitHub workflow "First scene (manual)", which reads the `PLANET_API_KEY` repository secret. The workflow defaults to the dry run, uploads only the JSON record and feature CSV, and discards the downloaded rasters with the runner, so a local run is preferable when the imagery should be kept.

## Open Sentinel-2 path

```bash
# list candidate dates with tide change and river flow, from catalog and station values only (no pixels read)
python -m estuary_intelligence.first_scene_sentinel --start 2025-01-01 --end 2026-12-21 --max-cloud 0.1 --output outputs/candidates.csv
# process one date (end is exclusive)
python -m estuary_intelligence.first_scene --provider sentinel --start 2025-08-22 --end 2025-08-23
```

It searches the `sentinel-2-c1-l2a` collection, takes the latest scene whose footprint covers the AOI centre (or `--scene-id`), reads the same NOAA and USGS observations as the Planet path plus the observed three-hour water-level change at Astoria (9439040) and Cape Disappointment (9440581), then reads only the AOI window of the public cloud-optimized GeoTIFFs. The quality mask is the Scene Classification Layer (classes 4, 5 and 6 kept) plus a reflectance range check; the record counts pixels per class and per exclusion reason, and `quality_mask.png` shows them. Outputs: `first_scene_record.json`, `scene_features.csv`, `scene_preview.png`, `quality_mask.png`. No raster is saved. A record is never overwritten.

## Usable scene

The record's `usability` block applies proposed automated minimums: clear-water fraction of the raster at least 0.05, at least 50,000 water pixels, red and green medians present, and a matched water level (within 10 minutes), wind (60 minutes) and discharge (60 minutes). Both pixel minimums can be changed with flags. Passing them is necessary, not sufficient: `manual_review` stays pending until a person has inspected the preview.

## Limits

- Features cover the full downloaded raster, not a clip to the AOI, and use the exploratory NDWI water mask.
- Station matches are the nearest non-null observation, never interpolated. Port Westward is far upstream of the AOI.
- The quota endpoint is experimental and may change; the account pages are authoritative.
- Dry-run records are labelled `dry_run_synthetic` and contain fabricated values only.
