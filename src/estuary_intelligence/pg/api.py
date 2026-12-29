"""Read-only JSON API over the query module (FR-21 ... FR-26) and a page to browse it, standard library only.

    python -m estuary_intelligence.pg.api                      # http://127.0.0.1:8765
    python -m estuary_intelligence.pg.api --port 9000
    open http://127.0.0.1:8765/app in a browser                # the page

``create_app()`` returns a plain WSGI callable, so tests call it directly without a socket.
The connection string comes from ``CEI_DATABASE_URL`` (or the ``database_url`` argument) and
is never printed, logged or returned. Every request opens its own READ ONLY connection.

Endpoints (GET and HEAD only; anything else is 405):

    /                      OpenAPI 3 description (same as /openapi.json)
    /openapi.json
    /health
    /sources
    /scenes
    /scenes/{provider}/{provider_scene_id}
    /stations
    /variables
    /runs
    /series
    /observations
    /dungeness-tows
    /app                   HTML page that reads the routes above (explorer_template.html)
    /app/dashboard         the dashboard already built under --pages-dir
    /app/plume             the satellite image page already built under --pages-dir
    /app/scene-preview     PNG: the water index map of one stored scene, from --scenes-dir
    /app/scene-mask        PNG: the quality mask of the same scene

Errors are JSON: ``{"error": {"code", "message"[, "parameter"]}}``. Scene features are
unvalidated reflectance proxies and are labelled so in every response.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
from typing import NamedTuple
from urllib.parse import parse_qsl

from . import DATABASE_URL_ENV
from . import query
from .query import QueryConnectionError, QueryParameterError
from .scenes import REVIEW_OUTDATED
from ..ingest.dashboard import BAD_FLAGS

API_VERSION = "1.3.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
ALLOWED_METHODS = "GET, HEAD"
JSON_TYPE = "application/json; charset=utf-8"
HTML_TYPE = "text/html; charset=utf-8"
PNG_TYPE = "image/png"
EXPLORER_TEMPLATE = Path(__file__).with_name("explorer_template.html")
BAD_FLAGS_MARKER = "__BAD_FLAGS__"       # replaced by the dashboard's list, so the two pages mark the same readings
REVIEW_OUTDATED_MARKER = "__REVIEW_OUTDATED__"      # replaced by the words that load-scenes puts before an earlier review
BUILT_PAGES_MARKER = b"__BUILT_PAGES__"               # replaced by the links to the two pages, for each request
DEFAULT_PAGES_DIR = Path("outputs")
DEFAULT_SCENES_DIR = Path("results/first_scenes")

_STATUS = {200: "200 OK", 400: "400 Bad Request", 404: "404 Not Found", 405: "405 Method Not Allowed",
           500: "500 Internal Server Error", 503: "503 Service Unavailable"}


class ApiConfigError(RuntimeError):
    """Configuration problem; names the environment variable, never its value."""


# --------------------------------------------------------------------------- parameter tables
# (name, kind, description). ``kind`` selects the parser and the OpenAPI type. These tables are
# the single source for both request parsing and the OpenAPI document.

_INCLUDE_SYNTHETIC = ("include_synthetic", "boolean",
                      "Also return rows with data_origin = synthetic (default false).")

SCENE_PARAMETERS = (
    ("start", "datetime", "Earliest acquisition instant, inclusive. ISO-8601 date or UTC timestamp."),
    ("end", "datetime", "End of the window, exclusive. A date-only value includes that whole UTC day."),
    ("provider", ("enum", query.PROVIDERS), "Imagery provider."),
    ("usable", "boolean", "Value of usable_by_automated_criteria (automated minimums only; not a review)."),
    ("manual_review_status", ("enum", query.MANUAL_REVIEW_STATUSES), "Manual review state."),
    ("season", ("enum", query.SEASONS),
     "Meteorological season of the local (America/Los_Angeles) acquisition date; a calendar convention."),
    ("tide_direction", ("enum", query.TIDE_DIRECTIONS),
     "Recorded water-level change before the overpass at the station of the water-level condition "
     "(or at tide_station_id)."),
    ("tide_station_id", "string", "Station whose recorded tide change tide_direction is tested against."),
    ("water_level_min", "number", "Matched water level at or above this value, m."),
    ("water_level_max", "number", "Matched water level at or below this value, m."),
    ("discharge_tidally_filtered_min", "number", "Matched tidally filtered discharge at or above this value, m3/s."),
    ("discharge_tidally_filtered_max", "number", "Matched tidally filtered discharge at or below this value, m3/s."),
    ("discharge_min", "number", "Matched instantaneous discharge at or above this value, m3/s."),
    ("discharge_max", "number", "Matched instantaneous discharge at or below this value, m3/s."),
    ("wind_speed_min", "number", "Matched wind speed at or above this value, m/s."),
    ("wind_speed_max", "number", "Matched wind speed at or below this value, m/s."),
    ("max_cloud_cover_fraction", "number", "Catalog cloud cover at or below this 0-1 fraction."),
    _INCLUDE_SYNTHETIC,
    ("limit", "integer", f"Page size, 1 to {query.MAX_LIMIT} (default {query.DEFAULT_LIMIT}). Larger values are refused."),
    ("offset", "integer", f"Number of matches to skip, 0 to {query.MAX_OFFSET} (default 0)."),
)
SCENE_DETAIL_PARAMETERS = (_INCLUDE_SYNTHETIC,)
SOURCE_PARAMETERS = (_INCLUDE_SYNTHETIC,)
STATION_PARAMETERS = (
    ("source_id", "string", "Only stations of this ingestion source."),
    _INCLUDE_SYNTHETIC,
    ("limit", "integer", f"Page size, 1 to {query.MAX_LIMIT} (default {query.MAX_LIMIT})."),
    ("offset", "integer", f"Number of rows to skip, 0 to {query.MAX_OFFSET} (default 0)."),
)
RUN_PARAMETERS = (
    ("run_id", "string", "Only this run; the run_id of an observation."),
    ("source_id", "string", "Only runs of this ingestion source."),
    ("status", ("enum", query.RUN_STATUSES), "Only runs in this state."),
    _INCLUDE_SYNTHETIC,
    ("limit", "integer", f"Page size, 1 to {query.MAX_LIMIT} (default {query.DEFAULT_LIMIT})."),
    ("offset", "integer", f"Number of runs to skip, 0 to {query.MAX_OFFSET} (default 0)."),
)
RAW_FILE_PARAMETERS = (
    ("sha256", "string", "SHA-256 of the file; the raw_sha256 of an observation. Required unless run_id is given."),
    ("run_id", "string", "Only files of this ingest run. Required unless sha256 is given."),
    _INCLUDE_SYNTHETIC,
    ("limit", "integer", f"Page size, 1 to {query.MAX_LIMIT} (default {query.DEFAULT_LIMIT})."),
    ("offset", "integer", f"Number of files to skip, 0 to {query.MAX_OFFSET} (default 0)."),
)
SERIES_PARAMETERS = (
    ("station_id", "string", "Station identifier (required)."),
    ("variable", "string", "Only this variable; a name from /variables."),
    _INCLUDE_SYNTHETIC,
)
OBSERVATION_PARAMETERS = (
    ("station_id", "string", "Station identifier (required)."),
    ("variable", "string", "Variable name from /variables (required)."),
    ("start", "datetime", "Start of the window, inclusive (required)."),
    ("end", "datetime", f"End of the window, exclusive (required). At most {query.MAX_OBSERVATION_WINDOW_DAYS} "
                        "days after start; a date-only value includes that whole UTC day."),
    ("source_id", "string", "Only observations of this ingestion source."),
    ("dataset", "string", "Only this dataset (see /series)."),
    ("depth_min", "number", "Smallest depth, inclusive: metres, positive down. An unknown depth never matches."),
    ("depth_max", "number", "Largest depth, inclusive: metres, positive down. An unknown depth never matches."),
    _INCLUDE_SYNTHETIC,
    ("limit", "integer", f"Page size, 1 to {query.MAX_OBSERVATION_LIMIT} (default {query.DEFAULT_OBSERVATION_LIMIT})."),
    ("offset", "integer", f"Number of rows to skip, 0 to {query.MAX_OFFSET} (default 0)."),
)
TOW_PARAMETERS = (
    ("year", "integer", "Calendar year of tow_date."),
    ("min_lon", "number", "Western edge of the box, inclusive, decimal degrees (negative west)."),
    ("min_lat", "number", "Southern edge of the box, inclusive, decimal degrees."),
    ("max_lon", "number", "Eastern edge of the box, inclusive, decimal degrees (negative west)."),
    ("max_lat", "number", "Northern edge of the box, inclusive, decimal degrees."),
    _INCLUDE_SYNTHETIC,
    ("limit", "integer", f"Page size, 1 to {query.MAX_LIMIT} (default {query.MAX_LIMIT})."),
    ("offset", "integer", f"Number of tows to skip, 0 to {query.MAX_OFFSET} (default 0)."),
)
PICTURE_PARAMETERS = (
    ("provider", ("enum", query.PROVIDERS), "Provider of the scene (required)."),
    ("provider_scene_id", "string", "Scene identifier, as /scenes returns it (required)."),
    _INCLUDE_SYNTHETIC,
)
_REQUIRED = {"/series": ("station_id",), "/observations": ("station_id", "variable", "start", "end"),
             "/app/scene-preview": ("provider", "provider_scene_id"), "/app/scene-mask": ("provider", "provider_scene_id")}

# Routed path templates. test_api_contract asserts that this tuple and the OpenAPI paths agree.
PAGE_ROUTES = ("/app", "/app/dashboard", "/app/plume")          # HTML
PICTURE_ROUTES = ("/app/scene-preview", "/app/scene-mask")      # PNG; every other route answers JSON
ROUTES = ("/", "/openapi.json", "/health", "/sources", "/scenes", "/scenes/{provider}/{provider_scene_id}",
          "/stations", "/variables", "/series", "/observations", "/dungeness-tows", "/runs", "/raw-files", *PAGE_ROUTES,
          *PICTURE_ROUTES)


def _parse_value(name: str, kind, text: str):
    if kind == "boolean":
        lowered = text.strip().lower()
        if lowered in ("true", "1"):
            return True
        if lowered in ("false", "0"):
            return False
        raise QueryParameterError(name, "expected true or false")
    if kind == "integer":
        try:
            return int(text.strip(), 10)
        except ValueError:
            raise QueryParameterError(name, "expected a whole number") from None
    if kind == "number":
        try:
            number = float(text.strip())
        except ValueError:
            raise QueryParameterError(name, "expected a number") from None
        if not math.isfinite(number):
            raise QueryParameterError(name, "expected a finite number")
        return number
    return text          # datetime, string and enum values are validated by the query module


def _parse_query(environ, table) -> dict:
    """Query string -> keyword arguments. Unknown, repeated and malformed parameters are 400s."""
    kinds = {name: kind for name, kind, _ in table}
    try:
        pairs = parse_qsl(environ.get("QUERY_STRING", ""), keep_blank_values=True,
                          strict_parsing=False, encoding="utf-8", errors="strict")
    except (UnicodeDecodeError, ValueError):
        raise QueryParameterError("query", "is not valid UTF-8 percent-encoding") from None
    values = {}
    for name, text in pairs:
        if name not in kinds:
            shown = name if name.isidentifier() and len(name) <= 64 else "query"
            raise QueryParameterError(shown, "is not a parameter of this endpoint")
        if name in values:
            raise QueryParameterError(name, "was given more than once")
        if text == "":
            raise QueryParameterError(name, "has no value")
        values[name] = _parse_value(name, kinds[name], text)
    return values


# --------------------------------------------------------------------------- OpenAPI

def _schema_for(kind) -> dict:
    if isinstance(kind, tuple):
        return {"type": "string", "enum": list(kind[1])}
    if kind == "datetime":
        return {"type": "string", "description": "YYYY-MM-DD or ISO-8601 UTC timestamp, e.g. 2026-07-01T19:00:00Z"}
    return {"type": kind}


def _parameters(table, path: str) -> list[dict]:
    required = _REQUIRED.get(path, ())
    return [{"name": name, "in": "query", "required": name in required, "description": text,
             "schema": _schema_for(kind)} for name, kind, text in table]


def openapi_document() -> dict:
    """Hand-maintained OpenAPI 3.0 description of exactly the routed endpoints."""
    error = {"description": "Error", "content": {"application/json": {
        "schema": {"$ref": "#/components/schemas/Error"}}}}

    def ok(description: str, schema: str) -> dict:
        return {"description": description, "content": {"application/json": {
            "schema": {"$ref": f"#/components/schemas/{schema}"}}}}

    def get(summary: str, table, path: str, schema: str, *, extra=(), codes=("400", "500", "503")) -> dict:
        responses = {"200": ok(summary, schema)}
        responses.update({code: error for code in codes})
        return {"get": {"summary": summary, "parameters": [*extra, *_parameters(table, path)],
                        "responses": responses}}

    def page_path(summary: str, codes: dict) -> dict:
        html = {"text/html": {"schema": {"type": "string"}}}
        return {"get": {"summary": summary, "parameters": [], "responses": {
            code: {"description": text, "content": html} for code, text in codes.items()}}}

    def picture_path(summary: str, path: str) -> dict:
        png = {"image/png": {"schema": {"type": "string", "format": "binary"}}}
        return {"get": {"summary": summary, "parameters": _parameters(PICTURE_PARAMETERS, path), "responses": {
            "200": {"description": "The picture", "content": png},
            "404": {**error, "description": "No such scene, or no picture is stored for it"},
            **{code: error for code in ("400", "500", "503")}}}}

    path_parameters = [
        {"name": "provider", "in": "path", "required": True,
         "schema": {"type": "string", "enum": list(query.PROVIDERS)}},
        {"name": "provider_scene_id", "in": "path", "required": True, "schema": {"type": "string"}},
    ]
    depth = {"type": "number", "nullable": True,
             "description": "Metres, positive down; null when the provider states no depth."}
    measure = {"type": "object", "required": ["value", "unit"], "properties": {
        "value": {"type": "number", "nullable": True}, "unit": {"type": "string"}}}
    condition = {"type": "object", "required": ["variable", "matched", "value", "unit", "station_id",
                                               "tolerance_minutes"], "properties": {
        "variable": {"type": "string"}, "matched": {"type": "boolean"},
        "value": {"type": "number", "nullable": True, "description": "Canonical unit; null when not matched."},
        "unit": {"type": "string"},
        "original_value": {"type": "number", "nullable": True}, "original_unit": {"type": "string", "nullable": True},
        "vertical_datum": {"type": "string", "nullable": True},
        "source_id": {"type": "string"}, "station_id": {"type": "string"}, "record_key": {"type": "string"},
        "matched_timestamp_utc": {"type": "string", "format": "date-time", "nullable": True},
        "offset_minutes": {"type": "number", "nullable": True}, "tolerance_minutes": {"type": "number"},
        "quality_flag": {"type": "string", "nullable": True}, "qualifier": {"type": "string", "nullable": True},
        "records_returned": {"type": "integer", "nullable": True},
        "non_null_records": {"type": "integer", "nullable": True},
        "error": {"type": "string", "nullable": True}}}
    scene = {"type": "object", "required": [
        "provider", "provider_scene_id", "acquired_utc", "season", "data_origin",
        "usable_by_automated_criteria", "failed_checks", "manual_review_status", "attribution",
        "scientific_caveat", "conditions", "tide_changes", "features"], "properties": {
        "provider": {"type": "string", "enum": list(query.PROVIDERS)},
        "provider_scene_id": {"type": "string"},
        "acquired_utc": {"type": "string", "format": "date-time"},
        "acquired_local_date": {"type": "string", "format": "date"},
        "local_time_zone": {"type": "string"},
        "season": {"type": "string", "enum": list(query.SEASONS)},
        "season_start_year": {"type": "integer"},
        "data_origin": {"type": "string", "enum": ["real", "synthetic"]},
        "record_mode": {"type": "string"}, "data_origin_note": {"type": "string", "nullable": True},
        "cloud_cover": {"type": "object", "description": "value is a 0-1 fraction; original_* as in the catalog."},
        "clear_fraction": {"$ref": "#/components/schemas/Measure"},
        "aoi_bbox": {"type": "object"},
        "usable_by_automated_criteria": {"type": "boolean", "nullable": True,
                                         "description": "Automated minimums only; a person must still review."},
        "failed_checks": {"type": "array", "items": {"type": "string"}},
        "checks_recorded": {"type": "integer"},
        "clear_water_fraction": {"$ref": "#/components/schemas/Measure"},
        "manual_review_status": {"type": "string", "enum": list(query.MANUAL_REVIEW_STATUSES)},
        "manual_review_note": {"type": "string", "nullable": True},
        "manual_reviewed_at_utc": {"type": "string", "format": "date-time", "nullable": True, "description":
                                   "When a person last set the status; null when nobody has. If the record changed "
                                   "after that, the status is pending and the note holds the earlier review."},
        "attribution": {"type": "string", "nullable": True},
        "scientific_caveat": {"type": "string", "nullable": True},
        "conditions_recorded": {"type": "integer"}, "conditions_matched": {"type": "integer"},
        "conditions": {"type": "array", "items": {"$ref": "#/components/schemas/Condition"}},
        "tide_changes": {"type": "array", "items": {"type": "object"}},
        "features": {"type": "object", "nullable": True, "description":
                     "Unvalidated reflectance proxies. validation_status is always 'unvalidated'; "
                     "values maps each stored column to {value, unit}.",
                     "properties": {"validation_status": {"type": "string", "enum": ["unvalidated"]},
                                    "note": {"type": "string"}, "feature_extent": {"type": "string"},
                                    "interpretation": {"type": "string", "nullable": True},
                                    "values": {"type": "object", "additionalProperties":
                                               {"$ref": "#/components/schemas/Measure"}},
                                    "band_count": {"type": "integer", "nullable": True, "description":
                                                   "Bands in the image. Single-scene response only."},
                                    "water_mask_mode": {"type": "string", "nullable": True, "description":
                                                        "How water pixels were chosen. Single-scene response only."},
                                    "quality_mask_rule": {"type": "string", "nullable": True, "description":
                                                          "Which pixels were left out, in words. Single-scene "
                                                          "response only."},
                                    "quality_mask": {"type": "object", "nullable": True, "description":
                                                     "Summary of the mask with its pixel counts. Single-scene "
                                                     "response only."},
                                    "features_csv_sha256": {"type": "string", "nullable": True, "description":
                                                            "SHA-256 of the feature file. Single-scene response only."}}},
        "checks": {"type": "array", "items": {"type": "object"}, "description": "Single-scene response only."},
        "usability_thresholds": {"type": "object", "description": "Single-scene response only."},
        "catalog": {"type": "object", "description": "Single-scene response only."},
        "aoi_geojson": {"type": "object", "description": "Single-scene response only."},
        "provenance": {"type": "object", "description": "Single-scene response only."}}}

    def page(item_ref: str) -> dict:
        return {"type": "object", "required": ["total", "limit", "offset", "items"], "properties": {
            "total": {"type": "integer"}, "limit": {"type": "integer"}, "offset": {"type": "integer"},
            "items": {"type": "array", "items": {"$ref": item_ref}}}}

    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Columbia Estuary Intelligence read API",
            "version": API_VERSION,
            "description": (
                "Read-only access to recorded satellite scenes and the station conditions matched to them. "
                "GET and HEAD only. Synthetic rows are excluded unless include_synthetic=true. "
                "Scene features are unvalidated reflectance proxies; nothing returned here is a finding."),
        },
        "paths": {
            "/": {"get": {"summary": "This OpenAPI document", "responses": {"200": ok("OpenAPI 3 document", "OpenApi")}}},
            "/openapi.json": {"get": {"summary": "This OpenAPI document",
                                      "responses": {"200": ok("OpenAPI 3 document", "OpenApi")}}},
            "/health": {"get": {"summary": "Database reachability and applied migration count", "parameters": [],
                                "responses": {"200": ok("Healthy", "Health"), "503": ok("Database unreachable", "Health")}}},
            "/sources": get("Ingestion sources with their row counts and newest reading", SOURCE_PARAMETERS, "/sources",
                            "SourceList"),
            "/scenes": get("Scenes with matched conditions, filtered and paged", SCENE_PARAMETERS, "/scenes", "ScenePage"),
            "/scenes/{provider}/{provider_scene_id}": get(
                "One scene with features, conditions, tide change and checks", SCENE_DETAIL_PARAMETERS,
                "/scenes/{provider}/{provider_scene_id}", "Scene", extra=path_parameters,
                codes=("400", "404", "500", "503")),
            "/stations": get("Stations", STATION_PARAMETERS, "/stations", "StationPage"),
            "/variables": get("Variable vocabulary with canonical units", (), "/variables", "VariableList",
                              codes=("400", "500", "503")),
            "/runs": get("Ingest runs, newest first", RUN_PARAMETERS, "/runs", "RunPage"),
            "/raw-files": get("Archived provider responses, newest first: by hash or by run", RAW_FILE_PARAMETERS,
                              "/raw-files", "RawFilePage"),
            "/series": get("Datasets and depths stored for one station, with their extent in time",
                           SERIES_PARAMETERS, "/series", "SeriesList"),
            "/observations": get("Stored observations for one station and variable in a time window",
                                 OBSERVATION_PARAMETERS, "/observations", "ObservationPage"),
            "/dungeness-tows": get("Bottom-trawl survey tows with their Dungeness crab catch, empty tows included",
                                   TOW_PARAMETERS, "/dungeness-tows", "TowPage"),
            "/app": page_path("HTML page to browse the database through these routes", {"200": "The page"}),
            "/app/dashboard": page_path("The dashboard page, if it has been built",
                                        {"200": "The page", "404": "Not built yet; says which command builds it"}),
            "/app/plume": page_path("The satellite image page, if it has been built",
                                    {"200": "The page", "404": "Not built yet; says which command builds it"}),
            "/app/scene-preview": picture_path("Map of the water index (NDWI) of one scene; not a photograph",
                                               "/app/scene-preview"),
            "/app/scene-mask": picture_path("Quality mask of one scene: pixels kept, and pixels left out",
                                            "/app/scene-mask"),
        },
        "components": {"schemas": {
            "Error": {"type": "object", "required": ["error"], "properties": {"error": {
                "type": "object", "required": ["code", "message"], "properties": {
                    "code": {"type": "string", "enum": ["invalid_parameter", "not_found", "method_not_allowed",
                                                        "internal_error", "database_unavailable"]},
                    "message": {"type": "string"},
                    "parameter": {"type": "string", "description": "Present for invalid_parameter."}}}}},
            "Measure": measure,
            "Condition": condition,
            "Scene": scene,
            "ScenePage": page("#/components/schemas/Scene"),
            "Source": {"type": "object", "properties": {
                "source_id": {"type": "string"}, "title": {"type": "string", "nullable": True},
                "stations": {"type": "integer"},
                "observations": {"type": "integer", "description": "Stored rows, missing values included."},
                "newest_reading_utc": {"type": "string", "format": "date-time", "nullable": True, "description":
                                       "Latest row that has a value and is not a prediction; a date label for a "
                                       "source that reports by day or week. Null when there is none."},
                "data_origin": {"type": "string"}}},
            "SourceList": {"type": "object", "properties": {
                "total": {"type": "integer"},
                "items": {"type": "array", "items": {"$ref": "#/components/schemas/Source"}}}},
            "Station": {"type": "object", "properties": {
                "source_id": {"type": "string"}, "station_id": {"type": "string"},
                "name": {"type": "string", "nullable": True},
                "latitude": {"type": "number", "nullable": True}, "longitude": {"type": "number", "nullable": True},
                "coordinate_unit": {"type": "string"}, "horizontal_datum": {"type": "string", "nullable": True},
                "metadata_status": {"type": "string"}, "data_origin": {"type": "string"}}},
            "StationPage": page("#/components/schemas/Station"),
            "Variable": {"type": "object", "properties": {
                "variable": {"type": "string"}, "canonical_unit": {"type": "string"},
                "plausible_min": {"type": "number", "nullable": True},
                "plausible_max": {"type": "number", "nullable": True}}},
            "VariableList": {"type": "object", "properties": {
                "total": {"type": "integer"},
                "items": {"type": "array", "items": {"$ref": "#/components/schemas/Variable"}}}},
            "Run": {"type": "object", "properties": {
                "run_id": {"type": "string"}, "source_id": {"type": "string"},
                "mode": {"type": "string", "description": "sqlite_copy: rows copied from the SQLite store, "
                                                          "not fetched from the provider by this run."},
                "status": {"type": "string", "enum": list(query.RUN_STATUSES)},
                "window_start": {"type": "string", "format": "date"}, "window_end": {"type": "string", "format": "date"},
                "started_at_utc": {"type": "string", "format": "date-time"},
                "finished_at_utc": {"type": "string", "format": "date-time", "nullable": True},
                "requests": {"type": "integer"},
                "observations": {"type": "integer", "description": "Rows written; for mode scene_load, scenes."},
                "error": {"type": "string", "nullable": True}, "schema_version": {"type": "string"},
                "data_origin": {"type": "string"}}},
            "RunPage": page("#/components/schemas/Run"),
            "RawFile": {"type": "object", "properties": {
                "sha256": {"type": "string"}, "source_id": {"type": "string"}, "dataset": {"type": "string"},
                "station_id": {"type": "string", "nullable": True},
                "request_url": {"type": "string", "description": "Address that was asked; a key in it is replaced."},
                "request_params": {"type": "object", "nullable": True, "description":
                                   "Parameters sent with the address; the value of a key is replaced."},
                "http_status": {"type": "integer"},
                "retrieved_at_utc": {"type": "string", "format": "date-time"}, "bytes": {"type": "integer"},
                "observations": {"type": "integer", "description": "Rows read from this response."},
                "note": {"type": "string", "nullable": True},
                "run_id": {"type": "string", "description": "The ingest run that stored this record; see /runs."},
                "data_origin": {"type": "string", "description": "That of the run."}}},
            "RawFilePage": page("#/components/schemas/RawFile"),
            "Observation": {"type": "object", "properties": {
                "timestamp_utc": {"type": "string", "format": "date-time"},
                "time_basis": {"type": "string", "description": "Only instant_utc rows are instants."},
                "value": {"type": "number", "nullable": True}, "unit": {"type": "string"},
                "original_value": {"type": "string", "nullable": True},
                "original_unit": {"type": "string", "nullable": True},
                "aggregation": {"type": "string"}, "dataset": {"type": "string"}, "source_id": {"type": "string"},
                "vertical_datum": {"type": "string", "nullable": True},
                "depth_m": depth,
                "quality_flag": {"type": "string", "nullable": True}, "qualifier": {"type": "string", "nullable": True},
                "screen_flag": {"type": "string"}, "data_origin": {"type": "string"},
                "run_id": {"type": "string", "description": "The ingest run that stored this row; see /runs."},
                "raw_sha256": {"type": "string", "nullable": True, "description":
                               "SHA-256 of the archived provider response the value was read from; see /raw-files."},
                "ingested_at_utc": {"type": "string", "format": "date-time"}}},
            "Series": {"type": "object", "properties": {
                "source_id": {"type": "string"}, "dataset": {"type": "string"},
                "variable": {"type": "string"}, "unit": {"type": "string"}, "aggregation": {"type": "string"},
                "time_basis": {"type": "string", "description": "Only instant_utc rows are instants."},
                "depth_m": depth,
                "observations": {"type": "integer", "description": "Stored rows, missing values included."},
                "first_timestamp_utc": {"type": "string", "format": "date-time"},
                "last_timestamp_utc": {"type": "string", "format": "date-time"},
                "data_origin": {"type": "string"}}},
            "SeriesList": {"type": "object", "properties": {
                "station_id": {"type": "string"}, "total": {"type": "integer"},
                "items": {"type": "array", "items": {"$ref": "#/components/schemas/Series"}}}},
            "Tow": {"type": "object", "properties": {
                "trawl_id": {"type": "string"},
                "tow_date": {"type": "string", "format": "date", "description": "Local date of the tow, not an instant."},
                "latitude": {"type": "number", "nullable": True}, "longitude": {"type": "number", "nullable": True},
                "depth_m": {**depth, "description": "Bottom depth of the tow in metres; null when unknown."},
                "performance": {"type": "string", "nullable": True, "description": "The survey's own rating of the tow."},
                "catch_status": {"type": "string", "enum": list(query.CATCH_STATUSES), "description":
                                 "caught: a catch is recorded. zero_inferred: none is, and the catches of that day "
                                 "were fetched. unknown: they are not known to be stored; unknown is not zero."},
                **{name: {"type": "number", "nullable": True, "description": "As recorded; null when no catch is."}
                   for name in ("crab_count", "crab_weight_kg", "crab_cpue_kg_per_ha")},
                **{name: {"type": "number", "nullable": True, "description":
                          "0 for zero_inferred, null for unknown. Average this one, over its non-null rows."}
                   for name in ("crab_count_filled", "crab_weight_kg_filled", "crab_cpue_kg_per_ha_filled")},
                "data_origin": {"type": "string"}}},
            "TowPage": {"type": "object", "required": ["total", "limit", "offset", "tows_by_catch_status", "note",
                                                       "items"], "properties": {
                "total": {"type": "integer"}, "limit": {"type": "integer"}, "offset": {"type": "integer"},
                "tows_by_catch_status": {"type": "object", "additionalProperties": {"type": "integer"},
                                         "description": "Counts over every match, not the page."},
                "units": {"type": "object", "additionalProperties": {"type": "string"}},
                "note": {"type": "string", "description": "How to average, and why unknown is not zero."},
                "items": {"type": "array", "items": {"$ref": "#/components/schemas/Tow"}}}},
            "ObservationPage": {"type": "object", "properties": {
                "station_id": {"type": "string"}, "variable": {"type": "string"}, "unit": {"type": "string"},
                "start": {"type": "string", "format": "date-time"}, "end": {"type": "string", "format": "date-time"},
                "total": {"type": "integer"}, "limit": {"type": "integer"}, "offset": {"type": "integer"},
                "items": {"type": "array", "items": {"$ref": "#/components/schemas/Observation"}}}},
            "Health": {"type": "object", "properties": {
                "status": {"type": "string", "enum": ["ok", "unavailable"]},
                "api_version": {"type": "string"}, "read_only": {"type": "boolean"},
                "database": {"type": "object", "properties": {
                    "reachable": {"type": "boolean"}, "migrations_applied": {"type": "integer", "nullable": True},
                    "latest_migration": {"type": "string", "nullable": True}}}}},
            "OpenApi": {"type": "object"},
        }},
    }


# --------------------------------------------------------------------------- HTML pages and scene pictures

# Route -> (name in the header of /app, file under the pages folder, command that writes it, what else to know). A request
# only ever picks a key. The commands use the Python that scripts/cei sets up: outside it there may be none, and not this
# package.
_BUILT_PAGES = {
    "/app/dashboard": ("Dashboard", "dashboard/index.html", ".venv/bin/python -m estuary_intelligence.ingest dashboard",
                       ("It is made from the station readings. If there are none on this computer yet, run "
                        "<code>scripts/cei sample</code> and then <code>scripts/cei start</code>, which also builds "
                        "this page.")),
    "/app/plume": ("Satellite images", "plume/index.html", ".venv/bin/python -m estuary_intelligence.plume_view",
                   "It reads public satellite images over the internet, which can take a quarter of an hour."),
}
# Route -> file name in the folder of one scene record.
_PICTURES = {"/app/scene-preview": "scene_preview.png", "/app/scene-mask": "quality_mask.png"}
_FOLDER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")         # one plain name: no separator, no leading dot
_POLICY = "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
_NOT_BUILT = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Page not built yet</title>
<style>body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 40rem; margin: 3rem auto; padding: 0 1rem; }}</style>
</head>
<body>
<h1>This page has not been built yet</h1>
<p>Run this command in the project folder, then reload:</p>
<pre>{command}</pre>
<p>{more}</p>
<p><a href="/app">Back to the database explorer</a></p>
</body>
</html>
"""


