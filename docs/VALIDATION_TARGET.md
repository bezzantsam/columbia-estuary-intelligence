# Validation target proposal

**Status: proposal for the owner to accept, change or reject. Nothing here has been run.** No model has been fitted and no result in this document is a finding. Counts of scenes, dates and SATURN readings were corrected on 2026-12-26; they count what exists in time only. No turbidity value was read out or compared with an image.

The optical pipeline produces four per-overpass numbers over quality-masked reference water: median red reflectance, median green reflectance, median NDWI and median red/green ratio. They are **unvalidated reflectance proxies**. This document proposes what they could be tested against using public in-situ data, and what outcome would count as failure. It does not propose predicting fish, and it does not propose reporting turbidity in NTU or any water-quality quantity.

## What "validation" can and cannot mean here

Two different things are often both called validation:

- **Calibration** compares the proxy with an optical or sediment measurement taken in the same water at nearly the same time. Only this could ever support a statement in turbidity units.
- **Construct checks** test whether the proxy responds to a physical driver in the direction that river-plume physics predicts. Passing shows the proxy is not noise. It does not show what the proxy measures.

Targets A and B below are construct checks. Target C is the only calibration route. Its turbidity data exist, but for far fewer dates than it needs.

## Public in-situ data verified on 2026-12-06

Each row was checked with a small metadata or data request on that date. "In AOI" refers to the rectangle in `config/aoi.geojson` (124.17°W to 123.91°W, 46.175°N to 46.345°N).

| Station | Position | In AOI | Verified variables | Verified coverage | Source |
| --- | --- | --- | --- | --- | --- |
| USGS-14246900, Columbia River at Port Westward | 46.181°N, 123.183°W | No, about 56 km east of the AOI edge | Turbidity `63680` (FNU), discharge `00060`, tidally filtered discharge `72137`, mean water velocity `72255`, gage height `00065`. Also regression-estimated suspended sediment (`99409`, `80297`), which is modelled, not sampled | Turbidity instantaneous series 2015-11-20 to present | USGS time-series metadata, bounding-box query |
| NOAA CO-OPS 9440581, Cape Disappointment | 46.281°N, 124.046°W | Yes | Water level, 6 minute, MLLW available | Established 2015-04-07. Verified rows returned for 2026-07-03 and 2026-11-15 near 19:00 UTC | CO-OPS metadata API and data API |
| NOAA CO-OPS 9439040, Astoria (Tongue Point) | 46.207°N, 123.768°W | No, about 11 km east | Water level, wind, air temperature. Water-temperature sensor listed as inactive | Already used by this project | CO-OPS metadata API |
| NDBC 46243, Clatsop Spit (CDIP 162) | 46.215°N, 124.129°W | Yes | Wave height, period and direction, water temperature, air temperature. No wind | Reporting on 2026-12-06 | NDBC station list and realtime file header |
| NDBC 46029, Columbia River Bar | 46.148°N, 124.508°W | No, about 26 km west | Wind speed, direction and gust, pressure, waves, water temperature | Reporting on 2026-12-06 | NDBC station list and realtime file header |
| CMOP SATURN-03 | 46.200°N, 123.940°W | Yes | Turbidity (NTU) at 2.4, 8.2 and 13.0 m nominal depth, in this project's store. The NANOOS ERDDAP copy has CDOM and nitrate only | Store: 2024-01-01 to 2025-11-14 with gaps (13.0 m from 2025-04-04). NANOOS copy: 22 minutes on 2025-11-14 | CRITFC/OHSU ERDDAP datasets `saturn03_240_A_Turbidity`, `saturn03_820_A_Turbidity`, `saturn03_1300_R_Turbidity`; NANOOS dataset `CMOP_Saturn03` |
| CMOP SATURN-07 | 46.286°N, 124.015°W | Yes | Turbidity (NTU) at 1.0 m below the surface, in this project's store. The NANOOS ERDDAP copy has CDOM and conductivity only | Store: 2024-01-01 to 2025-11-13 with gaps. NANOOS copy: 2025-11-13 to 2025-11-14 | CRITFC/OHSU ERDDAP dataset `saturn07_100_F_Turbidity`; NANOOS dataset `CMOP_Saturn07` |
| CMOP SATURN-04, Mott Basin | 46.204°N, 123.759°W | No, about 12 km east | Turbidity (NTU) at 0.3 m below the surface and at 6.2 m nominal depth, in this project's store | 2024-01-02 to 2026-12-19 (0.3 m) and 2026-10-27 (6.2 m), with gaps | CRITFC/OHSU ERDDAP datasets `saturn04_30_F_Turbidity`, `saturn04_620_A_Turbidity` |
| CMOP SATURN-02 | 46.174°N, 124.127°W | No, about 170 m south of the AOI edge | On NANOOS ERDDAP: wind, air temperature, pressure, PAR, chlorophyll. **No turbidity variable** | ERDDAP rows span 2025-09-23 to 2025-10-25 | NANOOS ERDDAP dataset `CMOP_Ogi02` |

