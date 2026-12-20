# Ingestion foundation: status and ranked next steps (2026-12-20)

## Where it stands

`feature/ingestion-foundation` (pushed 2026-12-19/20) holds the platform layer:
11 registered pipelines plus a bathymetry catalog, one SQLite store, a raw archive, a
data dictionary and a source inventory. The branch `claude/ingestion-verify-20261220` adds a
`check` command, documents the `noaa_currents` pipeline (it existed but was missing from both
docs) and adds a test that fails if a pipeline or variable is ever left out of the docs.

Test suite on 2026-12-20: 197 passed, 1 expected failure (a known redaction limit in the
satellite QA code, marked `xfail`). The ingest tests run offline against saved provider
responses (see `tests/ingest/fixtures/README.md`).

**Live retrieval was not re-run on 2026-12-20.** The cloud machine used for this review is
blocked by its network settings from every provider host (CO-OPS, USGS, NDBC, NCEI, CoastWatch,
CMOP, NWFSC, ODFW, WDFW). Two spot checks through a separate fetch tool answered with real
data that day: CO-OPS Astoria water level for 2026-12-10 (240 six-minute values, preliminary)
and the WDFW Buoy 10 creel page (2026 season through Sept. 30). The USGS API refused that fetch
tool (robots rule), so USGS was not re-checked. The live fetches recorded in
`docs/SOURCE_INVENTORY.md` were made on 2026-12-19/20 from another machine.

To confirm on a machine that can reach the providers:

```bash
python -m estuary_intelligence.ingest check --source all
python -m estuary_intelligence.ingest backfill --source all --start 2026-12-01 --end 2026-12-07
```

## Ranked next steps

1. **Re-confirm every source live** with the two commands above on the Mac, and record the
   result in the inventory. Nothing else should be trusted as current until this runs.
2. **Done 2026-12-20: zero catches for Dungeness trawl CPUE** (view `nwfsc_dungeness_per_tow`). `nwfsc_trawl` stores positive catches only.
   Crab.AI needs a per-tow table that has a zero for every in-box tow with no Dungeness row.
   Derive it from the `haul` rows (a view, not invented rows). Small and high value.
3. **ODFW recreational catch parsers**: ORBS halibut first, because it is HTML. The index page
   `estimates.asp` turned out (2026-12-20 capture) to hold only links to 25 per-season pages, no numbers.
   Next: run the capture workflow on a `claude/capture-*` branch (it now saves every linked
   `halcatchYYYY` page), then write the table parser and register `odfw_halibut`. Then the weekly
   ocean sport salmon PDFs. These close the largest gap in the
   "ODFW recreational catch" line of the spec.
4. **Buoy 10 history before 2023**: done as `odfw_lcr_summary` (2008–2022 season totals by
   state, plus mainstem monthly periods). Left: the 2009 fall and 2013 summer mainstem groups are
   skipped because the plain text layer cannot place one cell; pypdf's `layout` extraction mode
   keeps column positions and could recover them. Buoy 10 is season-level only before 2023.
5. **Estuary salinity and oxygen after Oct 2025.** Only CMOP saturn04 is still live. Retry the
   NANOOS ERDDAP (timed out on 2026-12-19) from the Mac and look for a replacement mouth station.
6. **WDFW catch record card and Ocean Sampling Program** annual PDFs (about a two-year lag).
7. **NOAA estuary juvenile-salmon purse seine** (NWFSC InPort 30834): the data link returned
   HTTP 504 every time. Ask the contact listed on InPort for an export.
8. **ODFW crab research pot CPUE**: no public Columbia dataset exists (Yaquina and Alsea only,
   as figures). This needs a data request to the ODFW shellfish program, not code.
9. **Done 2026-12-20: eHydro vertical datum** (`fetch-asset` reads it from the survey ZIP's XML into
   `vertical_datum`, `vertical_units`, `datum_metadata_json`; schema 1.2), so channel depths can
   be compared with CUDEM (NAVD88) and CO-OPS (MLLW). Still open: converting
   CRD depths to NAVD88 needs the per-river-mile CRD offset (only stated as text in each survey's abstract).
10. **Done 2026-12-20: schema versioning** (`schema_info`, `MIGRATIONS`). for `cei.sqlite` (a `schema_version` table and a migration step)
    before a second app reads the store.
