# Open Sentinel-2 pilot

## Outcome

The first imagery-backed CEI sample was processed on 2026-12-07 from public Sentinel-2 Level-2A data indexed by Element 84 Earth Search and stored as public COGs in AWS. No Planet account, token, paid order, or imagery was used.

| Source | Selected observation | Nearest observation to satellite time |
| --- | --- | --- |
| Sentinel-2 L2A | `S2C_T10TDS_20250822T191956_L2A`, 2025-08-22 19:22:01 UTC, tile MGRS-10TDS; STAC cloud cover 0.002074% | AOI clipped to 3,785,537 10 m pixels; clear candidate fraction 99.79%; NDWI-positive pixels 2,758,061; median NDWI 0.294; median red reflectance 0.0166; green reflectance 0.0264; red/green ratio 0.633 |
| NOAA CO-OPS water level | Station 9439040, Astoria; 240 six-minute rows that day, metric, GMT, MLLW | 2025-08-22 19:24 UTC: 1.725 m, 1.98 min from scene time |
| NOAA CO-OPS wind | Station 9439040; 24 hourly rows that day, metric, GMT | 2025-08-22 19:00 UTC: 2.4 m/s from 191°, gust 4.1 m/s, 22.02 min from scene time |
| USGS discharge | Station USGS-14246900, Port Westward; 288 five-minute rows | 2025-08-22 19:20 UTC: 173,000 ft³/s, Approved, 2.02 min from scene time |
| USGS tidally filtered discharge | Same station; 24 hourly rows | 2025-08-22 19:00 UTC: 125,000 ft³/s, Provisional, 22.02 min from scene time |
| USGS turbidity | Same station; 288 five-minute rows, source unit `_FNU` | 2025-08-22 19:20 UTC: 2.8 FNU, Provisional, 2.02 min from scene time |

The optical numbers above are from the 2026-12-07 run. The pixel rule changed on 2026-12-26 (see below); the current record of the same scene is in `results/first_scenes/S2C_T10TDS_20250822T191956_L2A/`: median NDWI 0.2937, red 0.0166, green 0.0264, red/green 0.6331, over 2,758,300 NDWI-water pixels.

These station records are environmental context, not measurements at the satellite pixels. The Port Westward turbidity reading is a separate instrument measurement and has **not** calibrated the Sentinel reflectance proxies. No association or fish-location prediction was fitted.

## Reproduce

Install the existing project dependencies and package, then run:

```bash
python -m pip install -r requirements.txt
python -m pip install -e .
python -m estuary_intelligence.sentinel \
  --aoi config/aoi.geojson --start 2025-08-01 --end 2025-09-01 \
  --max-cloud-cover 30 --output-dir outputs/sentinel_pilot
python -m estuary_intelligence.insitu --source noaa-water --start 2025-08-22 --end 2025-08-22 --output outputs/pilot_2025_08_22/noaa-water.json
python -m estuary_intelligence.insitu --source noaa-wind --start 2025-08-22 --end 2025-08-22 --output outputs/pilot_2025_08_22/noaa-wind.json
python -m estuary_intelligence.insitu --source usgs-discharge --start 2025-08-22 --end 2025-08-22 --output outputs/pilot_2025_08_22/usgs-discharge.json
python -m estuary_intelligence.insitu --source usgs-tidal-flow --start 2025-08-22 --end 2025-08-22 --output outputs/pilot_2025_08_22/usgs-tidal-flow.json
python -m estuary_intelligence.insitu --source usgs-turbidity --start 2025-08-22 --end 2025-08-22 --output outputs/pilot_2025_08_22/usgs-turbidity.json
```

The optical process reads AOI windows from the remote COGs. It does not save raw image tiles. Output includes STAC item metadata (asset URLs removed), the scene-search candidates, `scene_features.csv`, and `sentinel_ndwi_proxy.png`. Environment outputs preserve every returned value, source unit, timestamp, quality/approval flag, and null; they are not interpolated.

## Implemented behavior and limits

- Earth Search STAC endpoint: `https://earth-search.aws.element84.com/v1/search`; collection `sentinel-2-c1-l2a`.
- Red, green, and NIR are Sentinel MSI B04, B03, and B08. The adapter honors each asset's STAC `raster:bands` scale and offset (this selected collection uses scale `0.0001` and offset `-0.1`); it does not assume Planet's scale convention.
- Pixel values: the no-data code (stored number 0) and the clamped floor (stored number 1, reflectance -0.0999) are left out; slightly negative reflectances over dark water are kept, because the product stores them on purpose. The 2026-12-07 run dropped them. `docs/FIRST_SCENE.md` gives the reasons and says how NDWI treats a negative band.
- Scene Classification Layer is 20 m; nearest-neighbor resampling aligns it to the 10 m optical grid. Classes 4/5/6 are kept as clear candidates; class 6 is also recorded as the independent SCL water label. Class 2, cloud, shadow, unclassified, cirrus, snow, and defective pixels are excluded. This is not a haze or glint correction. The 1.6 µm band (B11) is read as well, to measure how much haze or glint lies over the offshore water; the first-scene command rejects a scene on it (`docs/FIRST_SCENE.md`).
- NDWI-positive water and SCL water counts are both kept. The NDWI water mask is not independent ground truth and can miss turbid water; SCL class 6 can also misclassify.
- Search results are a point-in-time snapshot from Earth Search/AWS. Catalog updates can alter later search results; the selected item ID and item properties provide the immutable reference used for the sample.
- The repository's existing Planet extractor, Planet pagination protections, USGS pagination/client, NOAA requests, and provenance tests remain intact. Sentinel support is a separate adapter because UDM2 and Sentinel SCL have different quality semantics.

