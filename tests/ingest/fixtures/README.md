# Ingestion test fixtures

> Files named `wdfw_*` are reproductions of WDFW documents. Read [NOTICE_WDFW.md](NOTICE_WDFW.md)
> before copying them anywhere.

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
and 62, and the page-excerpt PDF is those pages copied out of the 9.2 MB original
with pypdf's `PdfWriter` (content streams unchanged; since 2026-12-21 it also holds page 24). `wdfw_publication_02326_excerpt_20261220.html`
is the captured publication page cut to its head, title, heading and download link. The
`wdfw_crc_*_20261221*` files and the 2018/2019/2021 page excerpts were derived the same way from a
second capture on 2026-12-21 (table below). Nothing here is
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
| `erddap_oisst_nrt_20261101.csv` | 355 | 2026-12-21 (preliminary dataset `ncdcOisst21NrtAgg_LonPM180`, same six cells) |
| `erddap_oisst_nrt_info_excerpt.csv` | 188 | 2026-12-21 (`time_coverage_*` rows of the preliminary dataset info) |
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
| `odfw_lcr_2013_20261220.pdf` | 90,733 | 2026-12-20 (capture), added 2026-12-21 |
| `odfw_lcr_2013_pypdf_text_20261220.txt` | 2,514 | 2026-12-20 (capture), added 2026-12-21 |
| `odfw_lcr_2013_pypdf_words_20261220.json` | 14,418 | 2026-12-20 (capture), added 2026-12-21 |
| `odfw_lcr_2017_pypdf_text_20261220.txt` | 3,348 | 2026-12-20 06d8fa1 |
| `odfw_lcr_2022_20261220.pdf` | 64,202 | 2026-12-20 06d8fa1 |
| `odfw_lcr_2022_pypdf_text_20261220.txt` | 4,196 | 2026-12-20 06d8fa1 |
| `odfw_halibut_index_excerpt_20261220.html` | 3,377 | 2026-12-20 aa80242 |
| `odfw_halcatch_2002_20261220.html` | 52,106 | 2026-12-20 (capture), added 2026-12-21 |
| `odfw_halcatch_2003_20261220.html` | 72,769 | 2026-12-20 (capture), added 2026-12-21 |
| `odfw_halcatch_2004_20261220.html` | 72,325 | 2026-12-20 (capture), added 2026-12-21 |
| `odfw_halcatch_2008_excerpt_20261220.html` | 8,124 | 2026-12-20 (this branch) |
| `odfw_halcatch_2014_excerpt_20261220.html` | 31,172 | 2026-12-20 (this branch) |
| `odfw_halcatch_2023_excerpt_20261220.html` | 20,363 | 2026-12-20 (this branch) |
| `odfw_halcatch_2025_excerpt_20261220.html` | 19,592 | 2026-12-20 (this branch) |
| `wdfw_publication_02326_excerpt_20261220.html` | 1,771 | 2026-12-20 (this branch) |
| `usgs_series_in_estuary_box_00095_20261221.json` | 8,094 | 2026-12-21 (salinity survey) |
| `usgs_series_in_estuary_box_00300_20261221.json` | 7,790 | 2026-12-21 (salinity survey) |
| `usgs_continuous_14246900_00060_page1.json` | 2,787 | 2026-12-19 9545f18 |
| `usgs_daily_14105700_00060.json` | 2,284 | 2026-12-19 9545f18 |
| `wdfw_crc_2020_pages_pypdf_words_20261220.json` | 26,819 | 2026-12-20 (this branch) |
| `wdfw_buoy10_excerpt_20261219.html` | 8,693 | 2026-12-19 64cf605 |
| `wdfw_ocean_archives_excerpt_20261220.html` | 20,611 | 2026-12-20 ef53356 |
| `wdfw_ocean_current_excerpt_20261220.html` | 6,595 | 2026-12-20 ef53356 |

