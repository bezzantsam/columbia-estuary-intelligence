"""Canonical units. Every stored value is in the unit listed here for its variable.

The provider's own value and unit are kept in ``original_value`` /
``original_unit`` so any conversion can be audited or undone.
"""
from __future__ import annotations

# variable -> canonical unit
CANONICAL_UNITS: dict[str, str] = {
    "water_level": "m",
    "water_level_predicted": "m",
    "gage_height": "m",
    "water_temperature": "degC",
    "sea_surface_temperature": "degC",
    "air_temperature": "degC",
    "air_temperature_max": "degC",
    "air_temperature_min": "degC",
    "dewpoint_temperature": "degC",
    "wind_speed": "m/s",
    "wind_gust": "m/s",
    "wind_direction": "deg_true",
    "air_pressure": "hPa",
    "discharge": "m3/s",
    "discharge_tidally_filtered": "m3/s",
    "turbidity": "FNU",
    "turbidity_ntu": "NTU",          # CMOP optical sensors report NTU; not interchangeable with FNU
    "chlorophyll_fluorescence": "ug/L",  # CMOP fluorometer estimate, not lab chlorophyll-a
    "salinity": "PSU",              # practical salinity (dimensionless, PSS-78)
    "dissolved_oxygen": "mg/L",
    "dissolved_oxygen_saturation": "%",
    "wave_height_significant": "m",
    "wave_period_dominant": "s",
    "wave_period_average": "s",
    "wave_direction_mean": "deg_true",
    "precipitation": "mm",
    "current_velocity_major_predicted": "m/s",
    # creel (catch sampling) counts
    "boats_sampled": "count",
    "anglers_sampled": "count",
    "chinook_kept": "count",
    "coho_kept": "count",
    # trawl survey (per haul; near-bottom values measured at the trawl gear)
    "bottom_temperature": "degC",
    "bottom_salinity": "PSU",
    "bottom_dissolved_oxygen": "mg/L",
    "dungeness_crab_count": "count",
    "dungeness_crab_weight": "kg",
    "dungeness_crab_cpue": "kg/ha",   # catch weight per hectare swept
    # ODFW Buoy 10 summaries: fishery estimates (catch_summary layout) ...
    "est_boats": "count",
    "est_angler_trips": "count",
    "est_chinook_retained": "count",
    "est_coho_retained": "count",
    "est_steelhead_retained": "count",
    "est_total_retained": "count",
    "est_chinook_released": "count",
    "est_coho_released": "count",
    "est_steelhead_released": "count",
    # ... and sample counts (sample_summary layout); not the same as WDFW's sampled/kept
    "sampled_boats": "count",
    "sampled_anglers": "count",
    "sampled_chinook_kept": "count",
    "sampled_coho_kept": "count",
    "sampled_steelhead_kept": "count",
    "sampled_total_kept": "count",
    "reported_chinook_released": "count",
    "reported_coho_released": "count",
    "reported_steelhead_released": "count",
    # WDFW ocean sport salmon quota report (weekly landed catch / anglers)
    "anglers": "count",
    "chinook_landed": "count",
    "coho_landed": "count",
    "pink_landed": "count",
    "chinook_landed_cumulative": "count",
    "coho_landed_cumulative": "count",
    # ODFW lower Columbia season/period summaries (season or period totals, fishery-wide)
    "est_adult_chinook_retained": "count",
    "est_adult_chinook_released": "count",
    "est_jack_chinook_retained": "count",
    "est_jack_chinook_released": "count",
    "est_steelhead_unclipped_released": "count",
    "est_steelhead_clipped_released": "count",
    "est_steelhead_unknown_origin_released": "count",
    "est_sockeye_retained": "count",
    "est_sockeye_released": "count",
    "est_adult_coho_retained": "count",
    "est_adult_coho_released": "count",
    "est_jack_coho_retained": "count",
    "est_jack_coho_released": "count",
    "days_open_chinook": "d",
    # WDFW Sport Catch Report (catch record card / creel harvest estimates); also uses
    # est_chinook_retained, est_coho_retained, est_angler_trips above
    "est_pink_retained": "count",
    "est_chum_retained": "count",
    "est_salmon_retained": "count",
    "est_white_sturgeon_retained": "count",
    "est_green_sturgeon_retained": "count",
    "est_summer_steelhead_retained": "count",
    "est_winter_steelhead_retained": "count",
    # ODFW ORBS sport halibut landings (pounds net weight, headed and gutted, printed per port)
    "est_halibut_landed_net_weight": "kg",
    # 2002-2004 pages only: the same landings split by boat type (never add to the total above)
    "est_halibut_landed_net_weight_charter": "kg",
    "est_halibut_landed_net_weight_private": "kg",
    # ODFW weekly ocean recreational salmon estimates by port: season-to-date columns. The
    # weekly columns use est_angler_trips, est_chinook_retained, est_coho_retained above.
    "est_angler_trips_cumulative": "count",
    "est_chinook_retained_cumulative": "count",
    "est_coho_retained_cumulative": "count",
}

