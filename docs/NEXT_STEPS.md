# Ingestion foundation: status and ranked next steps (updated 2026-12-20)

## Where it stands

14 registered pipelines plus a bathymetry catalog, one SQLite store (schema 1.2, with
migrations), a raw archive, `docs/SOURCE_INVENTORY.md` and `docs/DATA_DICTIONARY.md`.
Offline suite on 2026-12-21: 357 passed, 1 skipped (opt-in check over all captured halibut pages),
no expected failures (the signed-URL redaction gap in the satellite QA code was fixed).

**Live confirmation.** `.github/workflows/live-ingest.yml` runs on every push to
`claude/ingestion-verify-20261220` (or by hand). It runs `check --source all`, backfills a short
real window per source on a GitHub-hosted runner, uploads the store and raw responses as
14-day artifacts (nothing is committed) and posts a per-source summary as a workflow notice.
The run on 2026-12-20 (run 50660401163, commit 5959f6c) returned real rows from all 14 sources and the
bathymetry catalog (3,691 USACE surveys, 17 NOAA tiles):

| source | window | rows |
|---|---|---:|
| noaa_coops | 2026-12-13..19 | 11,760 |
| noaa_currents | 2026-12-13..19 | 1,003 |
| usgs_waterdata | 2026-12-13..19 | 9,080 |
| ndbc | 2026-12-13..19 | 12,018 |
| cmop_saturn | 2026-12-13..19 | 4,766 |
| ncei_ghcnd | 2026-11-24..30 | 42 |
| erddap_oisst | 2026-11-24..30 (data to 11-28) | 30 |
| nwfsc_trawl | 2023 season | 225 |
| odfw_buoy10 | 2025-08-01..07 | 63 |
| odfw_lcr_summary | 2022 | 168 |
| odfw_halibut | 2025 season | 281 |
| wdfw_creel | 2025-08-01..07 | 28 |
| wdfw_ocean_creel | 2025-07-01..14 | 12 |
| wdfw_crc | 2020-08 | 58 |

**Capture.** `.github/workflows/capture.yml` saves real provider files to `captures/` on
`claude/capture-*` branches (used to build the ODFW, WDFW and eHydro parsers offline).

## Ranked next steps

1. **Longer backfills into the durable store.** The store now has a home: release assets under
   the rolling pre-release tag `data-store`, written by `.github/workflows/store-backfill.yml`
   (see `docs/DATA_STORE.md`; proven on 2026-12-21 with two one-week runs). What remains is to
   run the long windows, a year or so per run for the high-rate sources.
2. **ODFW weekly ocean sport salmon PDFs**: find the index page that links them (not yet
   located), capture, parse. Largest remaining gap in ODFW recreational catch.
3. **WDFW Sport Catch Report, more years and Table 4** (annual salmon by area, 1971–2020). Each
   year is a separate publication page that must be confirmed before use.
4. **Estuary salinity and oxygen after Oct 2025.** Only CMOP saturn04 is still live. Check the
   NANOOS ERDDAP from a runner and look for a replacement mouth station.
5. **Recover skipped rows**: ODFW LCR 2009 fall and 2013 summer mainstem groups (pypdf layout
   mode), and halibut 2002–2004 summary pages.
6. **CRD to NAVD88** for eHydro channel depths: the offset is per river mile and only stated as
   text in each survey abstract (`vertical_datum_note`).
7. **NOAA estuary juvenile-salmon purse seine** (NWFSC InPort 30834): request drafted to the
   InPort contact; waiting on the send and a reply.
8. **ODFW crab research pot data**: request drafted to ODFW's Dungeness contact; waiting on the
   send and a reply.

Done on 2026-12-20: live confirmation of every source, Dungeness zero-catch per-tow view,
schema versioning, ODFW halibut 2005–2026, ODFW lower Columbia 2008–2022, WDFW 2020 Sport Catch
Report tables, eHydro vertical datum on fetch.