Checked and found not usable:

- **No USGS site inside the AOI has a continuous turbidity series.** The bounding-box query from 124.4°W to 123.0°W returned turbidity only at Port Westward.
- NOAA CO-OPS 9439011 (Hammond) and 9440574 (North Jetty) are inside the AOI but are prediction and datum stations. They were removed in 2014 and 1983 and have no current sensors.

Corrected on 2026-12-26. An earlier version of this list said no SATURN turbidity could be found. That was true of the NANOOS copies it looked at. The CRITFC/OHSU ERDDAP server does serve it, and this project's store has held it since 2026-12-21 (source `cmop_saturn`). Three limits apply:

- Inside the AOI (SATURN-03 and SATURN-07) it stops in mid-November 2025, so it covers none of the 2026 scenes. SATURN-04 has 2026 turbidity but lies outside the AOI.
- Every SATURN-03 and SATURN-07 turbidity value in the store carries the provider's flag 0, "no quality control performed".
- It is in NTU from the operator's optical sensors, and is not interchangeable with the FNU series at Port Westward.

Not checked: USGS discrete water-quality samples, Washington Ecology or Oregon DEQ monitoring, and ship or glider data.

## Where the pilot stands

Figures from the private pilot ledgers as of the last checkpoint: 15 targeted July to October overpasses, of which nine passed the pixel gate, four failed and two Landsat dates are blocked on raster access. One passing date (October 6) is on hold after a cloud-screen audit. A supplemental November 15 date passed and November 25 failed. That leaves **nine optically usable independent dates, eight of them with all four station drivers matched**. All are between July and November of one year, from three Sentinel-2 platforms, and the shared water mask across dates is strongly reduced in the eastern half.

These nine dates were counted before the pixel rule was corrected and before the haze and glint check existed (both 2026-12-26), and the figures of about 21 more dates for Target A and about 15 for Target B rest on them, so the pilot dates must be run again under both rules before any of these counts is used. The pilot code has the corrected pixel rule but no haze check yet. One of the pilot's scenes, 2026-07-13, is already known to change: its first-scene record is now rejected for haze or glint.

Every target below needs more dates than that.

**First-scene records (counted 2026-12-26).** Separately from the pilot, `results/first_scenes/` holds 30 Sentinel-2 records on 30 dates, from 2025-01-19 to 2026-10-21. Of these, 21 pass every automated image check and 18 are usable by all the automated criteria (three more lack only an Astoria wind reading). Nine are rejected for haze, thin cloud or sun glint over the offshore water, and all nine fall between 11 May and 2 August, when the sun is highest. The usable set is therefore thin in exactly the season of the spring freshet. No person has reviewed any of them. The pilot and the records use different pixel gates and may share dates, so their counts must not be added.

Dates with a SATURN turbidity reading within 30 minutes of the overpass (a count of readings in time, nothing more):

| Sensors | All 30 records | Image checks passed (21) | Usable (18) |
| --- | ---: | ---: | ---: |
| In the AOI, near the surface: SATURN-03 at 2.4 m or SATURN-07 at 1.0 m | 12 | 8 | 6 |
| In the AOI, any depth: adds SATURN-03 at 8.2 and 13.0 m | 14 | 10 | 8 |
| Outside the AOI: SATURN-04, either depth | 27 | 18 | 18 |

Whether the image has usable water pixels beside each mooring on those dates has not been checked.