FT3S_TO_M3S = 0.028316846592  # exact: 1 ft = 0.3048 m
FT_TO_M = 0.3048
LB_TO_KG = 0.45359237   # exact: international avoirdupois pound
O2_ML_PER_L_TO_MG_PER_L = 1.42905  # 31.9988 g/mol O2 / 22.3916 L/mol (ideal gas, STP)

# (provider unit as written, canonical unit) -> converter
_CONVERTERS = {
    ("ft^3/s", "m3/s"): lambda v: v * FT3S_TO_M3S,
    ("ft3/s", "m3/s"): lambda v: v * FT3S_TO_M3S,
    ("ft", "m"): lambda v: v * FT_TO_M,
    ("degF", "degC"): lambda v: (v - 32.0) * 5.0 / 9.0,
    ("_FNU", "FNU"): lambda v: v,
    ("cm/s", "m/s"): lambda v: v / 100.0,
    ("ml/L", "mg/L"): lambda v: v * O2_ML_PER_L_TO_MG_PER_L,
    ("lb", "kg"): lambda v: v * LB_TO_KG,
}

_ALIASES = {"degC": "degC", "deg C": "degC", "C": "degC", "m": "m", "m/s": "m/s",
            "hPa": "hPa", "mb": "hPa", "s": "s", "sec": "s", "degT": "deg_true",
            "deg_true": "deg_true", "mm": "mm", "FNU": "FNU", "m3/s": "m3/s", "count": "count",
            "PSU": "PSU", "NTU": "NTU", "ug/L": "ug/L", "mg/L": "mg/L", "%": "%", "kg": "kg", "kg/ha": "kg/ha", "d": "d"}


def to_canonical(variable: str, value: float | None, unit: str) -> tuple[float | None, str]:
    """Convert ``value`` in provider ``unit`` to the canonical unit for ``variable``.

    Unknown combinations raise rather than silently storing mixed units.
    """
    target = CANONICAL_UNITS.get(variable)
    if target is None:
        raise KeyError(f"no canonical unit registered for variable {variable!r}")
    if _ALIASES.get(unit) == target:
        return value, target
    conv = _CONVERTERS.get((unit, target))
    if conv is None:
        raise ValueError(f"cannot convert {variable} from {unit!r} to {target!r}")
    return (None if value is None else conv(value)), target


# Physically plausible bounds (inclusive) in canonical units, for the
# ``observations_screened`` view. A value outside them is flagged, never
# deleted or changed. Bounds are generous: they catch sensor faults (e.g.
# negative oxygen) and unit mistakes, not unusual-but-real events.
# Tighter bounds for one dataset, checked before the general ones, keyed by
# (source_id, dataset, variable). SATURN-02 is an ocean buoy about 9 km off
# the river mouth: its sensors at 6 m and deeper sit in sea water (about 32-34),
# and river water at 1 m is diluted long before it gets there. The readings
# these bounds flag (0 to about 16 on 2024-06-07, in December 2024 and on
# 2025-07-10 to 07-18, at every depth at once) are the sensors out of the water.
SITE_RANGES: dict[tuple[str, str, str], tuple[float, float]] = {
    ("cmop_saturn", "saturn02_100_P_CT", "salinity"): (5.0, 42.0),
    **{("cmop_saturn", f"saturn02_{depth}_P_CT", "salinity"): (25.0, 42.0)
       for depth in ("600", "1100", "1600", "2100", "3500")},
}