## Data access, reuse and attribution

- [Copernicus Sentinel-2 overview](https://dataspace.copernicus.eu/data-collections/copernicus-sentinel-missions/sentinel-2): Sentinel data are free for scientific and commercial users; Level-2A is atmospherically corrected surface reflectance. The overview notes geographic/temporal availability by product source, so this pilot resolves imagery via Earth Search's global cloud archive.
- [Copernicus Sentinel data legal notice](https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice): when modified data are communicated/distributed, identify them as “Contains modified Copernicus Sentinel data [Year]”. Use **Contains modified Copernicus Sentinel data 2025** for this derived visualization.
- [Earth Search STAC collection](https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a) and [AWS Open Data Registry record](https://registry.opendata.aws/sentinel-2-l2a-cogs/).
- [USGS Water Data OGC API docs](https://api.waterdata.usgs.gov/docs/ogcapi/) and [NOAA CO-OPS API docs](https://api.tidesandcurrents.noaa.gov/api/dev/).

Landsat Collection 2 Level-2 is also a viable openly reusable alternative: USGS offers global 30 m surface-reflectance products, states there are no use/redistribution restrictions, and requests source acknowledgement. It is lower resolution than Sentinel-2 and requires its own QA-bit and reflectance scale/offset handling (USGS Collection 2 SR: `DN * 0.0000275 - 0.2`). The project should implement this as a separate sensor adapter only after the Sentinel pilot has stabilized.
- [USGS Landsat Collection 2 Level-2 products](https://www.usgs.gov/landsat-missions/landsat-collection-2-level-2-science-products)
- [USGS Landsat Collection 2 surface reflectance](https://www.usgs.gov/landsat-missions/landsat-collection-2-surface-reflectance)
- [USGS Landsat cloud STAC discovery](https://www.usgs.gov/landsat-missions/landsat-commercial-cloud-data-access)

The Sentinel open-data terms make this a practical alternative to the unresolved Planet education agreement. This conclusion applies to Sentinel source data, not third-party portal content or other data used by CEI.

## Acceptance checks

Unit/fixture checks (no network):

```bash
python -m pytest -q
```

Live pilot acceptance for the command above:

1. STAC response includes selected item ID `S2C_T10TDS_20250822T191956_L2A` and acquisition timestamp `2025-08-22T19:22:01.484000Z` (catalog results may change; if not returned, inspect search candidates and record the replacement ID/date).
2. `scene_features.csv` has one row with positive AOI, clear, SCL-water and NDWI-water pixel counts; clear fraction is in `[0,1]`; reflectances and NDWI are finite; interpretation says exploratory proxies.
3. Plot is non-empty and carries an unvalidated-proxy caveat. Do not interpret its coloration as turbidity concentration or measured plume extent.
4. NOAA water and wind and all three USGS series return timestamped records for the chosen date; station, source units, time zones, and quality flags are preserved. Keep provisional and approved USGS readings distinguishable.
5. Environmental sample records are compared at their actual timestamps, with temporal lag documented. They are not joined as if spatially co-located labels.

## Remaining engineering before routine operations

1. Refine the rectangular AOI using an independently sourced coastline/water polygon and quantify shore/bottom/glint exclusions.
2. Add a versioned, cached scene inventory and retries/resume for STAC plus in-situ API collection; save request parameters, retrieval time, catalog/item IDs, and file hashes.
3. Extend the pilot across enough dates/seasons and use Landsat Collection 2 Level-2 as a 30 m cross-sensor comparison (different spectral response and resolution need harmonization).
4. Add wind direction/lag and discharge/tide-window feature engineering; retain missingness and quality status rather than filling gaps silently.
5. Obtain independent in-situ turbidity observations spatially representative of the plume, plus reflectance/turbidity calibration and held-out-date evaluation before saying “turbidity estimate”.
6. Add production monitoring for provider/API/schema changes. Planet account, product entitlements, download/publication permissions and commercial restrictions remain unverified and are not a dependency for this open pilot.
