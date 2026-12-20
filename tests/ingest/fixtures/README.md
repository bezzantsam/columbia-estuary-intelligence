# Ingestion test fixtures

These files are what the offline ingest tests parse. No test touches the network.

**What they are.** The commits that added them (2026-12-19/20) describe each one as a real
provider response, saved as returned or trimmed to a few records, and named
`<provider>_<dataset/station>_<date>`. The date in a name is the data date or the capture date.
Files named `*_nodata_*` hold the provider's real "no data" answer. Files named `*_pypdf_text_*`
are the text that pypdf extracted from the real ODFW PDF of the same year. Nothing here is
simulated, and no file may be edited to change a value: a parser change that needs a different
response needs a newly captured one.

**What was checked.** On 2026-12-20 the Astoria water-level fixture's structure (station
metadata, 6-minute `t`/`v`/`s`/`f`/`q` records) matched a live CO-OPS response for 2026-12-10.
The other files were not re-fetched, because this check ran on a machine whose network blocks
these providers.

The synthetic files used by the satellite-side tests live in `tests/fixtures/` and are named
`synthetic_*`; they are not observations and are not used by the ingest pipelines.

| file | bytes | added (date, commit) |
|---|---:|---|
| `cmop_nodata_404_saturn09_50_F_CT.txt` | 208 | 2026-12-19 d166d5c |
| `cmop_saturn03_240_A_Oxygen_20250601.csv` | 543 | 2026-12-19 d166d5c |
| `cmop_saturn04_30_B_CT_20250701.csv` | 451 | 2026-12-19 d166d5c |
| `coops_currents_predictions_PCT1106_20261201.json` | 610 | 2026-12-20 868a835 |
| `coops_nodata_salinity_9440581.json` | 115 | 2026-12-19 9545f18 |
| `coops_predictions_9439040_20261101.json` | 141 | 2026-12-19 9545f18 |
| `coops_water_level_9439040_20261101.json` | 342 | 2026-12-19 9545f18 |
| `coops_wind_9439040_20261101.json` | 367 | 2026-12-19 9545f18 |
| `cudem_columbia_index_20261220.html` | 4,543 | 2026-12-20 095b056 |
| `cudem_columbia_s3_listing_20261220.xml` | 7,010 | 2026-12-20 095b056 |
| `cudem_ninth_mosaic_excerpt_20261220.vrt` | 2,947 | 2026-12-20 095b056 |
| `ehydro_surveyjob_lastpage_20261220.json` | 7,810 | 2026-12-20 095b056 |
| `ehydro_surveyjob_page1_20261220.json` | 8,354 | 2026-12-20 095b056 |
| `erddap_oisst_20261101.csv` | 355 | 2026-12-19 9545f18 |
| `erddap_oisst_info_excerpt.csv` | 188 | 2026-12-19 9545f18 |
| `ncei_ghcnd_USW00094224_20261101.json` | 767 | 2026-12-19 9545f18 |
| `ndbc_annual_46029_1995_excerpt.txt` | 316 | 2026-12-19 9545f18 |
| `ndbc_monthly_46029_nov2026_excerpt.txt` | 534 | 2026-12-19 9545f18 |
| `ndbc_realtime2_46243_excerpt.txt` | 470 | 2026-12-19 9545f18 |
| `nwfsc_catch_cancer_magister_2022_excerpt.csv` | 1,256 | 2026-12-20 ba9cb10 |
| `nwfsc_haul_2022_excerpt.json` | 8,782 | 2026-12-20 ba9cb10 |
| `odfw_B10_2023_20261220.pdf` | 77,354 | 2026-12-20 fe80852 |
| `odfw_B10_2023_pypdf_text_20261220.txt` | 6,254 | 2026-12-20 fe80852 |
| `odfw_B10_2024_pypdf_text_20261220.txt` | 5,673 | 2026-12-20 fe80852 |
| `odfw_B10_2025_pypdf_text_20261220.txt` | 7,340 | 2026-12-20 fe80852 |
| `odfw_B10_2026_pypdf_text_20261220.txt` | 6,488 | 2026-12-20 fe80852 |
| `odfw_columbia_index_excerpt_20261220.html` | 1,522 | 2026-12-20 fe80852 |
| `odfw_halibut_index_excerpt_20261220.html` | 3,377 | 2026-12-20 aa80242 |
| `usgs_continuous_14246900_00060_page1.json` | 2,787 | 2026-12-19 9545f18 |
| `usgs_daily_14105700_00060.json` | 2,284 | 2026-12-19 9545f18 |
| `wdfw_buoy10_excerpt_20261219.html` | 8,693 | 2026-12-19 64cf605 |
| `wdfw_ocean_archives_excerpt_20261220.html` | 20,611 | 2026-12-20 ef53356 |
| `wdfw_ocean_current_excerpt_20261220.html` | 6,595 | 2026-12-20 ef53356 |

`odfw_halibut_index_excerpt_20261220.html`: trimmed excerpt of https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp, captured on a hosted runner 2026-12-20T17:14:01Z (full page sha256 `0ec29908de15bb6b60486c925c3545e389a35e41a21b59061dc781bb11e1448a`). Site chrome, scripts, the methods prose and the worked example were removed; the year list and the footer's "last updated 05/13/2025" lines are verbatim. The page has no catch numbers.
