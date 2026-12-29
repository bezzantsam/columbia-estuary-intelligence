# First real scenes (Sentinel-2 L2A, open data)

30 scenes on 30 dates, made with `python -m estuary_intelligence.first_scene --provider sentinel --start <date> --end <next day> --output-dir results/first_scenes`. First processed on 2026-12-21 and 2026-12-22, and all 30 processed again on 2026-12-26 after two fixes to the code (see "What changed"). Each folder holds the record (`first_scene_record.json`), the feature row (`scene_features.csv`), the NDWI preview and the quality-mask image. No raster is stored. Contains modified Copernicus Sentinel data 2025–2026. Station data: NOAA CO-OPS and USGS.

**These are unvalidated reflectance proxies.** They are not turbidity, not sediment concentration and not plume extent, and they say nothing about fish. No comparison between dates is made here and none should be read into the tables. The validation target in `docs/VALIDATION_TARGET.md` is still a proposal and has not been run.

**No person has reviewed these scenes.** 18 of the 30 meet all the automated criteria. Nine are rejected for haze, thin cloud or sun glint, and three have a passing image but no wind reading at Astoria. Every record's `manual_review` field says pending.

## How the dates were chosen

`candidate_dates_2025-01-01_2026-12-20.csv` lists every date in that period with catalog cloud cover of 10% or less on tile 10TDS (25 dates), with the observed three-hour water-level change at Astoria and Cape Disappointment and the tidally filtered discharge at Port Westward. It was built from catalog metadata and station values only (`python -m estuary_intelligence.first_scene_sentinel`), before any pixel was read. All 25 have a record here.

Five were processed first, to cover rising, falling and near-slack water at lower and higher river flow: 2025-04-14, 2025-08-22, 2025-09-16, 2025-10-13 and 2026-04-24.

Five more, outside the list, were added on 2026-12-22 to look at late summer: 2025-08-02, 2025-08-07, 2026-08-02, 2026-08-29 and 2026-09-06. They were picked from passes with up to 80% catalog cloud because the ocean west of the mouth looked mostly clear (0.2% to 21% of ocean pixels in the wider viewer box classed as cloud or shadow).

## Scenes

AOI: `config/aoi.geojson`, 3,785,537 pixels of 10 m. Tile 10TDS covers the whole AOI on all dates (`tile_coverage_of_aoi` = 1.0). Reflectance is surface reflectance (unitless). "Haze measure" is the median 1.6 µm reflectance of the offshore water, and the next column is the share of that water above the limit of 0.0215; `docs/FIRST_SCENE.md` explains both.