**WDFW Sport Catch Report, reports 2018–2021** (`wdfw_crc` tests). Captured on a GitHub runner by the
"Capture provider files" workflow, run 50854315706 on branch `claude/capture-wdfw-crc-20261221`
(`captures/2026-12-21/manifest.json` there records URL, final URL, status, SHA-256, bytes and
retrieval time; the full PDFs stay on that branch and are not in this one). For each report the
`_pages_<n>_…pdf` file is the listed PDF pages copied out with pypdf's `PdfWriter` (content streams
unchanged), the `_pypdf_words_` JSON is what `pdf_words.page_words` (pypdf 7.4.2) extracts from those
pages (its header repeats the source URL, SHA-256 and capture time), and the `_excerpt_` HTML is the
captured publication page cut to its first four lines, its `<title>` line and the lines from the
`<h1>` block to the download link. No value was typed or changed. The 2020 PDF captured on 2026-12-21
has the same SHA-256 as the 2026-12-20 capture; `wdfw_crc_2020_pages_24_26_38_56_62_20261221.pdf`
replaces the earlier four-page excerpt (it adds page 24, Table 4), and
`wdfw_crc_2020_pages_pypdf_words_20261220.json` is unchanged.

| report | fixture files (bytes) | PDF pages | source PDF, sha256, retrieved (UTC) | publication page, sha256, retrieved (UTC) |
|---|---|---|---|---|
| 2018 | `wdfw_crc_2018_pages_26_38_56_62_63_20261221.pdf` (217,432), `wdfw_crc_2018_pages_pypdf_words_20261221.json` (38,325), `wdfw_publication_02158_excerpt_20261221.html` (1,771) | 26, 38, 56, 62, 63 of 81 | https://wdfw.wa.gov/sites/default/files/publications/02158/wdfw02158.pdf (15,017,710 bytes), `b0a52ba516615d713358e53a1938078f5d19a9095b58baabc02a671963b77a67`, 2026-12-21T17:09:17Z | https://wdfw.wa.gov/publications/02158, `c71299cd900b4235002ac1b52231bd2a7d05e1d837764fae8228072ea521a9f6`, 2026-12-21T17:09:14Z |
| 2019 | `wdfw_crc_2019_pages_26_39_56_62_20261221.pdf` (180,353), `wdfw_crc_2019_pages_pypdf_words_20261221.json` (31,984), `wdfw_publication_02257_excerpt_20261221.html` (1,772) | 26, 39, 56, 62 of 79 | https://wdfw.wa.gov/sites/default/files/publications/02257/wdfw02257.pdf (8,106,293 bytes), `6ceda9d5dbd978ac94d9210073e3cd9266365c756b865fe05c6d2f4efee29aab`, 2026-12-21T17:09:11Z | https://wdfw.wa.gov/publications/02257, `c73664a1d49fea1f8cdd84432b5a77c4b137980801da432f342394a518dd9f11`, 2026-12-21T17:09:08Z |
| 2020 | `wdfw_crc_2020_pages_24_26_38_56_62_20261221.pdf` (246,714), `wdfw_crc_2020_table4_page_24_pypdf_words_20261221.json` (36,343; page 24 only) | 24, 26, 38, 56, 62 of 79 | https://wdfw.wa.gov/sites/default/files/publications/02326/wdfw02326.pdf (9,167,557 bytes), `a49b17175cc6f9c4d349a5c5f424c61c39762df4b928429ddf698ae1da6ba2fd`, 2026-12-21T17:09:05Z | https://wdfw.wa.gov/publications/02326, `8597e4bcefa01140f58385b0d765fb52b0b6e97e3ba6422bac3c61cd40d30874`, 2026-12-21T17:09:02Z (excerpt fixture is the 2026-12-20 one) |
| 2021 | `wdfw_crc_2021_pages_26_37_56_61_20261221.pdf` (171,113), `wdfw_crc_2021_pages_pypdf_words_20261221.json` (31,485), `wdfw_publication_02469_excerpt_20261221.html` (1,771) | 26, 37, 56, 61 of 77 | https://wdfw.wa.gov/sites/default/files/publications/02469/wdfw02469.pdf (8,876,771 bytes), `85191d1a1dc64dd53e0276fbe475eb824b113e537116bb4248739c9daf0895f8`, 2026-12-21T17:08:59Z | https://wdfw.wa.gov/publications/02469, `999cae35835697cd424056dc76030555e81373ea893c9ccfc9e7bc721b0b7432`, 2026-12-21T17:08:56Z |

