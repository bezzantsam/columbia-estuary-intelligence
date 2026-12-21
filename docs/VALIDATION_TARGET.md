# Validation target proposal

**Status: proposal for the owner to accept, change or reject. Nothing here has been run.** No model has been fitted and no result in this document is a finding.

The optical pipeline produces four per-overpass numbers over quality-masked reference water: median red reflectance, median green reflectance, median NDWI and median red/green ratio. They are **unvalidated reflectance proxies**. This document proposes what they could be tested against using public in-situ data, and what outcome would count as failure. It does not propose predicting fish, and it does not propose reporting turbidity in NTU or any water-quality quantity.

## What "validation" can and cannot mean here

Two different things are often both called validation:

- **Calibration** compares the proxy with an optical or sediment measurement taken in the same water at nearly the same time. Only this could ever support a statement in turbidity units.
- **Construct checks** test whether the proxy responds to a physical driver in the direction that river-plume physics predicts. Passing shows the proxy is not noise. It does not show what the proxy measures.

Targets A and B below are construct checks. Target C is the only calibration route, and it is blocked on data today.

## Public in-situ data verified on 2026-12-06

Each row was checked with a small metadata or data request on that date. "In AOI" refers to the rectangle in `config/aoi.geojson` (124.17°W to 123.91°W, 46.175°N to 46.345°N).

| Station | Position | In AOI | Verified variables | Verified coverage | Source |
| --- | --- | --- | --- | --- | --- |
| USGS-14246900, Columbia River at Port Westward | 46.181°N, 123.183°W | No, about 56 km east of the AOI edge | Turbidity `63680` (FNU), discharge `00060`, tidally filtered discharge `72137`, mean water velocity `72255`, gage height `00065`. Also regression-estimated suspended sediment (`99409`, `80297`), which is modelled, not sampled | Turbidity instantaneous series 2015-11-20 to present | USGS time-series metadata, bounding-box query |
| NOAA CO-OPS 9440581, Cape Disappointment | 46.281°N, 124.046°W | Yes | Water level, 6 minute, MLLW available | Established 2015-04-07. Verified rows returned for 2026-07-03 and 2026-11-15 near 19:00 UTC | CO-OPS metadata API and data API |
| NOAA CO-OPS 9439040, Astoria (Tongue Point) | 46.207°N, 123.768°W | No, about 11 km east | Water level, wind, air temperature. Water-temperature sensor listed as inactive | Already used by this project | CO-OPS metadata API |
| NDBC 46243, Clatsop Spit (CDIP 162) | 46.215°N, 124.129°W | Yes | Wave height, period and direction, water temperature, air temperature. No wind | Reporting on 2026-12-06 | NDBC station list and realtime file header |
| NDBC 46029, Columbia River Bar | 46.148°N, 124.508°W | No, about 26 km west | Wind speed, direction and gust, pressure, waves, water temperature | Reporting on 2026-12-06 | NDBC station list and realtime file header |
| CMOP SATURN-03 | 46.200°N, 123.940°W | Yes | On NANOOS ERDDAP: CDOM and nitrate only. **No turbidity variable** | ERDDAP rows span 22 minutes on 2025-11-14 | NANOOS ERDDAP dataset `CMOP_Saturn03` |
| CMOP SATURN-07 | 46.286°N, 124.015°W | Yes | On NANOOS ERDDAP: CDOM and conductivity only. **No turbidity variable** | ERDDAP rows span 2025-11-13 to 2025-11-14 | NANOOS ERDDAP dataset `CMOP_Saturn07` |
| CMOP SATURN-02 | 46.174°N, 124.127°W | No, about 170 m south of the AOI edge | On NANOOS ERDDAP: wind, air temperature, pressure, PAR, chlorophyll. **No turbidity variable** | ERDDAP rows span 2025-09-23 to 2025-10-25 | NANOOS ERDDAP dataset `CMOP_Ogi02` |

Checked and found not usable:

- **No USGS site inside the AOI has a continuous turbidity series.** The bounding-box query from 124.4°W to 123.0°W returned turbidity only at Port Westward.
- NOAA CO-OPS 9439011 (Hammond) and 9440574 (North Jetty) are inside the AOI but are prediction and datum stations. They were removed in 2014 and 1983 and have no current sensors.
- The SATURN observatory historically reported turbidity, but **no SATURN turbidity for 2026 was found**. The NANOOS ERDDAP copies hold short 2025 windows without a turbidity variable. The observatory's own website responded, but no machine-readable data endpoint was verified. Two other hostnames did not respond. Treat SATURN turbidity for the study period as unverified, not as absent.

Not checked: USGS discrete water-quality samples, Washington Ecology or Oregon DEQ monitoring, and ship or glider data.

## Where the pilot stands

Figures from the private pilot ledgers as of the last checkpoint: 15 targeted July to October overpasses, of which nine passed the pixel gate, four failed and two Landsat dates are blocked on raster access. One passing date (October 6) is on hold after a cloud-screen audit. A supplemental November 15 date passed and November 25 failed. That leaves **nine optically usable independent dates, eight of them with all four station drivers matched**. All are between July and November of one year, from three Sentinel-2 platforms, and the shared water mask across dates is strongly reduced in the eastern half.

Every target below needs more dates than that.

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

**Missing today.** About 21 more usable dates. Winter and freshet coverage. A pre-specified lag. A fixed cell set with adequate eastern coverage. A decision on whether to extend backward into earlier years, since the turbidity record starts in November 2015.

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

**Missing today.** About 15 more dates with both regions usable. The Cape Disappointment series is not yet in the station client (the project currently reads Astoria, which is outside the AOI and lags the mouth). A tide-class balance check on the dates already held.

## Target C: co-located turbidity (calibration, blocked)

**Comparison.** Median red reflectance in a small window around an in-AOI mooring, excluding the pixels containing the platform, against near-surface turbidity from the same mooring within 30 minutes of the overpass.

**Test.** Rank correlation first. If it holds, a log-log regression with leave-one-date-out error. Report bias, median absolute percentage error and the fitted range. No value outside the fitted range is reported.

**Minimum dates.** 30 matchups spanning at least a tenfold range of turbidity.

**Assumptions.** A point sensor at depth represents the surface layer a satellite sees, which fails under stratification in a salt-wedge estuary. The 30-minute window is short relative to tidal change at the mooring. Sensor fouling and drift are documented by the operator.

**Failure.** Leave-one-date-out median absolute percentage error above 50%, or no monotonic relationship. On failure no turbidity unit is ever attached to the proxy.

**Confounders.** As in Target A, plus vertical stratification, sensor fouling and the mismatch between a point and a pixel footprint.

**Missing today.** The data. No SATURN turbidity series for 2026 was found through public endpoints, and the datasets that were found lack a turbidity variable. This target needs either a data request to the observatory operator or a historical period when the moorings reported turbidity and Sentinel-2 or Landsat imagery exists. Until then it cannot start.

## Recommendation

**Adopt Target A as the primary target, with tide stage from Target B as a required covariate, and keep Target C as the stated precondition for any turbidity-unit claim.**

Reasons:

1. It is the only target whose in-situ variable is optical, verified to exist, continuous and long (2015 to present). The others are either a non-optical driver (B) or unavailable (C).
2. It tests the project's stated question directly: whether reflectance near the mouth covaries with river conditions.
3. The long record allows the date count to be reached by extending backward in time with the existing bounded-read pipeline, rather than waiting through another cloudy season.
4. Its main weakness, the 56 km separation, is explicit and is addressed by a pre-declared lag, a placebo lag and seasonal adjustment. A pass supports "responds to upstream sediment supply" and nothing stronger.

What the recommendation does not give: a calibration. Even a clear pass of Target A does not justify reporting turbidity, sediment concentration or water quality at the river mouth.

## Before any fitting

1. The owner accepts or changes the target, proxy, cell set, lag set, test and failure thresholds, and the accepted version is committed before the comparison is run.
2. The date ledger is extended to at least 30 usable dates with failures and missing data kept in the ledger.
3. Whole dates are held out. Pixels and cells are never treated as independent samples.
4. Every reported number carries its date count, platform mix and the fraction of eligible water it represents.
