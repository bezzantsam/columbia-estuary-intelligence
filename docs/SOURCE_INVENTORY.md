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
| `odfw_buoy10` | ODFW Columbia River sport-fishery updates, Buoy 10 (Oregon) season summaries | PDFs linked as `docs/B10_YYYY.pdf` from `dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp`, discovered from the page each run (no key) | Buoy 10 fishery, Oregon side (`buoy10_odfw`); no coordinates | 2023–2026 (only years linked; 2008–2022 are separate lower-Columbia summary PDFs, not parsed) | daily (local day), ~Jul 31–Nov 2 | PDF with text layer (pypdf, optional `[pdf]` extra; no OCR) | in season, PDF replaced as the season goes on | Oregon state public record; no license stated |

## Checked but not ingested (yet)

| Topic | Finding |
|---|---|
| Salinity / conductivity / water temperature at CO-OPS estuary stations | Astoria, Cape Disappointment 9440581, Skamokawa 9440569 and Wauna 9439099 all return "No data was found" for salinity, conductivity and water temperature (2026-12-01/02). Longview has water temperature, so it was ingested. |
| CO-OPS current stations | The active-stations metadata API (`mdapi .../stations.json?type=currents`, 84 stations) lists none inside 45.9–46.5 N, 122.8–124.3 W. |
| NWS observations | `api.weather.gov/stations/KAST/observations` returned 200 (near real time). The NCEI daily series already covers history, so it is not ingested. |
| NDBC 46089 | It is live, but it sits 85 NM WNW of Tillamook, too far offshore for the estuary, so it was dropped. |
| USGS stations inside the estuary box (46.0–46.4 N, 124.15–123.2 W) | Only 12010000 (Naselle R.) and 14252950 (depth to bottom, ended 2026-06) are active, so neither was added. |

## Fisheries, water-quality, bathymetry and currents (checked 2026-12-19 with curl)