## Target A: upstream turbidity and discharge (construct check)

**Comparison.** Per-date median red reflectance over a fixed set of 5 km cells, against Port Westward turbidity (FNU). Secondary: the same proxy against tidally filtered discharge. Red/green ratio is reported alongside but is not the primary outcome. The cell set, the proxy and the lag are fixed before any data are examined.

**Station value.** The median of instantaneous turbidity over a fixed window ending at a pre-specified lag before the overpass. The lag must be chosen from independent information (for example published transit estimates or mean velocity at the station), not tuned on the outcome. Report sensitivity at a small pre-declared set of lags, such as 0, 12, 24 and 48 hours.

**Test.** One-sided Spearman rank correlation, hypothesis ρ > 0, with a bootstrap 95% interval over dates. Rank correlation is used because the relationship between reflectance and turbidity saturates and is not expected to be linear.

**Minimum dates.** 30 independent overpass dates. That gives about 80% power to detect ρ = 0.5 at a two-sided 5% level (Fisher z approximation, n ≈ 29, plus a margin for rank efficiency). With fewer than about 20 dates only a very strong association (ρ ≥ 0.6) is detectable. The dates must include both high-flow and low-flow periods, otherwise the range of turbidity is too narrow to test anything.

**Assumptions.**
- Each date is one observation. Pixels and cells within a date are not independent and are never counted as samples.
- Dates are exchangeable under the null. This is the weakest assumption: turbidity, discharge and sun angle all share a seasonal cycle. The primary test therefore uses anomalies from a seasonal fit, or a permutation test that shuffles within season blocks, with the choice declared in advance.
- The proxy is comparable across Sentinel-2A, 2B and 2C. Platform is recorded and a per-platform check is reported.

**Failure.** Any of: the interval for ρ includes zero with at least 30 dates; ρ < 0.3; the association disappears after seasonal adjustment; or a placebo does as well (turbidity taken 30 days *after* the overpass correlates as strongly as the pre-specified lag). On failure the proxy is not described as tracking sediment supply.

**Confounders.**
- *Distance and lag.* The station is in tidal fresh water roughly 56 km upstream of the AOI edge. Transit time varies with discharge and tide. Estuarine trapping and resuspension can decouple the mouth from the river.
- *Tide stage.* The same river turbidity looks different at the mouth on ebb and on flood. Tide stage from Cape Disappointment is a required covariate (see Target B).
- *Discharge.* Turbidity and discharge are correlated, so the two secondary analyses are not independent evidence.
- *Wind and waves.* Resuspension over shoals raises red reflectance with no change upstream. Wind (NDBC 46029 or Astoria) and wave height (NDBC 46243) are recorded per date.
- *Sun glint and sun angle.* Glint raises all bands and varies with season and wind. The overpass time is nearly fixed, so solar elevation is confounded with season.
- *Adjacency and bottom.* Bright land, jetties, breaking waves and shallow sand near the shore contaminate water pixels. The one-cell shoreline erosion already in the pipeline is the minimum control.
- *Cloud selection.* Clear days are not a random sample of weather or flow.

**Missing today.** About 21 more usable dates in the pilot ledger (a count that must be redone, see above), or about 12 more than the 18 usable first-scene records once the same cell set has been read on them. Winter and freshet coverage. A pre-specified lag. A fixed cell set with adequate eastern coverage. A decision on whether to extend backward into earlier years, since the turbidity record starts in November 2015.

## Target B: tide stage inside the AOI (construct check)

**Comparison.** Median red reflectance in the western (seaward) cells, and the west-minus-east difference, against tide stage at Cape Disappointment at the overpass time. Tide stage is defined in advance as the water-level change over the preceding three hours, which separates ebb from flood, with water level itself as a second descriptor.

**Hypothesis.** On ebb, river water is exported seaward, so the western proxy and the west-minus-east difference should be higher than on flood.

**Test.** One-sided Mann-Whitney U between ebb and flood dates, with the rank-biserial effect size and a bootstrap interval. As a secondary analysis, Spearman correlation with the three-hour water-level change.

**Minimum dates.** 24 independent dates with at least 10 in each tide class. With 12 per class the test has about 80% power only for a large shift (roughly 1.2 standard deviations), so smaller effects will not be detected at this size.

