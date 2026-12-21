# Ingestion test fixtures

These files are what the offline ingest tests parse. No test touches the network.

**What they are.** The commits that added them (2026-12-19/20) describe each one as a real
provider response, saved as returned or trimmed to a few records, and named
`<provider>_<dataset/station>_<date>`. The date in a name is the data date or the capture date.
Files named `*_nodata_*` hold the provider's real "no data" answer. Files named `*_pypdf_text_*`
are the text that pypdf extracted from the real ODFW PDF of the same year. `wdfw_crc_2020_*` files
come from the WDFW 2020 Washington State Sport Catch Report
(`https://wdfw.wa.gov/sites/default/files/publications/02326/wdfw02326.pdf`, linked from
`https://wdfw.wa.gov/publications/02326`, captured 2026-12-20 17:14 UTC on a GitHub runner, PDF
sha256 `a49b17175cc6f9c4d349a5c5f424c61c39762df4b928429ddf698ae1da6ba2fd`): the `_pypdf_words_` JSON
is the positioned words `pdf_words.page_words` (pypdf 7.4.2) extracted from report pages 26, 38, 56
and 62, and the `_pages_26_38_56_62_` PDF is those four pages copied out of the 9.2 MB original
with pypdf's `PdfWriter` (content streams unchanged). `wdfw_publication_02326_excerpt_20261220.html`
is the captured publication page cut to its head, title, heading and download link. Nothing here is
simulated, and no file may be edited to change a value: a parser change that needs a different
response needs a newly captured one.

**What was checked.** On 2026-12-20 the Astoria water-level fixture's structure (station
metadata, 6-minute `t`/`v`/`s`/`f`/`q` records) matched a live CO-OPS response for 2026-12-10.
The other files were not re-fetched, because this check ran on a machine whose network blocks
these providers.

**eHydro survey metadata.** The two `ehydro_CL_12_WST_20261124_CS_*` files are members extracted
unchanged (byte sizes match the ZIP listing) from
`https://ehydroprod.blob.core.usgovcloudapi.net/ehydro-surveys/CENWP/CENWP_DIS_CL_12_WST_20261124_CS.ZIP`
(4,679,824 bytes, sha256 `0b2295c4…dc4311`), downloaded on a GitHub runner on 2026-12-20 17:14 UTC:
`CL_12_WST_20261124_CS.XML` (FGDC record at the ZIP root, sha256 `88690eea…6e7643`, CRLF line
endings kept) and `CL_12_WST_20261124_CS_tin/metadata.xml` (ArcGIS TIN history, sha256
`3dc6bcd3…84f905`). Tests wrap them in a ZIP built in the test; the XML bytes are real, the ZIP
container is not the provider's.

**Estuary salinity / dissolved-oxygen survey (2026-12-21).** Captured on a GitHub runner by the
`estuary_salinity` job of `scripts/ci_capture.py` (branch `claude/capture-salinity-20261221`, commit
`29d2b91`, `captures/2026-12-21/manifest.json`). Every file below is the **whole response, byte for
byte**; nothing was trimmed. The SHA-256 is the manifest's and matches the committed file. The CMOP
requests are exactly the one-day requests `cmop_saturn.plan` makes.

