# In-situ environmental data (NOAA CO-OPS + USGS)

This project uses NOAA and USGS station observations to place satellite optical features into environmental context. **These measurements are at monitoring stations, not at the satellite pixel.** Correlation with upstream turbidity is *not* a validation of offshore sediment concentration.

## Selected monitoring sites

- **USGS-14246900**, Columbia River at Port Westward near Quincy, Oregon. Continuous discharge (parameter \`00060\`), tidally filtered discharge (\`72137\`), and turbidity (\`63680\`). USGS identifies turbidity here in **FNU**, and the discharge in **ft³/s**. Check each returned \`unit_of_measure\` before analysis, rather than assuming metric units. The station also has regression-estimated sediment series which are *not* direct sediment samples.
- **NOAA 9439040**, Astoria, Oregon (Tongue Point). Observed water levels, relative to MLLW in the initial client, are reported in **meters**, and wind speed in **m/s** with a direction in degrees. Times are returned in **GMT/UTC**.

Station evidence:
- https://waterdata.usgs.gov/monitoring-location/USGS-14246900/
- https://tidesandcurrents.noaa.gov/stationhome.html?id=9439040
- https://api.waterdata.usgs.gov/docs/ogcapi/
- https://api.tidesandcurrents.noaa.gov/api/dev

## Usage

Install the package and dependencies:

\`\`\`bash
python -m pip install -e . pytest
python -m pytest -q
\`\`\`

Retrieve short windows (inclusive start/end dates; at most 28 days per request):

\`\`\`bash
python -m estuary_intelligence.insitu --source noaa-water --start 2026-07-01 --end 2026-07-07 --output outputs/noaa_water.csv
python -m estuary_intelligence.insitu --source noaa-wind --start 2026-07-01 --end 2026-07-07 --output outputs/noaa_wind.csv
python -m estuary_intelligence.insitu --source usgs-turbidity --start 2026-07-01 --end 2026-07-07 --output outputs/usgs_turbidity.csv
python -m estuary_intelligence.insitu --source usgs-tidal-flow --start 2026-07-01 --end 2026-07-07 --output outputs/usgs_tidal_flow.csv
\`\`\`

USGS accepts an optional API key, set **locally** as \`USGS_API_KEY\`, for applicable rate-limit benefits. Never commit it. No Planet API key is required for these environmental data sources.

## Safety and scientific conventions

1. Keep \`timestamp_utc\` in ISO-8601. NOAA's \`time_zone=gmt\` is UTC; the USGS endpoint provides timezone-qualified timestamps.
2. Data from NOAA water levels have datum **MLLW**. Do not combine with NAVD88, predictions, or another vertical reference without explicitly converting datums.
3. Do not assume all returned records are verified: preserve provisional/approved flags and quality codes.
4. Preserve nulls and gaps instead of interpolating without a documented method.
5. Keep the public live check outside CI. The automated suite substitutes synthetic timestamps and provider responses.

## First public station check

The common window is **2026-07-01 00:00 UTC through 2026-07-02 00:00 UTC, exclusive**. On 2026-11-26 the Python clients attempted both NOAA feeds and all three USGS feeds without an API key. DNS resolution failed for both API hosts in the execution environment. The station pages corroborate the feed inventory and units below. Coverage, flags present, and gaps in the selected day remain **unverified**.

| Station / product | Provider units and vertical datum | Quality metadata retained | Reference interval | Match tolerance |
| --- | --- | --- | ---: | ---: |
| Astoria 9439040 / water level | m, MLLW | Data flags `f`, verification level `q` | 6 min | ±3 min |
| Astoria 9439040 / wind | m/s speed and gust, degrees direction | Data flags `f` | 60 min | ±30 min |
| Port Westward USGS-14246900 / turbidity `63680` | FNU | Approval status, qualifier | 5 min | ±2 min 30 s |
| Port Westward USGS-14246900 / instantaneous discharge `00060` | ft³/s | Approval status, qualifier | 5 min | ±2 min 30 s |
| Port Westward USGS-14246900 / tidally filtered discharge `72137` | ft³/s | Approval status, qualifier | 24 h | ±30 min |

The USGS reference intervals are pilot assumptions. Compare them with the report's observed interval counts before interpreting missing slots. Only water level has a vertical datum. NOAA `q` distinguishes preliminary (`p`) and verified (`v`) water levels. NOAA flag meanings depend on the product and verification level. USGS units and quality metadata are kept as returned. [NOAA response fields](https://api.tidesandcurrents.noaa.gov/api/dev/responseHelp.html) · [NOAA product intervals](https://api.tidesandcurrents.noaa.gov/api/dev) · [USGS station inventory](https://waterdata.usgs.gov/monitoring-location/USGS-14246900/) · [USGS continuous observation schema](https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/schema?f=html)

## Rerun the check and join

Run from the repository root with Python and `requests` installed.

```bash
env -u USGS_API_KEY PYTHONPATH=src python3 -m estuary_intelligence.station_match --day 2026-07-01 --acquisitions tests/fixtures/synthetic_acquisitions.json --output outputs/station-pilot.json
```

Substitute your own timestamp JSON and its UTC day. The input is an array of objects with unique `id` and timezone-qualified ISO 8601 `acquired` fields. The existing catalog export's `scenes` array also works as input. The example uses synthetic scene IDs and acquisition times.

The report contains the normalized observations, coverage per product, and one result per acquisition and product. Coverage includes first and last UTC times, intervals, missing and off-grid slots, duplicate timestamps, null values, units, datum, series IDs, and counts by quality flags. The NOAA reference grid starts at UTC midnight. The USGS grid uses the phase of the first returned in-window timestamp. Treat gap counts as reference-grid diagnostics if the observed cadence or series identity differs. A fetch failure exits nonzero without writing a report.

The join uses the nearest timestamp within the inclusive tolerance for each product. An equal-distance tie goes to the earlier observation. The offset is observation time minus acquisition time in seconds. A closest null value stays null with status `null_value`. With no eligible row the result is `no_match`. A feed with duplicate timestamps or multiple time series IDs receives `ambiguous_series`. Coverage and matching use only observations inside the selected UTC day, so acquisitions near midnight have fewer candidates. The join uses recorded measurements as supplied and performs no interpolation or flag-based filtering.

## Upstream lag

The tolerance measures timestamp proximity. Port Westward is upstream of the coastal plume, and advection, tidal reversals, and mixing can change both the timing and the signal. This check applies zero travel-time correction and estimates neither a physical lag nor the agencies' publication delay. The daily tidally filtered discharge is coarse background context. The two-sided matches can use observations after the acquisition and therefore apply to retrospective comparisons. A predictive analysis would need to test physically plausible lags with only data available at prediction time.