**Assumptions.**
- Dates are independent, and tide class is unrelated to season and cloud. This must be checked: a sun-synchronous satellite samples the tide in a slow, structured pattern, so tide class can alias with season.
- Both regions have usable water on the same date. This is the pilot's known weak point.

**Failure.** Effect in the wrong direction, or an interval that includes zero with the minimum sample, or an effect that vanishes when stratified by discharge.

**Confounders.** Discharge sets how much sediment the ebb carries. Wind and waves resuspend sediment on the western shoals. Spring-neap phase changes mixing. Glint, adjacency and cloud selection apply as in Target A. Water level is a driver, not an optical quantity, so this target can only show sensitivity to tides.

**Missing today.** About 15 more dates with both regions usable (from the same pilot count, to be redone). The first-scene records already hold the three-hour change at Cape Disappointment; the pilot ledger still uses Astoria, which is outside the AOI and lags the mouth. A tide-class balance check on the dates already held.

## Target C: co-located turbidity (calibration, short of dates)

**Comparison.** Median red reflectance in a small window around an in-AOI mooring, excluding the pixels containing the platform, against near-surface turbidity from the same mooring within 30 minutes of the overpass.

**Test.** Rank correlation first. If it holds, a log-log regression with leave-one-date-out error. Report bias, median absolute percentage error and the fitted range. No value outside the fitted range is reported.

**Minimum dates.** 30 matchups spanning at least a tenfold range of turbidity.

**Assumptions.** A point sensor at depth represents the surface layer a satellite sees, which fails under stratification in a salt-wedge estuary. The 30-minute window is short relative to tidal change at the mooring. Sensor fouling and drift are documented by the operator.

**Failure.** Leave-one-date-out median absolute percentage error above 50%, or no monotonic relationship. On failure no turbidity unit is ever attached to the proxy.

**Confounders.** As in Target A, plus vertical stratification, sensor fouling and the mismatch between a point and a pixel footprint.

**Missing today.** Dates. The plan asks for 30 matchups. The store has near-surface turbidity within 30 minutes of 12 of the 30 recorded scenes, and 6 of those scenes are usable (8 if a missing wind reading is accepted, since this target does not use wind). So the matching itself can be prepared now, but the test cannot be run as planned: at least 22 more dates are needed. They have to come from before mid-November 2025, because both moorings in the AOI stop there. The store reaches back to 2024-01-01 and no 2024 pass has been processed yet; the provider lists older SATURN-03 series as well (`docs/SOURCE_INVENTORY.md`). Also open: the readings have had no provider quality control, their range has not been looked at, and the pixel window around each mooring has not been defined. SATURN-04 has readings within 30 minutes of 27 of the 30 scenes, but it is about 12 km outside the AOI in a side basin, so using it would change the target and is for the owner to decide.

## Recommendation

**Adopt Target A as the primary target, with tide stage from Target B as a required covariate, and keep Target C as the stated precondition for any turbidity-unit claim.**

Reasons:

1. It is the only target whose in-situ variable is optical, verified to exist, continuous and long (2015 to present). The others are either a non-optical driver (B) or have a turbidity record that ends in November 2025 and matches few dates (C).
2. It tests the project's stated question directly: whether reflectance near the mouth covaries with river conditions.
3. The long record allows the date count to be reached by extending backward in time with the existing bounded-read pipeline, rather than waiting through another cloudy season.
4. Its main weakness, the 56 km separation, is explicit and is addressed by a pre-declared lag, a placebo lag and seasonal adjustment. A pass supports "responds to upstream sediment supply" and nothing stronger.

What the recommendation does not give: a calibration. Even a clear pass of Target A does not justify reporting turbidity, sediment concentration or water quality at the river mouth.

## Before any fitting

1. The owner accepts or changes the target, proxy, cell set, lag set, test and failure thresholds, and the accepted version is committed before the comparison is run.
2. The date ledger is extended to at least 30 usable dates (18 of the 30 first-scene records are usable today) with failures and missing data kept in the ledger.
3. Whole dates are held out. Pixels and cells are never treated as independent samples.
4. Every reported number carries its date count, platform mix and the fraction of eligible water it represents.