| Date | Scene | Excluded by scene classification | Excluded by pixel values | Clear NDWI water pixels | Median red | Median green | Median NDWI | Median red/green | Haze measure | Offshore water above limit | Automated checks |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 2025-01-19 | `S2B_T10TDS_20250119T191626_L2A` | 97,609 | 165 | 2,636,629 | 0.0162 | 0.0347 | 0.961 | 0.428 | -0.0002 | 0% | failed: no wind |
| 2025-04-14 | `S2C_T10TDS_20250414T191846_L2A` | 17,752 | 0 | 2,744,791 | 0.0234 | 0.0416 | 0.538 | 0.559 | 0.0080 | 0% | failed: no wind |
| 2025-04-16 | `S2A_T10TDS_20250416T191827_L2A` | 663,450 | 0 | 2,075,626 | 0.0366 | 0.0554 | 0.474 | 0.653 | 0.0128 | 16% | failed: no wind |
| 2025-05-24 | `S2C_T10TDS_20250524T192050_L2A` | 106,063 | 0 | 2,674,269 | 0.0307 | 0.0436 | 0.238 | 0.697 | 0.0220 | 55% | failed: no wind, haze or glint |
| 2025-06-03 | `S2C_T10TDS_20250603T191432_L2A` | 29,508 | 0 | 2,583,627 | 0.0470 | 0.0600 | 0.181 | 0.787 | 0.0395 | 99% | failed: no wind, haze or glint |
| 2025-06-08 | `S2B_T10TDS_20250608T191625_L2A` | 7,630 | 32 | 2,759,658 | 0.0248 | 0.0376 | 0.362 | 0.638 | 0.0245 | 66% | failed: no wind, haze or glint |
| 2025-07-13 | `S2C_T10TDS_20250713T192138_L2A` | 565,963 | 0 | 2,132,619 | 0.0692 | 0.0783 | 0.118 | 0.867 | 0.1147 | 100% | failed: haze or glint |
| 2025-07-28 | `S2B_T10TDS_20250728T191622_L2A` | 7,952 | 0 | 2,664,659 | 0.0222 | 0.0351 | 0.401 | 0.631 | 0.0137 | 0% | pass |
| 2025-08-02 | `S2C_T10TDS_20250802T191621_L2A` | 540,423 | 2 | 2,652,259 | 0.0246 | 0.0352 | 0.285 | 0.697 | 0.0196 | 27% | pass |
| 2025-08-07 | `S2B_T10TDS_20250807T191540_L2A` | 332,816 | 0 | 2,708,136 | 0.0188 | 0.0312 | 0.430 | 0.599 | 0.0107 | 0% | pass |
| 2025-08-22 | `S2C_T10TDS_20250822T191956_L2A` | 7,736 | 1 | 2,758,300 | 0.0166 | 0.0264 | 0.294 | 0.633 | 0.0168 | 3% | pass |
| 2025-09-16 | `S2B_T10TDS_20250916T191932_L2A` | 15,986 | 4 | 2,741,987 | 0.0083 | 0.0177 | 0.602 | 0.486 | 0.0028 | 0% | pass |
| 2025-09-23 | `S2A_T10TDS_20250923T191830_L2A` | 21,485 | 0 | 2,743,950 | 0.0130 | 0.0260 | 0.550 | 0.515 | 0.0037 | 0% | pass |
| 2025-10-06 | `S2B_T10TDS_20251006T191842_L2A` | 3,114 | 109 | 2,773,353 | 0.0071 | 0.0175 | 0.732 | 0.400 | 0.0007 | 0% | pass |
| 2025-10-13 | `S2A_T10TDS_20251013T191828_L2A` | 16,875 | 182 | 2,733,674 | 0.0078 | 0.0196 | 0.770 | 0.398 | 0.0028 | 0% | pass |
| 2026-01-19 | `S2C_T10TDS_20260119T192057_L2A` | 51,649 | 29,688 | 2,741,048 | 0.0087 | 0.0295 | 1.000 | 0.292 | 0.0005 | 0% | pass |
| 2026-01-24 | `S2B_T10TDS_20260124T191811_L2A` | 276,645 | 31 | 2,650,833 | 0.0156 | 0.0349 | 0.853 | 0.427 | -0.0001 | 0% | pass |
| 2026-04-09 | `S2C_T10TDS_20260409T191236_L2A` | 29,093 | 0 | 2,630,675 | 0.0247 | 0.0453 | 0.733 | 0.519 | 0.0069 | 0% | pass |
| 2026-04-24 | `S2B_T10TDS_20260424T191614_L2A` | 322,740 | 0 | 2,549,442 | 0.0269 | 0.0429 | 0.404 | 0.622 | 0.0173 | 24% | pass |
| 2026-04-29 | `S2C_T10TDS_20260429T191243_L2A` | 148,582 | 2 | 2,741,354 | 0.0278 | 0.0441 | 0.345 | 0.631 | 0.0205 | 35% | pass |
| 2026-05-11 | `S2A_T10TDS_20260511T192118_L2A` | 1,201,939 | 0 | 1,601,762 | 0.0344 | 0.0470 | 0.291 | 0.729 | 0.0266 | 91% | failed: haze or glint |
| 2026-05-31 | `S2A_T10TDS_20260531T191831_L2A` | 15,412 | 0 | 2,738,263 | 0.0488 | 0.0609 | 0.184 | 0.804 | 0.0365 | 100% | failed: haze or glint |
| 2026-06-13 | `S2B_T10TDS_20260613T191801_L2A` | 5,882 | 23 | 2,761,544 | 0.0332 | 0.0450 | 0.250 | 0.688 | 0.0355 | 100% | failed: haze or glint |
| 2026-07-13 | `S2B_T10TDS_20260713T191733_L2A` | 7,898 | 0 | 2,761,452 | 0.0345 | 0.0480 | 0.256 | 0.713 | 0.0266 | 96% | failed: haze or glint |
| 2026-08-02 | `S2B_T10TDS_20260802T191550_L2A` | 968,954 | 0 | 2,335,898 | 0.0401 | 0.0559 | 0.284 | 0.722 | 0.0276 | 93% | failed: haze or glint |
| 2026-08-29 | `S2A_T10TDS_20260829T191829_L2A` | 1,304,554 | 5 | 1,959,266 | 0.0173 | 0.0330 | 0.543 | 0.546 | 0.0068 | 15% | pass |
| 2026-09-06 | `S2C_T10TDS_20260906T191705_L2A` | 126,992 | 0 | 2,737,495 | 0.0139 | 0.0255 | 0.410 | 0.545 | 0.0100 | 0% | pass |
| 2026-09-16 | `S2C_T10TDS_20260916T191726_L2A` | 3,978 | 68 | 2,741,147 | 0.0062 | 0.0175 | 0.696 | 0.387 | 0.0065 | 0% | pass |
| 2026-10-11 | `S2B_T10TDS_20261011T191653_L2A` | 18,284 | 12 | 2,758,629 | 0.0072 | 0.0204 | 0.743 | 0.359 | 0.0020 | 0% | pass |
| 2026-10-21 | `S2B_T10TDS_20261021T191431_L2A` | 11,300 | 130 | 2,766,614 | 0.0068 | 0.0160 | 0.706 | 0.429 | 0.0011 | 0% | pass |

