"""Load ``first_scene_record.json`` files into the ``cei.scene*`` tables.

Reads the Sentinel-2 record (schema 1.1 or 1.2, ``first_scene_sentinel.py``) and the PlanetScope
record (schema 1.0, ``first_scene.py``) and writes ``scene``, ``scene_check``,
``scene_feature``, ``scene_condition`` and ``scene_tide_change`` exactly as mapped in
``docs/iee505/working-papers/COLUMN_DICTIONARY.md`` sections 3.8-3.12.

Rules:

* one ``ingest_run`` (source ``scene_records``, mode ``scene_load``) per load;
* only the layouts in ``RECORD_SCHEMA_VERSIONS`` are read; any other version is rejected;
* each record is validated in Python first, then written in its own transaction: a
  record that is malformed, or that the database refuses, is rejected whole and reported
  with its path and the reason, and the other records still load;
* loading a record again replaces its rows: one scene, one feature set, one condition set;
* a person's review (``pg review``) is of the record stored at that time. The same record again
  keeps it. A record with another SHA-256 makes the scene ``pending``, and the earlier review stays
  in ``manual_review_note`` until a person reviews the scene again (``_REVIEW_RULE``);
* ``REVIEWS_FILE`` keeps every review outside the database. ``review`` writes there first, and a load
  brings the newest line of a scene in, by the same rule, unless the database holds a later review;
* a condition with no observation inside its tolerance is stored unmatched with NULL
  values. Nothing is filled, interpolated or substituted;
* ``mode == 'dry_run_synthetic'`` makes the scene ``data_origin = 'synthetic'``;
* ``record_path`` is stored relative to the repository root (never an absolute path) and
  ``record_sha256`` is the SHA-256 of the file bytes;
* values are converted to canonical units with ``ingest.units.to_canonical``; the record's
  own value and unit are kept beside them;
* every timestamp must carry a time zone.

Scene features are unvalidated reflectance proxies. Loading them is not an analysis.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable

from ..ingest.units import to_canonical
from .store import PgStore, PgStoreError, aware_utc, iso_z, redact_text, require_review_time

REPO_ROOT = Path(__file__).resolve().parents[3]
RECORD_FILENAME = "first_scene_record.json"
SCENE_SOURCE_ID = "scene_records"
SCENE_LOAD_MODE = "scene_load"
DEFAULT_SCENE_DIR = REPO_ROOT / "results" / "first_scenes"
# Every review a person made, one JSON line each. It outlives the database. It belongs to this checkout,
# whatever the database: a trial needs its own file (--reviews-file), and tests point it elsewhere.
REVIEWS_FILE = REPO_ROOT / "results" / "scene_reviews.jsonl"

# first_scene_sentinel.TIDE_LOOKBACK_HOURS / TIDE_MATCH_MINUTES: an error entry of
# tide_context omits them (COLUMN_DICTIONARY.md 3.12). A test keeps these equal to that module.
TIDE_LOOKBACK_HOURS = 3
TIDE_MATCH_MINUTES = 10

RECORD_MODES = ("live", "dry_run_synthetic")
# The layouts this loader maps. A new one is added here together with its mapping: a renamed optional
# field would otherwise load as NULL without a word.
RECORD_SCHEMA_VERSIONS = {"sentinel-2-l2a": ("1.1", "1.2"), "planetscope": ("1.0",)}
REVIEW_STATES = ("pending", "accepted", "rejected")
PROVIDER_SOURCE = {"NOAA CO-OPS": "noaa_coops", "USGS": "usgs_waterdata"}
WIND_DIRECTION_RECORD_UNIT = "degrees true"   # DATA_MODEL.md 3.11; insitu.fetch_noaa field wind_direction_degrees

# station_context key -> (record variable name, canonical variable, ingestion source, stations key)
CONDITION_KEYS = {
    "noaa_water_level": ("water_level_mllw", "water_level", "noaa_coops", "noaa"),
    "noaa_wind": ("wind_speed", "wind_speed", "noaa_coops", "noaa"),
    "usgs_instantaneous_discharge": ("instantaneous_discharge", "discharge", "usgs_waterdata", "usgs"),
    "usgs_tidally_filtered_discharge": ("tidally_filtered_discharge", "discharge_tidally_filtered",
                                        "usgs_waterdata", "usgs"),
}


class SceneRecordError(ValueError):
    """The record cannot be loaded; the message is the reason shown to the user."""


@dataclass
class RejectedRecord:
    path: str
    reason: str


@dataclass
class LoadedScene:
    path: str
    provider: str
    provider_scene_id: str
    scene_id: int
    data_origin: str
    record_sha256: str
    conditions: int
    conditions_matched: int
    tide_changes: int
    checks: int


@dataclass
class SceneLoadReport:
    run_id: str | None
    status: str
    files_read: int = 0
    loaded: list[LoadedScene] = field(default_factory=list)
    rejected: list[RejectedRecord] = field(default_factory=list)
    # Scene ids: whose record changed after the review; whose review came from REVIEWS_FILE just now;
    # whose review only the database has. And provider/id of the lines whose scene the database lacks.
    reviews_outdated: list[str] = field(default_factory=list)
    reviews_from_file: list[str] = field(default_factory=list)
    reviews_not_in_file: list[str] = field(default_factory=list)
    reviews_without_scene: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.rejected

    def as_dict(self) -> dict:
        return {"run_id": self.run_id, "status": self.status, "files_read": self.files_read,
                "scenes_loaded": len(self.loaded), "records_rejected": len(self.rejected),
                "rejected": [vars(r) for r in self.rejected], "reviews_outdated": self.reviews_outdated,
                "reviews_from_file": self.reviews_from_file, "reviews_not_in_file": self.reviews_not_in_file,
                "reviews_without_scene": self.reviews_without_scene,
                "loaded": [vars(s) for s in self.loaded]}


@dataclass
class ParsedScene:
    """Rows for one record, ready to insert. Built by :func:`parse_scene_record`."""
    scene: dict
    checks: dict[str, bool]
    feature: dict
    conditions: list[dict]
    tide_changes: list[dict]

    @property
    def stations(self) -> list[tuple[str, str]]:
        return list(dict.fromkeys([(c["source_id"], c["station_id"]) for c in self.conditions]
                                  + [(t["source_id"], t["station_id"]) for t in self.tide_changes]))


# --- validation helpers ----------------------------------------------------

def _fail(message: str):
    raise SceneRecordError(message)


def _obj(parent: Any, key: str, where: str, *, required: bool = True) -> dict | None:
    value = parent.get(key) if isinstance(parent, dict) else None
    if value is None:
        if required:
            _fail(f"missing required object {where}.{key}")
        return None
    if not isinstance(value, dict):
        _fail(f"{where}.{key} must be an object, not {type(value).__name__}")
    return value


def _text(parent: dict, key: str, where: str, *, required: bool = False) -> str | None:
    value = parent.get(key)
    if value is None or value == "":
        if required:
            _fail(f"missing required text {where}.{key}")
        return None
    if not isinstance(value, str):
        _fail(f"{where}.{key} must be text, not {type(value).__name__}")
    return value


def _number(parent: dict, key: str, where: str, *, required: bool = False) -> float | None:
    value = parent.get(key)
    if value is None:
        if required:
            _fail(f"missing required number {where}.{key}")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(f"{where}.{key} must be a number, not {type(value).__name__} ({value!r})")
    if not math.isfinite(value):
        _fail(f"{where}.{key} is not finite")
    return float(value)


def _integer(parent: dict, key: str, where: str, *, required: bool = False) -> int | None:
    value = parent.get(key)
    if value is None:
        if required:
            _fail(f"missing required integer {where}.{key}")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        _fail(f"{where}.{key} must be a whole number, not {value!r}")
    return int(value)


def _boolean(parent: dict, key: str, where: str, *, required: bool = False) -> bool | None:
    value = parent.get(key)
    if value is None:
        if required:
            _fail(f"missing required true/false {where}.{key}")
        return None
    if not isinstance(value, bool):
        _fail(f"{where}.{key} must be true or false, not {value!r}")
    return value


def _stamp(parent: dict, key: str, where: str, *, required: bool = False) -> datetime | None:
    value = parent.get(key)
    if value is None:
        if required:
            _fail(f"missing required timestamp {where}.{key}")
        return None
    if not isinstance(value, str):
        _fail(f"{where}.{key} must be ISO-8601 text, not {type(value).__name__}")
    try:
        return aware_utc(value, f"{where}.{key}")
    except ValueError as exc:
        _fail(str(exc))


def _bbox(aoi: dict) -> tuple[float, float, float, float]:
    """Bounding box of a GeoJSON geometry: (min_lon, min_lat, max_lon, max_lat)."""
    lons: list[float] = []
    lats: list[float] = []

    def walk(node: Any) -> None:
        if (isinstance(node, list) and len(node) >= 2
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in node[:2])):
            lons.append(float(node[0]))
            lats.append(float(node[1]))
        elif isinstance(node, list):
            for child in node:
                walk(child)
        else:
            _fail("request.aoi.coordinates must be nested lists of numbers")

    coordinates = aoi.get("coordinates")
    if not isinstance(coordinates, list) or not coordinates:
        _fail("request.aoi has no coordinates (a GeoJSON geometry is required)")
    walk(coordinates)
    if not lons:
        _fail("request.aoi.coordinates holds no positions")
    box = (min(lons), min(lats), max(lons), max(lats))
    if not (-180 <= box[0] <= box[2] <= 180 and -90 <= box[1] <= box[3] <= 90):
        _fail(f"request.aoi is outside longitude/latitude bounds: {box}")
    return box


def _canonical(variable: str, value: float, unit: str, where: str) -> tuple[float, str]:
    try:
        converted, canonical_unit = to_canonical(variable, value, unit)
    except (KeyError, ValueError) as exc:
        _fail(f"{where}: {exc.args[0] if exc.args else exc}")
    return converted, canonical_unit


def _canonical_unit(variable: str) -> str:
    from ..ingest.units import CANONICAL_UNITS
    return CANONICAL_UNITS[variable]


# --- record -> rows --------------------------------------------------------

def _conditions(record: dict) -> list[dict]:
    context = _obj(record, "station_context", "record")
    stations = _obj(context, "stations", "station_context")
    unknown = sorted(set(context) - set(CONDITION_KEYS) - {"stations"})
    if unknown:
        _fail(f"station_context has entries with no mapping in the data model: {unknown}")
    rows: list[dict] = []
    for key, (record_variable, variable, source_id, station_key) in CONDITION_KEYS.items():
        where = f"station_context.{key}"
        entry = _obj(context, key, "station_context")
        station_id = _text(stations, station_key, "station_context.stations", required=True)
        matched = _boolean(entry, "matched", where, required=True)
        tolerance = _number(entry, "tolerance_minutes", where, required=True)
        if tolerance <= 0:
            _fail(f"{where}.tolerance_minutes must be positive")
        offset = _number(entry, "nearest_offset_minutes", where)
        observation = _obj(entry, "observation", where, required=matched)
        base = {
            "source_id": source_id, "station_id": station_id, "record_key": key,
            "tolerance_minutes": tolerance, "offset_minutes": offset,
            "records_returned": _integer(entry, "records_returned", where),
            "non_null_records": _integer(entry, "non_null_records", where),
            "error": _text(entry, "error", where),
        }
        empty = {"matched": False, "matched_timestamp_utc": None, "value": None, "original_value": None,
                 "original_unit": None, "vertical_datum": None, "quality_flag": None, "qualifier": None}
        variables = [variable] if key != "noaa_wind" else ["wind_speed", "wind_direction", "wind_gust"]
        if not matched:
            if observation is not None:
                _fail(f"{where} is unmatched but carries an observation")
            # FR-16: the gap stays a gap. Value, timestamp and original value are NULL.
            rows += [{**base, **empty, "variable": v, "unit": _canonical_unit(v)} for v in variables]
            continue
        owhere = f"{where}.observation"
        if offset is None:
            _fail(f"{where} is matched but has no nearest_offset_minutes")
        if offset > tolerance:
            _fail(f"{where} is matched but its offset ({offset} min) exceeds the tolerance ({tolerance} min)")
        provider = _text(observation, "source", owhere, required=True)
        if PROVIDER_SOURCE.get(provider) != source_id:
            _fail(f"{owhere}.source is {provider!r}; expected the provider of {source_id}")
        if _text(observation, "station", owhere, required=True) != station_id:
            _fail(f"{owhere}.station differs from station_context.stations.{station_key}")
        if _text(observation, "variable", owhere, required=True) != record_variable:
            _fail(f"{owhere}.variable is {observation['variable']!r}; expected {record_variable!r}")
        stamp = _stamp(observation, "timestamp_utc", owhere, required=True)
        unit = _text(observation, "units", owhere, required=True)
        if source_id == "noaa_coops":
            flags = {"quality_flag": _text(observation, "quality_level", owhere),
                     "qualifier": _text(observation, "quality", owhere)}
        else:
            flags = {"quality_flag": _text(observation, "quality", owhere),
                     "qualifier": _text(observation, "qualifier", owhere)}
        common = {**base, "matched_timestamp_utc": stamp, "vertical_datum": _text(observation, "datum", owhere),
                  **flags}
        # (canonical variable, field holding the value, unit as written in the record)
        parts = [(variable, "value", unit)]
        if key == "noaa_wind":
            parts += [("wind_direction", "wind_direction_degrees", WIND_DIRECTION_RECORD_UNIT),
                      ("wind_gust", "wind_gust", unit)]
        for index, (canonical_variable, value_field, original_unit) in enumerate(parts):
            original = _number(observation, value_field, owhere, required=(index == 0))
            if original is None:
                # Wind direction or gust blank in a matched wind reading: unmatched, not guessed.
                rows.append({**base, **empty, "variable": canonical_variable,
                             "unit": _canonical_unit(canonical_variable)})
                continue
            if canonical_variable == "wind_direction":
                value, canonical_unit = original, _canonical_unit("wind_direction")   # degrees true, no conversion
            else:
                value, canonical_unit = _canonical(canonical_variable, original, original_unit,
                                                   f"{owhere}.{value_field}")
            rows.append({**common, "matched": True, "variable": canonical_variable, "unit": canonical_unit,
                         "value": value, "original_value": original, "original_unit": original_unit})
    return rows


def _tide_reading(entry: dict, key: str, where: str) -> tuple[datetime | None, float | None, dict | None]:
    reading = _obj(entry, key, where, required=False)
    if reading is None:
        return None, None, None
    stamp = _stamp(reading, "timestamp_utc", f"{where}.{key}", required=True)
    value = _number(reading, "value", f"{where}.{key}", required=True)
    unit = _text(reading, "units", f"{where}.{key}", required=True)
    value, _ = _canonical("water_level", value, unit, f"{where}.{key}.value")
    return stamp, value, reading


def _tide_changes(record: dict) -> list[dict]:
    context = _obj(record, "tide_context", "record", required=False)
    rows = []
    for key, entry in (context or {}).items():
        where = f"tide_context.{key}"
        if not isinstance(entry, dict):
            _fail(f"{where} must be an object")
        station_id = key.rsplit("_", 1)[-1] if "_" in key else ""
        if not station_id:
            _fail(f"{where}: cannot read a station id from the key")
        at_stamp, at_value, at = _tide_reading(entry, "at_overpass", where)
        before_stamp, before_value, before = _tide_reading(entry, "before", where)
        for reading, name in ((at, "at_overpass"), (before, "before")):
            if reading is not None and reading.get("station") not in (None, station_id):
                _fail(f"{where}.{name}.station differs from the station id in the key")
        lookback = _number(entry, "lookback_hours", where)
        tolerance = _number(entry, "match_tolerance_minutes", where)
        rows.append({
            "source_id": "noaa_coops", "station_id": station_id, "record_key": key,
            "lookback_hours": TIDE_LOOKBACK_HOURS if lookback is None else lookback,
            "tolerance_minutes": TIDE_MATCH_MINUTES if tolerance is None else tolerance,
            "at_timestamp_utc": at_stamp, "at_value_m": at_value,
            "before_timestamp_utc": before_stamp, "before_value_m": before_value,
            "change_m": _number(entry, "change_m", where), "direction": _text(entry, "direction", where),
            "vertical_datum": _text(at, "datum", f"{where}.at_overpass") if at else None,
            "error": _text(entry, "error", where),
        })
    return rows


def _sentinel_feature(record: dict) -> dict:
    f = _obj(record, "features", "record")
    mask = _obj(record, "quality_mask", "record", required=False) or {}
    return {
        "feature_extent": "aoi",
        "pixel_count": _integer(f, "aoi_pixels_full", "features"),
        "covered_pixel_count": _integer(f, "pixel_count_in_aoi", "features"),
        "clear_valid_pixel_count": _integer(mask, "clear_valid_pixels", "quality_mask"),
        "excluded_pixel_count": _integer(mask, "excluded_pixels", "quality_mask"),
        "clear_valid_fraction": _number(f, "clear_valid_pixel_fraction", "features"),
        "water_pixel_count": _integer(f, "ndwi_water_pixel_count", "features"),
        "water_fraction_of_clear": None,
        "water_pixels_ndwi_would_exclude": _integer(f, "scl_water_pixels_ndwi_would_exclude", "features"),
        "median_ndwi_water": _number(f, "median_ndwi_ndwi_water", "features"),
        "median_red_reflectance_water": _number(f, "median_red_reflectance_ndwi_water", "features"),
        "median_green_reflectance_water": _number(f, "median_green_reflectance_ndwi_water", "features"),
        "median_red_green_ratio_water": _number(f, "median_red_green_ratio_ndwi_water", "features"),
        "band_count": None, "water_mask_mode": None,
        "tile_coverage_of_aoi": _number(f, "tile_coverage_of_aoi", "features"),
        "scl_water_pixel_count": _integer(f, "scl_water_pixel_count", "features"),
        "quality_mask_rule": _text(f, "quality_mask", "features"),
        "quality_mask": mask or None,
        "interpretation": _text(f, "interpretation", "features"),
        "provider_features": f,
    }


def _planet_feature(provenance: dict) -> dict:
    f = _obj(provenance, "features", "scene_provenance")
    where = "scene_provenance.features"
    return {
        "feature_extent": "full_raster",
        "pixel_count": _integer(f, "pixel_count", where),
        "covered_pixel_count": None, "clear_valid_pixel_count": None, "excluded_pixel_count": None,
        "clear_valid_fraction": _number(f, "clear_valid_fraction", where),
        "water_pixel_count": _integer(f, "water_pixel_count", where),
        "water_fraction_of_clear": _number(f, "water_fraction_of_clear", where),
        "water_pixels_ndwi_would_exclude": _integer(f, "water_pixels_that_ndwi_would_exclude", where),
        "median_ndwi_water": _number(f, "median_ndwi_water", where),
        "median_red_reflectance_water": _number(f, "median_red_reflectance_water", where),
        "median_green_reflectance_water": _number(f, "median_green_reflectance_water", where),
        "median_red_green_ratio_water": _number(f, "median_red_green_ratio_water", where),
        "band_count": _integer(f, "band_count", where),
        "water_mask_mode": _text(f, "water_mask_mode", where),
        "tile_coverage_of_aoi": None, "scl_water_pixel_count": None,
        "quality_mask_rule": None, "quality_mask": None,
        "interpretation": _text(f, "interpretation", where),
        "provider_features": f,
    }


def parse_scene_record(record: Any, *, record_path: str | None = None, record_sha256: str | None = None,
                       features_csv_sha256: str | None = None) -> ParsedScene:
    """Validate one parsed record and map it to rows. Raises :class:`SceneRecordError`.

    Pure: no database, no file access. ``record_path`` / ``record_sha256`` are stored as given.
    """
    if not isinstance(record, dict):
        _fail("the file does not hold a JSON object")
    schema_version = _text(record, "schema_version", "record", required=True)
    mode = _text(record, "mode", "record", required=True)
    if mode not in RECORD_MODES:
        _fail(f"record.mode is {mode!r}; expected one of {RECORD_MODES}")
    provider = record.get("provider")
    if provider is None and isinstance(record.get("scene_provenance"), dict):
        provider = "planetscope"     # first_scene.py writes no provider key (COLUMN_DICTIONARY.md 3.8)
    if provider not in ("sentinel-2-l2a", "planetscope"):
        _fail(f"unknown provider {provider!r}: expected 'sentinel-2-l2a', or a PlanetScope record "
              "with a scene_provenance object")
    if schema_version not in RECORD_SCHEMA_VERSIONS[provider]:
        _fail(f"record.schema_version is {schema_version!r}; this loader reads "
              f"{' and '.join(RECORD_SCHEMA_VERSIONS[provider])} for {provider}")
    planet = provider == "planetscope"

    selection = _obj(record, "selection", "record")
    scene = _obj(selection, "scene", "selection")
    scene_id = _text(scene, "id", "selection.scene", required=True)
    acquired = _stamp(scene, "acquired", "selection.scene", required=True)
    data_origin = "synthetic" if mode == "dry_run_synthetic" else "real"
    if scene_id.startswith("SYNTHETIC_") != (data_origin == "synthetic"):
        _fail(f"scene id {scene_id!r} and mode {mode!r} disagree: an id starts with SYNTHETIC_ exactly "
              "when the record is a synthetic dry run")
    if data_origin == "real" and not (record_path and record_sha256):
        _fail("a real scene needs the path and SHA-256 of its record file")

    request = _obj(record, "request", "record")
    aoi = _obj(request, "aoi", "request")
    if not isinstance(aoi.get("type"), str):
        _fail("request.aoi has no GeoJSON type")
    min_lon, min_lat, max_lon, max_lat = _bbox(aoi)

    usability = _obj(record, "usability", "record")
    checks = _obj(usability, "checks", "usability")
    for name, passed in checks.items():
        if not isinstance(passed, bool):
            _fail(f"usability.checks.{name} must be true or false, not {passed!r}")
    review_note = _text(usability, "manual_review", "usability")
    review_status = (review_note or "pending").split(":", 1)[0].strip()
    if review_status not in REVIEW_STATES:
        _fail(f"usability.manual_review starts with {review_status!r}; expected one of {REVIEW_STATES}")
    if review_status != "pending":       # a record has no review time, and a decision needs one (migration 0012)
        review_note = f'pending: the record file says "{review_note}" and not when; decide with pg review'
        review_status = "pending"

    catalog = _obj(record, "catalog", "record", required=False) or {}
    request_meta = {k: v for k, v in request.items() if k != "aoi"}
    if planet:
        provenance = _obj(record, "scene_provenance", "record")
        software = _obj(provenance, "software", "scene_provenance", required=False) or {}
        cloud_source = _number(scene, "cloud_cover", "selection.scene")
        cloud, cloud_unit = cloud_source, ("fraction" if cloud_source is not None else None)
        clear_percent = _number(scene, "clear_percent", "selection.scene")
        feature = _planet_feature(provenance)
        git_commit = _text(software, "git_commit", "scene_provenance.software")
        input_files = _obj(provenance, "inputs", "scene_provenance", required=False)
        # account_check (plan and quota of the Planet account) is deliberately not stored.
        metadata = {"request": request_meta, "catalog": catalog,
                    "selection_caveat": selection.get("caveat"),
                    "selection_considered": selection.get("considered"),
                    "selection_assets": selection.get("assets"),
                    "processing": provenance.get("processing"),
                    "image_metadata": provenance.get("image_metadata"),
                    "software": software or None,
                    "asset_type_assumption": provenance.get("asset_type_assumption"),
                    "provenance_schema_version": provenance.get("schema_version"),
                    "provenance_scientific_caveat": provenance.get("scientific_caveat")}
    else:
        cloud_source = _number(scene, "cloud_cover_percent", "selection.scene")
        cloud = None if cloud_source is None else cloud_source / 100.0
        cloud_unit = "percent" if cloud_source is not None else None
        clear_percent, git_commit, input_files = None, None, None
        feature = _sentinel_feature(record)
        metadata = {"request": request_meta, "catalog_returned_count": catalog.get("returned_count"),
                    "selection_considered": selection.get("considered"),
                    "outputs": record.get("outputs"),
                    "usability_tile_coverage_of_aoi": usability.get("tile_coverage_of_aoi")}
    if cloud is not None and not 0 <= cloud <= 1:
        _fail(f"catalog cloud cover {cloud_source!r} is outside its range")
    if git_commit is not None and not (7 <= len(git_commit) <= 40 and set(git_commit) <= set("0123456789abcdef")):
        _fail("scene_provenance.software.git_commit is not a 7-40 character hexadecimal revision")
    feature["features_csv_sha256"] = features_csv_sha256

    scene_row = {
        "provider": provider, "provider_scene_id": scene_id, "acquired_utc": acquired,
        "data_origin": data_origin, "record_mode": mode,
        "data_origin_note": _text(record, "data_origin", "record"),
        "cloud_cover_fraction": cloud, "cloud_cover_source_value": cloud_source,
        "cloud_cover_source_unit": cloud_unit,
        "clear_fraction": None if clear_percent is None else clear_percent / 100.0,
        "collection": _text(catalog, "collection", "catalog"),
        "catalog_endpoint": _text(catalog, "endpoint", "catalog"),
        "platform": _text(scene, "platform", "selection.scene"),
        "tile": _text(scene, "tile", "selection.scene"),
        "processing_baseline": _text(scene, "processing_baseline", "selection.scene"),
        "sun_elevation_deg": _number(scene, "sun_elevation_degrees", "selection.scene"),
        "item_type": _text(scene, "item_type", "selection.scene"),
        "instrument": _text(scene, "instrument", "selection.scene"),
        "quality_category": _text(scene, "quality_category", "selection.scene"),
        "selection_rule": _text(selection, "rule", "selection"),
        "aoi_geojson": aoi, "footprint_geojson": None,      # no record holds a footprint today
        "aoi_min_lon": min_lon, "aoi_min_lat": min_lat, "aoi_max_lon": max_lon, "aoi_max_lat": max_lat,
        "clear_water_fraction": _number(usability, "clear_water_fraction", "usability"),
        "min_clear_water_fraction": _number(usability, "min_clear_water_fraction", "usability"),
        "min_water_pixels": _integer(usability, "min_water_pixels", "usability"),
        "usable_by_automated_criteria": _boolean(usability, "usable_by_automated_criteria", "usability"),
        "manual_review_status": review_status, "manual_review_note": review_note,
        "record_schema_version": schema_version,
        "record_created_at_utc": _stamp(record, "created_at_utc", "record"),
        "record_path": record_path, "record_sha256": record_sha256,
        "software_git_commit": git_commit, "input_files": input_files,
        "attribution": _text(record, "attribution", "record"),
        "scientific_caveat": _text(record, "scientific_caveat", "record"),
        "provider_metadata": {k: v for k, v in metadata.items() if v is not None},
    }
    return ParsedScene(scene=scene_row, checks=dict(checks), feature=feature,
                       conditions=_conditions(record), tide_changes=_tide_changes(record))


# --- files -----------------------------------------------------------------

def find_record_files(paths: Iterable[str | Path] | str | Path) -> list[Path]:
    """Record files under the given directories (searched recursively) and files, sorted, no repeats."""
    if isinstance(paths, (str, Path)):
        paths = [paths]
    found: dict[Path, None] = {}
    for item in paths:
        path = Path(item)
        if path.is_dir():
            for record in sorted(path.rglob(RECORD_FILENAME)):
                found[record.resolve()] = None
        else:
            found[path.resolve()] = None      # a missing file is reported as a rejected record
    return list(found)


def stored_path(path: Path, repo_root: Path = REPO_ROOT) -> str:
    """Path to store and report: relative to the repository root, never absolute.

    A file outside the repository is reduced to ``<its folder>/<file name>``.
    """
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(Path(repo_root).resolve()).as_posix()
    except ValueError:
        return f"{resolved.parent.name}/{resolved.name}"


def _reject_constant(name: str):
    raise SceneRecordError(f"the file holds the non-finite number {name}")


def read_record_file(path: Path, repo_root: Path = REPO_ROOT) -> ParsedScene:
    """Read, hash and validate one record file."""
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise SceneRecordError(f"cannot read the file ({type(exc).__name__})") from None
    try:
        record = json.loads(data.decode("utf-8"), parse_constant=_reject_constant)
    except UnicodeDecodeError:
        raise SceneRecordError("the file is not UTF-8 text") from None
    except json.JSONDecodeError as exc:
        raise SceneRecordError(f"the file is not valid JSON (line {exc.lineno}: {exc.msg})") from None
    csv_path = Path(path).with_name("scene_features.csv")
    csv_sha = hashlib.sha256(csv_path.read_bytes()).hexdigest() if csv_path.is_file() else None
    return parse_scene_record(record, record_path=stored_path(path, repo_root),
                              record_sha256=hashlib.sha256(data).hexdigest(), features_csv_sha256=csv_sha)


# --- database --------------------------------------------------------------

def _insert(cur, table: str, row: dict) -> None:
    columns = list(row)
    cur.execute(f"INSERT INTO cei.{table} ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))})",
                [_adapt(row[c]) for c in columns])


def _adapt(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        from psycopg.types.json import Jsonb
        return Jsonb(value)
    return value


# What a load does with the review columns of a stored scene; ``scene`` is the row as it was. A review
# says something about one record, so it counts only while the record has the hash it had. For another
# record the scene is pending again, and the note keeps the decision, its time, the hash it was of and
# the person's words. That note stays until the next review, however often the record changes.
REVIEW_OUTDATED = "pending: the record changed after this review"
_NOT_REVIEWED = ("scene.manual_reviewed_at_utc IS NULL AND scene.manual_review_status = 'pending'"
                 f" AND starts_with(scene.manual_review_note, '{REVIEW_OUTDATED}') IS NOT TRUE")
_REVIEW_RULE = {
    "manual_review_status":
        f"CASE WHEN {_NOT_REVIEWED} THEN %(manual_review_status)s"
        " WHEN scene.record_sha256 = %(record_sha256)s THEN scene.manual_review_status ELSE 'pending' END",
    "manual_review_note":
        f"CASE WHEN {_NOT_REVIEWED} THEN %(manual_review_note)s"
        " WHEN scene.record_sha256 = %(record_sha256)s OR scene.manual_review_status = 'pending' AND"
        f" (scene.manual_review_note IS NULL OR starts_with(scene.manual_review_note, '{REVIEW_OUTDATED}'))"
        " THEN scene.manual_review_note"
        f" ELSE concat('{REVIEW_OUTDATED}: ', scene.manual_review_status, ', ', coalesce(to_char("
        "scene.manual_reviewed_at_utc AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'), 'time not recorded'),"
        " ', of record sha256 ', scene.record_sha256, ': ', scene.manual_review_note) END",
}


_REVIEW_COLUMNS = "manual_review_status, manual_review_note, manual_reviewed_at_utc"


def read_reviews(path: Path) -> dict[tuple[str, str], dict]:
    """The newest review of each scene in a reviews file; empty when there is no file.

    A line that is not a review stops it: it could be the newest one, and an older decision would then
    count as if it still held.
    """
    try:
        with path.open(encoding="utf-8") as file:
            fcntl.flock(file, fcntl.LOCK_SH)             # not while a line is being written
            text = file.read()
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as exc:
        raise PgStoreError(f"cannot read {stored_path(path)} ({type(exc).__name__})") from None
    newest: dict[tuple[str, str], dict] = {}
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            if not isinstance(entry, dict):
                _fail("not a JSON object")
            review = {key: _text(entry, key, "review", required=True)
                      for key in ("provider", "provider_scene_id", "record_sha256", "status")}
            review["note"] = _text(entry, "note", "review", required=review["status"] != "pending")
            if review["status"] != "pending" and not review["note"].strip():
                _fail("review.note is blank")
            review["reviewed_at_utc"] = _stamp(entry, "reviewed_at_utc", "review", required=True)
            if review["status"] not in REVIEW_STATES:
                _fail(f"review.status is {review['status']!r}")
            if len(review["record_sha256"]) != 64 or set(review["record_sha256"]) - set("0123456789abcdef"):
                _fail("review.record_sha256 is not a SHA-256")
        except ValueError as exc:                        # also JSONDecodeError and SceneRecordError
            raise PgStoreError(f"{stored_path(path)} line {number} is not a review ({exc}); "
                               "correct or delete that line, then repeat the command") from None
        key = (review["provider"], review["provider_scene_id"])
        if key not in newest or newest[key]["reviewed_at_utc"] <= review["reviewed_at_utc"]:
            newest[key] = review
    return newest


def _append_review(path: Path, review: dict) -> None:
    """Add one line, or leave the content as it was and raise ``OSError``."""
    line = json.dumps(review, ensure_ascii=False).encode("utf-8") + b"\n"
    with path.open("ab+", buffering=0) as file:
        fcntl.flock(file, fcntl.LOCK_EX)                 # until it is closed: the size below is ours to go back to
        size = file.seek(0, os.SEEK_END)
        if size:
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b"\n":                    # an editor took it off
                line = b"\n" + line
        try:
            if file.write(line) != len(line):
                raise OSError("only a part of the line was written")
            os.fsync(file.fileno())
        except BaseException:
            file.truncate(size)
            raise


def _take_review_from_file(store: PgStore, scene_id: int, scene: dict, reviews_file: Path) -> str | None:
    """Give a scene that was just written its newest review in the reviews file.

    Returns ``file`` when that changed something, ``database`` when only the database has the review
    it shows, and None when the two agree. The scene is locked here and ``review_scene`` writes the
    file while it holds that lock, so a review that is committed is in the file by now.
    """
    from psycopg.rows import dict_row

    review = read_reviews(reviews_file).get((scene["provider"], scene["provider_scene_id"]))
    with store.db.cursor(row_factory=dict_row) as cur:
        before = cur.execute(f"SELECT {_REVIEW_COLUMNS} FROM cei.scene WHERE scene_id = %s", (scene_id,)).fetchone()
        stored_at = before["manual_reviewed_at_utc"]
        if review is None or (stored_at is not None and stored_at > review["reviewed_at_utc"]):
            return None if stored_at is None else "database"
        # The scene as it was right after that review, and then the rule for the record that is loaded now.
        cur.execute("UPDATE cei.scene SET record_sha256 = %(record_sha256)s, manual_review_status = %(status)s,"
                    " manual_review_note = %(note)s, manual_reviewed_at_utc = %(reviewed_at_utc)s"
                    " WHERE scene_id = %(scene_id)s", {**review, "scene_id": scene_id})
        after = cur.execute(
            "UPDATE cei.scene SET record_sha256 = %(record_sha256)s, "
            + ", ".join(f"{column} = {rule}" for column, rule in _REVIEW_RULE.items())
            + f" WHERE scene_id = %(scene_id)s RETURNING {_REVIEW_COLUMNS}",
            {**{c: scene[c] for c in ("record_sha256", *_REVIEW_RULE)}, "scene_id": scene_id}).fetchone()
    return None if after == before else "file"


def write_scene(store: PgStore, parsed: ParsedScene, run_id: str) -> int:
    """Insert or replace one scene and its child rows inside the caller's transaction.

    The scene row is updated in place when ``(provider, provider_scene_id)`` exists, so its
    ``scene_id`` is stable across reloads; child rows are deleted and written again.
    """
    row = {**parsed.scene, "load_run_id": run_id}
    values = {c: _adapt(v) for c, v in row.items()}
    assignments = ", ".join(f"{c} = {_REVIEW_RULE.get(c, f'%({c})s')}" for c in row
                            if c not in ("provider", "provider_scene_id")) + ", loaded_at_utc = clock_timestamp()"
    with store.db.cursor() as cur:
        cur.execute(f"UPDATE cei.scene SET {assignments} WHERE provider = %(provider)s"
                    " AND provider_scene_id = %(provider_scene_id)s RETURNING scene_id", values)
        found = cur.fetchone()
        if found is None:
            cur.execute(f"INSERT INTO cei.scene ({', '.join(row)}) VALUES ({', '.join(f'%({c})s' for c in row)}) "
                        f"ON CONFLICT (provider, provider_scene_id) DO UPDATE SET {assignments} RETURNING scene_id",
                        values)
            found = cur.fetchone()
        scene_id = found[0]
        for table in ("scene_check", "scene_feature", "scene_condition", "scene_tide_change"):
            cur.execute(f"DELETE FROM cei.{table} WHERE scene_id = %s", (scene_id,))
        store.ensure_stations(parsed.stations, data_origin=row["data_origin"])
        for name, passed in parsed.checks.items():
            _insert(cur, "scene_check", {"scene_id": scene_id, "check_name": name, "passed": passed})
        _insert(cur, "scene_feature", {"scene_id": scene_id, **parsed.feature})
        for condition in parsed.conditions:
            _insert(cur, "scene_condition", {"scene_id": scene_id, **condition})
        for change in parsed.tide_changes:
            _insert(cur, "scene_tide_change", {"scene_id": scene_id, **change})
        # Check the deferred station keys now, inside this record's transaction.
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    return scene_id


def review_scene(store: PgStore, provider: str, provider_scene_id: str, status: str | None,
                 note: str | None = None, *, reviews_file: Path | None = None) -> tuple[dict, dict]:
    """Record a person's review of the stored scene. Returns the review columns before and after.

    ``accepted`` and ``rejected`` need a note; ``pending`` takes a review back. The time is stored,
    the person is not.

    The review goes to the file (``REVIEWS_FILE`` unless another is given) first and is then committed. If
    the file cannot be written, both stay as they were; if the commit fails, the next load takes the review
    from the file.
    """
    import psycopg
    from psycopg.rows import dict_row

    reviews_file = reviews_file or REVIEWS_FILE
    shown = stored_path(reviews_file)
    if status not in REVIEW_STATES:
        raise PgStoreError("--status must be accepted, rejected or pending")
    note = (note or "").strip() or None
    if note is None and status != "pending":
        raise PgStoreError(f"--note is required with --status {status}: say what you saw in the image")
    require_review_time(store.db)
    name = f"{provider}/{provider_scene_id}"
    stored = (f"SELECT {_REVIEW_COLUMNS}, record_path, record_sha256, loaded_at_utc FROM cei.scene"
              " WHERE provider = %s AND provider_scene_id = %s")
    try:
        with store.db.cursor(row_factory=dict_row) as cur:
            at_start = cur.execute(stored, (provider, provider_scene_id)).fetchone()
            before = cur.execute(stored + " FOR UPDATE", (provider, provider_scene_id)).fetchone()   # may wait
            if at_start is None or before is None:
                raise PgStoreError(f"no scene {name} in this database")
            _require_the_record_that_was_seen(name, at_start, before)
            last = read_reviews(reviews_file).get((provider, provider_scene_id))
            after = cur.execute(
                "UPDATE cei.scene SET manual_review_status = %s, manual_review_note = %s, manual_reviewed_at_utc = "
                f"clock_timestamp() WHERE provider = %s AND provider_scene_id = %s RETURNING {_REVIEW_COLUMNS},"
                " record_sha256, loaded_at_utc", (status, note, provider, provider_scene_id)).fetchone()
        now = after["manual_reviewed_at_utc"]
        # Only the date in the file matters: a load takes the newest line, and this review replaces the stored one.
        if last is not None and last["reviewed_at_utc"] >= now:
            raise PgStoreError(f"the last review of {name} in {shown} is dated {iso_z(last['reviewed_at_utc'])} and it "
                               f"is {iso_z(now)} now, so it would count over this one: correct that date, or the clock "
                               "of this computer, then repeat the review")
        try:
            _append_review(reviews_file, {
                "provider": provider, "provider_scene_id": provider_scene_id, "record_sha256": after["record_sha256"],
                "status": status, "note": note, "reviewed_at_utc": iso_z(now)})
        except OSError as exc:
            raise PgStoreError(f"cannot write {shown} ({type(exc).__name__}): "
                               "the review is not recorded in the database either; repeat it when that works") from None
    except BaseException:
        store.db.rollback()
        raise
    try:
        store.commit()
    except psycopg.Error as exc:
        raise PgStoreError(f"the review is in {shown}, but the database did not confirm it "
                           f"({type(exc).__name__}): run load-scenes to bring it in") from None
    return before, after


def _require_the_record_that_was_seen(name: str, at_start: dict, now: dict) -> None:
    """A person reviews the files on disk. Refuse when the stored record is known to be another one."""
    if now["record_sha256"] is None:
        raise PgStoreError(f"{name} has no record file, so there is nothing to review")
    if now["record_sha256"] != at_start["record_sha256"]:
        raise PgStoreError(f"a changed record of {name} was loaded again while this command waited: "
                           "look at the preview again, then repeat the review")
    file = REPO_ROOT / now["record_path"]
    if file.is_file() and hashlib.sha256(file.read_bytes()).hexdigest() != now["record_sha256"]:
        raise PgStoreError(f"{now['record_path']} is not the record that is in the database: "
                           "run load-scenes first, then repeat the review")


def _database_reason(exc) -> str:
    diag = getattr(exc, "diag", None)
    message = getattr(diag, "message_primary", None) or type(exc).__name__
    constraint = getattr(diag, "constraint_name", None)
    return redact_text(f"refused by the database: {message}"
                       + (f" (constraint {constraint})" if constraint and constraint not in message else ""))


def load_scene_records(paths: Iterable[str | Path] | str | Path, store_or_conn, *,
                       repo_root: str | Path = REPO_ROOT, reviews_file: Path | None = None) -> SceneLoadReport:
    """Load every ``first_scene_record.json`` under ``paths`` and return a report.

    ``paths`` is a directory, a record file, or a list of either. ``store_or_conn`` is a
    :class:`PgStore` or an open psycopg connection (not autocommit). The loader commits:
    once for the run row, once per record, once to finish the run.

    The run is recorded ``succeeded`` when every record loaded and ``failed`` (with the
    rejected paths and reasons in ``ingest_run.error``) when any was rejected; records that
    loaded stay loaded either way.
    """
    import psycopg

    store = store_or_conn if isinstance(store_or_conn, PgStore) else PgStore(conn=store_or_conn)
    require_review_time(store.db)
    reviews_file = reviews_file or REVIEWS_FILE
    read_reviews(reviews_file)                           # a line that cannot be read stops the load before it starts
    repo_root = Path(repo_root)
    files = find_record_files(paths)
    report = SceneLoadReport(run_id=None, status="running", files_read=len(files))

    parsed: list[tuple[Path, str, ParsedScene]] = []
    seen: dict[tuple[str, str], str] = {}
    for path in files:
        shown = stored_path(path, repo_root)
        try:
            item = read_record_file(path, repo_root)
        except SceneRecordError as exc:
            report.rejected.append(RejectedRecord(shown, redact_text(str(exc))))
            continue
        key = (item.scene["provider"], item.scene["provider_scene_id"])
        if key in seen:
            report.rejected.append(RejectedRecord(
                shown, f"second record for scene {key[1]} in this load (first: {seen[key]}); "
                       "one scene has one record"))
            continue
        seen[key] = shown
        parsed.append((path, shown, item))

    days = [item.scene["acquired_utc"].date() for _, _, item in parsed]
    today = datetime.now(timezone.utc).date()
    window: tuple[date, date] = (min(days), max(days)) if days else (today, today)
    # A run is labeled synthetic only when everything it writes is synthetic.
    origins = {item.scene["data_origin"] for _, _, item in parsed}
    run_store = store if origins != {"synthetic"} or store.data_origin == "synthetic" else \
        PgStore(conn=store.db, data_origin="synthetic")
    store.db.rollback()
    run_id = report.run_id = run_store.start_run(SCENE_SOURCE_ID, SCENE_LOAD_MODE, *window)
    try:
        for _, shown, item in parsed:
            try:
                with store.db.transaction():
                    scene_id = write_scene(store, item, run_id)
                    review_from = _take_review_from_file(store, scene_id, item.scene, reviews_file)
            except psycopg.Error as exc:
                report.rejected.append(RejectedRecord(shown, _database_reason(exc)))
                continue
            report.loaded.append(LoadedScene(
                path=shown, provider=item.scene["provider"], provider_scene_id=item.scene["provider_scene_id"],
                scene_id=scene_id, data_origin=item.scene["data_origin"],
                record_sha256=item.scene["record_sha256"], conditions=len(item.conditions),
                conditions_matched=sum(c["matched"] for c in item.conditions),
                tide_changes=len(item.tide_changes), checks=len(item.checks)))
            if review_from is not None:
                (report.reviews_from_file if review_from == "file" else report.reviews_not_in_file).append(
                    item.scene["provider_scene_id"])
        report.reviews_outdated = [r[0] for r in store.db.execute(
            "SELECT provider_scene_id FROM cei.scene WHERE scene_id = ANY(%s) AND manual_review_status = 'pending'"
            " AND starts_with(manual_review_note, %s) ORDER BY 1", ([s.scene_id for s in report.loaded], REVIEW_OUTDATED))]
        stored = set(store.db.execute("SELECT provider, provider_scene_id FROM cei.scene").fetchall())
        report.reviews_without_scene = ["/".join(key) for key in sorted(read_reviews(reviews_file)) if key not in stored]
    except BaseException as exc:
        store.db.rollback()
        report.status = "failed"
        store.finish_run(run_id, "failed", report.files_read, len(report.loaded), f"{type(exc).__name__}: {exc}")
        raise
    report.status = "succeeded" if report.ok else "failed"
    error = None if report.ok else (
        f"{len(report.rejected)} of {report.files_read} record(s) rejected: "
        + "; ".join(f"{r.path}: {r.reason}" for r in report.rejected))
    store.finish_run(run_id, report.status, report.files_read, len(report.loaded), error)
    return report
