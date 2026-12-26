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
| `erddap_oisst` (preliminary) | NOAA OISST v2.1 **preliminary** near-real-time, same server | griddap `coastwatch.pfeg.noaa.gov/erddap/griddap/ncdcOisst21NrtAgg_LonPM180` ("SST, Daily OI, AVHRR Only, Version 2.1, Preliminary, Global, 0.25°, 2020-present, Lon+/-180") | same six cells | 2020-05-04 → ~1 day before today (verified live 2026-12-21: `time_coverage_end` 2026-12-20) | 0.25°, daily | CSV | daily, ~1-day lag | Same dataset family and terms as the final product. Stored under source_id `erddap_oisst` with dataset key `oisst_v21_daily_preliminary`; values are provisional and are superseded by the final product (`oisst_v21_daily`) about 2–3 weeks later. Both are kept, never merged. |
| `odfw_buoy10` | ODFW Columbia River sport-fishery updates, Buoy 10 (Oregon) season summaries | PDFs linked as `docs/B10_YYYY.pdf` from `dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp`, discovered from the page each run (no key) | Buoy 10 fishery, Oregon side (`buoy10_odfw`); no coordinates | 2023–2026 (only years linked; 2008–2022 come from `odfw_lcr_summary`) | daily (local day), ~Jul 31–Nov 2 | PDF with text layer (pypdf, optional `[pdf]` extra; no OCR) | in season, PDF replaced as the season goes on | "© ODFW. All rights reserved"; no reuse terms found. See [Reuse terms](#reuse-terms) |
| `odfw_lcr_summary` | ODFW Columbia River sport-fishery updates, "Lower Columbia River Recreational Fisheries Season and Catch Summary" | one single-page PDF per year linked from `dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp` (2008–2020 under `CRM/LCR recreational/`, 2021–2022 under `sport_fishery_updates/docs/`), selected by link text each run (no key) | Buoy 10 by state (`buoy10_oregon`, `buoy10_washington`; 2010–2012 only `buoy10_both_states`) and the mainstem below Bonneville (`lcr_mainstem`, both states); no coordinates | 2008–2022 (all 15 linked PDFs parse; 2013 summer recovered by column position 2026-12-21; the 2009 fall mainstem group stays skipped — its rows are printed "Aug", "Sep", "Aug" — see data dictionary §4) | Buoy 10: one season total per year (`local_season`); mainstem: month / part-month periods Feb–Oct (`local_period`) | PDF with text layer (pypdf, optional `[pdf]` extra; no OCR) | archival; one PDF per finished season (none linked after 2022) | "© ODFW. All rights reserved"; no reuse terms found. See [Reuse terms](#reuse-terms) |
| `odfw_halibut` | ODFW Ocean Recreational Boat Survey (ORBS) sport Pacific halibut estimates | index `dfw.state.or.us/MRP/finfish/halibut/estimates.asp`; season pages discovered from its links each run (no key) | **Columbia River subarea** by state (`columbia_river_subarea_oregon`, `_washington`), Central Oregon Coast by port (`central_coast_subarea_<port>`, 9 ports), Southern Oregon subarea whole (`southern_oregon_subarea`); no coordinates | 2002–2026 (all 25 seasons parse; 2002–2004 pages use a charter/private summary layout: port × opening rows by boat type and total, Washington as one season line) | weekly (ODFW week of printed open days), some multi-week periods (Columbia nearshore, two-week Washington estimates 2014–2017), a few season lines; 2002–2004 per opening (2–4 days) or week | HTML tables | weekly in season, revised after it | "© ODFW. All rights reserved"; no reuse terms found. See [Reuse terms](#reuse-terms) |
| `odfw_ocean_salmon` | ODFW Marine Resources Program, weekly "Oregon Ocean Recreational Salmon Catch and Effort Estimates" (preliminary, by port) | index `https://dfw.state.or.us/MRP/salmon/catchindex.asp` ("ODFW Ocean Salmon Catch Index", reached from `dfw.state.or.us/MRP/salmon/`); weekly PDFs `docs/Wk_NN_YYYY_Sport_Salmon_Estimates.pdf` discovered from its links each run (no key) | 12 Oregon ports of landing (`ocean_port_<port>`); **Astoria** (`ocean_port_astoria`) is the Oregon port for the Columbia River ocean area (Leadbetter Pt. – Cape Falcon); no coordinates, no catch-area boundaries printed | 2026 only: weeks 11–44 linked (Mar 9 – Nov 1); week 17 is linked but answers HTTP 404. No earlier seasons are linked | weekly (Mon–Sun): angler trips, Chinook and coho harvested, each as the week's figure and the season cumulative | one-page PDF with text layer (pypdf, optional `[pdf]` extra; no OCR) | weekly in season; reports are preliminary and re-issued (PDF dates run 1–4 weeks after the week) | "© ODFW. All rights reserved"; no reuse terms found. See [Reuse terms](#reuse-terms) |
| `odfw_ocean_sport` | ODFW Ocean Salmon Management Program, "Preliminary 2026 Oregon Ocean Recreational Salmon Estimates: Leadbetter Pt., WA and Cape Falcon, OR (Columbia River Catch Area)" (the "NOF Sport Update") | PDF `https://dfw.state.or.us/MRP/salmon/docs/2026_NOF_Sport_Update.pdf`, the headline link on the same index page as `odfw_ocean_salmon` (`MRP/salmon/catchindex.asp`, caption "Updated through September 13, 2026 (pdf) - last updated September 15, 2026"); link read from the index each run (`YYYY_NOF_Sport_Update.pdf`), no URL built. Live 2026-12-21: HTTP 200, 177,473 bytes, `Last-Modified` 2026-09-22 | the Columbia River ocean catch area itself: Oregon-landed table (`ocean_catch_area_columbia_oregon`) and Washington + Oregon combined table (`ocean_catch_area_columbia_wa_or`); no coordinates | 2026 only (one fixed URL per season, overwritten as the season goes on; no earlier season is linked) | weekly (Mon–Sun, Jun 8 – Oct 4 listed; 13 weeks with figures, Jun 15 – Sep 13): Oregon angler trips, Chinook and coho harvested **and released**; combined angler trips, coho, Chinook harvested | 3-page PDF with text layer (pypdf, optional `[pdf]` extra; no OCR); cells placed by x-position and checked against the printed Totals and the landings block | in season, same URL re-issued with later "through" date | "© ODFW. All rights reserved" in the catch index page footer (read 2026-12-26); no reuse terms found there or in the PDF. See [Reuse terms](#reuse-terms). **PIPELINE** `odfw_ocean_sport`: 2026-12-21 live smoke backfill 104 rows (3 NULL `missing`). Released fish are not in the by-port weekly reports. Page 3 (dated regulation actions) and the Washington area table (WDFW-supplied) are not read; Retained Catch per Angler, Totals and quota percentages are checks only |
| `wdfw_crc` | WDFW Washington State Sport Catch Report (catch record card and creel harvest estimates) | Publication pages `wdfw.wa.gov/publications/02158`, `02257`, `02326`, `02469` (reports 2018–2021; table below); each report PDF is discovered from its page's own link each run (no key). Only listed, hand-checked report years are parsed | Marine Area 1 ocean; Buoy 10 (Area 1A / Columbia R 01); Columbia below Bonneville (salmon CRC 521); Columbia R 01–16 sections (sturgeon, steelhead mainstem); Cowlitz, Deep River, Snake R 1 (sturgeon rows as printed); statewide marine-area columns of the annual table; no coordinates | Reports 2018–2021 (license years Apr 2018–Mar 2022); annual salmon by area 1971–2020 (Table 4 of the 2020 report) | Area 1 ocean and Buoy 10 salmon by statistical week; freshwater salmon (CRC 519, 521) by statistical month; sturgeon and steelhead by calendar month; salmon by year and marine area | PDF with text layer, cells placed by x position (pypdf, optional `[pdf]` extra; no OCR) | annual, ~2-year lag | Restricted: non-commercial use only, and copies must carry WDFW's notice. See [Reuse terms](#reuse-terms) |
| `noaa_currents` | NOAA CO-OPS Tides & Currents, current predictions | REST `api.tidesandcurrents.noaa.gov/api/prod/datagetter` product `currents_predictions` (no key) | 19 prediction stations from Sand Island to Walker Island (PCT1106–PCT1251) | past and future dates (2000 verified; earliest not checked) | event times (max flood, max ebb, slack) | JSON | n/a: harmonic predictions, not observations | Public domain |

## Reuse terms

Read from the providers' own pages on 2026-12-26. This is a plain reading, not legal advice.

| Provider | What its page says | What this project does |
|---|---|---|
| WDFW (`wdfw_crc`, `wdfw_creel`, `wdfw_ocean_creel`) | [Privacy notice, section H](https://wdfw.wa.gov/privacy): documents may be copied and distributed for informational, **non-commercial** purposes only, and every copy or portion must carry the notice quoted in [`tests/ingest/fixtures/NOTICE_WDFW.md`](../tests/ingest/fixtures/NOTICE_WDFW.md) | The notice sits beside the excerpts kept as test fixtures. Raw WDFW files stay out of any public release |
| ODFW (`odfw_*`) | Page footers read "© ODFW. All rights reserved." No page found that grants or refuses reuse, so permission is **unknown** | Raw ODFW files stay out of any public release. Ask ODFW before redistributing its documents or building anything commercial on them |
| CMOP SATURN (`cmop_saturn`) | The ERDDAP `license` attribute: "This data may be redistributed and used without restriction", as is, with no assurance of quality control. It acknowledges NSF (through STC-CMOP) and NOAA (through NANOOS) | Credited in the README |
| CDIP (buoy 46243, read through NDBC) | [Data use](https://cdip.ucsd.edu/m/documents/data_access.html): free for public use if not altered; web displays should link to the CDIP homepage | Credited in the README |
| NOAA, USGS, NCEI, USACE | US Government work | Named as the source |

Facts such as a catch count or a water temperature are different from the document that prints them; the
rows above are about copying the providers' files and pages.

## Checked but not ingested (yet)

| Topic | Finding |
|---|---|
| Salinity / conductivity / water temperature at CO-OPS estuary stations | Astoria, Cape Disappointment 9440581, Skamokawa 9440569 and Wauna 9439099 all return "No data was found" for salinity, conductivity and water temperature (2026-12-01/02). Longview has water temperature, so it was ingested. |
| Estuary salinity and dissolved oxygen after October 2025 (survey 2026-12-21) | Only CMOP SATURN-04 still reports (30 cm pair, to 2026-12-19; 6.2 m pair to 2026-11-03 / 2026-10-27, now in `cmop_saturn`). NANOOS ERDDAP, IOOS Sensors ERDDAP (`erddap.sensors.ioos.us`), CO-OPS (stations, `type=cond` list and the Lower Columbia PORTS stations), USGS (`time-series-metadata` for 00095, 00480, 00300), NDBC `realtime2/*.ocean`, the Water Quality Portal (`waterqualitydata.us`), Washington Ecology and Oregon DEQ have no other continuous estuary series for that period. Every request and answer is tabled in `docs/INSITU_DATA.md`. |
| CO-OPS current stations | The active-stations metadata API (`mdapi .../stations.json?type=currents`, 84 stations) lists none inside 45.9–46.5 N, 122.8–124.3 W. |
| NWS observations | `api.weather.gov/stations/KAST/observations` returned 200 (near real time). The NCEI daily series already covers history, so it is not ingested. |
| NDBC 46089 | It is live, but it sits 85 NM WNW of Tillamook, too far offshore for the estuary, so it was dropped. |
| USGS stations inside the estuary box (46.0–46.4 N, 124.15–123.2 W) | Only 12010000 (Naselle R.) and 14252950 (depth to bottom, ended 2026-06) are active, so neither was added. |

## Fisheries, water-quality, bathymetry and currents (checked 2026-12-19 with curl)

| Topic | Official source and access | Years | Resolution / format | Update | Status |
|---|---|---|---|---|---|
| Salinity, DO, temperature, turbidity in the estuary | CMOP SATURN network (OHSU/CRITFC) ERDDAP `https://critfcweb.ohsu.edu/erddap`, tabledap. Stations: saturn04 Astoria (live), saturn02 mouth (to 2025-10), saturn03, saturn07, saturn09 | e.g. saturn02_100_F_CT from 2004; saturn04 oxygen from 2009 | 1–2 min; CSV; depth in cm; `_qc` flags | live (saturn04) | **PIPELINE** `cmop_saturn`: 38 datasets (CT and Oxygen at saturn04, 03, 02, 07, 09; the saturn04 6.2 m pair `saturn04_620_A_CT` / `_Oxygen` added 2026-12-21, running to 2026-11-03 / 2026-10-27; also added 2026-12-21: saturn02 at 6, 11, 16, 21 and 35 m (CT and Oxygen), saturn03 8.2 m (CT, Oxygen), and Turbidity (NTU) and Fluorometer (chlorophyll, ug/L) at saturn04 0.3 and 6.2 m, saturn03 2.4, 8.2 and 13 m, saturn07 1 m; see the section below for what was left out and why). The saturn04 30 cm pair is live (newest row 2026-12-19T23:56Z when read 2026-12-21); saturn02, 03 and 07 end 2025-10/11; saturn09 ends 2023-12. Oxygen comes in ml/L and is converted to mg/L (×1.42905). QC codes 0–9 are stored raw. saturn07 oxygen has impossible negative values flagged 2, so a plausibility screen is needed. Dataset license: "may be redistributed and used without restriction". NCEI archive copies: accessions 0162617 (SATURN-03) and 0162185 (SATURN-09) |
| Bottom temperature (shelf) | NWFSC Groundfish Bottom Trawl Survey, `https://www.webapps.nwfsc.noaa.gov/trips/api/v1/source/trawl.operation_haul_fact/selection.json?filters=date_dim$year=YYYY` | 2003–2025 (WCGBTS; the table also holds 1990s–2000s AFSC/NWFSC slope surveys, skipped) | per haul, May–Oct; JSON | annual | **PIPELINE** `nwfsc_trawl` (dataset `haul`): bottom temperature, salinity, DO (ml/L→mg/L) per tow inside lat 45.8–46.8, lon −125.0 to −123.8; 2022: 35 tows, 2023: 42. Dates are local days (API time field is date-only). Offshore shelf only (55–1100 m); no estuary hauls. `/variables` returns the full table, not a field list. Public domain (NOAA) |
| NOAA trawl catch (incl. Dungeness *Cancer magister*) | Same API, `trawl.catch_fact/selection.csv?filters=field_identified_taxonomy_dim$scientific_name=Cancer%20magister,date_dim$year=YYYY`. Join to hauls on `trawl_id` | 2003–2025 | per haul; CSV | annual | **PIPELINE** `nwfsc_trawl` (dataset `catch`): Dungeness count, kg, kg/ha for in-box tows; 2022: 24 tows, 2023: 33. Positive catches only; missing row is not stored as zero. Shelf survey, not estuary. Public domain |
| NOAA estuary juvenile-salmon purse seine (lower Columbia) | NWFSC InPort 30834. Its data link at `webapps.nwfsc.noaa.gov/apex/parrdata/...` returned HTTP 504 on every try | 2006–present | biweekly to monthly | ? | **PARTIAL / unreachable**. Contact the dataset owner listed on InPort |
| Jones Beach pair trawl | InPort records only ("In Work") | | | | **NOT FOUND** as data |
| ODFW crab research pots / CPUE | `dfw.state.or.us/MRP/shellfish/crab/research.asp`. Yaquina and Alsea bays only; results shown as figures | 2007– | prose and figures | | **PARTIAL**. No Columbia crab CPUE dataset exists publicly. Pre-season test results come only as notices and PDFs |
| ODFW recreational ocean/bay Dungeness crab effort and catch (ORBS, Astoria / Columbia River) | Checked 2026-12-21: `dfw.state.or.us/MRP/shellfish/crab/`, `…/crab/research.asp`, `dfw.state.or.us/MRP/shellfish/`, `myodfw.com/crabbing-clamming`, `myodfw.com/recreation-report/fishing-report/marine-zone`, `dfw.state.or.us/MRP/fishing_sport.asp`, `MRP/finfish/groundfish_sport/management.asp` and the Marine Resources `publications/` list, plus two web searches. No page links a crab catch or effort table, series or per-port estimate. The only recreational crab estimates found are one-off reports: "The Oregon Recreational Dungeness Crab Fishery" (`dfw.state.or.us/mrp/shellfish/docs/2012-04.pdf`, HTTP 200, 2012) and "Recreational shellfish catch and effort surveys in Oregon estuaries" (`…/shellfish/docs/Ainsworth_Vance_Rec_catch_effort.pdf`, HTTP 200). The 2022 Dungeness Crab FMP puts the recreational shares of crab harvest at Columbia River 0.3 %, ocean 2.2 %, bays 3.0 % (read from a chart heading in a web-search excerpt, not checked in the PDF) | 2008–2012 data in the reports | report prose and tables | none | **NOT FOUND** as a recurring publication; no pipeline. The two reports are static PDFs, not ingested |
| ODFW ORBS bottomfish catch and effort by port (Astoria) | `dfw.state.or.us/MRP/finfish/groundfish_sport/estimates.asp` (checked 2026-12-21) holds two statewide PDFs, `estimates/docs/Quota_Used_2026.pdf` (quota used in metric tons per species group, "Preliminary through July", dated 8/10/2026) and `estimates/docs/Species_2026.pdf` (charts). Annual "Sport Bottomfish Newsletter" PDFs (`myodfw.com/sites/default/files/2026-04/2025_Sport_Bottomfish_Newsletter.pdf`, 7 pages, April 2026) give statewide angler trips and a port-group share chart in which Astoria is "<1%" of effort | 2024–2026 (statewide) | statewide quota tracking by statistical month; annual port-group shares only as chart labels | monthly in season; annual | **NOT FOUND** at Columbia/Astoria resolution: no per-port table is published, the Astoria figure is a chart label, and the quota PDFs are statewide. Not built |
| ODFW ORBS halibut by Columbia River subarea | see the `odfw_halibut` row: the ORBS season pages carry the Columbia River subarea by state in pounds net weight | 2005–2026 | weekly | | **PIPELINE** `odfw_halibut` (already covered; this check found nothing further for halibut) |
| ODFW recreational catch | Ocean salmon weekly PDFs `dfw.state.or.us/mrp/salmon/docs/Wk_{NN}_{YYYY}_Sport_Salmon_Estimates.pdf`; ORBS halibut per-season pages linked from `MRP/finfish/halibut/estimates.asp` (2002–2026; see the halibut row below); lower Columbia summary PDFs (2008–2022) and Buoy 10 PDFs `fish/OSCRP/CRM/sport_fishery_updates/docs/B10_{2023..2026}.pdf` | 2002– | weekly / seasonal; PDF and HTML | weekly in season | **PARTIAL**. Buoy 10 PDFs now **PIPELINE** `odfw_buoy10` (2023/2025/2026 are ODFW catch *estimates* incl. released fish; 2024 is a *sample* summary); 2008–2022 lower Columbia summaries now **PIPELINE** `odfw_lcr_summary` (season/period totals, Buoy 10 by state). Weekly ocean salmon by port now **PIPELINE** `odfw_ocean_salmon` (index page `MRP/salmon/catchindex.asp`; 2026-12-21 live: 33 of the 34 linked 2026 reports parse, 2,376 rows, week 17 answers 404; the page links no earlier season — its 1979–2025 "by Catch Area, Month, and Year" tables under `Historical_Data/docs/` are monthly PDFs, not ingested). ORBS halibut 2005–2026 now **PIPELINE** `odfw_halibut` (own row below). RecFIN checked 2026-12-21: **PARTIAL**, no Columbia estuary / Buoy 10 coverage (section "Buoy 10 history and RecFIN" below) |
| WDFW Buoy 10 creel | `https://wdfw.wa.gov/fishing/reports/creel/buoy10` HTML table: daily boats, anglers, Chinook and coho kept (sample counts, not catch estimates). Private, charter and jetty rows kept separate | 2014–2026 on one page (~Jul 31–Oct 9 each year) | daily; HTML | weekly in season, preliminary | **PIPELINE** `wdfw_creel`. No released counts or coordinates on the page. 2020 has long all-zero runs, flagged `zero_effort`; confirm with WDFW |
| WDFW ocean sport salmon quota report (Columbia River Area incl. Oregon) | `https://wdfw.wa.gov/fishing/reports/creel/ocean` (current season, HTML) and the `/fishing/reports/creel/ocean/archives` page it links under "Previous Years" | 2016–2026 (current page 2026; archives 2016–2025) | weekly stat weeks (late Jun–Sep); anglers, Chinook, coho, pink landed + season cumulative; HTML tables | weekly in season ("typically by Friday") | **PIPELINE** `wdfw_ocean_creel` (2026-12-20 live: 759 rows, 130 weeks). Quota-tracking landed-catch figures; page doesn't say sampled vs estimated. Percent-of-quota and catch-per-trip columns not ingested (derived). Year of the current page comes from its "Updated:" line, checked by requiring every period to fit one Mon–Sun week. WA state agency web content; no explicit license on the page |
| ODFW ORBS sport Pacific halibut estimates (Oregon, by port) | Index page `https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp` (footer "last updated 05/13/2025"; no catch numbers, only links to one page per season, read from its own hrefs by `parse_index`) and the 25 linked season pages `estimates/halcatch2002.html` … `halcatch2004.html`, `halcatch2005.asp` … `halcatch2026.asp` (all captured 2026-12-20 on a hosted runner) | 2002–2026 linked and parsed | weekly by port (Central Coast) or state (Columbia River subarea: Oregon / Washington), per fishery (spring/summer all-depth, nearshore), pounds **net weight**; HTML tables; 2002–2004 pages are charter/private summaries by port and opening | weekly in season (2026 page: "through August 30", updated Sept 4, 2026) | **PIPELINE** `odfw_halibut` (2026-12-20 capture: all 22 week-table pages parse, 6,019 values; since 2026-12-21 the 2002–2004 pages parse too, 576 values: 124 / 199 / 253). Stored per port/state column per printed week or period as `est_halibut_landed_net_weight` (kg; printed lb in `original_value`); 2002–2004 also store the printed charter/private split as `est_halibut_landed_net_weight_charter` / `_private` (never added to the total); row/table totals checked, not stored; quotas not stored; 24 listed misprints (`ERRATA`) flagged. Fish counts and angler trips are not on these pages. The index's worked example (130 boats × 50% × 3 fish × 18.6 lb) is illustrative and never stored. "© ODFW. All rights reserved"; no reuse terms found. See [Reuse terms](#reuse-terms) |
| WDFW freshwater creel (Socrata) | `https://data.wa.gov/resource/dpqw-kc2b.json` (also `6y4e-8ftk`, `nbd2-vdmz`) | 2020-05 to 2026-12 | JSON API | daily | **VERIFIED**, but no lower Columbia or Buoy 10 rows |
| WDFW catch record card estimates; Ocean Sampling Program Marine Area 1 | Annual PDFs, one publication page per report year (list below) | ~2-year lag | PDF | annual | **PIPELINE** `wdfw_crc` for the 2018–2021 reports and the 2020 report's annual table (captured 2026-12-21; 2026-12-21 live from this machine: 3,115 rows; see findings below). 2013–2017 reports located but not parsed; Ocean Sampling Program reports not yet checked |
| Bathymetry: NCEI CUDEM 1/9 arc-second topobathy (~3 m) | Tile list from OCM index `coast.noaa.gov/htdata/raster2/elevation/NCEI_ninth_Topobathy_2014_8483/columbia_river/index.html`; sizes from S3 listing `noaa-nos-coastal-lidar-pds.s3.amazonaws.com/?list-type=2&prefix=dem/NCEI_ninth_Topobathy_2014_8483/columbia_river/`; bounds and datums (NAD83 / NAVD88 height, m) from NOAA's mosaic VRT `.../NCEI_ninth_Topobathy_2014_m8483_EPSG-4269.vrt` | 2024v1 | ~3 m; GeoTIFF, 17 tiles, 197–224 MB each (3.67 GB) | occasional | **PIPELINE/catalog** `bathymetry-catalog` → `bathymetry_assets` (kind `dem_tile`, metadata only). Tiles fetched on demand with `fetch-asset`. Metadata: no access restriction stated; no-warranty and "not to be used for navigation" constraints |
| Bathymetry: USACE eHydro channel surveys | ArcGIS `services7.arcgis.com/n1YM8pTrFmm7L4hs/arcgis/rest/services/eHydro_Survey_Data/FeatureServer/0/query` (layer SurveyJob, maxRecordCount 2000), envelope filter + `resultOffset` paging; each survey links a ZIP (`sourcedatalocation`) | 1981-10-21 → 2026-11-24 (3,691 surveys in 46.0–46.4 N, 124.3–123.2 W; all CENWP, 48 channel areas) | per survey; JSON plus ZIP (XYZ, PDF, GDB…) | per survey, days after | **PIPELINE/catalog** `bathymetry-catalog` → `bathymetry_assets` (kind `survey`). Vertical datum not in the index; since 2026-12-20 `fetch-asset` reads it from the survey ZIP's FGDC XML (`<job>.XML` at the ZIP root) into `vertical_datum`/`vertical_units` (two CENWP surveys of 2026-11-24 checked: `SD (Columbia River Datum: CRD)`, `usSurveyFoot`, depths positive down; CRD offset above NAVD 88 stated per river mile in the abstract). Since 2026-12-21 `bathymetry-datum` reads the same XML by HTTP Range without the ZIP and stores the stated datum and NAVD 88 offsets as fields (`datum_name`, `datum_parse_status`, `datum_parsed_json`); see "Columbia River Datum and NAVD 88" below. Live on 2026-12-21: 235 of the 236 surveys dated 2026 read (CRD 142, MLLW 93; 206 `exact`, 29 `stated_with_issues`); the 3,455 older surveys not read yet. Survey soundings, not for navigation (the surveys' own purpose line says so). Horizontal = source projection of the files. License not checked (USACE federal data) |
| Astoria 1/3 arc-second DEM | upwell ERDDAP info page responds, griddap returns 404; NCEI THREDDS timed out | 2012 | | | **PARTIAL** |
| Tidal current predictions | CO-OPS `api.tidesandcurrents.noaa.gov/api/prod/datagetter` product `currents_predictions` (no key); 19 stations PCT1106–PCT1251 from mdapi `stations.json?type=currentpredictions` inside 45.9–46.5 N, 124.3–122.8 W (checked 2026-12-20) | predictions exist for past and future dates (2000 verified) | flood/ebb/slack events; JSON; 31 days per request | n/a (harmonic predictions) | **PIPELINE** `noaa_currents`. **Predictions, not measurements.** `Velocity_Major` cm/s → m/s, sign kept (+ flood, − ebb). CO-OPS answered a fast multi-year backfill with HTTP 403 on 2026-12-20, so requests are paced 2 s apart. Public domain |
| Observed currents | No active CO-OPS current station or PORTS in the box. Survey stations cl2206 (2022–2024) and CLR2207 have pages only | | | | **NOT FOUND** as live data |
| NANOOS ERDDAP / NVS | `erddap.nanoos.org/erddap` (`data.nanoos.org/erddap` redirects to it) answered on 2026-12-21 (it had timed out 3 times on 2026-12-19): `tabledap/allDatasets.csv` lists 115 entries, 3 inside 124.4–123.2° W, 46.0–46.4° N — `CMOP_Ogi02`, `CMOP_Saturn03`, `CMOP_Saturn07` | records end 2025-10-25, 2025-11-14, 2025-11-14 | CSV | none live | **VERIFIED, nothing live**. Same stations as `cmop_saturn`; no SATURN-04 copy, no NERRS, Ecology or tribal dataset in the box. Full survey: `docs/INSITU_DATA.md` |

## WDFW Sport Catch Report: report years, publication pages and what is parsed

Each report year is its own publication page. The ids below were found with the site's own
publication search (`https://wdfw.wa.gov/publications?search=Washington+State+Sport+Catch+Report`) and
each page was read on 2026-12-21: its title states the report year and it links exactly one PDF under
its own files folder. No id or PDF address is built from a pattern. The search listed no report newer
than 2021 on that date. Pages and the four parsed PDFs were captured on a GitHub runner on 2026-12-21
(branch `claude/capture-wdfw-crc-20261221`, `captures/2026-12-21/manifest.json`).

| Report year | Publication page | Report PDF (linked from the page) | Published | Parsed by `wdfw_crc`? |
|---|---|---|---|---|
| 2021 | https://wdfw.wa.gov/publications/02469 | https://wdfw.wa.gov/sites/default/files/publications/02469/wdfw02469.pdf (8,876,771 bytes, sha256 `85191d1a…95f8`) | July 2023 | **yes** |
| 2020 | https://wdfw.wa.gov/publications/02326 | https://wdfw.wa.gov/sites/default/files/publications/02326/wdfw02326.pdf (9,167,557 bytes, sha256 `a49b1717…a2fd`) | July 2022 | **yes**, plus Table 4 (annual salmon by area 1971–2020) |
| 2019 | https://wdfw.wa.gov/publications/02257 | https://wdfw.wa.gov/sites/default/files/publications/02257/wdfw02257.pdf (8,106,293 bytes, sha256 `6ceda9d5…9aab`) | April 2021 | **yes** |
| 2018 | https://wdfw.wa.gov/publications/02158 | https://wdfw.wa.gov/sites/default/files/publications/02158/wdfw02158.pdf (15,017,710 bytes, sha256 `b0a52ba5…7a67`) | July 2020 | **yes** |
| 2017 | https://wdfw.wa.gov/publications/02108 | https://wdfw.wa.gov/sites/default/files/publications/02108/wdfw02108.pdf | September 2019 | no — the steelhead table has no CRC code column and adds a "Mark Type" column; the Area 1 weekly table also has three rows whose species differ from the row total by 1 |
| 2016 | https://wdfw.wa.gov/publications/02002 | https://wdfw.wa.gov/sites/default/files/publications/02002/wdfw02002.pdf | May 2018 | no — same steelhead layout as 2017, and its Columbia R. Mainstem block starts on the page before |
| 2015 | https://wdfw.wa.gov/publications/01886 | https://wdfw.wa.gov/sites/default/files/publications/01886/wdfw01886.pdf | February 2017 | no — PDF not examined |
| 2014 | https://wdfw.wa.gov/publications/01835 | https://wdfw.wa.gov/sites/default/files/publications/01835/wdfw01835.pdf | July 2016 | no — PDF not examined |
| 2013 | https://wdfw.wa.gov/publications/01790 | https://wdfw.wa.gov/sites/default/files/publications/01790/wdfw01790.pdf | February 2016 | no — PDF not examined |

Reports for 1998–2012 are also listed by the search (titled "<year> Sport Catch Report"); their pages
were not opened.

**Layout differences handled for 2018, 2019 and 2021** (the 2020 report is the reference):
"Week Ending" printed on one header line instead of two (2018, 2019); the sturgeon table prints a
`Columbia R 01` row, extra rows (Deep River, Snake R 1) and `STATEWIDE TOTALS` without an Unknown
block; the steelhead S/W column is headed "Race" in 2021; the steelhead Columbia R. Mainstem block
runs over a page break in 2018 (PDF pages 62–63); section 09 is printed as up to three reaches (CRC
534, 535, 536), each stored as its own station.

**Printed totals that do not add up.** The 2020 report adds exactly. The other three round each
estimate separately, so 18 printed totals differ from their printed parts by 1 or 2 (2018: 7, 2019: 4,
2021: 7). Every one was read on the page and is listed in `KNOWN_ROUNDING` in the parser; any other
difference raises, and so does a listed one that is no longer found. Cells are stored as printed; a
row whose own total differs is flagged `row_total_mismatch`.

**Skipped row (1).** 2021 report, Table 6 (Area 1 ocean), row "August 22": its Year cell prints 2022
in the 2021 table. The row is not stored (7 values) and the run note counts it. It is not corrected.

## WDFW Sport Catch Report 2020 (publication 02326): what it holds and what is parsed

Captured 2026-12-20 on a GitHub runner (this machine cannot reach wdfw.wa.gov): the
publication page and the PDF it links, `https://wdfw.wa.gov/sites/default/files/publications/02326/wdfw02326.pdf`
(9,167,557 bytes, sha256 `a49b1717…a2fd`). Title "2020 Washington State Sport Catch Report", WDFW, July
2022, 79 pages (Kraig and Scalici). Estimates cover the April 2020–March 2021 license year (weekly
marine tables are calendar 2020). Every page has a text layer.

| Table (2020 numbering) | Page | Parsed? | Why |
|---|---|---|---|
| 6, 7 Area 1 Ilwaco Ocean / River (Buoy 10), by week | 18 (PDF p. 26) | **yes** | species, total salmon, angler trips; checked against row sums, column totals and salmon-per-trip |
| 23 Freshwater salmon by area and month: CRC 519 Buoy 10, 521 Columbia below Bonneville | 30 (PDF p. 38) | **yes** (those two blocks) | statistical months; checked row/block totals; Buoy 10 months equal Table 7's weeks. Other lower-Columbia tributary blocks (Cowlitz, Lewis, Kalama…) not stored yet |
| 27 Sturgeon by area and month | 48 (PDF p. 56) | **yes** | calendar months; area rows sum to Total, Total + Unknown = Statewide |
| 31 Steelhead by area and month: Columbia R. Mainstem block | 54 (PDF p. 62) | **yes** | calendar months, S/W runs; sections sum to Mainstem Totals |
| 4 Annual sport salmon catch 1971–2020 by area (Total, Freshwater, Unknown, Area 1 … Area 13) | 16 (PDF p. 24) | **yes** (2020 report only) | one page, 50 year rows × 21 columns; column edges come from the right-aligned numbers and each header must sit over its column; a year row is stored only if its printed areas add exactly to its printed Total (all 50 do); "Closed" and blank cells are NULL. The table is printed a second time underneath Table 5 on PDF p. 25; that copy is not read. The 2021 report's Table 4 (1971–2021) is not ingested |
| 5 Total 2020 sport salmon catch by marine area | 17 | no | duplicates Tables 6–22 totals |
| 35 Coastal marine fish catch (Area 1 Ilwaco column) | 64 | no | parseable by position, but one printed row total is wrong (Other Cod: 4 + 11 + 37 + 15 printed as Total 7), so the table cannot be validated as a whole; could be ingested with that row flagged |
| 36 Coastal recreational Pacific halibut 2000–2020 (Columbia Area 1 column) | 65 | no | the table does not state its unit (fish or pounds) |
| 24–26, 28–30, 32–34 (residence, card distributions, inventories), 38–41 (razor clam, Puget Sound shellfish, crab) | — | no | not estuary catch series; the report says coastal / Columbia-mouth Dungeness crab is not estimated |

Cells are placed by x position because pypdf's plain text drops blank cells: `pdf_words.page_words`
reads each word's position from the text layer (no OCR) and each number is assigned to the header it
is right-aligned under (±6 pt), or the parse raises.

## Columbia River Datum and NAVD 88: what the surveys state and what it was checked against (2026-12-21)

Each eHydro survey abstract states the sounding datum and how far that datum is above or below
NAVD 88 at one to three Columbia River miles (wordings and counts in docs/DATA_DICTIONARY.md).
The stored values are those statements only. The sources below were looked for as an independent
check. Where they differ from the survey text, both numbers are given and neither is preferred.
Survey depths are soundings on the survey date and are not navigation advice.

| Source | Address | What it contains | Read? |
|---|---|---|---|
| USACE Portland District CRD profile (the definition: CRD relative to NAVD 88 at each river mile) | no public address found | NOAA's H11855 report says it defines CRD against OPUS-derived NAVD 88 "for each River Mile (RM) from RM 23 to RM 145 on the Columbia River and RM 0 to RM 26 on the Willamette River" and that Portland District, "the designated stewards of CRD", uses it for hydrographic surveys and dredging | **NOT FOUND.** Two web searches on 2026-12-21 found no USACE page or file holding the table. The per-survey abstracts are the only place the USACE values were seen. Nobody was contacted |
| NOAA notice "Updates to Columbia River Datum (CRD) references at 5 PORTS stations" | `https://tidesandcurrents.noaa.gov/crd.html` (HTTP 404 on 2026-12-21; read from `https://web.archive.org/web/2024/https://tidesandcurrents.noaa.gov/crd.html`) | CRD history (1912 USACE study; first defined against NGVD 29, now NAVD 88); "used as NOAA chart datum above river mile 22"; USACE supplied updated offsets in 2014; station datum minus updated CRD at Skamokawa 9440569 (−0.018 m), Wauna 9439099 (−0.044 m), Longview, St. Helens, Vancouver. No river-mile table | yes (archived copy) |
| NOAA CO-OPS published bench mark sheets | `https://tidesandcurrents.noaa.gov/benchmarks/9440569.html` (Skamokawa, published 2023-05-03), `.../9439099.html` (Wauna, published 2023-12-22) | tidal datums and NAVD 88 "referred to Columbia River Datum (CRD), in METERS"; text says CRD is "used as chart datum above river mile 23" | yes |
| NOAA CO-OPS datums API | `https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations/<id>/datums.json?units=english` for 9440581, 9439011, 9439040, 9440569, 9439099 | MLLW, NAVD88 and `CRD_OFFSET` on station datum, feet, tidal epoch 1983–2001 | yes |
| NOAA survey H11855 descriptive report, section C (David Evans and Associates, March 2009) | `https://data.ngdc.noaa.gov/platforms/ocean/nos/coast/H10001-H12000/H11855/TIDES/H11855.tn.pdf` | describes the USACE profile; Table 7: "Revised CRD Value to 0.398m NAVD88 from CO-OPS 0.469m NAVD88" at Wauna 9439099; Table 6: 0.804 m (revised) and 0.764 m (CO-OPS) at Longview; notes known NGS level-line differences across the river and the use of GEOID 03 | yes (3 pages) |
| NOAA Technical Memorandum NOS CS 22 (VDatum for north/central California, Oregon and western Washington) | `https://repository.library.noaa.gov/view/noaa/2526/noaa_2526_DS1.pdf` | a search result says it has a section on CRD ties to the ellipsoid | **not read** (HTTP 403 to the scripted request; too large for the page reader). Whether NOAA VDatum offers CRD as a datum was not verified |

Comparison (survey text against NOAA). Gauges are matched to reaches by place name. The CO-OPS
position of four of the five gauges lies inside the catalogued extent of the reach named; the
Hammond gauge is about 0.3 km east of the Hammond Boat Basin survey extent. NOAA gives no river
mile for a gauge, so no value was moved along the river:

| Place | Survey abstracts state (reach, river mile) | NOAA value | Difference |
|---|---|---|---|
| Hammond | MLLW 0.09 ft below NAVD 88 at RM 8.6 (`CM_08_HMB`) | 9439011: MLLW 2.50 ft, NAVD88 2.56 ft on station datum, so MLLW 0.06 ft below | agree within 0.03 ft |
| Cape Disappointment / Baker Bay | MLLW 0.22 ft below at RM 2.6 (`CM_01_BB1`); 0.23 ft below at RM 2.0 (`CL_00_MCR` and the other entrance reaches) | 9440581: MLLW 52.27 ft, NAVD88 52.73 ft, so MLLW 0.46 ft below | same direction, NOAA 0.23–0.24 ft further below |
| Tongue Point (CO-OPS "Astoria") | MLLW 0.29 ft **below** at RM 17.5 (`CL_05_TNG`) | 9439040: MLLW 2.23 ft, NAVD88 2.02 ft, so MLLW 0.21 ft **above** | **disagree**: 0.50 ft apart and opposite direction |
| Skamokawa | CRD 1.34 ft above at RM 32.9, 1.37 ft at RM 34.6, 1.40 ft at RM 36.6 (`CL_09_SKM`) | 9440569 bench mark sheet: NAVD88 = −0.380 m referred to CRD, so CRD 0.380 m (1.25 ft) above; the API agrees (NAVD88 −1.31 ft and `CRD_OFFSET` −0.06 ft on station datum) | NOAA 0.09–0.15 ft lower than each stated point |
| Wauna | CRD 1.45 ft above at RM 40.3, 1.46 ft at RM 43.3 (`CL_11_WAN`) | 9439099: no NAVD 88 value published. H11855 (2009): revised CRD 0.398 m (1.31 ft) above NAVD 88, earlier CO-OPS value 0.469 m (1.54 ft) | survey text lies between the two 2009 figures, 0.08–0.15 ft from each |

The comparison does not say which side is right. The H11855 report gives one reason the two
families can differ: USACE ties CRD to OPUS-derived (GPS) NAVD 88 heights, and the abstracts name
Geoid 09, while CO-OPS bench marks carry levelled NAVD 88 heights and tidal datums of the
1983–2001 epoch computed from low-river months. The Tongue Point difference is larger than the
others and is not explained by anything read here. Two provider statements look like slips and
are stored as written and flagged, not corrected: "1.30 feet below at River Mile 32.2" between
"above" values at river miles 28.9 and 32.9 (`*_08_BKW`), and "CRD is 0.82 above" with no unit
(`*_06_MLN`).

On the MLLW/CRD boundary: the survey abstracts put every reach with a stated river mile of 17.5
or less on MLLW and every reach from river mile 23.3 up on CRD (one small-channel survey,
`CM_14_CC1_20170210_CS`, says MLLW and then quotes a CRD offset). NOAA says CRD is chart datum
"above river mile 22" (notice) or "above river mile 23" (bench mark sheets). The two are
consistent; no survey text states the boundary itself.

## Buoy 10 history 2008–2022 and RecFIN (checked 2026-12-21 with curl)

### Which older Buoy 10 / lower Columbia documents exist

The ODFW index page `https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp` links, per year, only these documents (all HTTP 200 when fetched). There is **no daily Buoy 10 PDF before 2023**: the daily `B10_YYYY.pdf` series starts in 2023, so daily rows cannot be extended back. No such link is on the ODFW Columbia River (CRM) index (`.../CRM/index.asp`) or its reports, Joint Staff report, action-notice and fact-sheet pages. No URL was constructed or probed for years the pages do not link. All paths below are under `https://www.dfw.state.or.us/fish/OSCRP/CRM/`.

| Year | Document linked on ODFW | URL (relative to the CRM folder) | Parsed? | Rows (live 2026-12-21, scratch run) |
|---|---|---|---|---|
| 2008 | LCR season and catch summary (single page) | `LCR recreational/2008 LCR Recreational Fisheries Season and Catch Summary.pdf` | yes, `odfw_lcr_summary` (season totals) | 120 |
| 2008 | "The 2008 Lower Columbia River and Buoy 10 Recreational Fisheries", linked from `reports.asp` | `reports/08_reports/08_col_sport_report.pdf` (20 MB, 116 pages) | **no: image-only scan, no text layer** (pypdf returns 0 characters on every page; no OCR by rule). Not parsed, nothing stored | 0 |
| 2009 | LCR summary (`LCR recreational/2009 ...Summary.pdf`) | same pattern | yes (fall mainstem group skipped, see data dictionary §4) | 90 |
| 2010 | LCR summary | same pattern | yes (Buoy 10 both states only) | 121 |
| 2011 | LCR summary | same pattern | yes | 120 |
| 2012 | LCR summary | same pattern | yes | 130 |
| 2013 | LCR summary | same pattern | yes (summer cells placed by column position) | 143 |
| 2014 | LCR summary | same pattern | yes | 144 |
| 2015 | LCR summary | same pattern | yes | 144 |
| 2016 | LCR summary | same pattern | yes | 168 |
| 2017 | LCR summary | same pattern | yes | 208 |
| 2018 | LCR summary | same pattern | yes | 196 |
| 2019 | LCR summary | same pattern | yes | 168 |
| 2020 | LCR summary | same pattern | yes | 168 |
| 2021 | "2021 Lower Columbia River Recreational Fisheries Catch Summary.pdf" | `sport_fishery_updates/docs/` | yes | 168 |
| 2022 | "2022 Lower Columbia River Recreational Fisheries Season and Catch Summary.pdf" | `sport_fishery_updates/docs/` | yes | 168 |
| 2023–2026 | `docs/B10_YYYY.pdf` daily Buoy 10 | `sport_fishery_updates/docs/` | yes, `odfw_buoy10` (daily) | 819 / 792 / 846 / 837 |

2008–2022 are season and period totals (Buoy 10 one row per year per state; mainstem by period), already ingested by `odfw_lcr_summary` before this check. The rows per year above come from a live `backfill` into a scratch data dir (2008–2022: 2,557 rows; 2023–2026: 3,294 rows). Other ODFW documents seen but not Buoy-10-specific and not ingested: "Columbia River 2025 Fisheries Results and 2026 Expectations" (`returns_and_expectations/docs/2025_Results_2026_Expectations.pdf`, 5 pages, text layer; fall Buoy 10 to Wauna/WPI 2025 sport totals for the whole fall mainstem, not Buoy 10 alone) and "Annual Columbia River Salmonid Harvest" (`docs/2026/CR Sport and Commercial Harvest_2000-2025_w treaty_web table.pdf`, one page; sport harvest by reach from Buoy 10 upstream, not Buoy 10 alone).

### Cross-checks (live data, same pipeline)

* **Inside the daily PDFs (2023, 2025, 2026).** Sum of the stored daily rows + the printed "Clatsop Spit" shore line = the printed "Combined Grand Total", exactly, for trips, retained and released: trips 56,648 + 2,028 = 58,676 (2023); 63,156 + 4,628 = 67,784 (2025); 75,101 + 7,046 = 82,147 (2026); retained total 22,276 + 452 = 22,728; 48,857 + 1,859 = 50,716; 59,304 + 3,829 = 63,133. This is now enforced when parsing (`_check_combined`); the 2024 sample summary prints neither line.
* **Across agencies (2018–2021, Washington Buoy 10).** ODFW's LCR summary prints a Washington Buoy 10 row; WDFW's Sport Catch Report (`wdfw_crc`, Area 1 Buoy 10 by statistical week, summed) reports the same fishery. 2018: trips 23,231 / Chinook 3,362 / coho 2,364 on both. 2020: 29,509 / 4,551 / 2,984 on both. 2021: 26,117 / 2,925 / 8,884 on both. 2019: Chinook 2,638 on both; trips 22,480 (ODFW) vs 22,447 (WDFW), coho 6,039 vs 6,036 (differences 33 and 3, about 0.1%). The WDFW monthly table (CRC 519) differs from its weekly table by a few hundred fish in some years (2019 Chinook 2,670 vs 2,638), so weekly sums were used.
* **Not possible:** a daily-PDF season total against an independent agency total for 2023–2026 (WDFW publishes the Washington side only; Oregon Buoy 10 is not in the annual ODFW harvest tables, which start the Buoy 10 reach at Buoy 10 and run upstream).

### RecFIN (Pacific States Marine Fisheries Commission): status **PARTIAL**, not in scope for Buoy 10 or crab

Pages checked (no account, no login): `https://www.recfin.org/`, `/about/about-recfin/`, `/about/data-providers/`, `/rapid/`, `/resources/citing/`; the data warehouse `https://reports.psmfc.org/recfin/f?p=601:1000::::::` (report tree), `...f?p=601:5::::::` (CTE005 salmon catch estimates, Oregon and Washington), `...f?p=601:1::::::` (CTE001 catch estimates) and `...f?p=601:1005::::::` (login page).

* **Open without registration:** the Oracle APEX report tree and the report pages are viewable with no login ("Public Login" banner). The pages render the data, and the on-page CSV download button returned a real CSV (`CTE005-2025.csv`, 661 rows, columns year, month, week, agency, district, mode, water area, subregion, trip type, species, retained and released numbers) without any login. Reports found: CTE001 catch (number and metric tons), CTE002/003 total mortality, CTE005 salmon catch (OR/WA ocean), CTE007 salmon (CA), CEE001 effort, SD001 biological, plus Puget Sound reports and historic WA 1967–2002 and OR 1979–2000 reconstructions.
* **Requires registration:** the Login page offers username/password and "Request Account"; what an account unlocks is not stated on any public page I read, so it is unknown.
* **No documented API:** no ORDS / REST endpoint is linked from recfin.org or the report tree. The CSV link is an APEX session link (`f?p=601:5:<session>:CSVDOWNLOAD::::`) that only works from the same session that rendered the page (a stale session redirects to the dashboard) and exports the report's current filter (default year 2025). That is a browser feature, not a stable open endpoint, so **no pipeline was built**.
* **Data-use terms:** the report pages say users should read the "data usage guidelines" in each report's Metadata PDF; that PDF is generated in the session and was not obtained, so the actual terms are **not verified**. The public "Citing RecFIN Data and Documents" page asks users to cite the query, agency and year.
* **Scope:** RecFIN's data partners are marine surveys (WDFW Ocean Sampling Program, Puget Sound Sampling Program, Marine Fish Science BDS; ODFW Ocean Recreational Boat Survey and ORFS; CDFW CRFS; SAC). The CTE005 default view (2025) shows OR/WA ocean ports plus Puget Sound, with one "River" and one "Estuary" row, both on the Washington coast (Wa Central/Southern Coast), none named for the Columbia. So the Columbia River Buoy 10 fishery (an inland ODFW/WDFW creel and punch-card fishery) is **not** a RecFIN survey; ocean salmon off Astoria/Ilwaco is already covered by `odfw_ocean_salmon` and `wdfw_ocean_creel`. No Dungeness crab appears in the 1,000 CTE001 rows or 661 CTE005 rows I read, and the report text describes finfish; recreational crab is not shown in scope, but I did not enumerate every species or year, so treat it as not found rather than proven absent. RecFIN's Washington/Oregon data are the agencies' own ORBS and OSP estimates, so using them would double count `odfw_halibut` and the ocean salmon sources.


## CMOP SATURN datasets on the CRITFC ERDDAP not in the pipeline (catalog read 2026-12-21)

Catalog: `https://critfcweb.ohsu.edu/erddap/tabledap/allDatasets.csv?datasetID,minTime,maxTime,minAltitude,maxAltitude,title`
(HTTP 200: 154 datasets = 151 SATURN, `allDatasets`, `etopo180`, `etopo360`), then each SATURN dataset's `/erddap/info/<id>/index.csv`. Times are the `minTime` /
`maxTime` the server reported. **The server has no pH dataset, no water-velocity/current dataset, and no nitrate dataset reporting after 2023-03-20**: the complete list of data variables across
all 151 datasets is temperature, salinity, conductivity, pressure, oxygen, oxygensat, turbidity,
chlorophyll, cdom, phycoerythrin, scatter, nitrate, fluorescence (multi-wavelength),
fluorescence_min/max, quantum_yield, par, wind/air/humidity (one buoy met package), GPS offsets
and pump flow counts. Nitrate exists only in `*_ISUS` (2015), `*_SUNA` (to 2023-03-20) and
`saturn05_250_A_LOBO` (2020).

**Data in 2024 or later, not added** (revisit if a use appears):

| dataset id(s) | measures | coverage | why not added |
|---|---|---|---|
| `saturn03_{240_A,820_A,1300_R}_Phycoerythrin`, `saturn07_100_F_Phycoerythrin` | phycoerythrin, RFU (unitless, "not a UDUNIT") | 2020-07-01/2020-08-01/2022-01-01 to 2025-11-13/14 | cyanobacteria/cryptophyte proxy; relative units with no calibration to concentration |
| `saturn03_{240_A,820_A,1300_R}_CDOM_Fluorometer` | CDOM, ppb | 2012-08-02 to 2025-11-14 | not on the priority list; ready to add as a fifth kind (`cdom`, ppb) |
| `saturn03_{240_A,820_A,1300_R}_Phytoflash` | Fo, Fm, quantum yield | 2010-01-01 / 2020-10-01 to 2025-11-14 | phytoplankton physiology, three variables, no habitat-model use yet |
| `saturn03_{240,820,1300}_B_Multi_exciter`, `saturn02_{600,1100,1600,2100,3500}_P_Multi_exciter` | fluorescence by wavelength (extra `wavelength` axis), turbidity, temperature, pressure | 2020-10-01 (saturn02: 2022-05-24) to 2025-11-14 (saturn02: 2025-10-23) | needs a wavelength dimension; its turbidity and temperature duplicate other sensors |
| `saturn03_{240,820,1300}_B_Oxygen` | oxygen, oxygensat | 2020-06-05 to 2025-11-14 | second oxygen sensor at the same depth as the `_A`/`_R` one; kept out so one depth has one oxygen series |
| `saturn02_100_F_CT` | temperature, conductivity, salinity | 2004-05-18 to 2025-10-25 | second instrument at the same 100 cm depth as `saturn02_100_P_CT` (2016-05-27 to 2025-10-23), so overlapping; decide which to trust before adding. Older CT at other depths ended earlier (below) |
| `saturn03_{240_A,820_A,1300_R}_Thermistor` | temperature | 2020-10-01 to 2025-11-13/17 | temperature already comes from the CT sensors at those depths |
| `saturn04_0_A_PAR`, `saturn02__300_F_PAR` | photosynthetically available radiation, micromol m-2 s-1 | saturn04: 2020-10-01 to 2026-12-21 (live); saturn02: 2022-05-24 to 2025-10-25 | light above the water, not a water-quality variable; easy next addition (live) |
| `saturn02__300_B_MET` | wind speed/gust/direction, air temperature/pressure, humidity, PAR | 2022-05-26 to 2025-09-23 | atmospheric; NDBC/CO-OPS already supply wind and pressure |
| `saturn04_30_F_PUMP`, `saturn04_620_A_PUMP`, `saturn03_{240,820,1300}_*_PUMP` | pump flow counts | 2020-10-01 / 2023-09-21 to 2026-12-19 / 2026-10-27 / 2025-11-14 | instrument housekeeping, not water properties |
| `saturn02_0_F_GPS`, `saturn07_0_F_GPS` | buoy GPS offsets | to 2025-09-23 / 2025-11-13 | position, not a measurement |
| `saturn03_88888_*`, `saturn04_88888_*`, `saturn03_88887_A_Fluorometer` | instrument calibration (de-ionized water; "88888" is not a real depth) | to 2025-11-14 / 2026-11-20 | not river water |

**Stopped before 2024: not in the pipeline, listed for a future historical backfill.**

| station | dataset id | measures | time coverage (UTC date) |
|---|---|---|---|
| saturn04 | `saturn04_30_B_Oxygen` | oxygen | 2020-09-22 to 2021-02-27 |
| saturn04 | `saturn04_30_F_AlgaeWatch` / `_CyanoWatch` | chlorophyll / phycoerythrin | 2019-01-01 to 2022-06-04 / 2020-10-01 to 2022-06-01 |
| saturn04 | `saturn04_30_F_CDOM_Fluorometer` | CDOM | 2020-04-22 to 2023-05-11 |
| saturn04 | `saturn04_30_F_Thermistor` | temperature | 2020-10-01 to 2022-11-16 |
| saturn04 | `saturn04_860_A_CT` / `_A_CTD` / `_B_CT` / `_B_Oxygen` | 8.6 m CT; CT plus pressure; CT; oxygen | 2023-07-26 (one day) / 2023-06-18 to 2023-09-21 / 2020-10-01 to 2023-08-03 / 2020-09-22 to 2020-11-28 |
| saturn04 | `saturn04_860_R_Fluorometer` / `_Oxygen` / `_Turbidity` / `_Thermistor` / `_PUMP` / `_CDOM_Fluorometer` / `_AlgaeWatch` / `_CyanoWatch` | 8.6 m chlorophyll / oxygen / turbidity / temperature / pump / CDOM / AlgaeWatch / CyanoWatch | 2011-01-07 to 2023-09-19 / 2011-01-07 to 2023-09-19 / 2020-10-01 to 2023-09-19 / 2020-10-01 to 2023-06-16 / 2020-10-01 to 2022-12-20 / 2020-03-01 to 2022-12-20 / 2019-01-01 to 2022-06-03 / 2020-10-01 to 2022-06-01 |
| saturn02 | `saturn02_{100,600,2100,3500}_P_CDOM_Fluorometer` | CDOM | 2021-08-04 to 2023-01-19 |
| saturn02 | `saturn02_1100_F_CT` / `saturn02_1700_F_CT` / `saturn02_500_F_CT` | temperature, conductivity, salinity at 11 / 17 / 5 m | 2005-06-12 to 2015-08-29 / 2005-06-04 to 2006-10-17 / 2005-06-04 to 2006-09-09 |
| saturn03 | `saturn03_240_Z_Fluorometer` / `_Turbidity` / `_Phycoerythrin` | chlorophyll / turbidity / phycoerythrin | 2021-01-20 to 2023-12-07 / 2021-01-20 to 2023-10-31 / 2021-01-20 to 2023-10-31 |
| saturn03 | `saturn03_820_Z_Fluorometer` / `_Turbidity` / `_Phycoerythrin` | same | 2021-01-20 to 2023-12-12 (all three) |
| saturn03 | `saturn03_1300_Z_Fluorometer` / `_Turbidity` / `_Phycoerythrin` | same | 2021-01-20 to 2023-12-12 / 2021-01-20 to 2023-10-31 / 2021-01-20 to 2023-10-31 |
| saturn03 | `saturn03_{240,820,1300}_Z_CDOM_Fluorometer` | CDOM | 2021-01-20 to 2022-02-24 |
| saturn03 | `saturn03_{240,820,1300}_Z_Oxygen` | oxygen | 2022-02-15 to 2022-11-30 |
| saturn03 | `saturn03_{240_A,820_A,1300_R}_SUNA` | nitrate (millimol m-3) | 2020-10-01 to 2023-03-20 |
| saturn03 | `saturn03_{240_A,820_A,1300_R}_ISUS` | nitrate | 2015-01-01 to 2015-08-07 |
| saturn05 | `saturn05_250_A_LOBO` | CT, oxygen, chlorophyll, nitrate, turbidity, CDOM, scatter (one package) | 2020-10-01 to 2020-12-23 |
| saturn07 | `saturn07_100_F_CDOM_Fluorometer` / `saturn07_100_F_Multi_exciter` | CDOM / multi-wavelength fluorescence | 2021-04-13 to 2023-05-01 / 2012-12-02 to 2013-10-18 |
| saturn09 | `saturn09_50_F_Fluorometer` / `_Turbidity` / `_Phycoerythrin` / `_CDOM_Fluorometer` | chlorophyll / turbidity / phycoerythrin / CDOM | 2020-12-10 to 2023-12-07 / 2020-12-10 to 2023-12-07 / 2014-09-09 to 2023-12-07 / 2020-12-10 to 2022-11-02 |
| saturn09 | `saturn09_0_F_GPS` | GPS | 2020-12-10 to 2023-12-07 |

(saturn09 CT and Oxygen, to 2023-12-05, are already in the pipeline.)