PLAUSIBLE_RANGES: dict[str, tuple[float, float]] = {
    "water_level": (-3.0, 6.0),                  # m relative to MLLW, Astoria-scale tides
    "water_level_predicted": (-3.0, 6.0),
    "gage_height": (-5.0, 30.0),
    "water_temperature": (-2.0, 35.0),
    "sea_surface_temperature": (-2.0, 35.0),
    "air_temperature": (-40.0, 50.0),
    "air_temperature_max": (-40.0, 50.0),
    "air_temperature_min": (-40.0, 50.0),
    "dewpoint_temperature": (-50.0, 40.0),
    "wind_speed": (0.0, 75.0),
    "wind_gust": (0.0, 100.0),
    "wind_direction": (0.0, 360.0),
    "air_pressure": (870.0, 1085.0),
    "discharge": (-30000.0, 60000.0),            # m3/s; negative = tidal reversal (real)
    "discharge_tidally_filtered": (0.0, 60000.0),
    "turbidity": (0.0, 4000.0),
    "turbidity_ntu": (-1.0, 4000.0),             # NTU; clean-water baseline reads about -0.2 (seen 2025-09)
    "chlorophyll_fluorescence": (0.0, 1000.0),   # ug/L fluorometer estimate; high bound catches faults
    "wave_height_significant": (0.0, 30.0),
    "wave_period_dominant": (0.0, 40.0),
    "wave_period_average": (0.0, 40.0),
    "wave_direction_mean": (0.0, 360.0),
    "precipitation": (0.0, 500.0),
    "salinity": (0.0, 42.0),
    "dissolved_oxygen": (0.0, 25.0),             # mg/L
    "dissolved_oxygen_saturation": (0.0, 250.0),  # %
    "current_velocity_major_predicted": (-5.0, 5.0),
    "bottom_temperature": (-2.0, 30.0),
    "bottom_salinity": (0.0, 42.0),
    "bottom_dissolved_oxygen": (0.0, 25.0),      # mg/L
    "dungeness_crab_weight": (0.0, 10000.0),     # kg per haul
    "dungeness_crab_cpue": (0.0, 100000.0),      # kg/ha
    # ODFW lower Columbia summaries: season/period totals for the whole fishery. Largest
    # printed figures 2008-2022 are ~100,000 angler trips in a month or Buoy 10 season.
    "est_angler_trips": (0.0, 1000000.0),
    "est_steelhead_retained": (0.0, 500000.0),
    "est_steelhead_released": (0.0, 500000.0),
    "est_coho_retained": (0.0, 500000.0),
    "est_coho_released": (0.0, 500000.0),
    "est_adult_chinook_retained": (0.0, 500000.0),
    "est_adult_chinook_released": (0.0, 500000.0),
    "est_jack_chinook_retained": (0.0, 500000.0),
    "est_jack_chinook_released": (0.0, 500000.0),
    "est_steelhead_unclipped_released": (0.0, 500000.0),
    "est_steelhead_clipped_released": (0.0, 500000.0),
    "est_steelhead_unknown_origin_released": (0.0, 500000.0),
    "est_sockeye_retained": (0.0, 500000.0),
    "est_sockeye_released": (0.0, 500000.0),
    "est_adult_coho_retained": (0.0, 500000.0),
    "est_adult_coho_released": (0.0, 500000.0),
    "est_jack_coho_retained": (0.0, 500000.0),
    "est_jack_coho_released": (0.0, 500000.0),
    "days_open_chinook": (0.0, 366.0),           # days in one period/season row
    # ODFW halibut: one port/state per week or period. Largest printed weekly port figure
    # 2005-2026 is 42,040 lb (Newport, June 2013) = 19,069 kg.
    "est_halibut_landed_net_weight": (0.0, 50000.0),   # kg
    "est_halibut_landed_net_weight_charter": (0.0, 50000.0),   # kg
    "est_halibut_landed_net_weight_private": (0.0, 50000.0),   # kg
    # ODFW ocean salmon by port, season to date. Largest printed 2026 port figures: 22,235
    # angler trips (Newport) and 22,616 coho (Astoria).
    "est_angler_trips_cumulative": (0.0, 1000000.0),
    "est_chinook_retained_cumulative": (0.0, 500000.0),
    "est_coho_retained_cumulative": (0.0, 500000.0),
}
