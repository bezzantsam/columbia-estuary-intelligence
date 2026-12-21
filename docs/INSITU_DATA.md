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

## Estuary salinity and dissolved oxygen after October 2025 (survey of 2026-12-21)

Question: which public, machine-readable salinity (or conductivity) and dissolved-oxygen series
exist for the Columbia River estuary and mouth from November 2025 onward? Every row below is a
request made on **2026-12-21** (about 16:50–17:15 UTC from the project Mac unless marked *runner*, which
means the hosted capture run at 20:34 UTC, `captures/2026-12-21/manifest.json` on branch
`claude/capture-salinity-20261221`). The search box is 124.4–123.2° W, 46.0–46.4° N. The pilot
rectangle is 124.17–123.91° W, 46.175–46.345° N. These are **station measurements**. None of them is
a value at a satellite pixel, and nothing here is derived from imagery.

**Result.** One station still reports: **CMOP SATURN-04** (Mott Basin, 46.20361° N, 123.75857° W,
about 12 km east of the pilot rectangle). Its 30 cm pair is live with a lag of about a day and a
half, and its 6.2 m pair ran until autumn 2026. Nothing inside the pilot rectangle has reported
salinity or oxygen since 2025-11-14 (SATURN-03 and SATURN-07). No other provider has a continuous
series in the box for this period.

### (a) ERDDAP servers

| Request | Answer |
|---|---|
| `https://critfcweb.ohsu.edu/erddap/tabledap/allDatasets.csv?datasetID,title,institution,minLongitude,maxLongitude,minLatitude,maxLatitude,minTime,maxTime` (commas percent-encoded; also *runner*, sha256 `f53ab130…`) | HTTP 200, 154 entries. 150 are SATURN datasets in the box (stations saturn02, 03, 04, 07, 09); `saturn05_250_A_LOBO` (123.187° W, just east of the box) ended 2020-12-23. By newest `maxTime`: saturn04 only after 2025-11-17 (table below) |
| `https://erddap.nanoos.org/erddap/tabledap/allDatasets.csv?…` (same columns; `https://data.nanoos.org/erddap/…` answers 301 to it; also *runner*, sha256 `61283cc9…`) | HTTP 200, 115 entries. In the box: `CMOP_Ogi02` (SATURN-02, 2025-09-23 → 2025-10-25), `CMOP_Saturn03` (→ 2025-11-14), `CMOP_Saturn07` (2025-11-13 → 2025-11-14). No SATURN-04 dataset. The rest are Puget Sound / Hood Canal moorings (ORCA, Bellingham Bay), the Cha'ba mooring and Olympic-coast landers (Quileute, OCNMS; ≥ 47.3° N), CB-06 off Coos Bay (43.3° N), gliders and Backyard Buoys wave buoys. No NERRS, Washington Ecology or tribal dataset in the box |
| `https://erddap.sensors.ioos.us/erddap/tabledap/allDatasets.csv?…&maxLongitude>=-124.4&minLongitude<=-123.2&maxLatitude>=46.0&minLatitude<=46.4` (percent-encoded) | HTTP 200, 90 entries. With salinity/oxygen variables: `gov_noaa_ndbc_sefo3` (SATURN-04; this copy ends 2026-01-14), `gov_noaa_ndbc_seto3` (SATURN-03, → 2025-11-14), `gov_noaa_ndbc_46116` (SATURN-07, → 2025-11-14), `gov_noaa_ndbc_46096` (SATURN-02, → 2023-01-19), `ism-nanoos-cmop_saturn03` (→ 2025-11-14). The rest: CO-OPS water-level/prediction stations, CDIP 162 waves, KAST weather, USGS Naselle River, RAWS, and 56 gliders whose tracks cross the box offshore (newest ends 2026-10-21) |

SATURN datasets on the CRITFC server with salinity or oxygen and any row on or after 2025-11-01
(`…/tabledap/<id>.csv?time&time>=2025-11-01T00:00:00Z&orderByMinMax("time")` and `&orderByCount("")`,
percent-encoded; depth and units from `…/info/<id>/index.csv`):