**ODFW lower Columbia season summaries** (`odfw_lcr_summary` tests). Captured 2026-12-20 on a
GitHub runner (manifest: URL, SHA-256, retrieval time); the `*_pypdf_text_*` files are
`odfw_buoy10.extract_text` (pypdf 7.4.2) of the PDF, unedited.

| file | source URL | PDF sha256 | retrieved (UTC) |
|---|---|---|---|
| `odfw_lcr_2009_pypdf_text_20261220.txt` | https://dfw.state.or.us/fish/OSCRP/CRM/LCR%20recreational/2009%20LCR%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf | `ae6b55b7…556f9` | 2026-12-20T17:14:00Z |
| `odfw_lcr_2012_pypdf_text_20261220.txt` | https://dfw.state.or.us/fish/OSCRP/CRM/LCR%20recreational/2012%20LCR%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf | `88f98316…bbe586` | 2026-12-20T17:14:00Z |
| `odfw_lcr_2013_20261220.pdf` (byte-for-byte copy), `odfw_lcr_2013_pypdf_text_20261220.txt`, `odfw_lcr_2013_pypdf_words_20261220.json` | https://dfw.state.or.us/fish/OSCRP/CRM/LCR%20recreational/2013%20LCR%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf | `bcb6c825ca2c78ce2ad969215ac48a212f8b63848668bba525c10913ae9e40aa` | 2026-12-20T17:32:16Z |
| `odfw_lcr_2017_pypdf_text_20261220.txt` | https://dfw.state.or.us/fish/OSCRP/CRM/LCR%20recreational/2017%20LCR%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf | `a8da9c6b…c3c686a` | 2026-12-20T17:14:00Z |
| `odfw_lcr_2022_20261220.pdf`, `odfw_lcr_2022_pypdf_text_20261220.txt` | https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/docs/2022%20Lower%20Columbia%20River%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf | `66606778…be3ea2` | 2026-12-20T17:13:59Z |
| `odfw_columbia_index_lcr_excerpt_20261220.html` | https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp (lines 466–519 verbatim) | page `6c2045db…1167f` | 2026-12-20T17:13:58Z |

The 2013 files were derived on 2026-12-21 from `captures/2026-12-20/odfw_2013_20LCR_20Recreational_20Fisheries_20Season_20and_20Catch_20Summary.pdf`
on branch `claude/capture-fixtures` (capture manifest: URL, SHA-256 and time as in the table). The
`_pypdf_words_` JSON is `pdf_words.page_words` (pypdf 7.4.2) of the PDF's single page, each word as
`[x0, x1, y, text]` rounded to 0.01 pt; `test_2013_end_to_end_real_pdf` checks that both derived
files still equal what the PDF yields. The 2009 text fixture is identical under the capture's
later fetch of the same file (same SHA-256 `ae6b55b7…556f9`).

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

The 2002–2004 pages (charter/private summary layout) are committed whole, byte for byte, because
every table on them takes part in a check (port rows against subarea blocks and totals); derived
2026-12-21 from `captures/2026-12-20/` on branch `claude/capture-fixtures`:

| file | source URL | page sha256 (= fixture sha256) | retrieved (UTC) |
|---|---|---|---|
| `odfw_halcatch_2002_20261220.html` | https://dfw.state.or.us/MRP/finfish/halibut/estimates/halcatch2002.html | `bc94c6fac09999e77647d833e53069a39422f41db7da8b2c47825175dc937e3a` | 2026-12-20T17:32:44Z |
| `odfw_halcatch_2003_20261220.html` | https://dfw.state.or.us/MRP/finfish/halibut/estimates/halcatch2003.html | `073c78a214cc508a9b2afe6453775d58fea4101eb4886a802f725acba92eef16` | 2026-12-20T17:32:43Z |
| `odfw_halcatch_2004_20261220.html` | https://dfw.state.or.us/MRP/finfish/halibut/estimates/halcatch2004.html | `32faacb986b3fabca237082349a1129664f8a0d94dfe47722db2abf35174072b` | 2026-12-20T17:32:42Z |

