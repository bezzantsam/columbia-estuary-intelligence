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
    "salinity": "PSU",              # practical salinity (dimensionless, PSS-78)
    "dissolved_oxygen": "mg/L",
    "dissolved_oxygen_saturation": "%",
    "wave_height_significant": "m",
    "wave_period_dominant": "s",
    "wave_period_average": "s",
    "wave_direction_mean": "deg_true",
    "precipitation": "mm",
    # creel (catch sampling) counts
    "boats_sampled": "count",
    "anglers_sampled": "count",
    "chinook_kept": "count",
    "coho_kept": "count",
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
}

FT3S_TO_M3S = 0.028316846592  # exact: 1 ft = 0.3048 m
FT_TO_M = 0.3048
O2_ML_PER_L_TO_MG_PER_L = 1.42905  # 31.9988 g/mol O2 / 22.3916 L/mol (ideal gas, STP)

# (provider unit as written, canonical unit) -> converter
_CONVERTERS = {
    ("ft^3/s", "m3/s"): lambda v: v * FT3S_TO_M3S,
    ("ft3/s", "m3/s"): lambda v: v * FT3S_TO_M3S,
    ("ft", "m"): lambda v: v * FT_TO_M,
    ("degF", "degC"): lambda v: (v - 32.0) * 5.0 / 9.0,
    ("_FNU", "FNU"): lambda v: v,
    ("ml/L", "mg/L"): lambda v: v * O2_ML_PER_L_TO_MG_PER_L,
}

_ALIASES = {"degC": "degC", "deg C": "degC", "C": "degC", "m": "m", "m/s": "m/s",
            "hPa": "hPa", "mb": "hPa", "s": "s", "sec": "s", "degT": "deg_true",
            "deg_true": "deg_true", "mm": "mm", "FNU": "FNU", "m3/s": "m3/s", "count": "count",
            "PSU": "PSU", "mg/L": "mg/L", "%": "%"}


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