The medians of a rejected scene are kept in its record for the audit trail. They describe haze or glint as much as water and should not be used.

Station values for the first five scenes (all records hold them). Water level is metres above MLLW at Astoria (9439040). Discharge is ft³/s at Port Westward (USGS-14246900), about 56 km upstream of the AOI.

| Acquired (UTC) | Water level, Astoria (m MLLW) | 3 h change, Astoria (m) | 3 h change, Cape Disappointment (m) | Wind, Astoria (m/s) | Tidally filtered discharge (ft³/s) | Instantaneous discharge (ft³/s) |
|---|---:|---:|---:|---:|---:|---:|
| 2025-04-14 19:22:02 | 1.069 | +1.129 | +1.255 | no observation | 310,000 | 428,000 |
| 2025-08-22 19:22:01 | 1.725 | +1.743 | +1.506 | 2.4 | 125,000 | 173,000 |
| 2025-09-16 19:21:39 | 1.647 | -0.017 | -0.189 | 5.0 | 83,200 | -97,600 |
| 2025-10-13 19:21:55 | 1.121 | -0.755 | -0.376 | 3.3 | 118,000 | 165,000 |
| 2026-04-24 19:21:37 | 0.573 | -1.367 | -1.342 | 2.5 | 294,000 | 376,000 |

Station values are the nearest non-null observation to the overpass (water level within 10 minutes, wind and discharge within 60), never interpolated. The three-hour change is the difference of two observed readings. A negative instantaneous discharge is the provider's value for upstream (flood-tide) flow at a tidal gauge.

## What changed on 2026-12-26

**Dark water is kept.** The code used to drop every pixel whose near-infrared reflectance was below zero, or whose red or green was at or below zero. Over dark water those small negative values are normal, and the product stores them on purpose. On 2026-01-19 the rule removed about half of the water and raised the median red reflectance from 0.0087 to 0.0122. On 2025-01-19 it removed about a third of it (median 0.0162, was 0.0178). 2025-10-13, 2026-01-24 and 2025-10-06 lost 2% to 7%, the other dates less than 1%.

**Hazy and glinting scenes are rejected.** The scene classification calls most hazy water and sun glint clear, so such scenes used to pass. A new check measures them at 1.6 µm.