The other 18 season pages of that capture are not committed; `CEI_HALIBUT_CAPTURES=<folder>`
runs `test_every_captured_season_parses_and_uses_every_erratum` over all of them.

**ODFW weekly ocean recreational salmon estimates** (`odfw_ocean_salmon` tests). Captured
2026-12-21 on a GitHub runner by the "Capture provider files" workflow on branch
`claude/capture-odfw-ocean-20261221` (commit `1fb9457`, manifest: URL, SHA-256, retrieval time).
The `*_pypdf_text_*` files are `odfw_buoy10.extract_text` (pypdf 7.4.2) of the captured PDF,
unedited; the `.pdf` is the captured file, byte for byte. Source URLs are
`https://dfw.state.or.us/MRP/salmon/docs/Wk_NN_2026_Sport_Salmon_Estimates.pdf`.

| file | bytes | week | PDF sha256 | retrieved (UTC) | what it covers |
|---|---:|---|---|---|---|
| `odfw_ocean_salmon_Wk_11_2026_pypdf_text_20261221.txt` | 1,404 | 11 (Mar 9–15) | `9f398b8d77206c82dfb9336c940cd2bbf39516c03cf4490318be6f257a68b94c` | 2026-12-21T17:06:11Z | first report of the season; Astoria closed in every cell |
| `odfw_ocean_salmon_Wk_19_2026_pypdf_text_20261221.txt` | 1,478 | 19 (May 4–10) | `753829fad69c971efa7b55c24a62bb5974937f38fa6b60c5cd8b9aae1ef5d698` | 2026-12-21T17:06:15Z | cells `***3` and `***2` (a count beside a closure mark), counted in the printed Total |
| `odfw_ocean_salmon_Wk_25_2026_pypdf_text_20261221.txt` | 1,414 | 25 (Jun 15–21) | `bdb052d01514064d91da35ff7d8f848e257b551023b7cb3b98f92d5fd70b7600` | 2026-12-21T17:06:17Z | first week with Astoria numbers |
| `odfw_ocean_salmon_Wk_33_2026_20261221.pdf`, `odfw_ocean_salmon_Wk_33_2026_pypdf_text_20261221.txt` | 151,500; 1,662 | 33 (Aug 10–16) | `81ab07abb2dece7555624219d8ff7eb1e3dc7b4ba86eb1bed6231bf8e802b282` | 2026-12-21T17:06:19Z | largest Astoria week; hand-checked values |
| `odfw_ocean_salmon_Wk_37_2026_pypdf_text_20261221.txt` | 1,709 | 37 (Sep 7–13) | `6a6a9bfcfc0d59b50d9aa3011abed06c63f25bc8f3b4e88d45f151c0b7ba5560` | 2026-12-21T17:06:21Z | cell `****3` |
| `odfw_ocean_salmon_Wk_39_2026_pypdf_text_20261221.txt` | 1,671 | 39 (Sep 21–27) | `fe7074b76522cff090d8ff1d50c916b0cdea4148b994f8b429988af5f93fe3ed` | 2026-12-21T17:06:23Z | cell `**5` |
| `odfw_ocean_salmon_Wk_44_2026_pypdf_text_20261221.txt` | 1,660 | 44 (Oct 26–Nov 1) | `3ec88d9020bbf2c9593ea28bda034466ffd34b43e4dfcf68214915ed9581fef8` | 2026-12-21T17:06:25Z | latest report |
| `odfw_ocean_salmon_catchindex_excerpt_20261221.html` | 4,909 | — | page `643155d8b528d7c1a300d2aeb6f11f881c9783ee3e54666797e8e9614fa42f14` | 2026-12-21T17:06:08Z | https://dfw.state.or.us/MRP/salmon/catchindex.asp, lines 1–8 and 436–476 copied whole, each range after an added `<!-- excerpt: … -->` comment: all 35 weekly sport links (34 weeks, the newest linked twice) and the first troll link |