| Dataset | Variables (provider units) | Depth | First row ≥ 2025-11-01 | Last row | Rows | In pipeline |
|---|---|---|---|---|---:|---|
| `saturn04_30_B_CT` | temperature (degree_C), salinity (1), conductivity | 30 cm below the water surface (floating) | 2025-11-01T00:00:41Z | 2026-12-19T23:56:51Z | 272,845 | yes |
| `saturn04_30_F_Oxygen` | oxygen (ml/l), oxygensat (percent) | 30 cm below the water surface | 2025-11-01T00:09:00Z | 2026-12-19T23:43:00Z | 15,995 | yes |
| `saturn04_620_A_CT` | temperature, salinity, conductivity | 620 cm, nominal, relative to mean sea level (fixed) | 2025-11-01T00:05:55Z | 2026-11-03T20:41:51Z | 82,634 | **added 2026-12-21** |
| `saturn04_620_A_Oxygen` | oxygen (ml/l), oxygensat (percent) | 620 cm, nominal, relative to mean sea level | 2025-11-01T00:24:00Z | 2026-10-27T19:03:00Z | 14,127 | **added 2026-12-21** |
| `saturn04_88888_A_Oxygen` | oxygen, oxygensat | none: "The depth 88888 indicates the use of de-ionized water was used for quality assessment. This is not a real depth." | 2025-11-04T18:19:56Z | 2026-11-20T22:57:37Z | 5,781 | no (not river water) |
| saturn03 (`_240_A_`, `_820_A_`, `_1300_R_` CT and Oxygen), inside the pilot rectangle | as above | 240 / 820 / 1300 cm, mean sea level | | 2025-11-14T21:17–21:39Z (`maxTime`) | not counted | 240 and 1300 yes; 820 no |
| saturn07 (`_100_F_CT`, `_100_F_Oxygen`), inside the pilot rectangle | as above | 100 cm below the water surface | | 2025-11-14T22:01Z / 2025-11-13T20:03Z (`maxTime`) | not counted | yes |
| saturn02 (six depths 100–3500 cm), saturn09 | | | none | 2025-10-23/25; 2023-12-05 (`maxTime`) | 0 | 100 cm and 50 cm yes |

A request for the 6.2 m CT sensor on 2026-12-01 returns HTTP 404 with ERDDAP's "Your query produced no
matching results. (time>=2026-12-01T00:00:00Z is outside of the variable's actual_range:
2023-09-01T08:00:04Z to 2026-11-03T20:41:51Z)" (*runner*; fixture
`cmop_nodata_404_saturn04_620_A_CT_20261201.txt`). Why the 6.2 m pair stopped is not stated by the
provider and was not asked.

### (b) NOAA CO-OPS

| Request | Answer |
|---|---|
| `https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json?type=cond` | HTTP 200, 27 conductivity stations nationally, **none** in the box (nearest are in Alaska) |
| `…/stations.json?type=` `waterlevels`, `physocean`, `met`, `watertemp`, `waterlevelsandmet`, `historicphysocean`, `partnerstations`, `othercoastalstations` | Active in the box: 9439040 Astoria, 9440581 Cape Disappointment, 9440569 Skamokawa, 9439099 Wauna (the last three carry the PORTS affiliation). `historicphysocean` adds 9439011 Hammond. Partner / other-coastal lists: 0 stations returned |
| `…/stations/<id>/sensors.json` for those four | No conductivity sensor at any. Astoria lists a water-temperature sensor with status 0; the others list water level only |
| `…/webapi/ports.json` | HTTP 200, 43 PORTS; `cr` = Lower Columbia River PORTS. The per-PORTS station list endpoints tried (`ports/cr.json`, `ports/cr/stations.json`) are 404; the PORTS stations in the box are the three above |
| `https://api.tidesandcurrents.noaa.gov/api/prod/datagetter?station=<id>&product=<conductivity or salinity>&begin_date=…&end_date=…&time_zone=gmt&units=metric&format=json` for 9439040, 9440581, 9440569, 9439099, 9439011 × three windows (2025-11-01–30, 2026-07-01–31, 2026-12-01–20): 30 requests | All 30: "No data was found. This product may not be offered at this station at the requested time." (Astoria salinity, December window, also *runner*: fixture `coops_nodata_salinity_9439040_20261201.json`) |

### (c) USGS

| Request | Answer |
|---|---|
| `https://api.waterdata.usgs.gov/ogcapi/v1/collections/time-series-metadata/items?bbox=-124.4,46.0,-123.2,46.4&parameter_code=00095&f=json&limit=500` (specific conductance; also *runner*) | 8 series at two sites, USGS-460939123201600 (2009-05-28 → 2014-08-05) and USGS-461518123285700 (2014-04-11 → 2014-08-05), uS/cm. Nothing after 2014 |
| same with `parameter_code=00300` (dissolved oxygen; also *runner*) | 8 series at the same two sites and dates, mg/l. Nothing after 2014 |
| same with `00480` (salinity), `00301` (oxygen percent saturation), `90860` (salinity) | 0 series each |
| `…/time-series-metadata/items?monitoring_location_id=USGS-14246900&f=json&limit=500` (Port Westward, 123.18° W, just east of the box) | Specific conductance 00095 daily series ended 2003-09-30; no oxygen or salinity series. Turbidity and discharge are current (already ingested) |

### (d) NDBC / IOOS

