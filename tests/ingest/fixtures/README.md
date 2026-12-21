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

**eHydro survey metadata for the vertical-datum parser.** The ten `ehydro_*_metadata_20261221.*`
files are each survey's FGDC record (`<surveyjobidpk>.XML` at the ZIP root), unchanged. They were
read on a GitHub runner on 2026-12-21 20:39 UTC by the `ehydro_datum` job of
`scripts/ci_capture.py` (workflow run 50893949979, branch `claude/capture-crd-20261221`, files
under `captures/2026-12-21/`, commit `f9085e8`). The job takes each ZIP address from the eHydro
index and asks for only the ZIP directory and that one member by HTTP Range, so the ZIP itself
was never downloaded and has no recorded hash; `zipfile` checked each member's CRC-32. Each
fixture's SHA-256 equals the capture manifest's. Two more surveys in that capture
(`CL_05_TNG_20261105_CS`, `CM_08_HMB_20140527`) are not fixtures.

| fixture | bytes | sha256 | ZIP (under `https://ehydroprod.blob.core.usgovcloudapi.net/ehydro-surveys/`) | ZIP bytes | read (UTC) |
|---|---:|---|---|---:|---|
| `ehydro_CB_07_CB7_20261124_CS_metadata_20261221.XML` | 27,527 | `4344d337bb9738db5a63d72f19588fe2dff211c90a9b7d87b1be2c819d95250d` | `CENWP/CENWP_DIS_CB_07_CB7_20261124_CS.ZIP` | 8,834,974 | 2026-12-21T20:39:28Z |
| `ehydro_CL_00_MCR_20261031_CS_metadata_20261221.XML` | 29,272 | `59d90d44057716a1a272a4bf0d9ca4bf73c0e12f6f5bb99df93208d1fc49f2e7` | `CENWP/CENWP_DIS_CL_00_MCR_20261031_CS.ZIP` | 51,418,788 | 2026-12-21T20:39:31Z |
| `ehydro_CL_06_MLN_20261116_CS_metadata_20261221.XML` | 27,486 | `0b26646abf50f3ce2655c1a012722bf51afdd10a2a145921772f195e7d1aa37e` | `CENWP/CENWP_DIS_CL_06_MLN_20261116_CS.ZIP` | 13,299,425 | 2026-12-21T20:39:35Z |
| `ehydro_CL_07_PIL_20261110_CS_metadata_20261221.XML` | 27,475 | `beba0e5d7b4230e00c07a665473bd4934ccca643c6aac92943679aa269a47bd9` | `CENWP/CENWP_DIS_CL_07_PIL_20261110_CS.ZIP` | 12,232,704 | 2026-12-21T20:39:38Z |
| `ehydro_CL_08_BKW_20261109_CS_metadata_20261221.XML` | 27,538 | `4ed004ce16430f0c4ea3425009df7837de6cf8bfb06f013c5bf914f50a8694f1` | `CENWP/CENWP_DIS_CL_08_BKW_20261109_CS.ZIP` | 14,440,925 | 2026-12-21T20:39:40Z |
| `ehydro_CL_09_SKM_20261118_CS_metadata_20261221.XML` | 27,560 | `0d1c094822da3d15708cdbabdafd4d2de751116b845bf3577725c8c12652a52f` | `CENWP/CENWP_DIS_CL_09_SKM_20261118_CS.ZIP` | 14,359,811 | 2026-12-21T20:39:42Z |
| `ehydro_CM_13_ELO_20201229_CS_metadata_20261221.XML` | 28,899 | `22e546fdd79f75c8a9a23ad0a91cf38a6972ce1e78dd70aa5e6af1cb0c41428f` | `CENWP/CM_13_ELO_20201229_CS.ZIP` | 2,922,204 | 2026-12-21T20:39:46Z |
| `ehydro_CM_14_CC1_20170210_CS_metadata_20261221.xml` | 28,782 | `80f132596c373bb92b673ef87b589ef1c15cad126b68fb5000c6ef352fddcef2` | `CENWP/CM_14_CC1_20170210_CS.ZIP` | 5,862,683 | 2026-12-21T20:39:48Z |
| `ehydro_CM_15_SKC_20261110_BD_AA1_metadata_20261221.XML` | 29,487 | `327528f4d649b57293ab958197f70979334758a75c490c4df2482a48c54c3101` | `CENWP/CENWP_DIS_CM_15_SKC_20261110_BD_AA1.ZIP` | 1,851,897 | 2026-12-21T20:39:51Z |
| `ehydro_GH_04_CHR_20261124_BD_E_5_2_1030_metadata_20261221.XML` | 29,629 | `4d95c1c7ff3838f76be1b19f89c6625b2f3b7c90333838b48c9a206aad87e9dc` | `CENWS/CENWS_DIS_GH_04_CHR_20261124_BD_E_5_2_1030.ZIP` | 99,275,321 | 2026-12-21T20:39:53Z |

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
| `ehydro_CL_12_WST_20261124_CS_metadata_20261220.XML` | 27,522 | 2026-12-20 9526bde |
| `ehydro_CL_12_WST_20261124_CS_tin_metadata_20261220.xml` | 1,396 | 2026-12-20 9526bde |
| `ehydro_CB_07_CB7_20261124_CS_metadata_20261221.XML` | 27,527 | 2026-12-21 (CRD/NAVD88 branch) |
| `ehydro_CL_00_MCR_20261031_CS_metadata_20261221.XML` | 29,272 | 2026-12-21 (CRD/NAVD88 branch) |
| `ehydro_CL_06_MLN_20261116_CS_metadata_20261221.XML` | 27,486 | 2026-12-21 (CRD/NAVD88 branch) |
| `ehydro_CL_07_PIL_20261110_CS_metadata_20261221.XML` | 27,475 | 2026-12-21 (CRD/NAVD88 branch) |
| `ehydro_CL_08_BKW_20261109_CS_metadata_20261221.XML` | 27,538 | 2026-12-21 (CRD/NAVD88 branch) |
| `ehydro_CL_09_SKM_20261118_CS_metadata_20261221.XML` | 27,560 | 2026-12-21 (CRD/NAVD88 branch) |
| `ehydro_CM_13_ELO_20201229_CS_metadata_20261221.XML` | 28,899 | 2026-12-21 (CRD/NAVD88 branch) |
| `ehydro_CM_14_CC1_20170210_CS_metadata_20261221.xml` | 28,782 | 2026-12-21 (CRD/NAVD88 branch) |
| `ehydro_CM_15_SKC_20261110_BD_AA1_metadata_20261221.XML` | 29,487 | 2026-12-21 (CRD/NAVD88 branch) |
| `ehydro_GH_04_CHR_20261124_BD_E_5_2_1030_metadata_20261221.XML` | 29,629 | 2026-12-21 (CRD/NAVD88 branch) |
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