| file | request | HTTP | sha256 | retrieved (UTC) |
|---|---|---:|---|---|
| `cmop_saturn04_620_A_CT_20261103.csv` | `https://critfcweb.ohsu.edu/erddap/tabledap/saturn04_620_A_CT.csv?time,latitude,longitude,depth2,temperature,temperature_qc,salinity,salinity_qc&time%3E=2026-11-03T00:00:00Z&time%3C2026-11-04T00:00:00Z` | 200 | `95b632328ad056656bb3e4aef7279e66d5811484cd901b1a9c79eb2abefeab6e` | 2026-12-21T20:34:16Z |
| `cmop_saturn04_620_A_Oxygen_20261027.csv` | `…/tabledap/saturn04_620_A_Oxygen.csv?time,latitude,longitude,depth2,oxygen,oxygen_qc,oxygensat,oxygensat_qc&time%3E=2026-10-27T00:00:00Z&time%3C2026-10-28T00:00:00Z` | 200 | `478364c10351931de013e709f29c10bb44243dfeadd23c9fba53c71306e67974` | 2026-12-21T20:34:18Z |
| `cmop_nodata_404_saturn04_620_A_CT_20261201.txt` | `…/tabledap/saturn04_620_A_CT.csv?` (same columns) `&time%3E=2026-12-01T00:00:00Z&time%3C2026-12-02T00:00:00Z` | 404 | `7a273c0268cddcc580e0c7caaa872f57af6f9ff33c87996a8cba9fc1beddba89` | 2026-12-21T20:34:20Z |
| `cmop_saturn04_30_B_CT_20261219.csv` | `…/tabledap/saturn04_30_B_CT.csv?` (CT columns) `&time%3E=2026-12-19T00:00:00Z&time%3C2026-12-20T00:00:00Z` | 200 | `244a5caa982e9ee5f430b3f1e7cd4e14a4d7ae4618e6a019a68b50442fba14de` | 2026-12-21T20:34:24Z |
| `cmop_saturn04_30_F_Oxygen_20261219.csv` | `…/tabledap/saturn04_30_F_Oxygen.csv?` (oxygen columns) `&time%3E=2026-12-19T00:00:00Z&time%3C2026-12-20T00:00:00Z` | 200 | `5ee2bb59f1c464b302d2e2c8a26a5cec122784a394dc3a8f93560c2986c7f3f4` | 2026-12-21T20:34:26Z |
| `coops_nodata_salinity_9439040_20261201.json` | `https://api.tidesandcurrents.noaa.gov/api/prod/datagetter?station=9439040&product=salinity&begin_date=20261201&end_date=20261220&time_zone=gmt&units=metric&format=json&application=ColumbiaEstuaryIntelligence` | 200 | `500bdf8b7540e3b178fa94711e95e7bd7633578dac4778da5faed9dc45cbfb0f` | 2026-12-21T20:34:28Z |
| `usgs_series_in_estuary_box_00095_20261221.json` | `https://api.waterdata.usgs.gov/ogcapi/v1/collections/time-series-metadata/items?bbox=-124.4,46.0,-123.2,46.4&parameter_code=00095&f=json&limit=500` | 200 | `ddd104b5f66e1fb5f6f0d4be71d9cac781d872c394e60dccc1fcb0c0957a1b1b` | 2026-12-21T20:34:33Z |
| `usgs_series_in_estuary_box_00300_20261221.json` | same with `parameter_code=00300` | 200 | `7378943baa3d394ca5dcfe1e5f0a9affb7f57cda5c1a468dab85ff8f9d9f54d3` | 2026-12-21T20:34:39Z |

The synthetic files used by the satellite-side tests live in `tests/fixtures/` and are named
`synthetic_*`; they are not observations and are not used by the ingest pipelines.