Week 17 was also requested by that capture (it is linked on the index) and answered HTTP 404, so
there is no fixture for it; the test for that case uses a 404 written in the test.


**ODFW Columbia River catch-area weekly salmon update** (`odfw_ocean_sport` tests). Downloaded 2026-12-21
(about 21:06 UTC, direct `curl`/`pypdf` from the developer machine; no login).

| file | bytes | source URL | sha256 | what it covers |
|---|---:|---|---|---|
| `odfw_ocean_nof_sport_update_2026_20261221.pdf` | 177,473 | https://dfw.state.or.us/MRP/salmon/docs/2026_NOF_Sport_Update.pdf (`Last-Modified` 2026-09-22 19:08 GMT; "Updated through September 13, 2026") | `9f11f7bff3f7b716445a258a9db963e08245a19300aa0b337a3c1a22c04e9d0b` | the whole file, byte for byte (3 pages): Oregon table with released fish, WA & OR table, landings block |
| `odfw_ocean_nof_catchindex_excerpt_20261221.html` | | https://dfw.state.or.us/MRP/salmon/catchindex.asp, lines 424–433 verbatim after an added `<!-- excerpt -->` comment | page `643155d8b528d7c1a300d2aeb6f11f881c9783ee3e54666797e8e9614fa42f14` (same page as the `odfw_ocean_salmon` capture) | the NOF and SOF headline links |
| `odfw_ocean_catchindex_excerpt_20150428.html` | 1,434 | the same page as the Internet Archive captured it on 2015-04-28 (http://web.archive.org/web/20150428003609id_/https://www.dfw.state.or.us/MRP/salmon/catchindex.asp, fetched 2026-12-26), lines 387–400 verbatim after an added `<!-- excerpt -->` comment | page `3a44c2937290d72e0580d54594dd8e333b2424d06d15838c9e707e70f412b8de` | a spring page: South of Falcon update and weekly links, no North of Falcon link yet |

**CMOP turbidity, chlorophyll fluorometer and extra-depth CT/oxygen (captured 2026-12-21).** Real
responses from `https://critfcweb.ohsu.edu/erddap/tabledap/<dataset>.csv?` with the columns and
one-day window `cmop_saturn.plan` builds, fetched with curl on 2026-12-21. The `*_20250701.csv`
turbidity/fluorometer files keep the first 5 data rows of the day (header and unit rows intact,
no value edited); the two `20250915` files and the 404 file are the whole response. The 404 text
is the provider's answer for a dataset with no rows that day (saturn04_620_A_Turbidity starts
2023-09-01 but had none on 2025-07-01).

| file | dataset | day | HTTP |
|---|---|---|---:|
| `cmop_saturn04_30_F_Turbidity_20250701.csv` | saturn04_30_F_Turbidity | 2025-07-01 | 200 |
| `cmop_saturn03_820_A_Turbidity_20250701.csv` | saturn03_820_A_Turbidity | 2025-07-01 | 200 |
| `cmop_saturn07_100_F_Turbidity_20250701.csv` | saturn07_100_F_Turbidity | 2025-07-01 | 200 |
| `cmop_saturn04_30_F_Fluorometer_20250701.csv` | saturn04_30_F_Fluorometer | 2025-07-01 | 200 |
| `cmop_saturn03_820_A_Fluorometer_20250701.csv` | saturn03_820_A_Fluorometer | 2025-07-01 | 200 |
| `cmop_saturn02_600_P_CT_20250915.csv` | saturn02_600_P_CT | 2025-09-15 | 200 |
| `cmop_saturn02_3500_P_Oxygen_20250915.csv` | saturn02_3500_P_Oxygen | 2025-09-15 | 200 |
| `cmop_nodata_404_saturn04_620_A_Turbidity_20250701.txt` | saturn04_620_A_Turbidity | 2025-07-01 | 404 |
