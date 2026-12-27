"""Read-only query module over the ``cei`` schema (FR-19, FR-20, FR-24, FR-25, FR-26, FR-29).

Every function takes an open psycopg connection and returns plain, JSON-ready Python
values: instants are ISO-8601 UTC strings ending in ``Z``, and every measured value is
accompanied by its unit. Open the connection with :func:`connect_readonly` so that a bug
in this layer cannot write.

Conventions
-----------
* **Synthetic rows** (``data_origin = 'synthetic'``) are excluded unless
  ``include_synthetic=True``. Every scene, station and observation carries ``data_origin``.
* **Filters combine with AND.** A range filter on a condition (water level, discharge,
  wind speed) matches only scenes where that condition is *matched*: a scene whose record
  has no matched value for the variable is never returned by a range filter on it.
  ``usable=False`` matches scenes recorded as not usable; a scene with no recorded result
  (NULL) matches neither ``True`` nor ``False``.
* **Time window:** ``start <= acquired_utc < end``. A date-only ``end`` (``YYYY-MM-DD``)
  means the start of the following UTC day, so the whole day is included. A timestamp
  without an offset is read as UTC.
* **Out-of-range input is a parameter error, never an unhandled one.** An instant outside
  ``MIN_INSTANT``..``MAX_INSTANT`` (after the UTC conversion and the date-only ``end`` rule),
  an ``offset`` above ``MAX_OFFSET``, a range-filter number that is not finite or exceeds
  ``MAX_ABS_NUMBER``, and text longer than ``MAX_TEXT_LENGTH`` raise
  :class:`QueryParameterError` naming the argument, before any SQL runs.
* **Tide direction** is the recorded change at the station of the scene's water-level
  condition (``cei.v_scene_conditions.tide_direction``) unless ``tide_station_id`` names
  another station of ``cei.scene_tide_change``.
* **Order** is ``acquired_utc, provider_scene_id, provider``; pages use ``limit``/``offset``
  and report ``total``. ``limit`` above the maximum is refused, not capped.
* **Depth** (``depth_m``) is in metres, positive down, and ``None`` when the provider states none.
  A mooring reports one variable at several depths at the same instants: :func:`list_series`
  says which, and a depth or dataset filter picks one.
* **Unknown is not zero.** :func:`list_dungeness_tows` gives a tow without a catch row a zero only
  when catches of its year are stored; otherwise its catch is ``None``.
* **Units** are the canonical ones of ``cei.variable`` (discharge m3/s, water level m,
  wind m/s, cloud cover as a 0-1 fraction); the value and unit as written by the provider
  are returned beside the canonical value.
* Scene features are **unvalidated reflectance proxies**. They are returned as stored,
  labelled ``validation_status: "unvalidated"``; this module derives nothing from them.

All SQL uses bound parameters. No identifier, column or sort key ever comes from a caller:
the only SQL text that varies is assembled from the fixed fragments in this file.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import math
import re

from . import DATABASE_URL_ENV
from .store import redact_request_params, redact_text

MAX_LIMIT = 200                  # scenes and stations per page
DEFAULT_LIMIT = 50
MAX_OBSERVATION_LIMIT = 5000     # observations per page
DEFAULT_OBSERVATION_LIMIT = 1000
MAX_OBSERVATION_WINDOW_DAYS = 366
MAX_TEXT_LENGTH = 200
MAX_OFFSET = 1_000_000_000       # far beyond any table here; keeps OFFSET inside PostgreSQL's bigint
MAX_ABS_NUMBER = 1e15            # magnitude limit of the numeric range filters
# Instants a request may name. Anything outside is refused as a parameter error, before
# date arithmetic or the UTC conversion can overflow (datetime stops at year 9999).
MIN_INSTANT = datetime(1, 1, 1, tzinfo=timezone.utc)
MAX_INSTANT = datetime(9999, 12, 31, tzinfo=timezone.utc)
_INSTANT_RANGE = "0001-01-01T00:00:00Z to 9999-12-31T00:00:00Z"

PROVIDERS = ("planetscope", "sentinel-2-l2a")
MANUAL_REVIEW_STATUSES = ("pending", "accepted", "rejected")
SEASONS = ("winter", "spring", "summer", "autumn")
TIDE_DIRECTIONS = ("rising", "falling", "steady")

TOW_NOTE = ("Average the *_filled columns over the tows where they are not null. The columns without _filled "
            "are null for every tow that caught no crab, so their average leaves the empty tows out and is too "
            "high. catch_status zero_inferred: no catch was recorded although the catches of that day were fetched, "
            "so the filled values are 0, each only if its own variable was fetched. catch_status unknown: the "
            "catches of that day are not known to be stored, so the filled values are null; unknown is not zero. "
            "performance is the survey's own rating; no tow is left out for it.")
CATCH_STATUSES = ("caught", "zero_inferred", "unknown")
RUN_STATUSES = ("running", "succeeded", "failed")

FEATURE_NOTE = ("Unvalidated reflectance proxies, returned as stored. No physical quantity has been "
                "derived or validated from them, and no comparison between scenes is implied.")

# Range filters: (parameter stem, view column of the canonical value). Fixed; never from a caller.
_RANGE_FILTERS = (
    ("water_level", "v.water_level_m"),
    ("discharge_tidally_filtered", "v.discharge_tidally_filtered_m3s"),
    ("discharge", "v.discharge_m3s"),
    ("wind_speed", "v.wind_speed_ms"),
)

# scene_feature numeric columns and the unit returned with each.
_FEATURE_UNITS = (
    ("pixel_count", "pixels"),
    ("covered_pixel_count", "pixels"),
    ("clear_valid_pixel_count", "pixels"),
    ("excluded_pixel_count", "pixels"),
    ("clear_valid_fraction", "fraction"),
    ("water_pixel_count", "pixels"),
    ("water_fraction_of_clear", "fraction"),
    ("water_pixels_ndwi_would_exclude", "pixels"),
    ("median_ndwi_water", "unitless"),
    ("median_red_reflectance_water", "reflectance"),
    ("median_green_reflectance_water", "reflectance"),
    ("median_red_green_ratio_water", "ratio"),
    ("tile_coverage_of_aoi", "fraction"),
    ("scl_water_pixel_count", "pixels"),
)


class QueryParameterError(ValueError):
    """An invalid argument. ``parameter`` names it; ``message`` never echoes a secret."""

    def __init__(self, parameter: str, message: str):
        super().__init__(f"{parameter}: {message}")
        self.parameter = parameter
        self.message = message


class QueryConnectionError(RuntimeError):
    """Sanitized connection failure; never contains the connection string."""


# --------------------------------------------------------------------------- connection

def connect_readonly(database_url: str):
    """Open a connection whose every transaction is READ ONLY.

    PostgreSQL itself then refuses INSERT/UPDATE/DELETE/DDL on this connection, whatever
    role it uses (the local development role owns the tables and bypasses row-level security).
    """
    import psycopg

    if not database_url:
        raise QueryConnectionError(f"no database URL: set {DATABASE_URL_ENV}")
    try:
        conn = psycopg.connect(database_url, autocommit=False, application_name="cei-read")
    except psycopg.Error as exc:
        # Class name only: driver messages can echo parts of the connection string.
        raise QueryConnectionError(f"could not connect to the database ({type(exc).__name__}); "
                                   f"check {DATABASE_URL_ENV} and that the server is running") from None
    conn.read_only = True
    return conn


def _rows(conn, sql: str, params=()) -> list[dict]:
    from psycopg.rows import dict_row

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


# --------------------------------------------------------------------------- validation

def _iso(value: datetime | None) -> str | None:
    """ISO-8601 UTC with a ``Z`` suffix; microseconds only when present."""
    if value is None:
        return None
    value = value.astimezone(timezone.utc)
    text = value.strftime("%Y-%m-%dT%H:%M:%S")
    if value.microsecond:
        text += f".{value.microsecond:06d}".rstrip("0")
    return text + "Z"


def _instant(name: str, value, *, end: bool = False) -> datetime | None:
    """A request instant as aware UTC, or :class:`QueryParameterError` naming ``name``.

    Refused, never raised as anything else: text that is not ISO-8601, text longer than any
    timestamp, and an instant outside ``MIN_INSTANT``..``MAX_INSTANT`` after the UTC conversion
    (which includes a date-only ``end`` whose following day does not exist).
    """
    if value is None:
        return None
    out_of_range = QueryParameterError(name, f"is outside the supported range ({_INSTANT_RANGE})")
    try:
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, date):
            parsed = datetime(value.year, value.month, value.day) + (timedelta(days=1) if end else timedelta(0))
        elif isinstance(value, str):
            text = value.strip()
            if len(text) > 40:
                raise ValueError("too long for a timestamp")
            try:
                if len(text) == 10:
                    day = date.fromisoformat(text)
                    parsed = datetime(day.year, day.month, day.day)
                else:
                    day = None
                    parsed = datetime.fromisoformat(text)
            except ValueError:
                raise QueryParameterError(name, "expected an ISO-8601 date (YYYY-MM-DD) or UTC timestamp "
                                                "(for example 2026-07-01T19:00:00Z)") from None
            if day is not None and end:
                parsed += timedelta(days=1)
        else:
            raise QueryParameterError(name, "expected an ISO-8601 date or timestamp")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        parsed = parsed.astimezone(timezone.utc)
    except OverflowError:
        raise out_of_range from None
    except QueryParameterError:
        raise
    except ValueError:
        raise QueryParameterError(name, "expected an ISO-8601 date (YYYY-MM-DD) or UTC timestamp "
                                        "(for example 2026-07-01T19:00:00Z)") from None
    if not MIN_INSTANT <= parsed <= MAX_INSTANT:
        raise out_of_range
    return parsed


def _number(name: str, value, *, low: float | None = None, high: float | None = None) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise QueryParameterError(name, "expected a number")
    try:
        number = float(value)
    except OverflowError:            # a whole number too large for a float
        number = math.inf
    if not math.isfinite(number):
        raise QueryParameterError(name, "expected a finite number")
    if (low is not None and number < low) or (high is not None and number > high):
        raise QueryParameterError(name, f"expected a number between {low} and {high}")
    if abs(number) > MAX_ABS_NUMBER:
        raise QueryParameterError(name, f"expected a number between -{MAX_ABS_NUMBER:g} and {MAX_ABS_NUMBER:g}")
    return number


def _number_range(low_name: str, first, high_name: str, last, **limits) -> tuple[float | None, float | None]:
    """The two ends of an inclusive range filter; an error names the end that is wrong."""
    first, last = _number(low_name, first, **limits), _number(high_name, last, **limits)
    if first is not None and last is not None and first > last:
        raise QueryParameterError(low_name, f"must not be greater than {high_name}")
    return first, last


def _choice(name: str, value, allowed: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in allowed:
        raise QueryParameterError(name, "expected one of: " + ", ".join(allowed))
    return value


def _flag(name: str, value) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise QueryParameterError(name, "expected true or false")
    return value


def _text(name: str, value, *, required: bool = False) -> str | None:
    if value is None or value == "":
        if required:
            raise QueryParameterError(name, "is required")
        return None
    if not isinstance(value, str):
        raise QueryParameterError(name, "expected text")
    if len(value) > MAX_TEXT_LENGTH:
        raise QueryParameterError(name, f"is longer than {MAX_TEXT_LENGTH} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise QueryParameterError(name, "contains a control character")
    return value


def _page(limit, offset, *, maximum: int) -> tuple[int, int]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= maximum:
        raise QueryParameterError("limit", f"expected a whole number from 1 to {maximum}")
    if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= MAX_OFFSET:
        raise QueryParameterError("offset", f"expected a whole number from 0 to {MAX_OFFSET}")
    return limit, offset


def _window(start, end) -> tuple[datetime | None, datetime | None]:
    start_at, end_at = _instant("start", start), _instant("end", end, end=True)
    if start_at is not None and end_at is not None and start_at >= end_at:
        raise QueryParameterError("start", "must be earlier than end")
    return start_at, end_at


# --------------------------------------------------------------------------- scenes

def list_scenes(conn, *, start=None, end=None, provider: str | None = None, usable: bool | None = None,
                manual_review_status: str | None = None, season: str | None = None,
                tide_direction: str | None = None, tide_station_id: str | None = None,
                water_level_min: float | None = None, water_level_max: float | None = None,
                discharge_tidally_filtered_min: float | None = None,
                discharge_tidally_filtered_max: float | None = None,
                discharge_min: float | None = None, discharge_max: float | None = None,
                wind_speed_min: float | None = None, wind_speed_max: float | None = None,
                max_cloud_cover_fraction: float | None = None,
                include_synthetic: bool = False, limit: int = DEFAULT_LIMIT, offset: int = 0) -> dict:
    """Scenes with their recorded conditions, filtered and paged (FR-19, FR-20, FR-24).

    Returns ``{"total", "limit", "offset", "items"}``. ``total`` counts every match, not the
    page. Ranges are inclusive and in canonical units: water level m, discharge m3/s, wind
    speed m/s. See the module docstring for the filter rules.
    Raises :class:`QueryParameterError` naming the offending argument.
    """
    start_at, end_at = _window(start, end)
    limit, offset = _page(limit, offset, maximum=MAX_LIMIT)
    include_synthetic = bool(_flag("include_synthetic", include_synthetic))
    supplied = {
        "water_level": (water_level_min, water_level_max),
        "discharge_tidally_filtered": (discharge_tidally_filtered_min, discharge_tidally_filtered_max),
        "discharge": (discharge_min, discharge_max),
        "wind_speed": (wind_speed_min, wind_speed_max),
    }
    where, params = [], []

    def add(fragment: str, *values) -> None:
        where.append(fragment)
        params.extend(values)

    if start_at is not None:
        add("v.acquired_utc >= %s", start_at)
    if end_at is not None:
        add("v.acquired_utc < %s", end_at)
    if _choice("provider", provider, PROVIDERS) is not None:
        add("v.provider = %s", provider)
    if _flag("usable", usable) is not None:
        add("v.usable_by_automated_criteria = %s", usable)
    if _choice("manual_review_status", manual_review_status, MANUAL_REVIEW_STATUSES) is not None:
        add("v.manual_review_status = %s", manual_review_status)
    if _choice("season", season, SEASONS) is not None:
        add("v.season = %s", season)
    direction = _choice("tide_direction", tide_direction, TIDE_DIRECTIONS)
    station = _text("tide_station_id", tide_station_id)
    if station is not None and direction is None:
        raise QueryParameterError("tide_station_id", "needs tide_direction")
    if direction is not None and station is None:
        add("v.tide_direction = %s", direction)
    elif direction is not None:
        add("EXISTS (SELECT 1 FROM cei.scene_tide_change tc WHERE tc.scene_id = v.scene_id "
            "AND tc.station_id = %s AND tc.direction = %s)", station, direction)
    for stem, column in _RANGE_FILTERS:
        low, high = _number_range(f"{stem}_min", supplied[stem][0], f"{stem}_max", supplied[stem][1])
        # A NULL value (condition not matched or not recorded) fails both comparisons.
        if low is not None:
            add(f"{column} >= %s", low)
        if high is not None:
            add(f"{column} <= %s", high)
    cloud = _number("max_cloud_cover_fraction", max_cloud_cover_fraction, low=0.0, high=1.0)
    if cloud is not None:
        add("v.cloud_cover_fraction <= %s", cloud)
    if not include_synthetic:
        add("v.data_origin = %s", "real")

    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = _rows(conn, "SELECT count(*) AS n FROM cei.v_scene_conditions v" + clause, params)[0]["n"]
    page = _rows(conn, "SELECT v.scene_id FROM cei.v_scene_conditions v" + clause
                 + " ORDER BY v.acquired_utc, v.provider_scene_id, v.provider LIMIT %s OFFSET %s",
                 [*params, limit, offset])
    return {"total": total, "limit": limit, "offset": offset,
            "items": _load_scenes(conn, [row["scene_id"] for row in page], detail=False)}


def get_scene(conn, provider: str, provider_scene_id: str, *, include_synthetic: bool = False) -> dict | None:
    """One scene with features, conditions, tide-change rows and every check; ``None`` if absent.

    A synthetic scene is "absent" unless ``include_synthetic=True``.
    """
    _choice("provider", provider, PROVIDERS)
    if provider is None:
        raise QueryParameterError("provider", "is required")
    scene_key = _text("provider_scene_id", provider_scene_id, required=True)
    include_synthetic = bool(_flag("include_synthetic", include_synthetic))
    found = _rows(conn, "SELECT scene_id FROM cei.scene WHERE provider = %s AND provider_scene_id = %s"
                        " AND (%s OR data_origin = 'real')", (provider, scene_key, include_synthetic))
    if not found:
        return None
    return _load_scenes(conn, [found[0]["scene_id"]], detail=True)[0]


def _measure(value, unit: str) -> dict:
    return {"value": value, "unit": unit}


def _load_scenes(conn, scene_ids: list[int], *, detail: bool) -> list[dict]:
    """Build the scene payloads for ``scene_ids``, in that order."""
    if not scene_ids:
        return []
    ids = (list(scene_ids),)
    scenes = {row["scene_id"]: row for row in _rows(conn, """
        SELECT scene_id, provider, provider_scene_id, acquired_utc, acquired_local_date, season,
               season_start_year, data_origin, record_mode, data_origin_note,
               cloud_cover_fraction, cloud_cover_source_value, cloud_cover_source_unit, clear_fraction,
               collection, catalog_endpoint, platform, tile, processing_baseline, sun_elevation_deg,
               item_type, instrument, quality_category, selection_rule, aoi_geojson,
               aoi_min_lon, aoi_min_lat, aoi_max_lon, aoi_max_lat,
               clear_water_fraction, min_clear_water_fraction, min_water_pixels,
               usable_by_automated_criteria, manual_review_status, manual_review_note, manual_reviewed_at_utc,
               record_schema_version, record_created_at_utc, record_path, record_sha256,
               software_git_commit, attribution, scientific_caveat, load_run_id, loaded_at_utc
        FROM cei.scene WHERE scene_id = ANY(%s)""", ids)}
    features = {row["scene_id"]: row for row in _rows(
        conn, "SELECT * FROM cei.scene_feature WHERE scene_id = ANY(%s)", ids)}
    conditions, tides, checks = {}, {}, {}
    for row in _rows(conn, "SELECT * FROM cei.scene_condition WHERE scene_id = ANY(%s) "
                           "ORDER BY scene_id, variable", ids):
        conditions.setdefault(row["scene_id"], []).append(row)
    for row in _rows(conn, "SELECT * FROM cei.scene_tide_change WHERE scene_id = ANY(%s) "
                           "ORDER BY scene_id, source_id, station_id", ids):
        tides.setdefault(row["scene_id"], []).append(row)
    for row in _rows(conn, "SELECT scene_id, check_name, passed FROM cei.scene_check "
                           "WHERE scene_id = ANY(%s) ORDER BY scene_id, check_name", ids):
        checks.setdefault(row["scene_id"], []).append(row)
    return [_scene_payload(scenes[i], features.get(i), conditions.get(i, []), tides.get(i, []),
                           checks.get(i, []), detail=detail)
            for i in scene_ids if i in scenes]


def _condition_payload(c: dict) -> dict:
    return {
        "variable": c["variable"],
        "matched": c["matched"],
        "value": c["value"],
        "unit": c["unit"],
        "original_value": c["original_value"],
        "original_unit": c["original_unit"],
        "vertical_datum": c["vertical_datum"],
        "source_id": c["source_id"],
        "station_id": c["station_id"],
        "record_key": c["record_key"],
        "matched_timestamp_utc": _iso(c["matched_timestamp_utc"]),
        "offset_minutes": c["offset_minutes"],
        "tolerance_minutes": c["tolerance_minutes"],
        "quality_flag": c["quality_flag"],
        "qualifier": c["qualifier"],
        "records_returned": c["records_returned"],
        "non_null_records": c["non_null_records"],
        "error": c["error"],
    }


def _tide_payload(t: dict) -> dict:
    return {
        "source_id": t["source_id"],
        "station_id": t["station_id"],
        "record_key": t["record_key"],
        "lookback_hours": t["lookback_hours"],
        "tolerance_minutes": t["tolerance_minutes"],
        "at_overpass": {"timestamp_utc": _iso(t["at_timestamp_utc"]), "value": t["at_value_m"], "unit": "m"},
        "before": {"timestamp_utc": _iso(t["before_timestamp_utc"]), "value": t["before_value_m"], "unit": "m"},
        "change": _measure(t["change_m"], "m"),
        "direction": t["direction"],
        "vertical_datum": t["vertical_datum"],
        "error": t["error"],
    }


def _feature_payload(f: dict | None, *, detail: bool) -> dict | None:
    if f is None:
        return None
    payload = {
        "validation_status": f["validation_status"],
        "note": FEATURE_NOTE,
        "feature_extent": f["feature_extent"],
        "interpretation": f["interpretation"],
        "values": {name: _measure(f[name], unit) for name, unit in _FEATURE_UNITS},
    }
    if detail:
        payload.update({
            "band_count": f["band_count"],
            "water_mask_mode": f["water_mask_mode"],
            "quality_mask_rule": f["quality_mask_rule"],
            "quality_mask": f["quality_mask"],
            "features_csv_sha256": f["features_csv_sha256"],
        })
    return payload


def _scene_payload(s: dict, feature: dict | None, conditions: list[dict], tides: list[dict],
                   checks: list[dict], *, detail: bool) -> dict:
    payload = {
        "provider": s["provider"],
        "provider_scene_id": s["provider_scene_id"],
        "acquired_utc": _iso(s["acquired_utc"]),
        "acquired_local_date": s["acquired_local_date"].isoformat(),
        "local_time_zone": "America/Los_Angeles",
        "season": s["season"],
        "season_start_year": s["season_start_year"],
        "data_origin": s["data_origin"],
        "record_mode": s["record_mode"],
        "data_origin_note": s["data_origin_note"],
        "cloud_cover": {"value": s["cloud_cover_fraction"], "unit": "fraction",
                        "original_value": s["cloud_cover_source_value"],
                        "original_unit": s["cloud_cover_source_unit"]},
        "clear_fraction": _measure(s["clear_fraction"], "fraction"),
        "aoi_bbox": {"min_lon": s["aoi_min_lon"], "min_lat": s["aoi_min_lat"],
                     "max_lon": s["aoi_max_lon"], "max_lat": s["aoi_max_lat"],
                     "unit": "degrees", "crs": "EPSG:4326"},
        "usable_by_automated_criteria": s["usable_by_automated_criteria"],
        "failed_checks": sorted(c["check_name"] for c in checks if not c["passed"]),
        "checks_recorded": len(checks),
        "clear_water_fraction": _measure(s["clear_water_fraction"], "fraction"),
        "manual_review_status": s["manual_review_status"],
        "manual_review_note": s["manual_review_note"],
        "manual_reviewed_at_utc": _iso(s["manual_reviewed_at_utc"]),
        "attribution": s["attribution"],
        "scientific_caveat": s["scientific_caveat"],
        "conditions_recorded": len(conditions),
        "conditions_matched": sum(1 for c in conditions if c["matched"]),
        "conditions": [_condition_payload(c) for c in conditions],
        "tide_changes": [_tide_payload(t) for t in tides],
        "features": _feature_payload(feature, detail=detail),
    }
    if detail:
        payload.update({
            "checks": [{"check_name": c["check_name"], "passed": c["passed"]} for c in checks],
            "usability_thresholds": {
                "min_clear_water_fraction": _measure(s["min_clear_water_fraction"], "fraction"),
                "min_water_pixels": _measure(s["min_water_pixels"], "pixels")},
            "catalog": {
                "collection": s["collection"], "catalog_endpoint": s["catalog_endpoint"],
                "platform": s["platform"], "tile": s["tile"],
                "processing_baseline": s["processing_baseline"],
                "sun_elevation": _measure(s["sun_elevation_deg"], "degrees"),
                "item_type": s["item_type"], "instrument": s["instrument"],
                "quality_category": s["quality_category"], "selection_rule": s["selection_rule"]},
            "aoi_geojson": s["aoi_geojson"],
            "provenance": {
                "record_schema_version": s["record_schema_version"],
                "record_created_at_utc": _iso(s["record_created_at_utc"]),
                "record_path": s["record_path"], "record_sha256": s["record_sha256"],
                "software_git_commit": s["software_git_commit"],
                "load_run_id": s["load_run_id"], "loaded_at_utc": _iso(s["loaded_at_utc"])},
        })
    return payload


# --------------------------------------------------------------------------- sources, stations, variables, observations

def _series(order: tuple[str, ...], where: str) -> str:
    """SQL that opens with ``series``: each source, dataset, station, variable and aggregation stored, once.

    Reading every row to find a few thousand series takes seconds. This jumps from one series straight to
    the next larger one, which is quick when an index starts with the columns in ``order``.
    """
    columns, last = ", ".join(f"o.{c}" for c in order), ", ".join(f"s.{c}" for c in order)
    return f"""
        WITH RECURSIVE series AS (
            (SELECT {columns} FROM cei.observation o WHERE {where} ORDER BY {columns} LIMIT 1)
            UNION ALL
            SELECT later.* FROM series s CROSS JOIN LATERAL (
                SELECT {columns} FROM cei.observation o WHERE {where} AND ({columns}) > ({last})
                ORDER BY {columns} LIMIT 1) later)"""


# In the order of the primary key, so that a database without migration 0011 is slower and not stuck.
_ALL_SERIES = _series(("source_id", "dataset", "station_id", "variable", "aggregation"), "true")
_STATION_SERIES = _series(("station_id", "source_id", "dataset", "variable", "aggregation"),        # index of 0011
                          "o.station_id = %(station)s")
# The rows `o` of series `s` that the caller may see.
_OF_SERIES = """(o.station_id, o.source_id, o.dataset, o.variable, o.aggregation)
                = (s.station_id, s.source_id, s.dataset, s.variable, s.aggregation)
            AND (%(synthetic)s OR o.data_origin = 'real')"""


def list_sources(conn, *, include_synthetic: bool = False) -> dict:
    """Every ingestion source with its stored stations and observations, ordered by ``source_id``.

    ``observations`` counts the stored rows, missing values included. ``newest_reading_utc`` is the latest
    ``timestamp_utc`` that carries a value and is not a prediction (predictions run ahead of today);
    ``None`` when there is none. For a source that reports by day or week it is a date label.
    """
    include_synthetic = bool(_flag("include_synthetic", include_synthetic))
    # The rows are counted in the index alone; the newest reading of a source is the newest of its series' last ones.
    rows = _rows(conn, _ALL_SERIES + rf"""
        SELECT src.source_id, src.title, src.data_origin, coalesce(st.n, 0) AS stations,
               coalesce(counted.n, 0) AS observations, newest.newest
        FROM cei.source src
        LEFT JOIN (SELECT source_id, count(*) AS n FROM cei.station
                   WHERE %(synthetic)s OR data_origin = 'real' GROUP BY source_id) st USING (source_id)
        LEFT JOIN (SELECT source_id, count(*) AS n FROM cei.observation
                   WHERE %(synthetic)s OR data_origin = 'real' GROUP BY source_id) counted USING (source_id)
        LEFT JOIN (SELECT s.source_id, max(last.timestamp_utc) AS newest
                   FROM series s CROSS JOIN LATERAL (
                       SELECT o.timestamp_utc FROM cei.observation o
                       WHERE {_OF_SERIES} AND o.value IS NOT NULL
                       ORDER BY o.timestamp_utc DESC LIMIT 1) last
                   WHERE s.variable NOT LIKE '%%\_predicted' GROUP BY s.source_id) newest USING (source_id)
        WHERE %(synthetic)s OR src.data_origin = 'real'
        ORDER BY src.source_id COLLATE "C" """, {"synthetic": include_synthetic})      # the same order on every server
    return {"total": len(rows), "items": [
        {"source_id": r["source_id"], "title": r["title"], "stations": r["stations"],
         "observations": r["observations"], "newest_reading_utc": _iso(r["newest"]),
         "data_origin": r["data_origin"]} for r in rows]}


def list_stations(conn, *, source_id: str | None = None, include_synthetic: bool = False,
                  limit: int = MAX_LIMIT, offset: int = 0) -> dict:
    """Stations ordered by ``source_id, station_id`` (FR-26). Coordinates are decimal degrees."""
    limit, offset = _page(limit, offset, maximum=MAX_LIMIT)
    source = _text("source_id", source_id)
    include_synthetic = bool(_flag("include_synthetic", include_synthetic))
    clause = " WHERE (%s OR data_origin = 'real') AND (%s::text IS NULL OR source_id = %s)"
    params = [include_synthetic, source, source]
    total = _rows(conn, "SELECT count(*) AS n FROM cei.station" + clause, params)[0]["n"]
    rows = _rows(conn, "SELECT source_id, station_id, name, latitude, longitude, horizontal_datum, "
                       "metadata_status, data_origin FROM cei.station" + clause
                       + " ORDER BY source_id, station_id LIMIT %s OFFSET %s", [*params, limit, offset])
    items = [{"source_id": r["source_id"], "station_id": r["station_id"], "name": r["name"],
              "latitude": r["latitude"], "longitude": r["longitude"], "coordinate_unit": "degrees",
              "horizontal_datum": r["horizontal_datum"], "metadata_status": r["metadata_status"],
              "data_origin": r["data_origin"]} for r in rows]
    return {"total": total, "limit": limit, "offset": offset, "items": items}


def list_variables(conn) -> dict:
    """The variable vocabulary with canonical units and plausible bounds, ordered by name (FR-26)."""
    rows = _rows(conn, "SELECT variable, canonical_unit, plausible_min, plausible_max "
                       "FROM cei.variable ORDER BY variable")
    return {"total": len(rows), "items": [
        {"variable": r["variable"], "canonical_unit": r["canonical_unit"],
         "plausible_min": r["plausible_min"], "plausible_max": r["plausible_max"]} for r in rows]}


def _canonical_unit(conn, variable: str) -> str:
    known = _rows(conn, "SELECT canonical_unit FROM cei.variable WHERE variable = %s", (variable,))
    if not known:
        raise QueryParameterError("variable", "is not in the variable vocabulary (see /variables)")
    return known[0]["canonical_unit"]


def list_series(conn, *, station_id: str, variable: str | None = None, include_synthetic: bool = False) -> dict:
    """The series one station has: each dataset and depth of each variable, with its extent.

    One item per ``(variable, source_id, dataset, aggregation, time_basis, depth_m)``, with the
    number of stored rows (missing values included) and the first and last ``timestamp_utc``.
    ``depth_m`` is ``None`` when the provider states no depth. Use ``dataset``, or ``depth_min`` and
    ``depth_max``, of :func:`list_observations` to read one of them. An unknown station yields an
    empty list; an unknown variable is an error.
    """
    station = _text("station_id", station_id, required=True)
    name = _text("variable", variable)
    include_synthetic = bool(_flag("include_synthetic", include_synthetic))
    if name is not None:
        _canonical_unit(conn, name)
    # `g` reads the rows of a series in the order of the index, so nothing is sorted. In practice a dataset has one
    # depth and `g` is the answer; only where depths are mixed are the rows read again and split by depth.
    rows = _rows(conn, _STATION_SERIES + f"""
        SELECT s.variable, s.source_id, s.dataset, s.aggregation, g.time_basis, d.depth_m, v.canonical_unit AS unit,
               g.data_origin, d.n, d.first_at, d.last_at
        FROM series s JOIN cei.variable v USING (variable)
        CROSS JOIN LATERAL (
            SELECT o.time_basis, o.data_origin, count(*) AS n, min(o.timestamp_utc) AS first_at,
                   max(o.timestamp_utc) AS last_at, min(o.depth_m) AS depth_m,
                   count(o.depth_m) = 0 OR (count(o.depth_m) = count(*) AND min(o.depth_m) = max(o.depth_m)) AS one_depth
            FROM cei.observation o WHERE {_OF_SERIES} GROUP BY o.time_basis, o.data_origin) g
        CROSS JOIN LATERAL (
            SELECT g.depth_m, g.n, g.first_at, g.last_at WHERE g.one_depth
            UNION ALL
            SELECT o.depth_m, count(*), min(o.timestamp_utc), max(o.timestamp_utc) FROM cei.observation o
            WHERE NOT g.one_depth AND {_OF_SERIES}
              AND o.time_basis = g.time_basis AND o.data_origin = g.data_origin GROUP BY o.depth_m) d
        WHERE %(variable)s::text IS NULL OR s.variable = %(variable)s
        ORDER BY s.variable, s.source_id, s.dataset, s.aggregation, d.depth_m NULLS FIRST, g.time_basis,
                 g.data_origin""", {"station": station, "variable": name, "synthetic": include_synthetic})
    items = [{"source_id": r["source_id"], "dataset": r["dataset"], "variable": r["variable"], "unit": r["unit"],
              "aggregation": r["aggregation"], "time_basis": r["time_basis"], "depth_m": r["depth_m"],
              "observations": r["n"], "first_timestamp_utc": _iso(r["first_at"]),
              "last_timestamp_utc": _iso(r["last_at"]), "data_origin": r["data_origin"]} for r in rows]
    return {"station_id": station, "total": len(items), "items": items}


def list_observations(conn, *, station_id: str, variable: str, start, end, source_id: str | None = None,
                      dataset: str | None = None, depth_min: float | None = None, depth_max: float | None = None,
                      include_synthetic: bool = False, limit: int = DEFAULT_OBSERVATION_LIMIT,
                      offset: int = 0) -> dict:
    """Stored observations of one variable at one station in ``start <= timestamp_utc < end`` (FR-26).

    ``station_id``, ``variable``, ``start`` and ``end`` are required and the window may not
    exceed ``MAX_OBSERVATION_WINDOW_DAYS``. Every row carries its canonical unit, the provider
    value and unit, ``time_basis`` (only ``instant_utc`` rows are instants; other bases are
    date labels), ``depth_m`` and ``screen_flag`` from ``cei.observations_screened``. Values are
    returned as stored: nothing is interpolated or filled. An unknown variable is an error; an
    unknown station yields an empty list.

    One station can hold the same variable at several depths, one dataset each: without a filter
    they come back together, several rows per instant. ``depth_min`` and ``depth_max`` are inclusive
    metres, positive down; a row whose depth is unknown matches neither.
    """
    station = _text("station_id", station_id, required=True)
    name = _text("variable", variable, required=True)
    source = _text("source_id", source_id)
    dataset_id = _text("dataset", dataset)
    shallow, deep = _number_range("depth_min", depth_min, "depth_max", depth_max)
    if start is None or start == "":
        raise QueryParameterError("start", "is required")
    if end is None or end == "":
        raise QueryParameterError("end", "is required")
    start_at, end_at = _window(start, end)
    if end_at - start_at > timedelta(days=MAX_OBSERVATION_WINDOW_DAYS):
        raise QueryParameterError("end", f"window is longer than {MAX_OBSERVATION_WINDOW_DAYS} days")
    limit, offset = _page(limit, offset, maximum=MAX_OBSERVATION_LIMIT)
    include_synthetic = bool(_flag("include_synthetic", include_synthetic))
    unit = _canonical_unit(conn, name)
    clause = (" WHERE o.station_id = %s AND o.variable = %s AND o.timestamp_utc >= %s AND o.timestamp_utc < %s"
              " AND (%s::text IS NULL OR o.source_id = %s) AND (%s OR o.data_origin = 'real')")
    params = [station, name, start_at, end_at, source, source, include_synthetic]
    # A NULL depth fails every comparison, so an unknown depth is never counted as in range.
    for fragment, value in ((" AND o.dataset = %s", dataset_id), (" AND o.depth_m >= %s", shallow),
                            (" AND o.depth_m <= %s", deep)):
        if value is not None:
            clause += fragment
            params.append(value)
    total = _rows(conn, "SELECT count(*) AS n FROM cei.observation o" + clause, params)[0]["n"]
    rows = _rows(conn, "SELECT o.source_id, o.dataset, o.station_id, o.variable, o.aggregation, o.timestamp_utc, "
                       "o.time_basis, o.value, o.unit, o.original_value, o.original_unit, o.vertical_datum, o.depth_m, "
                       "o.quality_flag, o.qualifier, o.data_origin, o.screen_flag, "
                       "o.run_id, o.raw_sha256, o.ingested_at_utc "
                       "FROM cei.observations_screened o" + clause
                       + " ORDER BY o.timestamp_utc, o.source_id, o.dataset, o.aggregation LIMIT %s OFFSET %s",
                 [*params, limit, offset])           # the primary key without its fixed parts: a total order
    items = [{"timestamp_utc": _iso(r["timestamp_utc"]), "time_basis": r["time_basis"],
              "value": r["value"], "unit": r["unit"],
              "original_value": r["original_value"], "original_unit": r["original_unit"],
              "aggregation": r["aggregation"], "dataset": r["dataset"], "source_id": r["source_id"],
              "vertical_datum": r["vertical_datum"], "depth_m": r["depth_m"], "quality_flag": r["quality_flag"],
              "qualifier": r["qualifier"], "screen_flag": r["screen_flag"],
              "data_origin": r["data_origin"], "run_id": r["run_id"], "raw_sha256": r["raw_sha256"],
              "ingested_at_utc": _iso(r["ingested_at_utc"])} for r in rows]
    return {"station_id": station, "variable": name, "unit": unit,
            "start": _iso(start_at), "end": _iso(end_at),
            "total": total, "limit": limit, "offset": offset, "items": items}


def list_dungeness_tows(conn, *, year: int | None = None, min_lon: float | None = None,
                        min_lat: float | None = None, max_lon: float | None = None, max_lat: float | None = None,
                        include_synthetic: bool = False, limit: int = MAX_LIMIT, offset: int = 0) -> dict:
    """Survey tows with their Dungeness crab catch, empty tows included (``cei.nwfsc_dungeness_per_tow``).

    ``year`` is the calendar year of ``tow_date``, a local date and not an instant. The four box
    bounds are inclusive decimal degrees, each optional. ``tows_by_catch_status`` counts every match,
    not the page. See ``note`` in the result for how to average: a tow whose ``catch_status`` is
    ``unknown`` has ``None`` in the filled columns, never 0. Ordered by ``tow_date, trawl_id``.
    """
    if year is not None and (isinstance(year, bool) or not isinstance(year, int) or not 1 <= year <= 9999):
        raise QueryParameterError("year", "expected a whole number from 1 to 9999")
    west, east = _number_range("min_lon", min_lon, "max_lon", max_lon, low=-180, high=180)
    south, north = _number_range("min_lat", min_lat, "max_lat", max_lat, low=-90, high=90)
    limit, offset = _page(limit, offset, maximum=MAX_LIMIT)
    include_synthetic = bool(_flag("include_synthetic", include_synthetic))
    clause, params = " WHERE (%s OR data_origin = 'real')", [include_synthetic]
    for fragment, value in ((" AND extract(year FROM tow_date AT TIME ZONE 'UTC') = %s", year),
                            (" AND longitude >= %s", west), (" AND longitude <= %s", east),
                            (" AND latitude >= %s", south), (" AND latitude <= %s", north)):
        if value is not None:
            clause += fragment
            params.append(value)
    counts = {r["catch_status"]: r["n"] for r in _rows(
        conn, "SELECT catch_status, count(*) AS n FROM cei.nwfsc_dungeness_per_tow" + clause
        + " GROUP BY catch_status", params)}
    rows = _rows(conn, "SELECT trawl_id, tow_date, latitude, longitude, depth_m, performance, catch_status, "
                       "crab_count, crab_weight_kg, crab_cpue_kg_per_ha, crab_count_filled, crab_weight_kg_filled, "
                       "crab_cpue_kg_per_ha_filled, data_origin FROM cei.nwfsc_dungeness_per_tow" + clause
                       + " ORDER BY tow_date, trawl_id, data_origin LIMIT %s OFFSET %s", [*params, limit, offset])
    return {"total": sum(counts.values()), "limit": limit, "offset": offset,
            "tows_by_catch_status": {status: counts.get(status, 0) for status in CATCH_STATUSES},
            "units": {"crab_count": "count", "crab_weight_kg": "kg", "crab_cpue_kg_per_ha": "kg/ha", "depth_m": "m"},
            "note": TOW_NOTE,
            "items": [{**r, "tow_date": r["tow_date"].astimezone(timezone.utc).date().isoformat()} for r in rows]}


def list_runs(conn, *, run_id: str | None = None, source_id: str | None = None, status: str | None = None,
              include_synthetic: bool = False, limit: int = DEFAULT_LIMIT, offset: int = 0) -> dict:
    """Ingest runs, newest start first (FR-32). ``run_id`` is the one every observation names.

    A run of mode ``sqlite_copy`` copied rows from the SQLite store; the run that fetched them from the
    provider is recorded there, not here. ``error`` was redacted before it was stored.
    """
    limit, offset = _page(limit, offset, maximum=MAX_LIMIT)
    run = _text("run_id", run_id)
    source = _text("source_id", source_id)
    state = _choice("status", status, RUN_STATUSES)
    include_synthetic = bool(_flag("include_synthetic", include_synthetic))
    clause = (" WHERE (%s OR data_origin = 'real') AND (%s::text IS NULL OR run_id = %s)"
              " AND (%s::text IS NULL OR source_id = %s) AND (%s::text IS NULL OR status = %s)")
    params = [include_synthetic, run, run, source, source, state, state]
    total = _rows(conn, "SELECT count(*) AS n FROM cei.ingest_run" + clause, params)[0]["n"]
    rows = _rows(conn, "SELECT run_id, source_id, mode, status, window_start, window_end, started_at_utc, "
                       "finished_at_utc, requests, observations, error, schema_version, data_origin "
                       "FROM cei.ingest_run" + clause
                       + " ORDER BY started_at_utc DESC, run_id LIMIT %s OFFSET %s", [*params, limit, offset])
    return {"total": total, "limit": limit, "offset": offset, "items": [
        {**r, "window_start": r["window_start"].isoformat(), "window_end": r["window_end"].isoformat(),
         "started_at_utc": _iso(r["started_at_utc"]), "finished_at_utc": _iso(r["finished_at_utc"])} for r in rows]}


def list_raw_files(conn, *, sha256: str | None = None, run_id: str | None = None, include_synthetic: bool = False,
                   limit: int = DEFAULT_LIMIT, offset: int = 0) -> dict:
    """Archived provider responses, newest first (FR-30): those with the ``sha256`` an observation names, those of a run, or both.

    The same body received twice is two rows. A row is synthetic when its run is. Keys are taken out of an address and
    its parameters before they are stored; the same rule runs again here, for a row that came in another way.
    ``archive_path`` is left out: it can be an absolute path, which names folders of the computer that fetched the file.
    """
    limit, offset = _page(limit, offset, maximum=MAX_LIMIT)
    sha, run = _text("sha256", sha256), _text("run_id", run_id)
    if sha is None and run is None:
        raise QueryParameterError("sha256", "is required, or run_id")
    if sha is not None and not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise QueryParameterError("sha256", "expected 64 characters, 0-9 and a-f")
    include_synthetic = bool(_flag("include_synthetic", include_synthetic))
    clause = (" FROM cei.raw_file f JOIN cei.ingest_run r USING (run_id) WHERE (%s OR r.data_origin = 'real')"
              " AND (%s::text IS NULL OR f.sha256 = %s) AND (%s::text IS NULL OR run_id = %s)")
    params = [include_synthetic, sha, sha, run, run]
    total = _rows(conn, "SELECT count(*) AS n" + clause, params)[0]["n"]
    rows = _rows(conn, "SELECT f.sha256, f.source_id, f.dataset, f.station_id, f.request_url, f.request_params, f.http_status, "
                       "f.retrieved_at_utc, f.bytes, f.observations, f.note, run_id, r.data_origin" + clause
                       + " ORDER BY f.retrieved_at_utc DESC, f.raw_file_id DESC LIMIT %s OFFSET %s", [*params, limit, offset])
    return {"total": total, "limit": limit, "offset": offset, "items": [
        {**r, "request_url": redact_text(r["request_url"]), "request_params": redact_request_params(r["request_params"]),
         "retrieved_at_utc": _iso(r["retrieved_at_utc"])} for r in rows]}


def migration_status(conn) -> dict:
    """Number of applied migrations and the latest file name (for the health endpoint)."""
    row = _rows(conn, "SELECT count(*) AS n, max(filename) AS latest FROM cei.schema_migrations")[0]
    return {"migrations_applied": row["n"], "latest_migration": row["latest"]}
