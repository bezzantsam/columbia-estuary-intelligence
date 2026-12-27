"""Scene loader: ``first_scene_record.json`` files into the ``cei.scene*`` tables.

Offline. The records under ``results/first_scenes`` are real Sentinel-2 L2A records and are
read, never modified. Every altered record lives in ``tmp_path`` and is a test input only: a
real record deliberately damaged, or the SYNTHETIC PlanetScope dry-run record, which the
existing ``--dry-run`` path produces from fabricated responses with no network call.

Scene features are unvalidated reflectance proxies; these tests check that numbers are
copied faithfully, not that they mean anything.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import shutil

import pytest

from estuary_intelligence.pg import cli
from estuary_intelligence.pg import scenes
from estuary_intelligence.pg.scenes import SceneRecordError, load_scene_records, parse_scene_record
from estuary_intelligence.pg.store import PgStore, aware_utc

from .conftest import REPO_ROOT, counts

REAL_DIR = REPO_ROOT / "results" / "first_scenes"
REAL_RECORDS = sorted(REAL_DIR.glob("*/first_scene_record.json"))
N_REAL = len(REAL_RECORDS)
FT3S_TO_M3S = 0.028316846592          # written out here on purpose: an independent check of the conversion
SCENE_TABLES = ("scene", "scene_feature", "scene_check", "scene_condition", "scene_tide_change")
WIND_UNMATCHED = "S2A_T10TDS_20250416T191827_L2A"      # noaa_wind: matched false, error ValueError
WIND_MATCHED = "S2B_T10TDS_20261021T191431_L2A"


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _copy_scene(name: str, into: Path, edit=None, raw: str | None = None) -> Path:
    """Copy one real scene folder into tmp and optionally damage the copy. The original is untouched."""
    target = into / name
    shutil.copytree(REAL_DIR / name, target)
    record_path = target / "first_scene_record.json"
    if raw is not None:
        record_path.write_text(raw, encoding="utf-8")
    elif edit is not None:
        record = _json(record_path)
        edit(record)
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record_path


def _snapshot(conn) -> dict:
    """Every scene row and child row, without the columns a reload is allowed to change."""
    out = {}
    for table in SCENE_TABLES:
        rows = conn.execute(f"SELECT to_jsonb(t) - 'load_run_id' - 'loaded_at_utc' FROM cei.{table} t").fetchall()
        out[table] = sorted((json.dumps(r[0], sort_keys=True) for r in rows))
    conn.rollback()
    return out


def _scene_id(conn, provider_scene_id: str) -> int | None:
    row = conn.execute("SELECT scene_id FROM cei.scene WHERE provider_scene_id = %s", (provider_scene_id,)).fetchone()
    conn.rollback()
    return row[0] if row else None


@pytest.fixture
def loaded(pg_store):
    """The real records loaded once."""
    return load_scene_records(REAL_DIR, pg_store)


def test_the_real_records_to_load_are_present():
    assert N_REAL >= 30        # 30 on 2026-12-22; more may be added
    assert all(_json(p)["mode"] == "live" and _json(p)["provider"] == "sentinel-2-l2a" for p in REAL_RECORDS)


# --- FR-13, FR-33: the real records ------------------------------------------

def test_real_records_load_as_one_scene_each_with_lineage(pg_store, loaded):
    assert loaded.ok and loaded.status == "succeeded" and loaded.files_read == N_REAL and len(loaded.loaded) == N_REAL
    assert counts(pg_store.db, *SCENE_TABLES) == {
        "scene": N_REAL, "scene_feature": N_REAL, "scene_check": 8 * N_REAL, "scene_condition": 6 * N_REAL,
        "scene_tide_change": 2 * N_REAL}
    run = pg_store.db.execute("SELECT run_id, source_id, mode, status, requests, observations, error, data_origin,"
                              " finished_at_utc >= started_at_utc FROM cei.ingest_run").fetchall()
    assert run == [(loaded.run_id, "scene_records", "scene_load", "succeeded", N_REAL, N_REAL, None, "real", True)]
    rows = pg_store.db.execute(
        "SELECT provider_scene_id, provider, data_origin, record_mode, record_path, record_sha256,"
        " record_schema_version, load_run_id, season, acquired_utc, manual_review_status FROM cei.scene").fetchall()
    by_id = {row[0]: row for row in rows}
    for path in REAL_RECORDS:
        record = _json(path)
        _, provider, origin, mode, record_path, sha, version, run_id, season, acquired, review = by_id[record["selection"]["scene"]["id"]]
        assert (provider, origin, mode, version, run_id, review) == ("sentinel-2-l2a", "real", "live", "1.2", loaded.run_id, "pending")
        assert sha == hashlib.sha256(path.read_bytes()).hexdigest()                 # FR-33
        assert record_path == path.relative_to(REPO_ROOT).as_posix() and not record_path.startswith("/")
        assert (REPO_ROOT / record_path).is_file()
        assert acquired == aware_utc(record["selection"]["scene"]["acquired"])
        assert season in ("winter", "spring", "summer", "autumn")
    assert not pg_store.db.execute("SELECT 1 FROM cei.scene WHERE record_path LIKE '/%%' OR record_path LIKE '%%Users%%'").fetchall()


def test_scene_metadata_and_features_equal_the_json(pg_store, loaded):
    for path in REAL_RECORDS:
        r = _json(path)
        scene, f, mask, usability = r["selection"]["scene"], r["features"], r["quality_mask"], r["usability"]
        row = pg_store.db.execute(
            "SELECT s.cloud_cover_fraction, s.cloud_cover_source_value, s.cloud_cover_source_unit, s.platform, s.tile,"
            " s.processing_baseline, s.sun_elevation_deg, s.collection, s.catalog_endpoint, s.aoi_geojson,"
            " s.aoi_min_lon, s.aoi_min_lat, s.aoi_max_lon, s.aoi_max_lat, s.clear_water_fraction,"
            " s.usable_by_automated_criteria, s.manual_review_note, s.attribution, s.scientific_caveat,"
            " s.footprint_geojson, s.software_git_commit, s.clear_fraction,"
            " f.feature_extent, f.pixel_count, f.covered_pixel_count, f.clear_valid_pixel_count, f.excluded_pixel_count,"
            " f.clear_valid_fraction, f.water_pixel_count, f.water_pixels_ndwi_would_exclude, f.median_ndwi_water,"
            " f.median_red_reflectance_water, f.median_green_reflectance_water, f.median_red_green_ratio_water,"
            " f.tile_coverage_of_aoi, f.scl_water_pixel_count, f.quality_mask_rule, f.quality_mask, f.interpretation,"
            " f.validation_status, f.provider_features, f.features_csv_sha256, f.band_count"
            " FROM cei.scene s JOIN cei.scene_feature f USING (scene_id) WHERE s.provider_scene_id = %s",
            (scene["id"],)).fetchone()
        lons = [p[0] for p in r["request"]["aoi"]["coordinates"][0]]
        lats = [p[1] for p in r["request"]["aoi"]["coordinates"][0]]
        expected = (
            scene["cloud_cover_percent"] / 100, scene["cloud_cover_percent"], "percent", scene["platform"], scene["tile"],
            scene["processing_baseline"], scene["sun_elevation_degrees"], r["catalog"]["collection"], r["catalog"]["endpoint"],
            r["request"]["aoi"], min(lons), min(lats), max(lons), max(lats), usability["clear_water_fraction"],
            usability["usable_by_automated_criteria"], usability["manual_review"], r["attribution"], r["scientific_caveat"],
            None, None, None,
            "aoi", f["aoi_pixels_full"], f["pixel_count_in_aoi"], mask["clear_valid_pixels"], mask["excluded_pixels"],
            f["clear_valid_pixel_fraction"], f["ndwi_water_pixel_count"], f["scl_water_pixels_ndwi_would_exclude"],
            f["median_ndwi_ndwi_water"], f["median_red_reflectance_ndwi_water"], f["median_green_reflectance_ndwi_water"],
            f["median_red_green_ratio_ndwi_water"], f["tile_coverage_of_aoi"], f["scl_water_pixel_count"],
            f["quality_mask"], mask, f["interpretation"], "unvalidated", f,
            hashlib.sha256((path.parent / "scene_features.csv").read_bytes()).hexdigest(), None)
        assert row[0] == pytest.approx(expected[0], rel=1e-12)       # the one converted number: percent / 100
        assert row[1:] == expected[1:], scene["id"]
        checks = dict(pg_store.db.execute(
            "SELECT check_name, passed FROM cei.scene_check c JOIN cei.scene s USING (scene_id) "
            "WHERE s.provider_scene_id = %s", (scene["id"],)).fetchall())
        assert checks == usability["checks"]
        failed = pg_store.db.execute("SELECT failed_checks FROM cei.v_scene_conditions WHERE provider_scene_id = %s",
                                     (scene["id"],)).fetchone()[0]
        assert failed == sorted(usability["failed_checks"])


def _expected_conditions(record: dict) -> dict[str, dict]:
    """Independent restatement of DATA_MODEL.md 3.11 for one record: variable -> expected row."""
    context, stations = record["station_context"], record["station_context"]["stations"]
    plan = [("noaa_water_level", "water_level", "m", "value", None, "noaa_coops", stations["noaa"]),
            ("noaa_wind", "wind_speed", "m/s", "value", None, "noaa_coops", stations["noaa"]),
            ("noaa_wind", "wind_direction", "deg_true", "wind_direction_degrees", "degrees true", "noaa_coops", stations["noaa"]),
            ("noaa_wind", "wind_gust", "m/s", "wind_gust", None, "noaa_coops", stations["noaa"]),
            ("usgs_instantaneous_discharge", "discharge", "m3/s", "value", None, "usgs_waterdata", stations["usgs"]),
            ("usgs_tidally_filtered_discharge", "discharge_tidally_filtered", "m3/s", "value", None, "usgs_waterdata", stations["usgs"])]
    out = {}
    for key, variable, unit, value_field, fixed_unit, source_id, station_id in plan:
        entry = context[key]
        o = entry["observation"]
        original = o[value_field] if o else None
        matched = bool(entry["matched"] and original is not None)
        original_unit = (fixed_unit or o["units"]) if matched else None
        value = original
        if matched and original_unit == "ft^3/s":
            value = original * FT3S_TO_M3S
        out[variable] = {
            "unit": unit, "source_id": source_id, "station_id": station_id, "record_key": key, "matched": matched,
            "tolerance_minutes": entry["tolerance_minutes"], "offset_minutes": entry["nearest_offset_minutes"],
            "matched_timestamp_utc": aware_utc(o["timestamp_utc"]) if matched else None,
            "value": value if matched else None, "original_value": original if matched else None,
            "original_unit": original_unit,
            "vertical_datum": o.get("datum") if matched else None,
            "quality_flag": (o.get("quality_level") if source_id == "noaa_coops" else o.get("quality")) if matched else None,
            "qualifier": (o.get("quality") if source_id == "noaa_coops" else o.get("qualifier")) if matched else None,
            "records_returned": entry["records_returned"], "non_null_records": entry["non_null_records"],
            "error": entry.get("error"),
        }
    return out


CONDITION_COLUMNS = ("unit", "source_id", "station_id", "record_key", "matched", "tolerance_minutes", "offset_minutes",
                     "matched_timestamp_utc", "value", "original_value", "original_unit", "vertical_datum",
                     "quality_flag", "qualifier", "records_returned", "non_null_records", "error")


def _stored_conditions(conn, provider_scene_id: str) -> dict[str, dict]:
    rows = conn.execute(
        f"SELECT c.variable, {', '.join('c.' + c for c in CONDITION_COLUMNS)} FROM cei.scene_condition c "
        "JOIN cei.scene s USING (scene_id) WHERE s.provider_scene_id = %s", (provider_scene_id,)).fetchall()
    conn.rollback()
    return {row[0]: dict(zip(CONDITION_COLUMNS, row[1:])) for row in rows}


def test_conditions_equal_the_json_after_the_documented_unit_conversion(pg_store, loaded):
    converted = 0
    for path in REAL_RECORDS:
        record = _json(path)
        stored = _stored_conditions(pg_store.db, record["selection"]["scene"]["id"])
        expected = _expected_conditions(record)
        assert set(stored) == set(expected)
        for variable, want in expected.items():
            got = stored[variable]
            if want["value"] is not None:
                assert got.pop("value") == pytest.approx(want.pop("value"), rel=1e-12), (path, variable)
            assert got == want, (path.parent.name, variable)
            if want["original_unit"] == "ft^3/s":
                converted += 1
                assert got["unit"] == "m3/s" and got["original_value"] == record["station_context"][want["record_key"]]["observation"]["value"]
    assert converted >= 49        # instantaneous and tidally filtered discharge, ft^3/s -> m3/s; 49 on the first 25 records


def test_tide_changes_equal_the_json(pg_store, loaded):
    for path in REAL_RECORDS:
        record = _json(path)
        rows = pg_store.db.execute(
            "SELECT t.record_key, t.source_id, t.station_id, t.lookback_hours, t.tolerance_minutes, t.at_timestamp_utc,"
            " t.at_value_m, t.before_timestamp_utc, t.before_value_m, t.change_m, t.direction, t.vertical_datum, t.error"
            " FROM cei.scene_tide_change t JOIN cei.scene s USING (scene_id) WHERE s.provider_scene_id = %s",
            (record["selection"]["scene"]["id"],)).fetchall()
        assert len(rows) == len(record["tide_context"]) == 2
        for key, source_id, station_id, lookback, tolerance, at_t, at_v, before_t, before_v, change, direction, datum, error in rows:
            t = record["tide_context"][key]
            assert (source_id, station_id) == ("noaa_coops", t["at_overpass"]["station"]) and key.endswith(station_id)
            assert (lookback, tolerance) == (t["lookback_hours"], t["match_tolerance_minutes"])
            assert (at_t, at_v) == (aware_utc(t["at_overpass"]["timestamp_utc"]), t["at_overpass"]["value"])
            assert (before_t, before_v) == (aware_utc(t["before"]["timestamp_utc"]), t["before"]["value"])
            assert (change, direction, datum, error) == (t["change_m"], t["direction"], "MLLW", None)
    stations = dict(pg_store.db.execute("SELECT station_id, metadata_status FROM cei.station").fetchall())
    assert stations == {"9439040": "placeholder", "9440581": "placeholder", "USGS-14246900": "placeholder"}


def test_tide_defaults_match_the_sentinel_module():
    from estuary_intelligence import first_scene_sentinel as fss
    assert (scenes.TIDE_LOOKBACK_HOURS, scenes.TIDE_MATCH_MINUTES) == (fss.TIDE_LOOKBACK_HOURS, fss.TIDE_MATCH_MINUTES)


# --- FR-14 / NFR-01: reload -----------------------------------------------------

def test_reload_is_idempotent(pg_store, loaded):
    before = _snapshot(pg_store.db)
    ids = dict(pg_store.db.execute("SELECT provider_scene_id, scene_id FROM cei.scene").fetchall())
    again = load_scene_records(REAL_DIR, pg_store)
    assert again.ok and len(again.loaded) == N_REAL and again.run_id != loaded.run_id
    assert _snapshot(pg_store.db) == before
    assert dict(pg_store.db.execute("SELECT provider_scene_id, scene_id FROM cei.scene").fetchall()) == ids
    assert pg_store.db.execute("SELECT DISTINCT load_run_id FROM cei.scene").fetchall() == [(again.run_id,)]
    assert counts(pg_store.db, "ingest_run", "station") == {"ingest_run": 2, "station": 3}


def test_reloading_a_changed_record_replaces_its_rows_without_leftovers(pg_store, tmp_path):
    first = _copy_scene(WIND_MATCHED, tmp_path / "a")
    load_scene_records(first, pg_store, repo_root=tmp_path)
    scene_id = _scene_id(pg_store.db, WIND_MATCHED)

    def edit(record):                    # test input only: drop the tide context and one check
        del record["tide_context"]
        del record["usability"]["checks"]["tile_covers_aoi"]
    second = _copy_scene(WIND_MATCHED, tmp_path / "b", edit)
    report = load_scene_records(second, pg_store, repo_root=tmp_path)
    assert report.ok and _scene_id(pg_store.db, WIND_MATCHED) == scene_id
    assert counts(pg_store.db, *SCENE_TABLES) == {
        "scene": 1, "scene_feature": 1, "scene_check": 7, "scene_condition": 6, "scene_tide_change": 0}
    path, sha = pg_store.db.execute("SELECT record_path, record_sha256 FROM cei.scene").fetchone()
    assert path == f"b/{WIND_MATCHED}/first_scene_record.json" and sha == hashlib.sha256(second.read_bytes()).hexdigest()


def test_a_scene_whose_median_red_is_just_below_zero_loads_and_validates(pg_store, tmp_path):
    """Sentinel stores small negative results over dark water, and the processor keeps them (migration 0009)."""
    from estuary_intelligence.pg import validate

    def edit(record):                    # test input only: no real scene is this dark
        record["features"]["median_red_reflectance_ndwi_water"] = -0.0004
        record["features"]["median_red_green_ratio_ndwi_water"] = -0.02
    report = load_scene_records(_copy_scene(WIND_MATCHED, tmp_path, edit), pg_store, repo_root=tmp_path)
    assert report.ok, report.rejected
    assert pg_store.db.execute("SELECT median_red_reflectance_water, median_red_green_ratio_water "
                               "FROM cei.scene_feature").fetchall() == [(-0.0004, -0.02)]
    checks = {result.name: result for result in validate.run_checks(pg_store.db)}
    assert checks["values_outside_hard_ranges"].passed


# --- FR-15: malformed records ---------------------------------------------------

def _set(path: str, value):
    def edit(record):
        node = record
        *parents, last = path.split(".")
        for key in parents:
            node = node[key]
        node[last] = value
    return edit


def _delete(path: str):
    def edit(record):
        node = record
        *parents, last = path.split(".")
        for key in parents:
            node = node[key]
        del node[last]
    return edit


MALFORMED = {
    "not_json": (None, '{"schema_version": "1.1", "mode": ', "not valid JSON"),
    "not_an_object": (None, "[1, 2, 3]", "JSON object"),
    "nan_value": (None, '{"schema_version": NaN}', "non-finite"),
    "missing_scene_id": (_delete("selection.scene.id"), None, "selection.scene.id"),
    "missing_selection": (_delete("selection"), None, "record.selection"),
    "missing_aoi": (_delete("request.aoi"), None, "request.aoi"),
    "naive_acquired": (_set("selection.scene.acquired", "2026-10-21T19:21:54"), None, "no time zone"),
    "bad_acquired": (_set("selection.scene.acquired", "yesterday"), None, "ISO-8601"),
    "naive_observation_time": (_set("station_context.noaa_water_level.observation.timestamp_utc", "2026-10-21T19:24:00"),
                               None, "no time zone"),
    "matched_without_observation": (_set("station_context.noaa_water_level.observation", None), None,
                                    "station_context.noaa_water_level.observation"),
    "missing_condition_entry": (_delete("station_context.usgs_instantaneous_discharge"), None,
                                "station_context.usgs_instantaneous_discharge"),
    "unknown_condition_entry": (_set("station_context.synthetic_extra", {"matched": False}), None, "no mapping"),
    "text_where_number": (_set("station_context.noaa_water_level.observation.value", "0.45"), None, "must be a number"),
    "unknown_unit": (_set("station_context.usgs_instantaneous_discharge.observation.units", "acre-ft/day"), None,
                     "cannot convert"),
    "offset_beyond_tolerance": (_set("station_context.noaa_water_level.nearest_offset_minutes", 45.0), None,
                                "exceeds the tolerance"),
    "cloud_out_of_range": (_set("selection.scene.cloud_cover_percent", 250.0), None, "cloud cover"),
    "unknown_provider": (_set("provider", "landsat-9"), None, "unknown provider"),
    "unknown_mode": (_set("mode", "simulated"), None, "record.mode"),
    # A new layout may have renamed an optional field, which would load as NULL without a word.
    "unknown_schema_version": (_set("schema_version", "9.9"), None, "schema_version is '9.9'"),
    "schema_version_of_the_other_provider": (_set("schema_version", "1.0"), None, "schema_version is '1.0'"),
    "real_scene_with_synthetic_id": (_set("selection.scene.id", "SYNTHETIC_S2"), None, "SYNTHETIC_"),
    "check_not_boolean": (_set("usability.checks.wind_matched", "no"), None, "true or false"),
    # These pass the explicit validation; the database constraints are the backstop.
    "db_tide_direction_against_sign": (_set("tide_context.astoria_9439040.direction", "steady"), None,
                                       "scene_tide_change_direction_matches"),
    "db_reflectance_out_of_range": (_set("features.median_red_reflectance_ndwi_water", 2.5), None, "refused by the database"),
    "db_wind_direction_out_of_range": (_set("station_context.noaa_wind.observation.wind_direction_degrees", 400.0), None,
                                       "scene_condition_wind_direction_range"),
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_one_malformed_record_is_rejected_whole_and_the_others_load(case, pg_store, tmp_path):
    edit, raw, reason_part = MALFORMED[case]
    good = [_copy_scene(name, tmp_path) for name in (WIND_UNMATCHED, "S2C_T10TDS_20260916T191726_L2A")]
    bad = _copy_scene(WIND_MATCHED, tmp_path, edit, raw)

    report = load_scene_records(tmp_path, pg_store, repo_root=tmp_path)

    assert not report.ok and report.status == "failed" and report.files_read == 3
    assert sorted(s.provider_scene_id for s in report.loaded) == sorted(p.parent.name for p in good)
    rejected, = report.rejected
    assert rejected.path == f"{WIND_MATCHED}/first_scene_record.json"          # path, and not an absolute one
    assert reason_part in rejected.reason, rejected.reason
    # Rejected whole: no scene and no child row of the bad record; the good ones are complete.
    assert _scene_id(pg_store.db, WIND_MATCHED) is None and _scene_id(pg_store.db, "SYNTHETIC_S2") is None
    assert counts(pg_store.db, *SCENE_TABLES) == {
        "scene": 2, "scene_feature": 2, "scene_check": 16, "scene_condition": 12, "scene_tide_change": 4}
    status, requests_made, written, error = pg_store.db.execute(
        "SELECT status, requests, observations, error FROM cei.ingest_run").fetchone()
    assert (status, requests_made, written) == ("failed", 3, 2)
    assert "1 of 3 record(s) rejected" in error and rejected.path in error and str(tmp_path) not in error
    assert bad.is_file()


def test_a_unit_that_only_the_python_side_knows_is_a_rejection_and_the_others_load(pg_url, tmp_path, monkeypatch, capsys):
    """A converter added to units.py without a rule in the schema: the row is refused by name, not with a traceback."""
    from estuary_intelligence.ingest import units

    monkeypatch.setitem(units._CONVERTERS, ("knots", "m/s"), lambda v: v * 1852 / 3600)
    _copy_scene(WIND_UNMATCHED, tmp_path)
    _copy_scene(WIND_MATCHED, tmp_path, _set("station_context.noaa_wind.observation.units", "knots"))
    assert cli.main(["load-scenes", str(tmp_path), "--database-url", pg_url]) == 1
    captured = capsys.readouterr()
    rejected, = [line for line in captured.err.splitlines() if "REJECTED" in line]
    assert WIND_MATCHED in rejected and "scene_condition_conversion" in rejected
    assert "Traceback" not in captured.err and "1 rejected" in captured.out


def test_cli_exits_non_zero_when_a_record_is_rejected(pg_url, tmp_path, capsys):
    _copy_scene(WIND_UNMATCHED, tmp_path)
    assert cli.main(["load-scenes", str(tmp_path), "--database-url", pg_url]) == 0
    _copy_scene(WIND_MATCHED, tmp_path, _delete("selection.scene.id"))
    assert cli.main(["load-scenes", str(tmp_path), "--database-url", pg_url]) == 1
    captured = capsys.readouterr()
    # Outside the repository the path is reduced to <folder>/<file>: never an absolute path.
    assert f"REJECTED {WIND_MATCHED}/first_scene_record.json: " in captured.err and str(tmp_path) not in captured.err
    assert "selection.scene.id" in captured.err and "1 rejected" in captured.out
    assert pg_url not in captured.out + captured.err
    assert cli.main(["load-scenes", str(tmp_path / "missing" / "first_scene_record.json"), "--database-url", pg_url]) == 1


def test_missing_file_and_second_record_for_the_same_scene_are_rejected(pg_store, tmp_path):
    first = _copy_scene(WIND_MATCHED, tmp_path / "a")
    duplicate = _copy_scene(WIND_MATCHED, tmp_path / "b")
    missing = tmp_path / "c" / "first_scene_record.json"
    report = load_scene_records([first, duplicate, missing], pg_store, repo_root=tmp_path)
    assert [s.path for s in report.loaded] == [f"a/{WIND_MATCHED}/first_scene_record.json"]
    reasons = {r.path: r.reason for r in report.rejected}
    assert "second record for scene" in reasons[f"b/{WIND_MATCHED}/first_scene_record.json"]
    assert "cannot read the file" in reasons["c/first_scene_record.json"]
    assert counts(pg_store.db, "scene")["scene"] == 1


def test_parse_scene_record_is_pure_and_requires_file_lineage_for_real_scenes():
    record = _json(REAL_DIR / WIND_MATCHED / "first_scene_record.json")
    untouched = copy.deepcopy(record)
    parsed = parse_scene_record(record, record_path="x/first_scene_record.json", record_sha256="0" * 64)
    assert record == untouched and parsed.scene["provider"] == "sentinel-2-l2a" and len(parsed.conditions) == 6
    with pytest.raises(SceneRecordError, match="path and SHA-256"):
        parse_scene_record(record)


# --- FR-16: gaps stay gaps -------------------------------------------------------

def test_unmatched_wind_is_stored_as_unmatched_null_rows(pg_store, tmp_path):
    record = _json(REAL_DIR / WIND_UNMATCHED / "first_scene_record.json")
    assert record["station_context"]["noaa_wind"]["matched"] is False
    load_scene_records(REAL_DIR / WIND_UNMATCHED, pg_store)
    stored = _stored_conditions(pg_store.db, WIND_UNMATCHED)
    for variable, unit in (("wind_speed", "m/s"), ("wind_direction", "deg_true"), ("wind_gust", "m/s")):
        row = stored[variable]
        assert row["matched"] is False and row["unit"] == unit and row["station_id"] == "9439040"
        assert (row["value"], row["original_value"], row["original_unit"], row["matched_timestamp_utc"],
                row["offset_minutes"]) == (None, None, None, None, None)
        assert (row["tolerance_minutes"], row["records_returned"], row["error"]) == (60, 0, "ValueError")
    view = pg_store.db.execute(
        "SELECT wind_speed_matched, wind_speed_ms, wind_direction_deg_true, wind_gust_ms, water_level_matched,"
        " conditions_recorded, conditions_matched, failed_checks FROM cei.v_scene_conditions").fetchone()
    assert view == (False, None, None, None, True, 6, 3, ["wind_matched"])
    assert not pg_store.db.execute("SELECT 1 FROM cei.scene_condition WHERE NOT matched AND value IS NOT NULL").fetchall()


def test_blank_wind_direction_in_a_matched_wind_reading_is_unmatched_not_guessed(pg_store, tmp_path):
    path = _copy_scene(WIND_MATCHED, tmp_path, _set("station_context.noaa_wind.observation.wind_direction_degrees", None))
    assert load_scene_records(path, pg_store, repo_root=tmp_path).ok
    stored = _stored_conditions(pg_store.db, WIND_MATCHED)
    assert stored["wind_speed"]["matched"] is True and stored["wind_gust"]["matched"] is True
    direction = stored["wind_direction"]
    assert (direction["matched"], direction["value"], direction["original_value"], direction["matched_timestamp_utc"]) == (
        False, None, None, None)


def test_tidally_filtered_discharge_gap_in_the_real_records_is_null(pg_store, loaded):
    gaps = [p for p in REAL_RECORDS if not _json(p)["station_context"]["usgs_tidally_filtered_discharge"]["matched"]]
    assert len(gaps) == 1
    row = _stored_conditions(pg_store.db, gaps[0].parent.name)["discharge_tidally_filtered"]
    assert (row["matched"], row["value"], row["original_value"]) == (False, None, None)


# --- FR-17: the SYNTHETIC PlanetScope dry-run record -----------------------------

@pytest.fixture(scope="module")
def synthetic_planet_record(tmp_path_factory):
    """A PlanetScope first-scene record made by the existing dry-run path: fabricated catalog,
    rasters and station values from ``synthetic.SyntheticSession``. No network, no Planet data."""
    from datetime import date
    from estuary_intelligence.first_scene import run_first_scene

    out = tmp_path_factory.mktemp("synthetic_planet")
    aoi = json.loads((REPO_ROOT / "config" / "aoi.geojson").read_text(encoding="utf-8"))
    aoi = aoi["features"][0]["geometry"] if aoi.get("type") == "FeatureCollection" else aoi.get("geometry", aoi)
    record, path = run_first_scene(aoi=aoi, start=date(2026, 7, 1), end=date(2026, 7, 2), dry_run=True,
                                   output_dir=out / "out", raw_dir=out / "raw")
    assert record["mode"] == "dry_run_synthetic" and record["selection"]["scene"]["id"].startswith("SYNTHETIC_")
    return path


def test_planet_dry_run_record_loads_as_synthetic(pg_store, synthetic_planet_record):
    path = synthetic_planet_record
    record = _json(path)
    report = load_scene_records(path, pg_store, repo_root=path.parents[2])
    assert report.ok and report.loaded[0].data_origin == "synthetic"
    scene_id = record["selection"]["scene"]["id"]
    row = pg_store.db.execute(
        "SELECT provider, data_origin, record_mode, data_origin_note, cloud_cover_fraction, cloud_cover_source_unit,"
        " clear_fraction, item_type, instrument, record_schema_version, record_sha256, record_path, software_git_commit,"
        " input_files, provider_metadata ? 'account_check', attribution FROM cei.scene WHERE provider_scene_id = %s",
        (scene_id,)).fetchone()
    selected, provenance = record["selection"]["scene"], record["scene_provenance"]
    assert row[:4] == ("planetscope", "synthetic", "dry_run_synthetic", record["data_origin"])
    assert row[4:10] == (selected["cloud_cover"], "fraction", selected["clear_percent"] / 100, "PSScene", "SYNTHETIC", "1.0")
    assert row[10] == hashlib.sha256(path.read_bytes()).hexdigest() and not row[11].startswith("/")
    assert row[12] == provenance["software"]["git_commit"] and row[13] == provenance["inputs"]
    assert row[14] is False and row[15] == record["attribution"]

    f = provenance["features"]
    feature = pg_store.db.execute(
        "SELECT feature_extent, pixel_count, water_pixel_count, clear_valid_fraction, water_fraction_of_clear,"
        " water_pixels_ndwi_would_exclude, median_ndwi_water, median_red_reflectance_water,"
        " median_green_reflectance_water, median_red_green_ratio_water, band_count, water_mask_mode,"
        " validation_status, provider_features, covered_pixel_count, quality_mask FROM cei.scene_feature").fetchone()
    assert feature == ("full_raster", f["pixel_count"], f["water_pixel_count"], f["clear_valid_fraction"],
                       f["water_fraction_of_clear"], f["water_pixels_that_ndwi_would_exclude"], f["median_ndwi_water"],
                       f["median_red_reflectance_water"], f["median_green_reflectance_water"],
                       f["median_red_green_ratio_water"], f["band_count"], f["water_mask_mode"], "unvalidated", f, None, None)

    stored, expected = _stored_conditions(pg_store.db, scene_id), _expected_conditions(record)
    for variable, want in expected.items():
        got = stored[variable]
        assert got.pop("value") == pytest.approx(want.pop("value"), rel=1e-12)
        assert got == want
    stored = _stored_conditions(pg_store.db, scene_id)
    assert stored["wind_direction"]["value"] == 290.0 and stored["discharge"]["value"] == pytest.approx(250000 * FT3S_TO_M3S)
    assert counts(pg_store.db, "scene_tide_change", "scene_check") == {"scene_tide_change": 0, "scene_check": 6}
    # The run and the placeholder stations it had to create are labeled synthetic too.
    assert pg_store.db.execute("SELECT data_origin, status FROM cei.ingest_run").fetchall() == [("synthetic", "succeeded")]
    assert set(pg_store.db.execute("SELECT data_origin, metadata_status FROM cei.station").fetchall()) == {("synthetic", "placeholder")}
    assert pg_store.db.execute("SELECT data_origin FROM cei.v_scene_conditions").fetchall() == [("synthetic",)]


def test_real_and_synthetic_records_stay_distinguishable_in_one_database(pg_store, synthetic_planet_record):
    load_scene_records(synthetic_planet_record, pg_store, repo_root=synthetic_planet_record.parents[2])
    mixed = load_scene_records([REAL_DIR / WIND_MATCHED, synthetic_planet_record], pg_store,
                               repo_root=REPO_ROOT)
    assert mixed.ok and sorted(s.data_origin for s in mixed.loaded) == ["real", "synthetic"]
    rows = pg_store.db.execute("SELECT provider, data_origin, left(provider_scene_id, 10) = 'SYNTHETIC_' FROM cei.scene ORDER BY 1").fetchall()
    assert rows == [("planetscope", "synthetic", True), ("sentinel-2-l2a", "real", False)]
    # A run that writes any real scene is a real run; stations a real record needs become real placeholders.
    assert pg_store.db.execute("SELECT data_origin FROM cei.ingest_run ORDER BY started_at_utc").fetchall() == [("synthetic",), ("real",)]
    assert set(pg_store.db.execute("SELECT data_origin FROM cei.station").fetchall()) == {("real",)}
    assert counts(pg_store.db, "scene")["scene"] == 2


def test_dry_run_record_claiming_to_be_live_is_rejected(pg_store, synthetic_planet_record, tmp_path):
    record = _json(synthetic_planet_record)
    record["mode"] = "live"              # test input only: a synthetic scene id must not pass as real
    target = tmp_path / "scene" / "first_scene_record.json"
    target.parent.mkdir()
    target.write_text(json.dumps(record), encoding="utf-8")
    report = load_scene_records(target, pg_store, repo_root=tmp_path)
    assert not report.ok and "SYNTHETIC_" in report.rejected[0].reason and counts(pg_store.db, "scene")["scene"] == 0


# --- plumbing --------------------------------------------------------------------

def test_loader_accepts_a_plain_connection_and_a_stored_provider_station_is_kept(pg_conn):
    from estuary_intelligence.ingest.core import Station
    store = PgStore(conn=pg_conn)
    store.ensure_source("noaa_coops")
    store.upsert_stations([Station("noaa_coops", "9439040", "Astoria", 46.2073, -123.7683)])
    store.commit()
    report = load_scene_records(REAL_DIR / WIND_MATCHED, pg_conn)
    assert report.ok and not pg_conn.closed
    stations = dict(pg_conn.execute("SELECT station_id, metadata_status FROM cei.station").fetchall())
    assert stations == {"9439040": "provider", "9440581": "placeholder", "USGS-14246900": "placeholder"}


def test_loading_does_not_modify_the_record_files(pg_store):
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in REAL_RECORDS}
    load_scene_records(REAL_DIR, pg_store)
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in REAL_RECORDS} == before