| Request | Answer |
|---|---|
| `https://www.ndbc.noaa.gov/activestations.xml` (created 2026-12-21T17:00:05 UTC, 1,357 stations) | 17 stations within 45.5–47.0° N, 125.5–123.0° W. The SATURN stations are listed (46096, 46116, 46117, `sefo3`, `seto3`, `srfw1`) but all with `waterquality="n"` |
| `https://www.ndbc.noaa.gov/data/realtime2/<ID>.ocean` for all 17 | HTTP 404 for every one except **46099** (OOI Westport Shelf, 46.988° N, 124.567° W): 200, salinity 31.62 psu at 1.1 m at 2026-12-21 14:50 UTC, oxygen columns `MM`. It is about 80 km north of the mouth on the open shelf, so it was not ingested as an estuary series |
| `…/realtime2/SEFO3.txt`, `SEFO3.ocean`, `46096.txt` | 404 |

### (e) State agencies and the Water Quality Portal

| Request | Answer |
|---|---|
| `https://waterqualitydata.us/data/Result/search?bBox=-124.4,46.0,-123.2,46.4&characteristicName=Salinity;Dissolved oxygen (DO);Specific conductance;Conductivity&startDateLo=11-01-2025&mimeType=csv&dataProfile=narrowResult` (the `www.` host presents a certificate for `*.epa.gov` and fails verification; the bare host works) | HTTP 200, 52 results, all Oregon DEQ **grab samples** (conductivity in umho/cm and dissolved oxygen in mg/L, 4–6 visits per site, 2025-12-01 → 2026-09-08) at five sites south of the estuary: Skipanon River at Hwy 101, Lewis & Clark River at Logan Road, Klaskanine River at Olney, Youngs River at Youngs River Loop Road, Cullaby Lake. No salinity results, no mainstem or mouth site, no Washington Ecology or tribal results. Not ingested: discrete samples in tributaries, not a continuous estuary series |
| Oregon DEQ AWQMS, `https://ordeq.gselements.com/LandingPage.aspx` (linked from `https://www.oregon.gov/deq/wq/Pages/WQdata.aspx`) | Redirects to a sign-in page; `…/api`, `…/api/v1`, `…/api/MonitoringLocations` are 404. No public API found. `https://orwater.deq.state.or.us/` did not connect. DEQ's results reach the Water Quality Portal (row above) |
| Washington Ecology continuous freshwater network, `https://gis.ecology.wa.gov/serverext/rest/services/EAP/FlowMonitoringNetwork/MapServer/0/query` with the box as an envelope | 6 stations, all on tributaries (Chinook River ×2, Elochoman River, Grays River, Bear Branch, Mill Creek); none on the estuary |
| Washington Ecology marine data: `https://apps.ecology.wa.gov/eim/search/default.aspx` | Redirects to a download sign-in. `https://api.us.socrata.com/api/catalog/v1?domains=data.wa.gov&q=marine water salinity mooring` returns 3 unrelated datasets. No public API found, and no Ecology dataset in the box on NANOOS ERDDAP or the Water Quality Portal |

**Not checked:** the NERRS Centralized Data Management Office (no request made; neither Pacific
Northwest reserve, South Slough and Padilla Bay, is in this estuary); the OOI data portal beyond
the NDBC copy of 46099; anything that needs an account or a request to a person.

### What was added, and the live run

`cmop_saturn` gained `saturn04_620_A_CT` and `saturn04_620_A_Oxygen` (same server, columns, units and
QC flags as the existing datasets; nothing interpolated or filled; oxygen ml/l → mg/L through
`ingest/units.py` with the provider value kept in `original_value`).

Live run from the project Mac on 2026-12-21 (20:34:22–20:40:06 UTC), into a temporary store:

```bash
python -m estuary_intelligence.ingest --data-dir <scratch>/store backfill --source cmop_saturn --start 2025-11-01 --end 2026-12-20
```

Status `succeeded`, 196 requests, **801,280 observation rows**, no nulls. Every 31-day window with
no rows came back as the provider's HTTP 404 "no matching results" and is recorded as a note. The
row counts for the four SATURN-04 datasets equal the server's own `orderByCount` figures above.

