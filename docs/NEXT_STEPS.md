# Ingestion foundation: status and ranked next steps (updated 2026-12-26)

## Where it stands

16 registered pipelines plus a bathymetry catalog, one SQLite store (schema 1.3, with
migrations), a raw archive, `docs/SOURCE_INVENTORY.md` and `docs/DATA_DICTIONARY.md`. The full
store on the owner's Mac holds about 7.3 million rows and is updated by a daily job
(`docs/OPERATIONS.md`). Once a week the job copies the store and the raw files to a private
repository, and the first copy made by that script was downloaded and restored on 2026-12-26
(`docs/DATA_STORE.md`). The PostgreSQL side is described in `docs/iee505/`. Test counts are in
`docs/iee505/TEST_RESULTS.md`.

**What an independent audit on 2026-12-25 led to (2026-12-26).** A renamed field or a changed
index page now fails the run instead of storing nothing, sensor sources read their last 60 days
again once a week, the dashboard leaves out readings the provider marks as bad and judges each
station's freshness by itself, the scene code keeps very dark water and rejects haze and sun
glint, the API returns depth and one row per survey tow, and a copy into PostgreSQL never
replaces a newer value with an older one.

**Live confirmation.** `.github/workflows/live-ingest.yml` runs on every push to
`claude/ingestion-verify-20261220` (or by hand). It runs `check --source all`, backfills a short
real window per source on a GitHub-hosted runner, uploads the store and the raw responses, except
WDFW and ODFW documents, as 14-day artifacts (nothing is committed) and posts a per-source summary
as a workflow notice. The run on 2026-12-20 (run 50660401163, commit 5959f6c) returned real rows
from all 14 sources there were then and the bathymetry catalog (3,691 USACE surveys, 17 NOAA
tiles). `odfw_ocean_salmon` and `odfw_ocean_sport` were added after this run.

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

Live runs of the sources added or extended on 2026-12-21 (from this Mac, through the ingest CLI;
the stores were temporary and are not in the durable release):

| source | window | rows |
|---|---|---:|
| odfw_ocean_salmon | 2026 season, weeks 11–44 (week 17 returns 404) | 2,376 (1,689 with a value) |
| wdfw_crc | reports 2018–2021 plus Table 4, 1971–2020 | 3,115 |
| cmop_saturn | 2025-11-01..2026-12-20, SATURN-04 6.2 m CT | 82,634 salinity + 82,634 temperature |
| odfw_halibut | 2002–2004 summaries (new) | 576 values |
| odfw_lcr_summary | 2013 summer mainstem (recovered) | 22 values |

**Capture.** `.github/workflows/capture.yml` saves real provider files to `captures/` on
`claude/capture-*` branches (used to build parsers offline). Those branches are public, so WDFW and
ODFW files are refused there; capture them on your own machine.

## Ranked next steps

1. **Owner decisions that block analysis**: accept or change `docs/VALIDATION_TARGET.md`, and
   review the 30 scene previews in `results/first_scenes/`. The other open choices are listed under
   "Decisions waiting on the owner" below.
2. **More scene dates with a turbidity reading.** 12 of the 30 scenes have a near-surface SATURN
   reading inside the study area within 30 minutes, and 6 of those are usable; the plan asks for 30.
   Those sensors stopped in November 2025, so the missing dates must be earlier ones.
3. **Longer backfills into the store**, a year or so per run for the high-rate sources. Before
   storing years before 2024, lower the 6 m SATURN-02 salinity limit in both places that hold it,
   `SITE_RANGES` in `ingest/units.py` and `dataset_range` (migration 0007, so a new migration): the
   owner's audit found that it would flag 43 real plume readings from 2017 to 2022.
4. **Planet first scene**: set `PLANET_API_KEY` locally, verify entitlements and quota, then run
   `first_scene --provider planet` for one of the 30 Sentinel-2 dates in `results/first_scenes/`.
   Planet's terms are noncommercial: keep its data out of the shared database.
5. **eHydro datums for 1981–2025**: `bathymetry-datum --limit 0` reads the other 3,455
   surveys (about 250 MB of range reads); explain the Tongue Point disagreement before any depth
   is converted.
6. **WDFW Sport Catch Report 2013–2017**: 2016 and 2017 need a second steelhead layout (no CRC
   code column, an added Mark Type column); 2013–2015 PDFs have not been opened. The 2021
   report's Table 4 (1971–2021) is not yet read.
7. **NOAA estuary juvenile-salmon purse seine** (NWFSC InPort 30834): request drafted to the
   InPort contact; waiting on the send and a reply.
8. **ODFW crab research pot data**: request drafted to ODFW's Dungeness contact; waiting on the
   send and a reply.

Done on 2026-12-21 (items 2–6 of the previous list, each merged by pull request after CI and a
reviewer check against the rendered provider page or a live query):

- ODFW weekly ocean sport salmon (#5): index found, 2026 weeks 11–44 parsed by port.
- WDFW Sport Catch Report 2018–2021 and Table 4 (#7).
- Estuary salinity and oxygen (#6): only SATURN-04 still reports; its 6.2 m pair was added. It
  stopped on 2026-11-03 (CT) and 2026-10-27 (oxygen). The endpoint survey is in
  `docs/INSITU_DATA.md`.
- Skipped rows (#4): halibut 2002–2004 and LCR 2013 summer recovered. LCR 2009 fall stays
  skipped: the PDF labels its rows "Aug", "Sep", "Aug", and which month the third covers is
  printed nowhere.
- CRD to NAVD88: each survey's stated datum offset is parsed and stored (#8, schema 1.3)
  and listed per river mile in `bathymetry_navd88_offsets_exact`. No depth is converted: the
  stated river mile is a reference point, not the survey's location. Read live for 235 of the 236
  surveys dated 2026 (206 exact, 29 flagged as written). NOAA's published offsets differ by
  0.03–0.24 ft at Hammond and Cape Disappointment and by 0.09–0.15 ft at Skamokawa. At Tongue
  Point they disagree in direction (0.29 ft below vs 0.21 ft above), which is unexplained.

## Decisions waiting on the owner

- **Validation target** (`docs/VALIDATION_TARGET.md`): proposal only; nothing is fitted until it
  is accepted.
- **ODFW ocean salmon marks with a number** (for example `***3`): stored as that number with a
  `*_with_count` flag, because ODFW's own Total includes them. The alternative is NULL.
- **WDFW totals off by 1–2 from their parts** (18 printed cells): kept with `row_total_mismatch`
  rather than skipping the rows.
- **LCR 2009 fall**: stays out unless you accept assigning the third row to a month by inference.
- **Numbers read from WDFW and ODFW documents**: their files are kept out of the public
  `data-store` release, but a `store-backfill` run with `all` would put the numbers in it. Do not
  start one until this is decided. The release now holds only NOAA and USGS observations.
- **ODFW test files**: small ODFW documents are in `tests/ingest/fixtures/` of this public
  repository, and no reuse terms were found for them (`docs/SOURCE_INVENTORY.md`, "Reuse terms").
- **Code licence**: none is chosen, so nobody else may reuse the code yet.

Done on 2026-12-20: live confirmation of every source, Dungeness zero-catch per-tow view,
schema versioning, ODFW halibut 2005–2026, ODFW lower Columbia 2008–2022, WDFW 2020 Sport Catch
Report tables, eHydro vertical datum on fetch.
