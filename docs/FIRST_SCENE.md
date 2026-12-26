# First real scene: one command

`estuary_intelligence.first_scene` runs the whole path for one scene. It has two providers:

- `--provider planet` (default): one PlanetScope scene. Needs a Planet key and uses quota. Exercised on synthetic data only; no real PlanetScope scene has been processed.
- `--provider sentinel`: one open Sentinel-2 Level-2A scene from the public Earth Search catalog. No account, no quota. 30 real scenes on 30 dates are recorded with it; see `results/first_scenes/README.md`.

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

It searches the `sentinel-2-c1-l2a` collection, takes the latest scene whose footprint covers the AOI centre (or `--scene-id`), reads the same NOAA and USGS observations as the Planet path plus the observed three-hour water-level change at Astoria (9439040) and Cape Disappointment (9440581), then reads only the AOI window of the public cloud-optimized GeoTIFFs (green, red, NIR, 1.6 µm and the scene classification). The quality mask is the Scene Classification Layer (classes 4, 5 and 6 kept) plus a value check on green, red and NIR; the record counts pixels per class and per exclusion reason, and `quality_mask.png` shows them. Outputs: `first_scene_record.json`, `scene_features.csv`, `scene_preview.png`, `quality_mask.png`. No raster is saved. A record is never overwritten.

### Which pixel values count

Sentinel-2 stores reflectance as a whole number with an offset of -0.1, so that dark surfaces, where noise and atmospheric correction often give a result slightly below zero, are stored and not cut off. The value check follows that encoding:

- stored number 0 is the no-data code and is left out;
- stored number 1 (reflectance -0.0999) is the lowest the product can hold, and ESA clamps anything darker to it, so it is a limit and not a measurement, and is left out;
- everything above it is kept, slightly negative values included, up to reflectance 1.5.

Until 2026-12-26 the code also dropped every pixel with NIR below zero or red or green at or below zero. That removed the darkest water, up to about half of the water on low-sun dates, and raised the medians of what was left. Records made that way have `schema_version` 1.1; current ones have 1.2.

NDWI is computed with green and NIR floored at zero. A negative NIR means "not measurably above zero"; left negative it would push the index above 1. Dark water with no measurable NIR therefore reads exactly 1, the ceiling, and on very dark dates the median NDWI is 1 and says nothing more. Where neither band is above zero the index has no value and the pixel is not counted as NDWI water.

### Haze and sun-glint check

The scene classification often calls hazy water and water in sun glint clear. The check uses the 1.6 µm band (B11): water absorbs so strongly there that it stays dark however much sediment it carries, so light that does come back was added at or above the surface. That is why it does not reject a real plume, which near-infrared brightness could.

- **Measure:** median 1.6 µm surface reflectance over the pixels the scene classification calls water, west of 124.09°W. That line is seaward of both jetties and of the surf, so no flat, beach or breaking wave is judged.
- **Limit:** 0.0215. A scene above it fails `offshore_haze_measure_within_limit` and is not usable. A scene with fewer offshore water pixels in view than the water-pixel minimum (50,000 by default) fails too, because a few clear pixels cannot vouch for a scene under cloud.
- **Where the limit comes from:** Wang and Shi (2006, doi:10.1109/TGRS.2006.876293) give 2.15% at 1640 nm as the coastal equivalent of the 2.7% near-infrared cloud test used over open ocean, because turbid water is dark in the shortwave infrared. ACOLITE, a widely used processor for coastal water, uses 0.0215 near 1600 nm as its default. It was not fitted to these scenes, and no turbidity or river-flow value was used.
- **What is this project's own choice:** both sources use the limit pixel by pixel, to mask cloud or anything that is not water. Neither grades a whole scene with it. Failing a scene when its median is above the limit, that is when more than half of its offshore water is, was decided here.
- **How sure it is:** the band and the order of size of the limit are well founded; the exact cut is not. Both sources apply it before aerosol correction, and this product is already corrected, so the two scales can differ by some percent. The 30 scenes spread evenly across the limit with no gap, so scenes near it could fall either way. Counted from the 30 records, with everything else unchanged:

  | Limit | Usable scenes | Image checks passed |
  |---:|---:|---:|
  | 0.015 | 14 | 17 |
  | 0.020 | 17 | 20 |
  | **0.0215 (in use)** | **18** | **21** |
  | 0.025 | 18 | 23 |
  | 0.030 | 21 | 26 |

- **What a pass means:** haze or glint does not cover more than half of the offshore water in view. It does not mean there is none. The measure itself is in the record (`usability.haze_check`) for that reason.

## Usable scene

The record's `usability` block applies proposed automated minimums. For both providers: clear-water fraction of the raster at least 0.05, at least 50,000 water pixels, red and green medians present, and a matched water level (within 10 minutes), wind (60 minutes) and discharge (60 minutes). Sentinel-2 records add two: the tile covers at least 99% of the AOI, and the haze and glint check above. Both pixel minimums can be changed with flags. Passing them is necessary, not sufficient: `manual_review` stays pending until a person has inspected the preview.

## Limits

- Planet features cover the full downloaded raster, not a clip to the AOI; Sentinel-2 features cover the AOI. Both use the exploratory NDWI water mask.
- Station matches are the nearest non-null observation, never interpolated. Port Westward is far upstream of the AOI.
- The quota endpoint is experimental and may change; the account pages are authoritative.
- Dry-run records are labelled `dry_run_synthetic` and contain fabricated values only.