| Topic | Official source and access | Years | Resolution / format | Update | Status |
|---|---|---|---|---|---|
| Salinity, DO, temperature, turbidity in the estuary | CMOP SATURN network (OHSU/CRITFC) ERDDAP `https://critfcweb.ohsu.edu/erddap`, tabledap. Stations: saturn04 Astoria (live), saturn02 mouth (to 2025-10), saturn03, saturn07, saturn09 | e.g. saturn02_100_F_CT from 2004; saturn04 oxygen from 2009 | 1–2 min; CSV; depth in cm; `_qc` flags | live (saturn04) | **PIPELINE** `cmop_saturn`: 12 datasets (CT and Oxygen at saturn04, 03, 02, 07, 09). saturn04 is live; saturn02, 03 and 07 end 2025-10/11; saturn09 ends 2023-12. Oxygen comes in ml/L and is converted to mg/L (×1.42905). QC codes 0–9 are stored raw. saturn07 oxygen has impossible negative values flagged 2, so a plausibility screen is needed. Dataset license: "may be redistributed and used without restriction". NCEI archive copies: accessions 0162617 (SATURN-03) and 0162185 (SATURN-09) |
| Bottom temperature (shelf) | NWFSC Groundfish Bottom Trawl Survey, `https://www.webapps.nwfsc.noaa.gov/trips/api/v1/source/trawl.operation_haul_fact/selection.json?filters=date_dim$year=YYYY` | 2003–2025 (WCGBTS; the table also holds 1990s–2000s AFSC/NWFSC slope surveys, skipped) | per haul, May–Oct; JSON | annual | **PIPELINE** `nwfsc_trawl` (dataset `haul`): bottom temperature, salinity, DO (ml/L→mg/L) per tow inside lat 45.8–46.8, lon −125.0 to −123.8; 2022: 35 tows, 2023: 42. Dates are local days (API time field is date-only). Offshore shelf only (55–1100 m); no estuary hauls. `/variables` returns the full table, not a field list. Public domain (NOAA) |
| NOAA trawl catch (incl. Dungeness *Cancer magister*) | Same API, `trawl.catch_fact/selection.csv?filters=field_identified_taxonomy_dim$scientific_name=Cancer%20magister,date_dim$year=YYYY`. Join to hauls on `trawl_id` | 2003–2025 | per haul; CSV | annual | **PIPELINE** `nwfsc_trawl` (dataset `catch`): Dungeness count, kg, kg/ha for in-box tows; 2022: 24 tows, 2023: 33. Positive catches only; missing row is not stored as zero. Shelf survey, not estuary. Public domain |
| NOAA estuary juvenile-salmon purse seine (lower Columbia) | NWFSC InPort 30834. Its data link at `webapps.nwfsc.noaa.gov/apex/parrdata/...` returned HTTP 504 on every try | 2006–present | biweekly to monthly | ? | **PARTIAL / unreachable**. Contact the dataset owner listed on InPort |
| Jones Beach pair trawl | InPort records only ("In Work") | | | | **NOT FOUND** as data |
| ODFW crab research pots / CPUE | `dfw.state.or.us/MRP/shellfish/crab/research.asp`. Yaquina and Alsea bays only; results shown as figures | 2007– | prose and figures | | **PARTIAL**. No Columbia crab CPUE dataset exists publicly. Pre-season test results come only as notices and PDFs |
| ODFW recreational catch | Ocean salmon weekly PDFs `dfw.state.or.us/mrp/salmon/docs/Wk_{NN}_{YYYY}_Sport_Salmon_Estimates.pdf`; ORBS halibut HTML tables `MRP/finfish/halibut/estimates.asp` (2002–2026); lower Columbia summary PDFs (2008–2022) and Buoy 10 PDFs `fish/OSCRP/CRM/sport_fishery_updates/docs/B10_{2023..2026}.pdf` | 2002– | weekly / seasonal; PDF and HTML | weekly in season | **PARTIAL**. Buoy 10 PDFs now **PIPELINE** `odfw_buoy10` (2023/2025/2026 are ODFW catch *estimates* incl. released fish; 2024 is a *sample* summary). Ocean salmon, halibut and 2008–2022 summaries still need parsers. RecFIN not yet checked |
| WDFW Buoy 10 creel | `https://wdfw.wa.gov/fishing/reports/creel/buoy10` HTML table: daily boats, anglers, Chinook and coho kept (sample counts, not catch estimates). Private, charter and jetty rows kept separate | 2014–2026 on one page (~Jul 31–Oct 9 each year) | daily; HTML | weekly in season, preliminary | **PIPELINE** `wdfw_creel`. No released counts or coordinates on the page. 2020 has long all-zero runs, flagged `zero_effort`; confirm with WDFW |
| WDFW ocean creel (Columbia River Area incl. Oregon) | `https://wdfw.wa.gov/fishing/reports/creel/ocean` HTML | several years ("Previous Years") | weekly; HTML | in season | **VERIFIED**, no pipeline yet |
| WDFW freshwater creel (Socrata) | `https://data.wa.gov/resource/dpqw-kc2b.json` (also `6y4e-8ftk`, `nbd2-vdmz`) | 2020-05 to 2026-12 | JSON API | daily | **VERIFIED**, but no lower Columbia or Buoy 10 rows |
| WDFW catch record card estimates; Ocean Sampling Program Marine Area 1 | Annual PDFs (e.g. `wdfw.wa.gov/publications/02326`) | ~2-year lag | PDF | annual | **PARTIAL** |
| Bathymetry: NCEI CUDEM 1/9 arc-second topobathy (~3 m) | `noaa-nos-coastal-lidar-pds.s3.amazonaws.com/dem/NCEI_ninth_Topobathy_2014_8483/columbia_river/ncei19_n46x25_w124x00_2024v1.tif` (index, VRT and tile-index zip in the same folder) | 2024v1 | ~3 m; GeoTIFF (~224 MB per tile) | occasional | **VERIFIED**. Estuary needs tiles n46x25/n46x50 × w124x00/w124x25/w123x75/w123x50 |
| Bathymetry: USACE eHydro channel surveys | ArcGIS `services7.arcgis.com/n1YM8pTrFmm7L4hs/arcgis/rest/services/eHydro_Survey_Data/FeatureServer/0/query`. Each survey links a ZIP | 1981 to 2026-11 (1,520 surveys in box, CENWP) | per survey; JSON plus ZIP | per survey | **VERIFIED** |
| Astoria 1/3 arc-second DEM | upwell ERDDAP info page responds, griddap returns 404; NCEI THREDDS timed out | 2012 | | | **PARTIAL** |
| Tidal current predictions | CO-OPS `currents_predictions`, stations PCT1106 … PCT1176 (12 in box, from mdapi `type=currentpredictions`) | predictions | flood/ebb/slack; JSON/CSV | n/a | **VERIFIED**, no pipeline yet |
| Observed currents | No active CO-OPS current station or PORTS in the box. Survey stations cl2206 (2022–2024) and CLR2207 have pages only | | | | **NOT FOUND** as live data |
| NANOOS ERDDAP / NVS | `erddap.nanoos.org` timed out 3 times; NVS is HTML only | | | | **NOT REACHABLE** |