class _Page(NamedTuple):
    body: bytes
    policy: str
    content_type: str = HTML_TYPE


def _own_code_only(html: str) -> _Page:
    """The page with a policy that names its inline script and style by hash, so no other code runs."""
    def sources(tag: str) -> str:
        blocks = re.findall(rf"<{tag}>(.*?)</{tag}>", html, re.DOTALL)
        return " ".join("'sha256-" + base64.b64encode(hashlib.sha256(b.encode("utf-8")).digest()).decode("ascii") + "'"
                        for b in blocks) or "'none'"

    return _Page(html.encode("utf-8"), _POLICY + f"script-src {sources('script')}; style-src {sources('style')}; "
                                                 "connect-src 'self'; img-src 'self' data:")      # data: is its empty icon


def _built_page(route: str, pages_dir: Path):
    """``(status, page)`` for one of the two pages that other commands write."""
    _, name, command, more = _BUILT_PAGES[route]
    try:
        html = (pages_dir / name).read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return 404, _own_code_only(_NOT_BUILT.format(command=command, more=more))
    # On disk the two pages link to each other's file; here each has a route instead.
    for other, (_, file, *_) in _BUILT_PAGES.items():
        html = html.replace(f'href="../{file}"'.encode(), f'href="{other}"'.encode())
    # They hold their data and pictures themselves and use style attributes, which a hash cannot name.
    policy = _POLICY + "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:"
    if route == "/app/plume":                        # it asks GET /scenes which images a person reviewed
        policy += "; connect-src 'self'"
    return 200, _Page(html, policy)