How the 30 scenes fall on that measure, against the limit of 0.0215:

- 2025-07-13 stands alone at 0.1147. In true colour, thick haze or cloud covers its ocean.
- Eight more are above the limit, between 0.0220 and 0.0395: 2026-05-11, 2025-05-24, 2026-05-31, 2025-06-03, 2025-06-08, 2026-06-13, 2026-07-13 and 2026-08-02.
- 21 are below it, from about zero in winter to 0.0205.

The values run through the limit without a gap, so the scenes close to it could fall either way with a slightly different limit or a slightly different patch of sea. Just above: 2025-05-24 (0.0220) and 2025-06-08 (0.0245). Just below: 2026-04-29 (0.0205), 2025-08-02 (0.0196), 2026-04-24 (0.0173) and 2025-08-22 (0.0168). In the four just below, 3% to 35% of the offshore water is still above the limit. Measured over the viewer's wider ocean box, 2025-05-24 and 2025-06-08 would pass and the other seven would still be rejected.

All nine rejected scenes are between 11 May and 2 August, when the sun is highest (59° to 65°). That fits sun glint better than haze for most of them, but the check does not tell the two apart.

## Review of the first five scenes

Reviewed by Claude (the project's AI engineer) on 2026-12-21 from the preview and mask images made that day. The code was also reviewed independently with the Gemini CLI. That review did not look for haze or glint, and the other 25 scenes have had no review of their previews or masks. The owner has not reviewed any.

- **2025-04-14** (sentinel-2c): Water clear of cloud. Astoria reported no wind for the whole day (0 non-null of the returned rows), so the automated wind check fails; the gap is kept, not filled.
- **2025-08-22** (sentinel-2c): Water clear of cloud. Same scene as the earlier Sentinel pilot; the first record matched that run exactly, and the current one differs from it only by the pixel rule. Close to the haze limit.
- **2025-09-16** (sentinel-2b): Water clear of cloud; small cloud and shadow patches over land. Near slack water.
- **2025-10-13** (sentinel-2a): Water clear of cloud. The first record had lost 195,889 pixels to the old range rule, and an earlier version of this file blamed zero or negative red or green. That was wrong: 188,147 of them (96%) had near-infrared at or just below zero, 7,567 had only red or green at or below zero, and 175 had no data. All but the ones without a usable value are now kept.
- **2026-04-24** (sentinel-2b): Cloud, cirrus and shadow cover the north-east land and part of the inner bay; the masked area matches the cloud visible in the preview. Low water exposes more flats than on the other four dates. Close to the haze limit.

## Known limits

- Passing the haze check means haze or glint does not cover more than half of the offshore water in view. Some can remain, and it raises red reflectance too.
- "Excluded by pixel values" counts pixels with no data, clamped at the lowest value the product can store, or above reflectance 1.5 (`excluded_by_band_presence_or_reflectance_range`). On 2026-01-19 that is 29,688 pixels, almost all of them water whose near-infrared is stored as the no-data code while red and green have values. They are probably very dark, but the product gives no value, so they stay out.
- On very dark dates the median NDWI is at or near 1, its ceiling, because near-infrared is not measurably above zero. It says nothing more there.
- The water mask is scene-classification class 4/5/6 plus NDWI > 0, so exposed tidal flats move in and out of the water set with the tide. On the August scenes with more cloud, thin cloud edges that the classification misses can still count as water.
- Tile-wide catalog cloud cover is not AOI cloud cover: 2026-04-24 is 3.9% in the catalog and 8.5% of AOI pixels excluded.
- Three satellites (Sentinel-2A, 2B, 2C) are mixed; no cross-platform check has been done.
- All overpasses are near 19:22 UTC, so tide and season are sampled in a structured way, not at random. The haze check adds to this by removing mostly late spring and early summer.

The records feed `python -m estuary_intelligence.plume_view --video outputs/plume/plume.mp4`, which shows the passes in date order as separate still pictures. Its slideshow and the video leave out the images that the automated checks or a person rejected.