| file | bytes | added (date, commit) |
|---|---:|---|
| `cmop_nodata_404_saturn09_50_F_CT.txt` | 208 | 2026-12-19 d166d5c |
| `cmop_saturn03_240_A_Oxygen_20250601.csv` | 543 | 2026-12-19 d166d5c |
| `cmop_saturn04_30_B_CT_20250701.csv` | 451 | 2026-12-19 d166d5c |
| `cmop_nodata_404_saturn04_620_A_CT_20261201.txt` | 208 | 2026-12-21 (salinity survey, table below) |
| `cmop_saturn04_30_B_CT_20261219.csv` | 9,496 | 2026-12-21 (salinity survey) |
| `cmop_saturn04_30_F_Oxygen_20261219.csv` | 790 | 2026-12-21 (salinity survey) |
| `cmop_saturn04_620_A_CT_20261103.csv` | 522 | 2026-12-21 (salinity survey) |
| `cmop_saturn04_620_A_Oxygen_20261027.csv` | 3,337 | 2026-12-21 (salinity survey) |
| `coops_currents_predictions_PCT1106_20261201.json` | 610 | 2026-12-20 868a835 |
| `coops_nodata_salinity_9439040_20261201.json` | 115 | 2026-12-21 (salinity survey) |
| `coops_nodata_salinity_9440581.json` | 115 | 2026-12-19 9545f18 |
| `coops_predictions_9439040_20261101.json` | 141 | 2026-12-19 9545f18 |
| `coops_water_level_9439040_20261101.json` | 342 | 2026-12-19 9545f18 |
| `coops_wind_9439040_20261101.json` | 367 | 2026-12-19 9545f18 |
| `cudem_columbia_index_20261220.html` | 4,543 | 2026-12-20 095b056 |
| `cudem_columbia_s3_listing_20261220.xml` | 7,010 | 2026-12-20 095b056 |
| `cudem_ninth_mosaic_excerpt_20261220.vrt` | 2,947 | 2026-12-20 095b056 |
| `ehydro_CL_12_WST_20261124_CS_metadata_20261220.XML` | 27,522 | 2026-12-20 9526bde |
| `ehydro_CL_12_WST_20261124_CS_tin_metadata_20261220.xml` | 1,396 | 2026-12-20 9526bde |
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
| `odfw_columbia_index_lcr_excerpt_20261220.html` | 4,510 | 2026-12-20 06d8fa1 |
| `odfw_lcr_2009_pypdf_text_20261220.txt` | 1,934 | 2026-12-20 06d8fa1 |
| `odfw_lcr_2012_pypdf_text_20261220.txt` | 2,536 | 2026-12-20 06d8fa1 |
| `odfw_lcr_2017_pypdf_text_20261220.txt` | 3,348 | 2026-12-20 06d8fa1 |
| `odfw_lcr_2022_20261220.pdf` | 64,202 | 2026-12-20 06d8fa1 |
| `odfw_lcr_2022_pypdf_text_20261220.txt` | 4,196 | 2026-12-20 06d8fa1 |
| `odfw_halibut_index_excerpt_20261220.html` | 3,377 | 2026-12-20 aa80242 |
| `odfw_halcatch_2008_excerpt_20261220.html` | 8,124 | 2026-12-20 (this branch) |
| `odfw_halcatch_2014_excerpt_20261220.html` | 31,172 | 2026-12-20 (this branch) |
| `odfw_halcatch_2023_excerpt_20261220.html` | 20,363 | 2026-12-20 (this branch) |
| `odfw_halcatch_2025_excerpt_20261220.html` | 19,592 | 2026-12-20 (this branch) |
| `wdfw_publication_02326_excerpt_20261220.html` | 1,771 | 2026-12-20 (this branch) |
| `usgs_series_in_estuary_box_00095_20261221.json` | 8,094 | 2026-12-21 (salinity survey) |
| `usgs_series_in_estuary_box_00300_20261221.json` | 7,790 | 2026-12-21 (salinity survey) |
| `usgs_continuous_14246900_00060_page1.json` | 2,787 | 2026-12-19 9545f18 |
| `usgs_daily_14105700_00060.json` | 2,284 | 2026-12-19 9545f18 |
| `wdfw_crc_2020_pages_26_38_56_62_20261220.pdf` | 219,718 | 2026-12-20 (this branch) |
| `wdfw_crc_2020_pages_pypdf_words_20261220.json` | 26,819 | 2026-12-20 (this branch) |
| `wdfw_buoy10_excerpt_20261219.html` | 8,693 | 2026-12-19 64cf605 |
| `wdfw_ocean_archives_excerpt_20261220.html` | 20,611 | 2026-12-20 ef53356 |
| `wdfw_ocean_current_excerpt_20261220.html` | 6,595 | 2026-12-20 ef53356 |

**ODFW lower Columbia season summaries** (`odfw_lcr_summary` tests). Captured 2026-12-20 on a
GitHub runner (manifest: URL, SHA-256, retrieval time); the `*_pypdf_text_*` files are
`odfw_buoy10.extract_text` (pypdf 7.4.2) of the PDF, unedited.