def _built_page_links(pages_dir: Path) -> str:
    """For the header of ``/app``: a link to each of the two pages that is there, and for the others how to build them."""
    return " ".join(
        f'<a href="{route}">{label}</a>' if (pages_dir / name).is_file() else
        f"<details><summary>{label}: not built yet</summary><p>Run <code>{command}</code> in the project folder, then reload. "
        f"{more}</p></details>"
        for route, (label, name, command, more) in _BUILT_PAGES.items())


def _picture(route: str, scene: dict | None, scenes_dir: Path):
    """``(status, picture)`` of a scene that was found in the database. Its stored id names the folder."""
    if scene is None:
        return _error(404, "not_found", _NO_SCENE)
    folder = scene["provider_scene_id"]
    try:
        if _FOLDER_NAME.fullmatch(folder):
            return 200, _Page((scenes_dir / folder / _PICTURES[route]).read_bytes(), "default-src 'none'", PNG_TYPE)
    except (FileNotFoundError, NotADirectoryError):
        pass
    return _error(404, "not_found", "There is no picture for this scene in the scenes folder.")


# --------------------------------------------------------------------------- application

_NO_SCENE = "No such scene. Synthetic scenes need include_synthetic=true."


def _encode(body: dict) -> bytes:
    return json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _error(status: int, code: str, message: str, parameter: str | None = None):
    body = {"code": code, "message": message}
    if parameter is not None:
        body["parameter"] = parameter
    return status, {"error": body}


