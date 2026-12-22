# First real scenes (Sentinel-2 L2A, open data)

Processed on 2026-12-21 with `python -m estuary_intelligence.first_scene --provider sentinel --start <date> --end <next day> --output-dir results/first_scenes`. Each folder holds the record (`first_scene_record.json`), the feature row (`scene_features.csv`), the NDWI preview and the quality-mask image. No raster is stored. Contains modified Copernicus Sentinel data 2025–2026. Station data: NOAA CO-OPS and USGS.

**These are unvalidated reflectance proxies.** They are not turbidity, not sediment concentration and not plume extent, and they say nothing about fish. Five dates are a pipeline demonstration, not a sample: no comparison between dates is made here and none should be read into the table. The validation target in `docs/VALIDATION_TARGET.md` is still a proposal and has not been run.

## How the dates were chosen

`candidate_dates_2025-01-01_2026-12-20.csv` lists every date in that period with catalog cloud cover of 10% or less on tile 10TDS (25 dates), with the observed three-hour water-level change at Astoria and Cape Disappointment and the tidally filtered discharge at Port Westward. It was built from catalog metadata and station values only (`python -m estuary_intelligence.first_scene_sentinel`), before any pixel was read. Five dates were then taken to cover rising, falling and near-slack water at lower and higher river flow. The first (2025-08-22) repeats the date of the earlier Sentinel pilot and reproduces its numbers.

## Scenes

AOI: `config/aoi.geojson`, 3,785,537 pixels of 10 m. Tile 10TDS covers the whole AOI on all five dates (`tile_coverage_of_aoi` = 1.0). Reflectance is surface reflectance (unitless). Water level is metres above MLLW at Astoria (9439040). Discharge is ft³/s at Port Westward (USGS-14246900), about 56 km upstream of the AOI.

| Acquired (UTC) | Scene | Excluded by scene classification | Excluded by reflectance range | Clear NDWI water pixels | Median red | Median green | Median NDWI | Median red/green |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-04-14 19:22:02 | `S2C_T10TDS_20250414T191846_L2A` | 17,752 | 0 | 2,744,791 | 0.0234 | 0.0416 | 0.538 | 0.559 |
| 2025-08-22 19:22:01 | `S2C_T10TDS_20250822T191956_L2A` | 7,736 | 240 | 2,758,061 | 0.0166 | 0.0264 | 0.294 | 0.633 |
| 2025-09-16 19:21:39 | `S2B_T10TDS_20250916T191932_L2A` | 15,986 | 540 | 2,741,459 | 0.0083 | 0.0177 | 0.602 | 0.486 |
| 2025-10-13 19:21:55 | `S2A_T10TDS_20251013T191828_L2A` | 16,875 | 195,889 | 2,542,462 | 0.0080 | 0.0200 | 0.754 | 0.405 |
| 2026-04-24 19:21:37 | `S2B_T10TDS_20260424T191614_L2A` | 322,740 | 0 | 2,549,442 | 0.0269 | 0.0429 | 0.404 | 0.622 |

| Acquired (UTC) | Water level, Astoria (m MLLW) | 3 h change, Astoria (m) | 3 h change, Cape Disappointment (m) | Wind, Astoria (m/s) | Tidally filtered discharge (ft³/s) | Instantaneous discharge (ft³/s) | Automated checks |
|---|---:|---:|---:|---:|---:|---:|---|
| 2025-04-14 19:22:02 | 1.069 | +1.129 | +1.255 | no observation | 310,000 | 428,000 | failed: wind_matched |
| 2025-08-22 19:22:01 | 1.725 | +1.743 | +1.506 | 2.4 | 125,000 | 173,000 | pass |
| 2025-09-16 19:21:39 | 1.647 | -0.017 | -0.189 | 5.0 | 83,200 | -97,600 | pass |
| 2025-10-13 19:21:55 | 1.121 | -0.755 | -0.376 | 3.3 | 118,000 | 165,000 | pass |
| 2026-04-24 19:21:37 | 0.573 | -1.367 | -1.342 | 2.5 | 294,000 | 376,000 | pass |

Station values are the nearest non-null observation to the overpass (water level within 10 minutes, wind and discharge within 60), never interpolated. The three-hour change is the difference of two observed readings. A negative instantaneous discharge is the provider's value for upstream (flood-tide) flow at a tidal gauge.

## Review of each scene

Reviewed by Claude (the project's AI engineer) on 2026-12-21 from the preview and mask images. The code that made these records was also reviewed independently with the Gemini CLI; the defects it found were fixed and the scenes regenerated, with every feature and station value unchanged. The owner has not reviewed them; each record's `manual_review` field still says pending.

- **2025-04-14** (`S2C_T10TDS_20250414T191846_L2A`, sentinel-2c): Water clear of cloud. Astoria reported no wind for the whole day (0 non-null of the returned rows), so the automated wind check fails; the gap is kept, not filled.
- **2025-08-22** (`S2C_T10TDS_20250822T191956_L2A`, sentinel-2c): Water clear of cloud. Same scene as the 2025-12-07 Sentinel pilot; pixel counts and medians match that run exactly.
- **2025-09-16** (`S2B_T10TDS_20250916T191932_L2A`, sentinel-2b): Water clear of cloud; small cloud and shadow patches over land. Near slack water.
- **2025-10-13** (`S2A_T10TDS_20251013T191828_L2A`, sentinel-2a): Water clear of cloud, but 195,889 pixels of the water class were dropped because the offset-corrected red or green reflectance was zero or negative (very dark water). Dropping them raises the median of what is left. This is a limitation of the current range rule and affects any cross-date use of this scene.
- **2026-04-24** (`S2B_T10TDS_20260424T191614_L2A`, sentinel-2b): Cloud, cirrus and shadow cover the north-east land and part of the inner bay (322,740 pixels excluded by classification); the masked area matches the cloud visible in the preview. The western and channel water is clear. Low water exposes more flats than on the other dates.

## Known limits

- The reflectance range rule (0 < reflectance ≤ 1.5) removes dark-water pixels on some dates (see 2025-10-13). The count is recorded per scene as `excluded_by_band_presence_or_reflectance_range`.
- The water mask is scene-classification class 4/5/6 plus NDWI > 0, so exposed tidal flats move in and out of the water set with the tide.
- Tile-wide catalog cloud cover is not AOI cloud cover: 2026-04-24 is 3.9% in the catalog and 8.5% of AOI pixels excluded.
- Three satellites (Sentinel-2A, 2B, 2C) are mixed; no cross-platform check has been done.
- All overpasses are near 19:22 UTC, so tide and season are sampled in a structured way, not at random.

## Added for the plume viewer and video (2026-12-21)

The other 20 dates in the candidate list were processed the same way on 2026-12-21, so all 25 candidate dates now have a record here. The tables and the scene-by-scene review above cover only the first five; the 20 added scenes have had no review of their previews or masks, and several fail the automated wind check because Astoria reported no wind. They feed `python -m estuary_intelligence.plume_view --video outputs/plume/plume.mp4`, which shows the passes in date order as separate still pictures.

## August passes with more cloud (2026-12-22)

Five more scenes were added to look at late summer, when only one candidate date was under 10% cloud: 2025-08-02, 2025-08-07, 2026-08-02, 2026-08-29 and 2026-09-06. They were picked from passes with up to 80% catalog cloud because the ocean west of the mouth was mostly clear (0.2% to 21% of ocean pixels in the wider plume box classed as cloud or shadow). They are not in the candidate CSV, have had no mask review, and thin cloud edges that the scene classification misses show up bright in the water-colour layer.