| file | source URL | PDF sha256 | retrieved (UTC) |
|---|---|---|---|
| `odfw_lcr_2009_pypdf_text_20261220.txt` | https://dfw.state.or.us/fish/OSCRP/CRM/LCR%20recreational/2009%20LCR%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf | `ae6b55b7…556f9` | 2026-12-20T17:14:00Z |
| `odfw_lcr_2012_pypdf_text_20261220.txt` | https://dfw.state.or.us/fish/OSCRP/CRM/LCR%20recreational/2012%20LCR%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf | `88f98316…bbe586` | 2026-12-20T17:14:00Z |
| `odfw_lcr_2017_pypdf_text_20261220.txt` | https://dfw.state.or.us/fish/OSCRP/CRM/LCR%20recreational/2017%20LCR%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf | `a8da9c6b…c3c686a` | 2026-12-20T17:14:00Z |
| `odfw_lcr_2022_20261220.pdf`, `odfw_lcr_2022_pypdf_text_20261220.txt` | https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/docs/2022%20Lower%20Columbia%20River%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf | `66606778…be3ea2` | 2026-12-20T17:13:59Z |
| `odfw_columbia_index_lcr_excerpt_20261220.html` | https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp (lines 466–519 verbatim) | page `6c2045db…1167f` | 2026-12-20T17:13:58Z |

`odfw_halibut_index_excerpt_20261220.html`: trimmed excerpt of https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp, captured on a hosted runner 2026-12-20T17:14:01Z (full page sha256 `0ec29908de15bb6b60486c925c3545e389a35e41a21b59061dc781bb11e1448a`). Site chrome, scripts, the methods prose and the worked example were removed; the year list and the footer's "last updated 05/13/2025" lines are verbatim. The page has no catch numbers.

**ODFW ORBS halibut season pages** (`odfw_halibut` tests). Captured 2026-12-20 on a GitHub runner
(manifest: URL, SHA-256, retrieval time). Each excerpt is whole lines of the captured page, copied
byte for byte, with an HTML comment `<!-- excerpt: lines a-b of the captured page, verbatim -->`
before each range (the comments are the only added text). Only whole tables are kept, so every
printed total in an excerpt still checks; the parser gives the same records from an excerpt as
from the full page for the tables kept.

| file | source URL | full page sha256 | retrieved (UTC) | lines kept | what it covers |
|---|---|---|---|---|---|
| `odfw_halcatch_2008_excerpt_20261220.html` | https://dfw.state.or.us/MRP/finfish/halibut/estimates/halcatch2008.asp | `32944a1b9fb9a884eea6b25f11910a739920056a13882fc4ee06c6c75652cf56` | 2026-12-20T17:32:37Z | 1–6, 62–194, 852–868 | iso-8859-1 template; Columbia "Spring:"/"Summer:" labels side by side; `1,067 *` footnote; South Coast "Total lbs. taken: 0" line |
| `odfw_halcatch_2014_excerpt_20261220.html` | https://dfw.state.or.us/MRP/finfish/halibut/estimates/halcatch2014.asp | `6ef08699333920047155a8465b70ebcced5af24ffeb2b6e294075e58f0e56ce9` | 2026-12-20T17:32:31Z | 7–9, 437–991 | two-week Washington cells (rowspan); Columbia nearshore "19-23" periods; Central Coast nearshore with errata "2.682", "1.123", week 32 total, "Oct 20-67" |
| `odfw_halcatch_2023_excerpt_20261220.html` | https://dfw.state.or.us/MRP/finfish/halibut/estimates/halcatch2023.asp | `df4d4506fba46ae3975bbe17ba1cd1207ed15c43f2ba5196c07f19f9d30c668c` | 2026-12-20T17:32:20Z | 7–9, 437–440, 604–608, 860–1062, 1063–1227 | Central Coast summer all-depth (nested table in the "Remaining lbs" cell; three row-total and one table-total misprint); Southern Oregon with week 36 printed twice |
| `odfw_halcatch_2025_excerpt_20261220.html` | https://dfw.state.or.us/MRP/finfish/halibut/estimates/halcatch2025.asp | `901591bda27145fe24d7802dbb6327fdc8e9bbd4bb0fc68b1e14001ff44b17f3` | 2026-12-20T17:32:18Z | 17–19, 447–661, 1150–1316 | current layout: listed open days ("Jun 9, 10, 12, 13, 15"), nearshore "… beginning May 5" (start only), Southern Oregon `Pounds` column |

The other 21 season pages of that capture are not committed; `CEI_HALIBUT_CAPTURES=<folder>`
runs `test_every_captured_season_parses_and_uses_every_erratum` over all of them.