def _match(path: str):
    """Return ``(route template, path arguments)`` or ``(None, {})``."""
    if path in ROUTES and "{" not in path:
        return path, {}
    parts = path.split("/")
    if len(parts) == 4 and parts[0] == "" and parts[1] == "scenes" and parts[2] and parts[3]:
        return "/scenes/{provider}/{provider_scene_id}", {"provider": parts[2], "provider_scene_id": parts[3]}
    return None, {}


def create_app(database_url: str | None = None, pages_dir: str | Path = DEFAULT_PAGES_DIR,
               scenes_dir: str | Path = DEFAULT_SCENES_DIR):
    """Build the WSGI application. ``pages_dir`` holds the two pages that other commands build,
    ``scenes_dir`` one folder of record and pictures per scene.

    ``database_url`` defaults to the ``CEI_DATABASE_URL`` environment variable. If neither is
    set, :class:`ApiConfigError` names the variable. The URL is held in a closure and never
    appears in a response, a log line or an exception message.
    """
    url = database_url or os.environ.get(DATABASE_URL_ENV, "")
    if not url:
        raise ApiConfigError(f"no database URL: set the {DATABASE_URL_ENV} environment variable")
    explorer = _own_code_only(EXPLORER_TEMPLATE.read_text(encoding="utf-8")
                              .replace(BAD_FLAGS_MARKER, json.dumps(BAD_FLAGS))
                              .replace(REVIEW_OUTDATED_MARKER, json.dumps(REVIEW_OUTDATED)))
    pages_dir, scenes_dir = Path(pages_dir), Path(scenes_dir)

    def with_connection(handler):
        conn = query.connect_readonly(url)
        try:
            return handler(conn)
        finally:
            try:
                conn.rollback()
            finally:
                conn.close()

    def handle(route: str, path_args: dict, environ):
        if route in ("/", "/openapi.json"):
            _parse_query(environ, ())
            return 200, openapi_document()
        if route in PAGE_ROUTES:
            _parse_query(environ, ())
            if route == "/app":                      # looked up each time: a page can be built while the server runs
                links = _built_page_links(pages_dir).encode("utf-8")
                return 200, explorer._replace(body=explorer.body.replace(BUILT_PAGES_MARKER, links))
            return _built_page(route, pages_dir)
        if route == "/health":
            _parse_query(environ, ())
            try:
                status = with_connection(query.migration_status)
            except QueryConnectionError:
                return 503, {"status": "unavailable", "api_version": API_VERSION, "read_only": True,
                             "database": {"reachable": False, "migrations_applied": None, "latest_migration": None}}
            return 200, {"status": "ok", "api_version": API_VERSION, "read_only": True,
                         "database": {"reachable": True, **status}}
        if route == "/scenes":
            args = _parse_query(environ, SCENE_PARAMETERS)
            return 200, with_connection(lambda conn: query.list_scenes(conn, **args))
        if route == "/scenes/{provider}/{provider_scene_id}":
            args = _parse_query(environ, SCENE_DETAIL_PARAMETERS)
            scene = with_connection(lambda conn: query.get_scene(
                conn, path_args["provider"], path_args["provider_scene_id"], **args))
            if scene is None:
                return _error(404, "not_found", _NO_SCENE)
            return 200, scene
        if route in PICTURE_ROUTES:
            args = _parse_query(environ, PICTURE_PARAMETERS)
            wanted = args.pop("provider", None), args.pop("provider_scene_id", None)
            return _picture(route, with_connection(lambda conn: query.get_scene(conn, *wanted, **args)), scenes_dir)
        if route == "/sources":
            args = _parse_query(environ, SOURCE_PARAMETERS)
            return 200, with_connection(lambda conn: query.list_sources(conn, **args))
        if route == "/stations":
            args = _parse_query(environ, STATION_PARAMETERS)
            return 200, with_connection(lambda conn: query.list_stations(conn, **args))
        if route == "/runs":
            args = _parse_query(environ, RUN_PARAMETERS)
            return 200, with_connection(lambda conn: query.list_runs(conn, **args))
        if route == "/raw-files":
            args = _parse_query(environ, RAW_FILE_PARAMETERS)
            return 200, with_connection(lambda conn: query.list_raw_files(conn, **args))
        if route == "/variables":
            _parse_query(environ, ())
            return 200, with_connection(query.list_variables)
        if route == "/dungeness-tows":
            args = _parse_query(environ, TOW_PARAMETERS)
            return 200, with_connection(lambda conn: query.list_dungeness_tows(conn, **args))
        table, read = ((SERIES_PARAMETERS, query.list_series) if route == "/series"
                       else (OBSERVATION_PARAMETERS, query.list_observations))
        args = _parse_query(environ, table)
        for name in _REQUIRED[route]:
            if name not in args:
                raise QueryParameterError(name, "is required")
        return 200, with_connection(lambda conn: read(conn, **args))

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        raw_path = environ.get("PATH_INFO", "") or "/"
        try:
            path = raw_path.encode("latin-1").decode("utf-8")       # PEP 3333 path decoding
        except (UnicodeEncodeError, UnicodeDecodeError):
            path = None
        headers = []
        route, path_args = _match(path) if path is not None else (None, {})
        payload = None
        try:
            if route is None:
                status, body = _error(404, "not_found", "No such path. See /openapi.json for the endpoints.")
            elif method not in ("GET", "HEAD"):
                headers.append(("Allow", ALLOWED_METHODS))
                status, body = _error(405, "method_not_allowed", "This API is read-only: use GET or HEAD.")
            else:
                status, body = handle(route, path_args, environ)
            # In here, so that a value JSON cannot hold is a 500 like any other error.
            payload = None if isinstance(body, _Page) else _encode(body)
        except QueryParameterError as exc:
            status, body = _error(400, "invalid_parameter", exc.message, exc.parameter)
        except QueryConnectionError:
            status, body = _error(503, "database_unavailable", "The database is not reachable.")
        except Exception as exc:  # noqa: BLE001 - last line of defence; nothing internal may leak
            # Class name only: driver messages can contain SQL or connection details.
            print(f"cei-api: unhandled {type(exc).__name__} on {method} {route}",
                  file=environ.get("wsgi.errors") or sys.stderr)
            status, body = _error(500, "internal_error", "The request could not be completed.")
        if isinstance(body, _Page):
            payload, content_type = body.body, body.content_type
            headers.append(("Content-Security-Policy", body.policy))
        else:
            if payload is None:
                payload = _encode(body)
            content_type = JSON_TYPE
        headers += [("Content-Type", content_type), ("Content-Length", str(len(payload))),
                    ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")]
        start_response(_STATUS[status], headers)
        return [b""] if method == "HEAD" else [payload]

    return app


# --------------------------------------------------------------------------- serving and CLI

def make_api_server(host: str, port: int, app):
    """A bound ``wsgiref`` server that answers each connection in its own thread.

    A browser opens spare connections and sends nothing on them; one thread would wait on the
    first of those and leave the page loading. Every request has its own database connection.
    """
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer, make_server

    class Server(ThreadingMixIn, WSGIServer):
        daemon_threads = True

    return make_server(host, port, app, server_class=Server)


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, database_url: str | None = None,
          pages_dir: str | Path = DEFAULT_PAGES_DIR, scenes_dir: str | Path = DEFAULT_SCENES_DIR) -> None:
    """Serve the API with ``wsgiref`` until interrupted. Binds to localhost by default.

    ``wsgiref.simple_server`` is meant for local use; it is not a production server and
    nothing here adds authentication.
    """
    app = create_app(database_url, pages_dir, scenes_dir)
    with make_api_server(host, port, app) as server:
        print(f"CEI read API on http://{host}:{server.server_port}/ (read-only; Ctrl-C to stop). "
              f"Page to browse it: http://{host}:{server.server_port}/app", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"bind address (default {DEFAULT_HOST}: local only)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port (default {DEFAULT_PORT})")
    parser.add_argument("--database-url", help=f"PostgreSQL connection string (default: ${DATABASE_URL_ENV})")
    parser.add_argument("--pages-dir", type=Path, default=DEFAULT_PAGES_DIR,
                        help="folder with the built dashboard/ and plume/ pages (default: %(default)s)")
    parser.add_argument("--scenes-dir", type=Path, default=DEFAULT_SCENES_DIR,
                        help="folder with one folder of record and pictures per scene (default: %(default)s)")


def run(args: argparse.Namespace) -> int:
    """Command body for ``serve``; returns a process exit code."""
    try:
        serve(args.host, args.port, getattr(args, "database_url", None), args.pages_dir, args.scenes_dir)
    except ApiConfigError as exc:
        print(f"API NOT STARTED: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"API NOT STARTED: could not bind {args.host}:{args.port} ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


def register(subparsers) -> argparse.ArgumentParser:
    """Add the ``serve`` subcommand to an ``argparse`` subparsers object; sets ``func=run``."""
    parser = subparsers.add_parser("serve", help="serve the read-only JSON API on localhost",
                                   description="Serve the read-only JSON API (GET/HEAD only).")
    add_arguments(parser)
    parser.set_defaults(func=run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m estuary_intelligence.pg.api",
                                     description="Serve the read-only CEI JSON API.")
    add_arguments(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
