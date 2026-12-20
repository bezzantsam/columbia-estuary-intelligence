# Source inventory: Columbia Estuary Intelligence

The first live checks ran on 2026-12-19/20 UTC. **Status** means:
- **PIPELINE**: a pipeline in `src/estuary_intelligence/ingest/sources/` fetched real data from the source.
- **VERIFIED**: the endpoint was fetched and returned real data, but no pipeline exists yet.
- **PARTIAL**: the data exists only as PDFs, HTML reports or a manual download.
- **NOT FOUND**: no machine-reachable public source was confirmed.

An entry's "Years" range comes from provider metadata when the provider exposes it, for example the USGS `time-series-metadata` collection and the ERDDAP `time_coverage_*` attributes. Otherwise it is marked as unverified.

## Pipelines (working)

| source_id | Official source | Access | Stations / extent | Years | Resolution | Format | Update | License |
|---|---|---|---|---|---|---|---|---|
| `noaa_coops` | NOAA CO-OPS Tides & Currents | REST `api.tidesandcurrents.noaa.gov/api/prod/datagetter` (no key) | 9439040 Astoria (water level MLLW, 6-min predictions, air temp, wind), 9440422 Longview (water temp) | Astoria 6-min water level confirmed back to 1996-01-01 (earlier exists, not checked) | 6 min | JSON | near real time, verified data after QC | US Government work, public domain |
| `usgs_waterdata` | USGS Water Data OGC API | REST `api.waterdata.usgs.gov/ogcapi/v1/collections/{continuous,daily}/items` (optional `USGS_API_KEY`) | 14246900 Port Westward (Q, tidally filtered Q, turbidity, stage), 14144700 Vancouver (Q), 14105700 The Dalles (Q, water temp) | Daily Q: 14246900 from 1968, 14105700 from 1878, 14144700 from 1963. Instantaneous: 14246900 from 1991, 14105700 from 1989, 14144700 from 2016. Turbidity at 14246900 from 2015 | 5–15 min; daily | GeoJSON | near real time; provisional → approved | Public domain |
| `ndbc` | NOAA National Data Buoy Center | HTTPS files: `data/historical/stdmet/{id}h{yr}.txt.gz`, `data/stdmet/{Mon}/{id}.txt`, `data/realtime2/{id}.txt` | 46029 Columbia River Bar (20 NM W), 46243 Clatsop Spit (CDIP 162) | 46029 annual files back to at least 1995 (1984 deployment not checked) | 10–30 min | whitespace text | realtime 45 d (unQC'd); monthly/annual archives after QC | Public domain; 46243 operated by Scripps CDIP |
| `ncei_ghcnd` | NOAA NCEI GHCN-Daily | REST `www.ncei.noaa.gov/access/services/data/v1` (dataset `daily-summaries`) | USW00094224 Astoria Regional Airport | multi-decade (start not checked) | daily (local standard day) | JSON | daily, recent days back-filled | Public domain |
| `erddap_oisst` | NOAA OISST v2.1 via NOAA CoastWatch ERDDAP | griddap `coastwatch.pfeg.noaa.gov/erddap/griddap/ncdcOisst21Agg_LonPM180` | six 0.25° cells, 46.125–46.375 N, 124.625–124.125 W | 1981-09-01 → ~2 weeks before today | 0.25°, daily | CSV | daily, ~2-week lag | Free use and redistribution; no warranty (dataset license attribute) |

## Checked but not ingested (yet)

| Topic | Finding |
|---|---|
| Salinity / conductivity / water temperature at CO-OPS estuary stations | Astoria, Cape Disappointment 9440581, Skamokawa 9440569 and Wauna 9439099 all return "No data was found" for salinity, conductivity and water temperature (2026-12-01/02). Longview has water temperature, so it was ingested. |
| CO-OPS current stations | The active-stations metadata API (`mdapi .../stations.json?type=currents`, 84 stations) lists none inside 45.9–46.5 N, 122.8–124.3 W. |
| NWS observations | `api.weather.gov/stations/KAST/observations` returned 200 (near real time). The NCEI daily series already covers history, so it is not ingested. |
| NDBC 46089 | It is live, but it sits 85 NM WNW of Tillamook, too far offshore for the estuary, so it was dropped. |
| USGS stations inside the estuary box (46.0–46.4 N, 124.15–123.2 W) | Only 12010000 (Naselle R.) and 14252950 (depth to bottom, ended 2026-06) are active, so neither was added. |

<!-- FISHERIES-AND-ESTUARY-SECTION -->