| station | dataset | depth_m | variable (stored unit; provider unit) | rows | first (UTC) | last (UTC) | min – max as stored | provider QC flags (rows) |
|---|---|---:|---|---:|---|---|---|---|
| saturn04 | saturn04_30_B_CT | 0.3 | salinity (PSU; "1") | 272,845 | 2025-11-01T00:00:41Z | 2026-12-19T23:56:51Z | −0.347 – 59.0 | 2: 272,825 (−0.347 – 10.872); 5: 20 (40.0 – 59.0) |
| saturn04 | saturn04_30_B_CT | 0.3 | water_temperature (degC; degree_C) | 272,845 | same | same | 0.0 – 80.0 | 2: 272,830 (0.0 – 27.995); 5: 15 (28.006 – 80.0) |
| saturn04 | saturn04_30_F_Oxygen | 0.3 | dissolved_oxygen (mg/L; ml/l × 1.42905) | 15,995 | 2025-11-01T00:09:00Z | 2026-12-19T23:43:00Z | 6.465 – 12.006 | 1: 15,424; 2: 511; 5: 60 |
| saturn04 | saturn04_30_F_Oxygen | 0.3 | dissolved_oxygen_saturation (%; percent) | 15,995 | same | same | 70.091 – 106.055 | 1: 15,424; 2: 511; 5: 60 |
| saturn04 | saturn04_620_A_CT | 6.2 | salinity (PSU; "1") | 82,634 | 2025-11-01T00:05:55Z | 2026-11-03T20:41:51Z | 0.049 – 28.0 | 2: 82,634 |
| saturn04 | saturn04_620_A_CT | 6.2 | water_temperature (degC) | 82,634 | same | same | 0.073 – 22.592 | 2: 82,634 |
| saturn04 | saturn04_620_A_Oxygen | 6.2 | dissolved_oxygen (mg/L) | 14,127 | 2025-11-01T00:24:00Z | 2026-10-27T19:03:00Z | 3.274 – 11.252 | 1: 13,950; 2: 158; 4: 4; 5: 15 |
| saturn04 | saturn04_620_A_Oxygen | 6.2 | dissolved_oxygen_saturation (%) | 14,127 | same | same | 37.371 – 105.112 | 1: 13,950; 2: 158; 4: 4; 5: 15 |
| saturn03 | saturn03_240_A_CT | 2.4 | salinity / water_temperature | 3,333 each | 2025-11-01T00:06:00Z | 2025-11-14T21:17:59Z | 2.711 – 31.719 PSU; 12.006 – 13.813 degC | 2 (salinity), 0 (temperature) |
| saturn03 | saturn03_240_A_Oxygen | 2.4 | dissolved_oxygen / _saturation | 3,211 each | 2025-11-01T00:11:00Z | 2025-11-14T21:17:00Z | 7.846 – 9.140 mg/L; 84.484 – 94.856 % | 0 (oxygen), 2 (saturation) |
| saturn03 | saturn03_1300_R_CT | 13.0 | salinity / water_temperature | 3,339 each | 2025-11-01T00:01:59Z | 2025-11-14T21:39:59Z | 3.323 – 31.911 PSU; 12.267 – 15.507 degC | 2, 0 |
| saturn03 | saturn03_1300_R_Oxygen | 13.0 | dissolved_oxygen / _saturation | 3,224 each | 2025-11-01T00:01:00Z | 2025-11-14T21:39:00Z | 7.332 – 9.146 mg/L; 83.495 – 94.803 % | 0, 2 |
| saturn07 | saturn07_100_F_CT | 1.0 | salinity / water_temperature | 1,761 each | 2025-11-01T08:23:56Z | 2025-11-14T22:01:56Z | 7.753 – 17.397 PSU; 11.604 – 13.603 degC | 2 |
| saturn07 | saturn07_100_F_Oxygen | 1.0 | dissolved_oxygen / _saturation | 171 each | 2025-11-01T10:07:00Z | 2025-11-13T20:03:00Z | −2.392 – 22.350 mg/L; −23.422 – 223.102 % | 5 and 2 |
| saturn02, saturn09 | all four datasets | | | 0 | | | | every window: no data |

Reading these numbers:

- Values are stored exactly as delivered. The provider's flag is kept and nothing is dropped, so
  the flag-5 ("bad_data") rows and the impossible saturn07 oxygen values are in the store; filter on
  `quality_flag` and use the `observations_screened` view before any analysis.
- Flag 2 means "probably_good_data", not verified. A few flag-2 extremes in the 6.2 m CT series
  look like sensor artefacts rather than river conditions (two temperatures below 2 °C, one
  salinity of exactly 28.0 above a next-highest 26.656) and were not investigated further.
- Both depths are mostly fresh (flag-2 median salinity 0.36 at 30 cm, 0.42 at 6.2 m), but the
  deeper sensor sees more salt: 95th / 99th percentile 12.1 / 19.1 at 6.2 m against 3.5 / 6.1 at
  30 cm (30 cm maximum 10.9). The two depths are different measurements and must not be averaged
  or substituted for each other.
- After 2025-11-14 there is no salinity or oxygen observation inside the pilot rectangle from any
  public machine-readable source found in this survey; after 2026-11-03 the only one anywhere in
  the estuary is the SATURN-04 30 cm pair.
