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
