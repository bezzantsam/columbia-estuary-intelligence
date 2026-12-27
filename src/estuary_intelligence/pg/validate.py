"""Data-validation checks on a loaded ``cei`` database (FR-27, FR-28).

    python -m estuary_intelligence.pg.validate
    python -m estuary_intelligence.pg.validate --records-dir results/first_scenes

Prints one line per check with the number of offending rows and exits non-zero if any
check FAILS. The database is opened READ ONLY; nothing is changed or repaired.

What is checked
---------------
Checks marked *error* fail the command; checks marked *warning* are reported and do not.

* ``scenes_without_features`` (error): every scene has its ``scene_feature`` row.
* ``scenes_missing_expected_conditions`` (error): every scene, of either provider, has a
  ``scene_condition`` row for each variable in :data:`EXPECTED_CONDITION_VARIABLES`. Both
  record writers call the same ``collect_station_context``, which always writes the four
  ``station_context`` entries (``docs/iee505/working-papers/COLUMN_DICTIONARY.md`` section 3.11,
  the record_key table). ``wind_direction`` and ``wind_gust`` are fields of the wind entry and are not
  required: their rows exist only if the loader writes them.
* ``matched_conditions_null_or_beyond_tolerance`` (error) and
  ``unmatched_conditions_with_value`` (error): the two matching rules of DATA_MODEL.md section 3.11.
* ``values_outside_hard_ranges`` (error): the CHECK ranges of the schema, re-tested in SQL
  (fractions in 0..1, wind direction 0..360, non-negative wind and filtered discharge,
  NDWI in -1..1, reflectance in (0, 1.5], offsets >= 0, no NaN or Infinity).
* ``condition_unit_conversion_mismatch`` (error): a discharge stored in m3/s with an
  original value in ft^3/s must equal ``original * 0.028316846592`` (section 3.11); a value
  in the same unit, or in degrees true for deg_true, must equal the original. A pair of units
  without a rule is reported as well, and so is an original value without its unit or the reverse.
* ``usability_flag_disagrees_with_checks`` (error): ``usable_by_automated_criteria`` must
  equal "all recorded checks passed", and must be NULL when no check is recorded.
* ``fetched_observations_without_raw_file`` (error) and
  ``copied_observations_without_raw_file`` (**warning**): observations whose ``raw_sha256`` has
  no row in ``cei.raw_file``. ``ingest`` writes both in one transaction, so there it is a defect.
  ``copy-sqlite`` brings what the SQLite store has: it stores the rows first, the raw files at the
  end, and reports a hash the store cannot explain instead of refusing the row. Observations
  that name no raw file at all (NULL) are not counted.
* ``orphan_scene_children``, ``orphan_station_references``, ``orphan_run_references``
  (error): child rows whose parent row is missing.
* ``synthetic_label_mismatch`` (error): a ``SYNTHETIC_``-prefixed id on a row labelled real
  (any table), or a synthetic scene whose id lacks the prefix (section 5.8). Runs, stations
  and observations may be labelled synthetic without a prefix, as the schema allows.
* ``observation_values_outside_plausible_range`` and
  ``condition_values_outside_plausible_range`` (**warning**): values outside the
  plausible bounds (observations: as flagged by the view, which uses ``cei.dataset_range``
  before ``cei.variable``; conditions: ``cei.variable``). A warning by design: the store *screens* such values
  (``cei.observations_screened.screen_flag``) and never rejects or alters what a provider
  reported, so their presence is information for a reader, not a loading defect.

With ``--records-dir`` (every ``first_scene_record.json`` below the directory), four more
error checks compare the database with its inputs. The JSON is read here, independently of
the scene loader, with the field mapping of COLUMN_DICTIONARY.md sections 3.8-3.12:

* ``record_files_vs_scenes``: every record file has exactly one scene row, every scene row
  that names a record file corresponds to a file found below the directory or where the row says
  it is, and the stored ``record_sha256`` equals the SHA-256 of the file.
* ``record_scene_fields``, ``record_feature_values``, ``record_condition_values``: stored
  acquisition time, cloud cover, usability, features, conditions and tide change equal the
  JSON. Discharge is converted ft^3/s -> m3/s with the factor above; Sentinel cloud cover
  is divided by 100.

Numeric comparison tolerance: ``abs(a - b) <= 1e-9 * max(1, abs(a), abs(b))``.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys

from . import DATABASE_URL_ENV
from .query import QueryConnectionError, connect_readonly
from .store import PgStoreError, require_review_time

FT3S_TO_M3S = 0.028316846592      # exact; ingest/units.py FT3S_TO_M3S, DATA_MODEL.md section 3.11
NUMERIC_TOLERANCE = 1e-9
RECORD_FILE_NAME = "first_scene_record.json"
REPO_ROOT = Path(__file__).resolve().parents[3]          # a stored record_path is relative to it
MAX_EXAMPLES = 5

# station_context key -> canonical variable (COLUMN_DICTIONARY.md section 3.11).
RECORD_KEY_VARIABLES = {
    "noaa_water_level": "water_level",
    "noaa_wind": "wind_speed",
    "usgs_tidally_filtered_discharge": "discharge_tidally_filtered",
    "usgs_instantaneous_discharge": "discharge",
}
EXPECTED_CONDITION_VARIABLES = tuple(sorted(RECORD_KEY_VARIABLES.values()))
# Extra wind fields of the noaa_wind observation -> canonical variable.
WIND_FIELD_VARIABLES = {"wind_direction_degrees": "wind_direction", "wind_gust": "wind_gust"}

# scene_feature column -> key in the record's feature dictionary, per provider (section 3.10).
PLANET_FEATURES = {
    "pixel_count": "pixel_count",
    "clear_valid_fraction": "clear_valid_fraction",
    "water_pixel_count": "water_pixel_count",
    "water_fraction_of_clear": "water_fraction_of_clear",
    "water_pixels_ndwi_would_exclude": "water_pixels_that_ndwi_would_exclude",
    "median_ndwi_water": "median_ndwi_water",
    "median_red_reflectance_water": "median_red_reflectance_water",
    "median_green_reflectance_water": "median_green_reflectance_water",
    "median_red_green_ratio_water": "median_red_green_ratio_water",
    "band_count": "band_count",
}
SENTINEL_FEATURES = {
    "pixel_count": "aoi_pixels_full",
    "covered_pixel_count": "pixel_count_in_aoi",
    "clear_valid_fraction": "clear_valid_pixel_fraction",
    "water_pixel_count": "ndwi_water_pixel_count",
    "water_pixels_ndwi_would_exclude": "scl_water_pixels_ndwi_would_exclude",
    "median_ndwi_water": "median_ndwi_ndwi_water",
    "median_red_reflectance_water": "median_red_reflectance_ndwi_water",
    "median_green_reflectance_water": "median_green_reflectance_ndwi_water",
    "median_red_green_ratio_water": "median_red_green_ratio_ndwi_water",
    "tile_coverage_of_aoi": "tile_coverage_of_aoi",
    "scl_water_pixel_count": "scl_water_pixel_count",
}
SENTINEL_MASK_FEATURES = {"clear_valid_pixel_count": "clear_valid_pixels", "excluded_pixel_count": "excluded_pixels"}


@dataclass
class CheckResult:
    name: str
    severity: str                 # "error" fails the command; "warning" does not
    offending: int
    description: str
    examples: list[str] = field(default_factory=list)
    ways_out: list[str] = field(default_factory=list)     # one line each: the scenes, and what to do

    @property
    def passed(self) -> bool:
        return self.offending == 0

    @property
    def failed(self) -> bool:
        """True when this result makes the command exit non-zero."""
        return self.severity == "error" and self.offending > 0

    @property
    def status(self) -> str:
        return "PASS" if self.passed else ("FAIL" if self.severity == "error" else "WARN")

    def line(self) -> str:
        text = f"{self.status:4}  {self.name:46} offending={self.offending:<6} {self.description}"
        if self.examples:
            text += "  e.g. " + "; ".join(self.examples[:MAX_EXAMPLES])
        return text


# --------------------------------------------------------------------------- SQL checks
# Each query returns one text column describing an offending row. Fixed SQL, no parameters
# except the expected-variable list.

_SQL_CHECKS: tuple[tuple[str, str, str, str], ...] = (
    ("scenes_without_features", "error", "scenes with no scene_feature row", """
        SELECT s.provider || '/' || s.provider_scene_id
        FROM cei.scene s LEFT JOIN cei.scene_feature f USING (scene_id)
        WHERE f.scene_id IS NULL ORDER BY 1"""),
    ("scenes_missing_expected_conditions", "error",
     "scene x expected variable with no scene_condition row (" + ", ".join(EXPECTED_CONDITION_VARIABLES) + ")", """
        SELECT s.provider || '/' || s.provider_scene_id || ' lacks ' || e.variable
        FROM cei.scene s CROSS JOIN unnest(%(expected)s::text[]) AS e(variable)
        LEFT JOIN cei.scene_condition c ON c.scene_id = s.scene_id AND c.variable = e.variable
        WHERE c.scene_id IS NULL ORDER BY 1"""),
    ("matched_conditions_null_or_beyond_tolerance", "error",
     "matched conditions with a NULL value/time/offset or an offset beyond tolerance", """
        SELECT 'scene_id ' || c.scene_id || ' ' || c.variable
        FROM cei.scene_condition c
        WHERE c.matched AND (c.value IS NULL OR c.matched_timestamp_utc IS NULL OR c.offset_minutes IS NULL
                             OR c.offset_minutes > c.tolerance_minutes) ORDER BY 1"""),
    ("unmatched_conditions_with_value", "error", "unmatched conditions that carry a value or matched time", """
        SELECT 'scene_id ' || c.scene_id || ' ' || c.variable
        FROM cei.scene_condition c
        WHERE NOT c.matched AND (c.value IS NOT NULL OR c.original_value IS NOT NULL
                                 OR c.matched_timestamp_utc IS NOT NULL) ORDER BY 1"""),
    ("values_outside_hard_ranges", "error", "values outside the schema's CHECK ranges", """
        SELECT x.what FROM (
            SELECT 'scene ' || provider_scene_id || ' fraction' AS what FROM cei.scene
            WHERE cloud_cover_source_value IN ('NaN', 'Infinity', '-Infinity')
               OR NOT (coalesce(cloud_cover_fraction, 0) BETWEEN 0 AND 1
                       AND coalesce(clear_fraction, 0) BETWEEN 0 AND 1
                       AND coalesce(clear_water_fraction, 0) BETWEEN 0 AND 1)
            UNION ALL
            SELECT 'scene_feature scene_id ' || scene_id FROM cei.scene_feature
            WHERE NOT (coalesce(median_ndwi_water, 0) BETWEEN -1 AND 1
                       AND coalesce(median_red_reflectance_water, 1)
                           > CASE feature_extent WHEN 'aoi' THEN -0.1 ELSE 0 END      -- Sentinel; Planet
                       AND coalesce(median_red_reflectance_water, 1) <= 1.5
                       AND coalesce(median_green_reflectance_water, 1) > 0
                       AND coalesce(median_green_reflectance_water, 1) <= 1.5
                       AND coalesce(median_red_green_ratio_water, 0) NOT IN ('NaN', 'Infinity', '-Infinity')
                       AND (coalesce(median_red_green_ratio_water, 0) >= 0 OR feature_extent = 'aoi')
                       AND coalesce(clear_valid_fraction, 0) BETWEEN 0 AND 1
                       AND coalesce(water_fraction_of_clear, 0) BETWEEN 0 AND 1
                       AND coalesce(tile_coverage_of_aoi, 0) BETWEEN 0 AND 1
                       AND coalesce(pixel_count, 0) >= 0 AND coalesce(water_pixel_count, 0) >= 0
                       AND (water_pixel_count IS NULL OR pixel_count IS NULL OR water_pixel_count <= pixel_count)
                       AND validation_status = 'unvalidated')
            UNION ALL
            SELECT 'scene_condition scene_id ' || scene_id || ' ' || variable FROM cei.scene_condition
            WHERE (variable = 'wind_direction' AND value IS NOT NULL AND NOT (value BETWEEN 0 AND 360))
               OR (variable IN ('wind_speed', 'wind_gust', 'discharge_tidally_filtered') AND value < 0)
               OR offset_minutes < 0 OR tolerance_minutes <= 0
               OR value IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)
               OR original_value IN ('NaN', 'Infinity', '-Infinity')
               OR offset_minutes IN ('NaN', 'Infinity') OR tolerance_minutes IN ('NaN', 'Infinity')
            UNION ALL
            SELECT 'scene_tide_change scene_id ' || scene_id || ' ' || station_id FROM cei.scene_tide_change
            WHERE (change_m IS NOT NULL AND abs(change_m - (at_value_m - before_value_m)) > 0.00051)
               OR (change_m > 0 AND direction IS DISTINCT FROM 'rising')
               OR (change_m < 0 AND direction IS DISTINCT FROM 'falling')
               OR (change_m = 0 AND direction IS DISTINCT FROM 'steady')
               OR (change_m IS NULL AND direction IS NOT NULL)
               OR (change_m IS NOT NULL) <> (at_value_m IS NOT NULL AND before_value_m IS NOT NULL)
               OR lookback_hours <= 0 OR lookback_hours IN ('NaN', 'Infinity')
               OR tolerance_minutes <= 0 OR tolerance_minutes IN ('NaN', 'Infinity')
               OR at_value_m IN ('NaN', 'Infinity', '-Infinity') OR before_value_m IN ('NaN', 'Infinity', '-Infinity')
            UNION ALL
            SELECT 'variable ' || variable FROM cei.variable
            WHERE plausible_min IN ('NaN', 'Infinity', '-Infinity') OR plausible_max IN ('NaN', 'Infinity', '-Infinity')
            UNION ALL
            SELECT 'dataset_range ' || source_id || ' ' || dataset || ' ' || variable FROM cei.dataset_range
            WHERE plausible_min IN ('NaN', 'Infinity', '-Infinity') OR plausible_max IN ('NaN', 'Infinity', '-Infinity')
        ) x ORDER BY 1"""),
    ("condition_unit_conversion_mismatch", "error",
     "conditions whose canonical value does not equal the original value converted (ft^3/s x 0.028316846592, "
     "ft x 0.3048, cm/s / 100) or copied (same unit, or degrees true as deg_true), or that have only one of the "
     "original value and its unit", """
        SELECT 'scene_id ' || c.scene_id || ' ' || c.variable
        FROM cei.scene_condition c
        LEFT JOIN (VALUES ('ft^3/s', 'm3/s', 0.028316846592::float8), ('ft3/s', 'm3/s', 0.028316846592),
                          ('ft', 'm', 0.3048), ('cm/s', 'm/s', 0.01))
             AS f(original_unit, unit, factor) ON (f.original_unit, f.unit) = (c.original_unit, c.unit)
        WHERE NOT (c.original_value IS NULL AND c.original_unit IS NULL) AND NOT coalesce(
              (c.original_unit = c.unit OR (c.original_unit = 'degrees true' AND c.unit = 'deg_true'))
               AND c.value = c.original_value
           OR abs(c.value - c.original_value * f.factor) <= 1e-9 * greatest(abs(c.value), 1.0), false)
        ORDER BY 1"""),
    ("usability_flag_disagrees_with_checks", "error",
     "scenes whose usable_by_automated_criteria differs from 'all recorded checks passed', or has no check", """
        SELECT s.provider || '/' || s.provider_scene_id
        FROM cei.scene s
        LEFT JOIN (SELECT scene_id, bool_and(passed) AS all_passed FROM cei.scene_check GROUP BY scene_id) k
             USING (scene_id)
        WHERE s.usable_by_automated_criteria IS DISTINCT FROM k.all_passed ORDER BY 1"""),
    ("orphan_scene_children", "error", "feature, check, condition or tide-change rows whose scene is missing", """
        SELECT x.what FROM (
            SELECT 'scene_feature scene_id ' || t.scene_id AS what FROM cei.scene_feature t
            WHERE NOT EXISTS (SELECT 1 FROM cei.scene s WHERE s.scene_id = t.scene_id)
            UNION ALL
            SELECT 'scene_check scene_id ' || t.scene_id || ' ' || t.check_name FROM cei.scene_check t
            WHERE NOT EXISTS (SELECT 1 FROM cei.scene s WHERE s.scene_id = t.scene_id)
            UNION ALL
            SELECT 'scene_condition scene_id ' || t.scene_id || ' ' || t.variable FROM cei.scene_condition t
            WHERE NOT EXISTS (SELECT 1 FROM cei.scene s WHERE s.scene_id = t.scene_id)
            UNION ALL
            SELECT 'scene_tide_change scene_id ' || t.scene_id || ' ' || t.station_id FROM cei.scene_tide_change t
            WHERE NOT EXISTS (SELECT 1 FROM cei.scene s WHERE s.scene_id = t.scene_id)
        ) x ORDER BY 1"""),
    ("orphan_station_references", "error",
     "observation, condition or tide-change rows whose (source_id, station_id) is not in cei.station", """
        SELECT x.what FROM (
            SELECT DISTINCT 'observation ' || t.source_id || '/' || t.station_id AS what FROM cei.observation t
            WHERE NOT EXISTS (SELECT 1 FROM cei.station st WHERE st.source_id = t.source_id AND st.station_id = t.station_id)
            UNION ALL
            SELECT 'scene_condition scene_id ' || t.scene_id || ' ' || t.source_id || '/' || t.station_id
            FROM cei.scene_condition t
            WHERE NOT EXISTS (SELECT 1 FROM cei.station st WHERE st.source_id = t.source_id AND st.station_id = t.station_id)
            UNION ALL
            SELECT 'scene_tide_change scene_id ' || t.scene_id || ' ' || t.source_id || '/' || t.station_id
            FROM cei.scene_tide_change t
            WHERE NOT EXISTS (SELECT 1 FROM cei.station st WHERE st.source_id = t.source_id AND st.station_id = t.station_id)
        ) x ORDER BY 1"""),
    ("orphan_run_references", "error",
     "scene, observation or raw-file rows whose ingest run is missing, or rows whose source is missing", """
        SELECT x.what FROM (
            SELECT 'scene ' || t.provider_scene_id || ' run ' || t.load_run_id AS what FROM cei.scene t
            WHERE NOT EXISTS (SELECT 1 FROM cei.ingest_run r WHERE r.run_id = t.load_run_id)
            UNION ALL
            SELECT DISTINCT 'observation run ' || t.run_id FROM cei.observation t
            WHERE NOT EXISTS (SELECT 1 FROM cei.ingest_run r WHERE r.run_id = t.run_id)
            UNION ALL
            SELECT 'raw_file ' || t.raw_file_id || ' run ' || t.run_id FROM cei.raw_file t
            WHERE NOT EXISTS (SELECT 1 FROM cei.ingest_run r WHERE r.run_id = t.run_id)
            UNION ALL
            SELECT 'ingest_run ' || t.run_id || ' source ' || t.source_id FROM cei.ingest_run t
            WHERE NOT EXISTS (SELECT 1 FROM cei.source so WHERE so.source_id = t.source_id)
            UNION ALL
            SELECT 'station ' || t.station_id || ' source ' || t.source_id FROM cei.station t
            WHERE NOT EXISTS (SELECT 1 FROM cei.source so WHERE so.source_id = t.source_id)
        ) x ORDER BY 1"""),
    ("synthetic_label_mismatch", "error",
     "a SYNTHETIC_ id labelled real (any table), or a synthetic scene without a SYNTHETIC_ id", """
        SELECT x.what FROM (
            SELECT 'scene ' || provider_scene_id AS what FROM cei.scene
            WHERE (data_origin = 'synthetic') <> (left(provider_scene_id, 10) = 'SYNTHETIC_')
            UNION ALL
            SELECT 'source ' || source_id FROM cei.source
            WHERE left(source_id, 10) = 'SYNTHETIC_' AND data_origin <> 'synthetic'
            UNION ALL
            SELECT 'station ' || source_id || '/' || station_id FROM cei.station
            WHERE (left(station_id, 10) = 'SYNTHETIC_' OR left(source_id, 10) = 'SYNTHETIC_')
                  AND data_origin <> 'synthetic'
            UNION ALL
            SELECT 'ingest_run ' || run_id FROM cei.ingest_run
            WHERE left(run_id, 10) = 'SYNTHETIC_' AND data_origin <> 'synthetic'
            UNION ALL
            SELECT DISTINCT 'observation ' || source_id || '/' || station_id FROM cei.observation
            WHERE (left(source_id, 10) = 'SYNTHETIC_' OR left(station_id, 10) = 'SYNTHETIC_'
                   OR left(run_id, 10) = 'SYNTHETIC_') AND data_origin <> 'synthetic'
        ) x ORDER BY 1"""),
    ("observation_values_outside_plausible_range", "warning",
     "observations flagged out_of_plausible_range by cei.observations_screened (screened, not rejected)", """
        SELECT o.source_id || '/' || o.station_id || ' ' || o.variable || ' ' || o.timestamp_utc
        FROM cei.observations_screened o WHERE o.screen_flag = 'out_of_plausible_range' ORDER BY 1"""),
    ("condition_values_outside_plausible_range", "warning",
     "scene conditions outside the cei.variable plausible bounds (screened, not rejected)", """
        SELECT 'scene_id ' || c.scene_id || ' ' || c.variable
        FROM cei.scene_condition c JOIN cei.variable v USING (variable)
        WHERE c.value IS NOT NULL AND v.plausible_min IS NOT NULL
          AND NOT (c.value BETWEEN v.plausible_min AND v.plausible_max) ORDER BY 1"""),
)


# One pass over the observations for both results. A copy is known by its mode; one made before migration
# 0006 has mode backfill and no request, and a killed one of those no raw file (pg/store.py _OLD_COPIES).
_MISSING_RAW_FILES = """
    WITH missing AS (
        SELECT o.run_id, o.source_id, count(*) AS n FROM cei.observation o
        WHERE o.raw_sha256 IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM cei.raw_file f WHERE f.sha256 = o.raw_sha256)
        GROUP BY o.run_id, o.source_id)
    SELECT m.n, m.n || ' of run ' || m.run_id || ' (' || m.source_id || ')',
           coalesce(r.mode = 'sqlite_copy' OR (r.mode = 'backfill' AND r.requests = 0 AND (r.finished_at_utc IS NOT NULL
                    OR NOT EXISTS (SELECT 1 FROM cei.raw_file f WHERE f.run_id = r.run_id))), false) AS copied
    FROM missing m LEFT JOIN cei.ingest_run r USING (run_id) ORDER BY m.n DESC, m.run_id"""


def _raw_file_checks(conn) -> list[CheckResult]:
    rows = conn.execute(_MISSING_RAW_FILES).fetchall()
    results = []
    for name, severity, copied, whose in (
            ("fetched_observations_without_raw_file", "error", False, "fetched observations"),
            ("copied_observations_without_raw_file", "warning", True, "observations copied from SQLite")):
        mine = [row for row in rows if row[2] is copied]
        results.append(CheckResult(name, severity, sum(row[0] for row in mine),
                                   f"{whose} whose raw_sha256 has no row in cei.raw_file",
                                   [row[1] for row in mine[:MAX_EXAMPLES]]))
    return results


def _sql_check(conn, name: str, severity: str, description: str, sql: str) -> CheckResult:
    with conn.cursor() as cur:
        cur.execute(sql, {"expected": list(EXPECTED_CONDITION_VARIABLES)})
        rows = [row[0] for row in cur.fetchall()]
    return CheckResult(name, severity, len(rows), description, rows[:MAX_EXAMPLES])


# --------------------------------------------------------------------------- record comparison

def _close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool) or isinstance(a, str) or isinstance(b, str):
        return a == b
    a, b = float(a), float(b)
    return abs(a - b) <= NUMERIC_TOLERANCE * max(1.0, abs(a), abs(b))


def _instant(text) -> datetime | None:
    if not text:
        return None
    parsed = datetime.fromisoformat(text)
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _to_canonical(value, unit):
    """Record value -> canonical unit, by the documented rule only."""
    if value is None:
        return None
    return float(value) * FT3S_TO_M3S if unit in ("ft^3/s", "ft3/s") else float(value)


def read_records(records_dir: Path) -> tuple[list[dict], list[str]]:
    """Parse every record file below ``records_dir``. Returns ``(records, unreadable)``."""
    return _read_files(sorted(Path(records_dir).rglob(RECORD_FILE_NAME)))


def _read_files(paths: list[Path]) -> tuple[list[dict], list[str]]:
    records, unreadable = [], []
    for path in paths:
        data = path.read_bytes()
        try:
            record = json.loads(data.decode("utf-8"))
            scene = record["selection"]["scene"]
            provider = record.get("provider") or "planetscope"     # Planet records carry no provider key
            records.append({"path": path, "sha256": hashlib.sha256(data).hexdigest(), "record": record,
                            "provider": provider, "scene_id": scene["id"], "acquired": _instant(scene["acquired"])})
        except (ValueError, KeyError, TypeError):
            unreadable.append(str(path))
    return records, unreadable


def _fetch_scene(conn, provider: str, scene_id: str) -> dict | None:
    from psycopg.rows import dict_row

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM cei.scene WHERE provider = %s AND provider_scene_id = %s", (provider, scene_id))
        scene = cur.fetchone()
        if scene is None:
            return None
        key = (scene["scene_id"],)
        cur.execute("SELECT * FROM cei.scene_feature WHERE scene_id = %s", key)
        scene["_feature"] = cur.fetchone()
        cur.execute("SELECT * FROM cei.scene_condition WHERE scene_id = %s", key)
        scene["_conditions"] = {row["variable"]: row for row in cur.fetchall()}
        cur.execute("SELECT * FROM cei.scene_tide_change WHERE scene_id = %s", key)
        scene["_tides"] = {row["station_id"]: row for row in cur.fetchall()}
        cur.execute("SELECT check_name, passed FROM cei.scene_check WHERE scene_id = %s", key)
        scene["_checks"] = {row["check_name"]: row["passed"] for row in cur.fetchall()}
    return scene


def _scene_field_problems(item: dict, scene: dict) -> list[str]:
    record, label, problems = item["record"], item["scene_id"], []

    def expect(what: str, stored, expected) -> None:
        if not _close(stored, expected):
            problems.append(f"{label} {what}: database {stored!r}, record {expected!r}")

    if scene["acquired_utc"].astimezone(timezone.utc) != item["acquired"]:
        problems.append(f"{label} acquired_utc: database {scene['acquired_utc'].isoformat()}, "
                        f"record {item['acquired'].isoformat()}")
    selected = record["selection"]["scene"]
    if item["provider"] == "sentinel-2-l2a":
        percent = selected.get("cloud_cover_percent")
        expect("cloud_cover_fraction", scene["cloud_cover_fraction"], None if percent is None else percent / 100.0)
        expect("cloud_cover_source_value", scene["cloud_cover_source_value"], percent)
    else:
        expect("cloud_cover_fraction", scene["cloud_cover_fraction"], selected.get("cloud_cover"))
        clear = selected.get("clear_percent")
        expect("clear_fraction", scene["clear_fraction"], None if clear is None else clear / 100.0)
    expect("record_mode", scene["record_mode"], record.get("mode"))
    expect("data_origin", scene["data_origin"], "synthetic" if record.get("mode") == "dry_run_synthetic" else "real")
    expect("record_schema_version", scene["record_schema_version"], record.get("schema_version"))
    expect("attribution", scene["attribution"], record.get("attribution"))
    expect("scientific_caveat", scene["scientific_caveat"], record.get("scientific_caveat"))
    usability = record.get("usability") or {}
    expect("clear_water_fraction", scene["clear_water_fraction"], usability.get("clear_water_fraction"))
    expect("usable_by_automated_criteria", scene["usable_by_automated_criteria"],
           usability.get("usable_by_automated_criteria"))
    if scene["manual_review_status"] != "pending" and scene["manual_reviewed_at_utc"] is None:
        problems.append(f"{label} is {scene['manual_review_status']} without a review time")
    checks = usability.get("checks") or {}
    if scene["_checks"] != {name: bool(passed) for name, passed in checks.items()}:
        problems.append(f"{label} usability checks differ from the record")
    return problems


def _feature_problems(item: dict, scene: dict) -> list[str]:
    record, label = item["record"], item["scene_id"]
    stored = scene["_feature"]
    if stored is None:
        return [f"{label} has no scene_feature row"]
    if item["provider"] == "sentinel-2-l2a":
        source, mapping = record.get("features") or {}, SENTINEL_FEATURES
        mask, mask_mapping = record.get("quality_mask") or {}, SENTINEL_MASK_FEATURES
    else:
        source = (record.get("scene_provenance") or {}).get("features") or {}
        mapping, mask, mask_mapping = PLANET_FEATURES, {}, {}
    problems = []
    for column, key in mapping.items():
        if not _close(stored[column], source.get(key)):
            problems.append(f"{label} {column}: database {stored[column]!r}, record {source.get(key)!r}")
    for column, key in mask_mapping.items():
        if not _close(stored[column], mask.get(key)):
            problems.append(f"{label} {column}: database {stored[column]!r}, record {mask.get(key)!r}")
    if stored["validation_status"] != "unvalidated":
        problems.append(f"{label} validation_status is not 'unvalidated'")
    return problems


def _condition_problems(item: dict, scene: dict) -> list[str]:
    record, label, problems = item["record"], item["scene_id"], []
    context = record.get("station_context") or {}
    stored = scene["_conditions"]

    def compare(variable: str, entry: dict, record_value, units) -> None:
        row = stored.get(variable)
        if row is None:
            problems.append(f"{label} {variable}: no scene_condition row")
            return
        matched = bool(entry.get("matched")) and record_value is not None
        if row["matched"] != matched:
            problems.append(f"{label} {variable}: matched database {row['matched']}, record {matched}")
            return
        if not _close(row["tolerance_minutes"], entry.get("tolerance_minutes")):
            problems.append(f"{label} {variable}: tolerance_minutes differs")
        if not matched:
            if row["value"] is not None:
                problems.append(f"{label} {variable}: unmatched in the record but a value is stored")
            return
        observation = entry["observation"]
        if not _close(row["value"], _to_canonical(record_value, units)):
            problems.append(f"{label} {variable}: value database {row['value']!r}, record {record_value!r} {units}")
        if not _close(row["original_value"], record_value):
            problems.append(f"{label} {variable}: original_value database {row['original_value']!r}, "
                            f"record {record_value!r}")
        if not _close(row["offset_minutes"], entry.get("nearest_offset_minutes")):
            problems.append(f"{label} {variable}: offset_minutes differs")
        if row["matched_timestamp_utc"].astimezone(timezone.utc) != _instant(observation.get("timestamp_utc")):
            problems.append(f"{label} {variable}: matched_timestamp_utc differs")

    for key, variable in RECORD_KEY_VARIABLES.items():
        entry = context.get(key)
        if not isinstance(entry, dict):
            problems.append(f"{label} record has no station_context.{key}")
            continue
        observation = entry.get("observation") or {}
        compare(variable, entry, observation.get("value"), observation.get("units"))
        if key == "noaa_wind":
            # Direction and gust are optional rows; compare them only where the loader wrote one.
            for field_name, extra in WIND_FIELD_VARIABLES.items():
                if extra in stored:
                    compare(extra, entry, observation.get(field_name),
                            "m/s" if extra == "wind_gust" else "deg_true")

    tides = record.get("tide_context") or {}
    for key, entry in tides.items():
        found = re.search(r"(\d+)$", key)
        row = next((r for station, r in scene["_tides"].items()
                    if r["record_key"] == key or (found and station.endswith(found.group(1)))), None)
        if row is None:
            problems.append(f"{label} tide {key}: no scene_tide_change row")
            continue
        if not _close(row["change_m"], entry.get("change_m")) or row["direction"] != entry.get("direction"):
            problems.append(f"{label} tide {key}: database {row['change_m']!r} {row['direction']}, "
                            f"record {entry.get('change_m')!r} {entry.get('direction')}")
        for side, value_column in (("at_overpass", "at_value_m"), ("before", "before_value_m")):
            if not _close(row[value_column], (entry.get(side) or {}).get("value")):
                problems.append(f"{label} tide {key}: {value_column} differs")
    if len(scene["_tides"]) != len(tides):
        problems.append(f"{label}: {len(scene['_tides'])} tide-change rows, record has {len(tides)}")
    return problems


def _way_out(path: Path | None, *, found: bool) -> str:
    """What to do about scenes (``{}``) that differ from their record in the file ``path``, or whose record is not there."""
    folder = os.path.relpath(path.parent, REPO_ROOT) if path else "a file without a name"
    if found:
        return ("differ from their record file: {}. Load it again: CEI_DATABASE_URL=\"$(scripts/pg_local.sh url)\" "
                f".venv/bin/python -m estuary_intelligence.pg load-scenes {shlex.quote(folder)}")
    known = [place for place in ("outputs/first_scene_dry_run", "results/first_scenes") if folder.startswith(place)]
    gone = f"are stored, but their record file is no longer in {(known or [folder])[0]}: {{}}. "      # one line for all of them
    if folder.startswith("outputs/first_scene_dry_run"):
        return gone + ("To make it again, run the export line of docs/iee505/README.md section 4, then both commands of "
                       "its section 8.")
    if folder.startswith("results/first_scenes"):   # git has these; the file with the reviews, beside them, must stay as it is
        return gone + "Run: git switch main (and if it is missing there too: git restore results/first_scenes)"
    return gone + "Make it again and load it with load-scenes."


def _record_checks(conn, records_dir: Path) -> list[CheckResult]:
    records, unreadable = read_records(records_dir)
    files_problems = []
    if not records and not unreadable:
        files_problems.append(f"no {RECORD_FILE_NAME} found below {records_dir}")
    with conn.cursor() as cur:
        cur.execute("SELECT provider, provider_scene_id, record_path FROM cei.scene WHERE record_sha256 IS NOT NULL "
                    "ORDER BY provider, provider_scene_id")
        loaded = cur.fetchall()
    # A scene can also be loaded from another folder: it is compared with the file that its row names, if that is there.
    found = {(item["provider"], item["scene_id"]) for item in records}
    elsewhere = [REPO_ROOT / path for *key, path in loaded if tuple(key) not in found and path]
    more, more_unreadable = _read_files([path for path in elsewhere if path.is_file()])
    records += more
    files_problems += [f"unreadable record {path}" for path in unreadable + more_unreadable]
    seen: dict[tuple[str, str], Path] = {}
    scene_problems, feature_problems, condition_problems = [], [], []
    ways_out: dict[str, list[str]] = {}
    for item in records:
        key = (item["provider"], item["scene_id"])
        if key in seen:
            files_problems.append(f"{item['scene_id']} appears in two record files")
            continue
        seen[key] = item["path"]
        scene = _fetch_scene(conn, *key)
        if scene is None:
            files_problems.append(f"{item['scene_id']} has a record file but no scene row")
            continue
        fields, features, conditions = (find(item, scene) for find in
                                        (_scene_field_problems, _feature_problems, _condition_problems))
        if scene["record_sha256"] != item["sha256"]:
            files_problems.append(f"{item['scene_id']} record_sha256 differs from the file")
        if scene["record_sha256"] != item["sha256"] or fields or features or conditions:
            ways_out.setdefault(_way_out(item["path"].resolve(), found=True), []).append(item["scene_id"])
        scene_problems += fields
        feature_problems += features
        condition_problems += conditions
    for provider, scene_id, path in loaded:               # a scene that says it came from a record file must have one
        if (provider, scene_id) not in seen:
            files_problems.append(f"{scene_id} has a scene row loaded from a record but no file was found")
            ways_out.setdefault(_way_out(REPO_ROOT / path if path else None, found=False), []).append(scene_id)
    files_description = (f"record files vs scene rows ({len(records)} record file(s) read, "
                         f"{len(loaded)} scene row(s) loaded from a record)")

    def result(name: str, description: str, problems: list[str]) -> CheckResult:
        return CheckResult(name, "error", len(problems), description, problems[:MAX_EXAMPLES])

    files = result("record_files_vs_scenes", files_description, files_problems)
    files.ways_out = [f"{len(scenes)} scene(s) {way.replace('{}', ', '.join(scenes), 1)}" for way, scenes in ways_out.items()]
    return [
        files,
        result("record_scene_fields", "stored scene fields that differ from the record JSON", scene_problems),
        result("record_feature_values", "stored feature values that differ from the record JSON", feature_problems),
        result("record_condition_values",
               "stored condition and tide-change values that differ from the record JSON", condition_problems),
    ]


# --------------------------------------------------------------------------- entry points

def run_checks(conn, records_dir: Path | str | None = None) -> list[CheckResult]:
    """Run every check on ``conn`` and return the results in a fixed order.

    Only SELECTs are issued. Pass ``records_dir`` to add the database-versus-JSON checks.
    """
    results = [_sql_check(conn, *spec) for spec in _SQL_CHECKS] + _raw_file_checks(conn)
    if records_dir is not None:
        results += _record_checks(conn, Path(records_dir))
    return results


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--database-url", help=f"PostgreSQL connection string (default: ${DATABASE_URL_ENV})")
    parser.add_argument("--records-dir", type=Path,
                        help=f"also compare the database with every {RECORD_FILE_NAME} below this directory")


def run(args: argparse.Namespace) -> int:
    """Command body for ``validate``: 0 all checks pass, 1 a check failed, 2 could not run."""
    database_url = getattr(args, "database_url", None) or os.environ.get(DATABASE_URL_ENV, "")
    if not database_url:
        print(f"No database URL: set {DATABASE_URL_ENV} or pass --database-url.", file=sys.stderr)
        return 2
    records_dir = getattr(args, "records_dir", None)
    if records_dir is not None and not Path(records_dir).is_dir():
        print(f"records directory not found: {records_dir}", file=sys.stderr)
        return 2
    try:
        conn = connect_readonly(database_url)
    except QueryConnectionError as exc:
        print(f"VALIDATION NOT RUN: {exc}", file=sys.stderr)
        return 2
    try:
        require_review_time(conn)
        results = run_checks(conn, records_dir)
    except PgStoreError as exc:
        print(f"VALIDATION NOT RUN: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.rollback()
        conn.close()
    for item in results:
        print(item.line())
    for way_out in (way for item in results for way in item.ways_out):
        print(f"NOTE: {way_out}")                         # scripts/cei start shows these lines as warnings
    failed = [item.name for item in results if item.failed]
    warned = [item.name for item in results if item.status == "WARN"]
    print(f"{len(results)} checks: {len(results) - len(failed) - len(warned)} passed, "
          f"{len(warned)} warning(s), {len(failed)} failed")
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    return 0


def register(subparsers) -> argparse.ArgumentParser:
    """Add the ``validate`` subcommand to an ``argparse`` subparsers object; sets ``func=run``."""
    parser = subparsers.add_parser("validate", help="run the data-validation checks; non-zero exit on failure",
                                   description="Run the data-validation checks (read-only).")
    add_arguments(parser)
    parser.set_defaults(func=run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m estuary_intelligence.pg.validate",
                                     description="Run the CEI data-validation checks (read-only).")
    add_arguments(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
