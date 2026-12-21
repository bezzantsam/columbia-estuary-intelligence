# In-situ environmental data (NOAA CO-OPS + USGS)

This project uses NOAA and USGS station observations to place satellite optical features into environmental context. **These measurements are at monitoring stations, not at the satellite pixel.** Correlation with upstream turbidity is *not* a validation of offshore sediment concentration.

## Selected monitoring sites

- **USGS-14246900**, Columbia River at Port Westward near Quincy, Oregon. Continuous discharge (parameter \`00060\`), tidally filtered discharge (\`72137\`), and turbidity (\`63680\`). USGS identifies turbidity here in **FNU**, and the discharge in **ft³/s**. Check each returned \`unit_of_measure\` before analysis, rather than assuming metric units. The station also has regression-estimated sediment series which are *not* direct sediment samples.
- **NOAA 9439040**, Astoria, Oregon (Tongue Point). Observed water levels, relative to MLLW in the initial client, are reported in **meters**, and wind speed in **m/s** with a direction in degrees. Times are returned in **GMT/UTC**.

Station evidence:
- https://waterdata.usgs.gov/monitoring-location/USGS-14246900/
- https://tidesandcurrents.noaa.gov/stationhome.html?id=9439040
- https://api.waterdata.usgs.gov/docs/ogcapi/
- https://api.tidesandcurrents.noaa.gov/api/dev

## Usage

Install the package and dependencies:

\`\`\`bash
python -m pip install -e . pytest
python -m pytest -q
\`\`\`

Retrieve short windows (inclusive start/end dates; at most 28 days per request):

\`\`\`bash
python -m estuary_intelligence.insitu --source noaa-water --start 2026-07-01 --end 2026-07-07 --output outputs/noaa_water.csv
python -m estuary_intelligence.insitu --source noaa-wind --start 2026-07-01 --end 2026-07-07 --output outputs/noaa_wind.csv
python -m estuary_intelligence.insitu --source usgs-turbidity --start 2026-07-01 --end 2026-07-07 --output outputs/usgs_turbidity.csv
python -m estuary_intelligence.insitu --source usgs-tidal-flow --start 2026-07-01 --end 2026-07-07 --output outputs/usgs_tidal_flow.csv
\`\`\`

USGS accepts an optional API key, set **locally** as \`USGS_API_KEY\`, for applicable rate-limit benefits. Never commit it. No Planet API key is required for these environmental data sources.

## Safety and scientific conventions

1. Keep \`timestamp_utc\` in ISO-8601. NOAA's \`time_zone=gmt\` is UTC; the USGS endpoint provides timezone-qualified timestamps.
2. Data from NOAA water levels have datum **MLLW**. Do not combine with NAVD88, predictions, or another vertical reference without explicitly converting datums.
3. Do not assume all returned records are verified: preserve provisional/approved flags and quality codes.
4. Preserve nulls and gaps instead of interpolating without a documented method.
5. Keep the public live check outside CI. The automated suite substitutes synthetic timestamps and provider responses.

## July 1–7, 2026 station validation

The live audit, `station-validation-2026-07-01-to-07-live.json`, covers **July 1 00:00 through July 8 00:00 UTC, exclusive**. It contains 5,900 observations from five feeds. All feeds begin July 1 at 00:00 UTC and end on July 7. The table shows observed cadence and completeness against the corresponding grid.

| Feed | Last July 7 UTC time and observed cadence | Rows / expected slots | Missing slots | Units and datum | Quality on all rows |
| --- | --- | ---: | ---: | --- | --- |
| Astoria water level | 23:54, 6 min | 1,680 / 1,680 | 0 | m, MLLW | `f=0,0,0,0`, `q=v` |
| Astoria wind | 23:00, hourly | 168 / 168 | 0 | m/s speed and gust, degrees direction | `f=0,0` |
| Port Westward turbidity `63680` | 23:55, 5 min | 1,976 / 2,016 | 40 | `_FNU` (FNU) | Provisional |
| Port Westward discharge `00060` | 23:55, 5 min | 1,981 / 2,016 | 35 | `ft^3/s` | Provisional |
| Port Westward tidal flow `72137` | 23:00, hourly outside one gap | 95 / 168 hourly slots | 73 | `ft^3/s` | Provisional |

No feed had duplicate timestamps or null measurements, including wind direction and gust. USGS qualifiers were null. Water level is the only measurement with a vertical datum. Each USGS feed used one series ID across the week. Turbidity was `6ea64e1f9cb44444a3eacb13fe4b55a9`, instantaneous discharge was `94e23e3ff66c4a03bac2bd11acb8e7a8`, and tidal flow was `af26c2e227a34fc898a501b17b409989`. The NOAA records carry the station and product identifiers. [NOAA flags and verification codes](https://api.tidesandcurrents.noaa.gov/api/dev/responseHelp.html) · [USGS continuous observation schema](https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/schema?f=html)

Turbidity has four missing runs, with 37 missing slots on July 2 and three on July 3. Its longest interval between observations was 2 h 50 min, from July 2 18:20 to 21:10 UTC. Instantaneous discharge has one 3-hour interval between observations, from July 2 18:05 to 21:05 UTC.

### Tidal-flow interval

The 74-hour interval runs from **July 1 07:00 to July 4 09:00 UTC**. It leaves 73 intervening hourly slots absent, from July 1 08:00 through July 4 08:00 UTC. The other 93 intervals were exactly one hour, with the same series ID on both sides. Daily row counts were 8, 0, 0, 15, 24, 24, and 24. The hourly missing count here applies to this audit window. The general matcher leaves the tidal-flow reference interval unset.

The July 2 instantaneous-discharge outage falls inside this gap. The missing tidal-flow timestamps extend roughly 35 hours on each side of that outage, consistent with a centered tide filter that needs a continuous input window. USGS documents that pattern at other stations. The saved data establish the overlap and timing, while the exact processing configuration at Port Westward remains unknown. [USGS computation of daily discharge](https://pubs.usgs.gov/sir/2005/5004/sir20055004.pdf) · [USGS filter-gap example](https://pubs.usgs.gov/of/2022/1024/ofr20221024.pdf)

### Public acquisition metadata and station join

The catalog query uses the pilot rectangle in `config/aoi.geojson`, the same UTC window, and a positive footprint intersection. The manifest records the STAC scene ID and UTC acquisition timestamp, source item URL, original footprint, and the fraction of the rectangular AOI covered by that footprint. The fraction uses planar longitude and latitude for this small AOI. Catalog cloud percentages are scene-level metadata. All cloud percentages qualify for this timing check. [Earth Search Sentinel-2 collection](https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a) · [USGS Landsat STAC API](https://landsatlook.usgs.gov/stac-server/api.html)

The Earth Search and LandsatLook item queries failed at DNS resolution from the execution environment. `acquisition-manifest-2026-07-01-to-07.json` records both exact query URLs and the connection errors. The companion join report has status `catalog_unverified`. No real-scene offsets or unmatched feeds can be reported from this run. A complete response yielding zero positive-overlap scenes is recorded separately as `no_qualifying_scenes`.

The follow-up Mac run completed both catalog searches. It found four overlapping STAC records representing three overpasses. Two Sentinel-2 tiles on July 3 matched four station feeds each and had no tidal-flow match during the 74-hour gap. Landsat 8 on July 5 and Landsat 9 on July 6 matched all five feeds. The station join matched 18 of 20 scene–feed pairs. One Sentinel-2 tile overlaps roughly 0.09% of the AOI, while its adjacent tile covers the full AOI. These timing matches use scene footprints and scene-level cloud metadata. The later pixel audit accepted the July 3 Sentinel-2 overpass. The July 5 and 6 Landsat optical decisions remain blocked on required raster reads. The private artifacts are `acquisition-manifest-2026-07-01-to-07-mac.json` and `acquisition-station-join-2026-07-01-to-07-mac.json`.

Signed offset is station time minus acquisition time. Inclusive tolerances are ±180 s for NOAA water level, ±1,800 s for NOAA wind and USGS tidal flow, and ±150 s for USGS turbidity and instantaneous discharge. Equal-distance ties go to the earlier row. The join preserves provider flags and a closest null retains status `null_value` and its offset. A feed with no observation within tolerance receives `no_match`.

## Rerun the check and join

Run from the repository root with Python and `requests` installed. These commands use the project's local virtual environment.

```bash
cei_artifacts="$HOME/project-coordination/artifacts/columbia-estuary-public-station-pilot"
env -u USGS_API_KEY PYTHONPATH=src .venv/bin/python -m estuary_intelligence.station_match \
  --start 2026-07-01 --end 2026-07-07 \
  --acquisitions tests/fixtures/synthetic_acquisitions_week.json --acquisition-kind synthetic \
  --output "$cei_artifacts/station-validation-2026-07-01-to-07-live.json"
```

To query public metadata and match against the saved live audit, run the following from the repository root.

```bash
cei_artifacts="$HOME/project-coordination/artifacts/columbia-estuary-public-station-pilot"
PYTHONPATH=src .venv/bin/python -m estuary_intelligence.public_acquisitions \
  --station-report "$cei_artifacts/station-validation-2026-07-01-to-07-live.json" \
  --manifest "$cei_artifacts/acquisition-manifest-2026-07-01-to-07.json" \
  --join-report "$cei_artifacts/acquisition-station-join-2026-07-01-to-07.json"
```

Append `--catalog sentinel2 --stac "$cei_artifacts/sentinel2-stac.json"` to replay a saved Earth Search response offline. Use `--catalog landsat` for a saved LandsatLook response. A saved response with a next-page link is marked incomplete. The input file digests make the join reproducible.

The report records normalized observations, input SHA-256 hashes for file inputs, coverage per product, and offsets per acquisition plus a per-feed summary. Reference-grid gaps apply only inside the half-open observation window. A partial-day replay counts grid slots from the opening timestamp through the last slot before the closing timestamp. The NOAA grid starts at UTC midnight. The 5-minute USGS grids use the phase of the first in-window timestamp. Compare the reference gaps with observed intervals and series IDs before interpreting them. A fetch failure exits nonzero without writing a report.

## Upstream lag

The tolerance measures timestamp proximity. Port Westward is upstream of the coastal plume, and advection, tidal reversals, and mixing can change both the timing and the signal. This check applies zero travel-time correction. Tidally filtered discharge supplies background flow context. The two-sided matches can use observations after an acquisition and apply to retrospective comparisons.
