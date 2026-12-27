"""Data-validation command tests (AC-20; FR-27, FR-28).

The clean SYNTHETIC seed must pass. Each failure case breaks one row inside a transaction
that is rolled back, or in a temporary database that is dropped. The record files written
here are SYNTHETIC test documents, not scene records of any real acquisition.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from _readlayer_fixtures import (SCENE_A, SCENE_B, ro_conn, scratch_url, seeded_url,  # noqa: E402,F401
                                 sql_conn, table_counts)

pytest.importorskip("psycopg")
from estuary_intelligence.pg import validate  # noqa: E402

ERROR_CHECKS = {
    "scenes_without_features", "scenes_missing_expected_conditions",
    "matched_conditions_null_or_beyond_tolerance", "unmatched_conditions_with_value",
    "values_outside_hard_ranges", "condition_unit_conversion_mismatch",
    "usability_flag_disagrees_with_checks", "orphan_scene_children", "orphan_station_references",
    "orphan_run_references", "synthetic_label_mismatch", "fetched_observations_without_raw_file"}
RANGE_WARNINGS = {"observation_values_outside_plausible_range", "condition_values_outside_plausible_range"}
WARNING_CHECKS = RANGE_WARNINGS | {"copied_observations_without_raw_file"}
RECORD_CHECKS = {"record_files_vs_scenes", "record_scene_fields", "record_feature_values",
                 "record_condition_values"}
SCENE_ID_A = "(SELECT scene_id FROM cei.scene WHERE provider_scene_id = 'SYNTHETIC_SEED_PS_20260701_A')"
SCENE_ID_B = "(SELECT scene_id FROM cei.scene WHERE provider_scene_id = 'SYNTHETIC_SEED_PS_20260702_B')"


def by_name(results):
    return {result.name: result for result in results}


# ----------------------------------------------------------------- clean seed

def test_clean_seed_passes_every_check(ro_conn):
    results = validate.run_checks(ro_conn)
    assert {r.name for r in results if r.severity == "error"} == ERROR_CHECKS
    assert {r.name for r in results if r.severity == "warning"} == WARNING_CHECKS
    assert all(r.passed and r.offending == 0 and not r.failed and r.status == "PASS" for r in results)


def test_command_exits_zero_on_the_clean_seed_and_prints_one_line_per_check(seeded_url, capsys):   # AC-20
    before = table_counts(seeded_url)
    assert validate.main(["--database-url", seeded_url]) == 0
    out = capsys.readouterr().out
    lines = [line for line in out.splitlines() if line.startswith(("PASS ", "FAIL ", "WARN "))]
    assert len(lines) == len(ERROR_CHECKS | WARNING_CHECKS)
    assert all(line.startswith("PASS") and "offending=0" in line for line in lines)
    assert "15 checks: 15 passed, 0 warning(s), 0 failed" in out
    assert seeded_url not in out
    assert table_counts(seeded_url) == before


def test_expected_condition_set_is_the_four_station_context_entries():
    assert validate.EXPECTED_CONDITION_VARIABLES == (
        "discharge", "discharge_tidally_filtered", "water_level", "wind_speed")


# ----------------------------------------------------------------- one broken row, rolled back

BREAKAGES = [
    ("scenes_without_features", [f"DELETE FROM cei.scene_feature WHERE scene_id = {SCENE_ID_A}"], 1),
    ("scenes_missing_expected_conditions",
     [f"DELETE FROM cei.scene_condition WHERE scene_id = {SCENE_ID_A} AND variable = 'wind_speed'"], 1),
    ("scenes_missing_expected_conditions",
     [f"DELETE FROM cei.scene_condition WHERE scene_id = {SCENE_ID_A}"], 4),
    ("matched_conditions_null_or_beyond_tolerance",
     ["ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_matched_has_value",
      f"UPDATE cei.scene_condition SET value = NULL, original_value = NULL, original_unit = NULL "
      f"WHERE scene_id = {SCENE_ID_A} AND variable = 'water_level'"], 1),
    ("matched_conditions_null_or_beyond_tolerance",
     ["ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_matched_has_value",
      f"UPDATE cei.scene_condition SET offset_minutes = 999 WHERE scene_id = {SCENE_ID_A} AND variable = 'discharge'"], 1),
    ("unmatched_conditions_with_value",
     ["ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_unmatched_is_empty",
      f"UPDATE cei.scene_condition SET value = 5 WHERE scene_id = {SCENE_ID_B} AND variable = 'wind_speed'"], 1),
    ("values_outside_hard_ranges",
     ["ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_wind_direction_range",
      f"UPDATE cei.scene_condition SET value = 400, original_value = 400 "
      f"WHERE scene_id = {SCENE_ID_A} AND variable = 'wind_direction'"], 1),
    ("values_outside_hard_ranges",
     ["ALTER TABLE cei.scene_feature DROP CONSTRAINT scene_feature_median_red_reflectance_water_check",
      f"UPDATE cei.scene_feature SET median_red_reflectance_water = 2.5 WHERE scene_id = {SCENE_ID_A}"], 1),
    ("values_outside_hard_ranges",      # below 0 is possible for Sentinel (extent aoi), not for Planet
     ["ALTER TABLE cei.scene_feature DROP CONSTRAINT scene_feature_median_red_reflectance_water_check",
      f"UPDATE cei.scene_feature SET median_red_reflectance_water = -0.01 WHERE scene_id = {SCENE_ID_A}"], 1),
    ("values_outside_hard_ranges",
     ["ALTER TABLE cei.scene_feature DROP CONSTRAINT scene_feature_median_red_green_ratio_water_check",
      f"UPDATE cei.scene_feature SET median_red_green_ratio_water = 'Infinity' WHERE scene_id = {SCENE_ID_A}"], 1),
    ("condition_unit_conversion_mismatch",
     ["ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_conversion",
      f"UPDATE cei.scene_condition SET value = value + 1 WHERE scene_id = {SCENE_ID_A} AND variable = 'discharge'"], 1),
    ("usability_flag_disagrees_with_checks",
     [f"UPDATE cei.scene SET usable_by_automated_criteria = false WHERE scene_id = {SCENE_ID_A}"], 1),
    ("usability_flag_disagrees_with_checks",      # usable, and no check that says so
     [f"DELETE FROM cei.scene_check WHERE scene_id = {SCENE_ID_A}"], 1),
    ("condition_unit_conversion_mismatch",
     ["ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_conversion",
      f"UPDATE cei.scene_condition SET original_value = value + 1, original_unit = 'degrees true' "
      f"WHERE scene_id = {SCENE_ID_A} AND variable = 'wind_direction'"], 1),
    ("condition_unit_conversion_mismatch",      # a pair of units that has no rule
     ["ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_conversion",
      f"UPDATE cei.scene_condition SET original_unit = 'knots' "
      f"WHERE scene_id = {SCENE_ID_A} AND variable = 'wind_speed'"], 1),
    ("condition_unit_conversion_mismatch",      # a unit of nothing
     ["ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_conversion",
      f"UPDATE cei.scene_condition SET original_value = NULL WHERE scene_id = {SCENE_ID_A} AND variable = 'wind_speed'"], 1),
    ("values_outside_hard_ranges",
     ["ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_tolerance_finite",
      f"UPDATE cei.scene_condition SET tolerance_minutes = 'NaN' WHERE scene_id = {SCENE_ID_A} "
      "AND variable = 'discharge'"], 1),
    ("values_outside_hard_ranges",
     ["ALTER TABLE cei.scene DROP CONSTRAINT scene_cloud_cover_source_value_finite",
      f"UPDATE cei.scene SET cloud_cover_fraction = NULL, cloud_cover_source_value = 'NaN' WHERE scene_id = {SCENE_ID_A}"],
     1),
    ("values_outside_hard_ranges",
     ["ALTER TABLE cei.scene_tide_change DROP CONSTRAINT scene_tide_change_lookback_finite",
      "UPDATE cei.scene_tide_change SET lookback_hours = 'Infinity' WHERE station_id = 'SYNTHETIC_SEED_TIDE_B'"], 1),
    ("values_outside_hard_ranges",      # a change with one of its two readings missing compares as NULL, not as wrong
     ["ALTER TABLE cei.scene_tide_change DROP CONSTRAINT scene_tide_change_needs_both",
      "UPDATE cei.scene_tide_change SET before_value_m = NULL, before_timestamp_utc = NULL "
      "WHERE station_id = 'SYNTHETIC_SEED_TIDE_B'"], 1),
    ("values_outside_hard_ranges",
     ["ALTER TABLE cei.variable DROP CONSTRAINT variable_plausible_range_finite",
      "UPDATE cei.variable SET plausible_max = 'Infinity' WHERE variable = 'water_level'"], 1),
    ("values_outside_hard_ranges",
     ["ALTER TABLE cei.dataset_range DROP CONSTRAINT dataset_range_plausible_range_finite",
      "UPDATE cei.dataset_range SET plausible_max = 'Infinity' WHERE ctid = (SELECT min(ctid) FROM cei.dataset_range)"], 1),
    ("orphan_station_references",       # the station foreign key is deferred, so the row exists until COMMIT
     [f"UPDATE cei.scene_condition SET station_id = 'SYNTHETIC_MISSING_STATION' "
      f"WHERE scene_id = {SCENE_ID_A} AND variable = 'water_level'"], 1),
    ("orphan_scene_children",
     ["ALTER TABLE cei.scene_check DROP CONSTRAINT scene_check_scene_id_fkey",
      "INSERT INTO cei.scene_check (scene_id, check_name, passed) VALUES (-1, 'synthetic_orphan', true)"], 1),
    ("orphan_run_references",
     ["ALTER TABLE cei.scene DROP CONSTRAINT scene_load_run_id_fkey",
      f"UPDATE cei.scene SET load_run_id = 'SYNTHETIC_MISSING_RUN' WHERE scene_id = {SCENE_ID_A}"], 1),
    ("synthetic_label_mismatch",        # a SYNTHETIC_ station id labelled real
     ["ALTER TABLE cei.station DROP CONSTRAINT station_synthetic_prefix_labeled",
      "INSERT INTO cei.station (source_id, station_id, name, data_origin) "
      "VALUES ('noaa_coops', 'SYNTHETIC_TEST_STATION', 'SYNTHETIC test row', 'real')"], 1),
    ("synthetic_label_mismatch",        # the reverse: a prefixed scene labelled real
     ["ALTER TABLE cei.scene DROP CONSTRAINT scene_synthetic_iff_prefixed",
      "ALTER TABLE cei.scene DROP CONSTRAINT scene_dry_run_is_synthetic",
      "ALTER TABLE cei.scene DROP CONSTRAINT scene_real_has_record_hash",
      f"UPDATE cei.scene SET data_origin = 'real' WHERE scene_id = {SCENE_ID_A}"], 1),
]


@pytest.mark.parametrize("check, statements, offending", BREAKAGES,
                         ids=[f"{i:02d}-{case[0]}" for i, case in enumerate(BREAKAGES)])
def test_one_broken_row_fails_the_named_check(sql_conn, check, statements, offending):
    for statement in statements:
        sql_conn.execute(statement)
    results = by_name(validate.run_checks(sql_conn))
    assert results[check].offending == offending and results[check].failed
    assert results[check].status == "FAIL" and results[check].examples
    assert check in results[check].line() and f"offending={offending}" in results[check].line()
    others = {name for name, result in results.items() if result.failed} - {check}
    assert not others, f"unrelated checks failed: {others}"
    sql_conn.rollback()
    assert all(result.passed for result in validate.run_checks(sql_conn))      # nothing leaked out


def test_an_infinite_original_value_is_out_of_range_and_no_conversion_of_the_value(sql_conn):
    sql_conn.execute("ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_original_value_finite, "
                     "DROP CONSTRAINT scene_condition_conversion")
    sql_conn.execute(f"UPDATE cei.scene_condition SET original_value = 'Infinity' WHERE scene_id = {SCENE_ID_A} "
                     "AND variable = 'discharge'")
    failed = {r.name: r.offending for r in validate.run_checks(sql_conn) if r.failed}
    assert failed == {"values_outside_hard_ranges": 1, "condition_unit_conversion_mismatch": 1}


def test_implausible_values_warn_but_do_not_fail(sql_conn):
    sql_conn.execute("""UPDATE cei.observation SET value = 99, original_value = '99'
                        WHERE station_id = 'SYNTHETIC_SEED_TIDE_A' AND variable = 'water_level'
                          AND timestamp_utc = '2026-07-01T00:00:00Z'""")
    sql_conn.execute(f"""UPDATE cei.scene_condition SET value = 99, original_value = 99
                         WHERE scene_id = {SCENE_ID_A} AND variable = 'water_level'""")
    results = by_name(validate.run_checks(sql_conn))
    for name in RANGE_WARNINGS:
        assert results[name].offending == 1 and results[name].status == "WARN" and not results[name].failed
        assert results[name].line().startswith("WARN")
    assert not [name for name, result in results.items() if result.failed]


# ----------------------------------------------------------------- raw files behind the observations (FR-30)

def test_a_missing_raw_file_fails_for_a_fetch_and_warns_for_a_copy(sql_conn):
    """``ingest`` writes an observation and its raw-file row in one transaction; ``copy-sqlite`` does not promise it."""
    run_id, held = sql_conn.execute(
        "SELECT o.run_id, count(*) FROM cei.observation o WHERE station_id = 'SYNTHETIC_SEED_TIDE_A' GROUP BY 1").fetchone()
    total = sql_conn.execute("SELECT count(*) FROM cei.observation WHERE run_id = %s", (run_id,)).fetchone()[0]
    assert 0 < held <= total
    sql_conn.execute("DELETE FROM cei.raw_file WHERE run_id = %s", (run_id,))
    fetched, copied = "fetched_observations_without_raw_file", "copied_observations_without_raw_file"

    results = by_name(validate.run_checks(sql_conn))
    assert results[fetched].offending == total and results[fetched].status == "FAIL"          # rows, not runs
    assert results[fetched].examples == [f"{total} of run {run_id} (SYNTHETIC_SEED_tide_met)"]
    assert results[copied].passed

    for as_a_copy in ("mode = 'sqlite_copy'", "mode = 'backfill', requests = 0"):             # since 0006, and before
        sql_conn.execute(f"UPDATE cei.ingest_run SET {as_a_copy} WHERE run_id = %s", (run_id,))
        results = by_name(validate.run_checks(sql_conn))
        assert results[copied].offending == total and results[copied].status == "WARN" and results[fetched].passed

    # A raw file stored by another run is the same file; a row that names none is not counted.
    sql_conn.execute("UPDATE cei.observation SET raw_sha256 = NULL WHERE run_id = %s", (run_id,))
    assert by_name(validate.run_checks(sql_conn))[copied].passed


# ----------------------------------------------------------------- the command on a broken database (AC-20)

def test_command_exits_non_zero_and_names_the_failed_check(scratch_url, capsys):
    import psycopg

    with psycopg.connect(scratch_url) as conn:      # a matched condition set to NULL, committed
        conn.execute("ALTER TABLE cei.scene_condition DROP CONSTRAINT scene_condition_matched_has_value")
        conn.execute(f"UPDATE cei.scene_condition SET value = NULL, original_value = NULL, original_unit = NULL "
                     f"WHERE scene_id = {SCENE_ID_A} AND variable = 'water_level'")
    assert validate.main(["--database-url", scratch_url]) == 1
    out = capsys.readouterr().out
    failing = [line for line in out.splitlines() if line.startswith("FAIL ")]
    assert len(failing) == 1 and "matched_conditions_null_or_beyond_tolerance" in failing[0]
    assert "offending=1" in failing[0]
    assert "FAILED: matched_conditions_null_or_beyond_tolerance" in out
    assert "14 passed, 0 warning(s), 1 failed" in out
    assert scratch_url not in out


def test_command_reports_configuration_problems_without_the_url(monkeypatch, capsys, tmp_path, seeded_url):
    monkeypatch.delenv("CEI_DATABASE_URL", raising=False)
    assert validate.main([]) == 2
    assert "CEI_DATABASE_URL" in capsys.readouterr().err
    unreachable_url = "postgresql://marker_user@127.0.0.1:1/marker_database"
    assert validate.main(["--database-url", unreachable_url]) == 2
    captured = capsys.readouterr()
    for fragment in (unreachable_url, "marker_user", "marker_database"):
        assert fragment not in captured.out + captured.err
    assert validate.main(["--database-url", seeded_url, "--records-dir", str(tmp_path / "missing")]) == 2


def test_register_adds_a_validate_subcommand():
    import argparse

    parser = argparse.ArgumentParser()
    validate.register(parser.add_subparsers(dest="command"))
    arguments = parser.parse_args(["validate", "--records-dir", "somewhere"])
    assert arguments.func is validate.run and arguments.records_dir == Path("somewhere")


# ----------------------------------------------------------------- database versus record JSON (FR-28)

RECORD_SCENE = "SYNTHETIC_TEST_S2_20260703_R"


def synthetic_record() -> dict:
    """A SYNTHETIC record in the Sentinel layout (record schema 1.1). Every value is fabricated."""
    def reading(stamp, value):
        return {"timestamp_utc": stamp, "source": "SYNTHETIC", "station": "SYNTHETIC", "variable": "water_level_mllw",
                "value": value, "units": "m", "datum": "MLLW"}

    return {
        "schema_version": "1.1", "created_at_utc": "2026-07-04T00:00:00+00:00", "mode": "dry_run_synthetic",
        "provider": "sentinel-2-l2a", "data_origin": "SYNTHETIC test record; fabricated values.",
        "request": {"aoi": {"type": "Polygon", "coordinates": [[[-124.2, 46.1], [-123.9, 46.1], [-123.9, 46.4],
                                                                 [-124.2, 46.4], [-124.2, 46.1]]]}},
        "selection": {"rule": "SYNTHETIC", "scene": {"id": RECORD_SCENE, "acquired": "2026-07-03T19:21:54+00:00",
                                                      "cloud_cover_percent": 12.5}},
        "station_context": {
            "noaa_water_level": {"matched": True, "tolerance_minutes": 10, "nearest_offset_minutes": 2.1,
                                 "observation": reading("2026-07-03T19:24:00+00:00", 0.75)},
            "noaa_wind": {"matched": False, "tolerance_minutes": 60, "nearest_offset_minutes": None,
                          "observation": None, "error": "ValueError"},
            "usgs_tidally_filtered_discharge": {
                "matched": True, "tolerance_minutes": 60, "nearest_offset_minutes": 21.9,
                "observation": {"timestamp_utc": "2026-07-03T19:00:00+00:00", "value": 240000.0, "units": "ft^3/s"}},
            "usgs_instantaneous_discharge": {
                "matched": True, "tolerance_minutes": 60, "nearest_offset_minutes": 6.9,
                "observation": {"timestamp_utc": "2026-07-03T19:15:00+00:00", "value": 250000.0, "units": "ft^3/s"}},
            "stations": {"noaa": "SYNTHETIC", "usgs": "SYNTHETIC"}},
        "tide_context": {"synthetic_seed_tide_a": {
            "lookback_hours": 3, "match_tolerance_minutes": 10,
            "at_overpass": reading("2026-07-03T19:24:00+00:00", 0.75),
            "before": reading("2026-07-03T16:24:00+00:00", 1.25), "change_m": -0.5, "direction": "falling"}},
        "quality_mask": {"clear_valid_pixels": 800000, "excluded_pixels": 200000},
        "features": {
            "pixel_count_in_aoi": 1000000, "aoi_pixels_full": 1000000, "tile_coverage_of_aoi": 1.0,
            "clear_valid_pixel_fraction": 0.8, "scl_water_pixel_count": 520000, "ndwi_water_pixel_count": 500000,
            "scl_water_pixels_ndwi_would_exclude": 20000, "median_ndwi_ndwi_water": 0.5,
            "median_red_reflectance_ndwi_water": 0.05, "median_green_reflectance_ndwi_water": 0.1,
            "median_red_green_ratio_ndwi_water": 0.5, "interpretation": "SYNTHETIC"},
        "usability": {"clear_water_fraction": 0.5, "min_clear_water_fraction": 0.05, "min_water_pixels": 10000,
                      "checks": {"water_level_matched": True, "wind_matched": False},
                      "failed_checks": ["wind_matched"], "usable_by_automated_criteria": False,
                      "manual_review": "pending: SYNTHETIC test record"},
        "attribution": "SYNTHETIC test record; no data source.",
        "scientific_caveat": "SYNTHETIC test values; not a result.",
    }


def insert_scene_for(conn, record: dict, sha256: str) -> None:
    """Hand-written SQL mirror of the record (independent of the scene loader)."""
    conn.execute("""
        INSERT INTO cei.scene (provider, provider_scene_id, acquired_utc, data_origin, record_mode,
            cloud_cover_fraction, cloud_cover_source_value, cloud_cover_source_unit, aoi_geojson,
            aoi_min_lon, aoi_min_lat, aoi_max_lon, aoi_max_lat, clear_water_fraction, usable_by_automated_criteria,
            manual_review_status, record_schema_version, record_path, record_sha256, attribution,
            scientific_caveat, load_run_id)
        VALUES ('sentinel-2-l2a', %s, '2026-07-03T19:21:54Z', 'synthetic', 'dry_run_synthetic', 0.125, 12.5, 'percent',
            %s::jsonb, -124.2, 46.1, -123.9, 46.4, 0.5, false, 'pending', '1.1', 'synthetic/test/record.json', %s,
            %s, %s, 'SYNTHETIC_SEED_RUN_scenes')""",
                 (RECORD_SCENE, json.dumps(record["request"]["aoi"]), sha256, record["attribution"],
                  record["scientific_caveat"]))
    scene = f"(SELECT scene_id FROM cei.scene WHERE provider_scene_id = '{RECORD_SCENE}')"
    conn.execute(f"""
        INSERT INTO cei.scene_feature (scene_id, feature_extent, pixel_count, covered_pixel_count,
            clear_valid_pixel_count, excluded_pixel_count, clear_valid_fraction, water_pixel_count,
            water_pixels_ndwi_would_exclude, median_ndwi_water, median_red_reflectance_water,
            median_green_reflectance_water, median_red_green_ratio_water, tile_coverage_of_aoi, scl_water_pixel_count)
        VALUES ({scene}, 'aoi', 1000000, 1000000, 800000, 200000, 0.8, 500000, 20000, 0.5, 0.05, 0.1, 0.5, 1.0, 520000)""")
    conn.execute(f"""
        INSERT INTO cei.scene_condition (scene_id, variable, unit, source_id, station_id, record_key, matched,
            tolerance_minutes, matched_timestamp_utc, offset_minutes, value, original_value, original_unit)
        VALUES
        ({scene}, 'water_level', 'm', 'SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_A', 'noaa_water_level', true,
            10, '2026-07-03T19:24:00Z', 2.1, 0.75, 0.75, 'm'),
        ({scene}, 'wind_speed', 'm/s', 'SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_A', 'noaa_wind', false,
            60, NULL, NULL, NULL, NULL, NULL),
        ({scene}, 'discharge_tidally_filtered', 'm3/s', 'SYNTHETIC_SEED_river', 'SYNTHETIC_SEED_RIVER_A',
            'usgs_tidally_filtered_discharge', true, 60, '2026-07-03T19:00:00Z', 21.9, 240000 * 0.028316846592, 240000, 'ft^3/s'),
        ({scene}, 'discharge', 'm3/s', 'SYNTHETIC_SEED_river', 'SYNTHETIC_SEED_RIVER_A',
            'usgs_instantaneous_discharge', true, 60, '2026-07-03T19:15:00Z', 6.9, 250000 * 0.028316846592, 250000, 'ft^3/s')""")
    conn.execute(f"""
        INSERT INTO cei.scene_tide_change (scene_id, source_id, station_id, record_key, lookback_hours,
            tolerance_minutes, at_timestamp_utc, at_value_m, before_timestamp_utc, before_value_m, change_m, direction)
        VALUES ({scene}, 'SYNTHETIC_SEED_tide_met', 'SYNTHETIC_SEED_TIDE_A', 'synthetic_seed_tide_a', 3, 10,
            '2026-07-03T19:24:00Z', 0.75, '2026-07-03T16:24:00Z', 1.25, -0.5, 'falling')""")
    conn.execute(f"""INSERT INTO cei.scene_check (scene_id, check_name, passed)
                     VALUES ({scene}, 'water_level_matched', true), ({scene}, 'wind_matched', false)""")


@pytest.fixture
def record_case(sql_conn, tmp_path):
    """A SYNTHETIC record file plus matching rows, inside a transaction that is rolled back."""
    record = synthetic_record()
    path = tmp_path / "records" / RECORD_SCENE / validate.RECORD_FILE_NAME
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    insert_scene_for(sql_conn, record, hashlib.sha256(path.read_bytes()).hexdigest())
    return sql_conn, tmp_path / "records", record, path


def record_results(conn, directory):
    results = by_name(validate.run_checks(conn, directory))
    assert RECORD_CHECKS <= set(results)
    return results


def test_database_equal_to_the_record_passes(record_case):
    conn, directory, _, _ = record_case
    results = record_results(conn, directory)
    assert all(result.passed for result in results.values()), [r.line() for r in results.values() if not r.passed]
    assert "1 record file(s) read, 1 scene row(s) loaded from a record" in results["record_files_vs_scenes"].description


SCENE_R = f"(SELECT scene_id FROM cei.scene WHERE provider_scene_id = '{RECORD_SCENE}')"


@pytest.mark.parametrize("check, statement", [
    ("record_feature_values", f"UPDATE cei.scene_feature SET median_red_reflectance_water = 0.0501 WHERE scene_id = {SCENE_R}"),
    ("record_feature_values", f"UPDATE cei.scene_feature SET water_pixel_count = 499999 WHERE scene_id = {SCENE_R}"),
    ("record_condition_values", f"UPDATE cei.scene_condition SET value = 0.76, original_value = 0.76 "
                                f"WHERE scene_id = {SCENE_R} AND variable = 'water_level'"),
    ("record_condition_values", f"UPDATE cei.scene_condition SET offset_minutes = 3 "
                                f"WHERE scene_id = {SCENE_R} AND variable = 'discharge'"),
    ("record_condition_values", f"UPDATE cei.scene_tide_change SET change_m = -0.5004 WHERE scene_id = {SCENE_R}"),
    ("record_condition_values", f"DELETE FROM cei.scene_tide_change WHERE scene_id = {SCENE_R}"),
    ("record_scene_fields", f"UPDATE cei.scene SET acquired_utc = acquired_utc + interval '1 second' WHERE scene_id = {SCENE_R}"),
    ("record_scene_fields", f"UPDATE cei.scene SET cloud_cover_fraction = 0.13, cloud_cover_source_value = 13 WHERE scene_id = {SCENE_R}"),
    ("record_scene_fields", f"UPDATE cei.scene_check SET passed = true WHERE scene_id = {SCENE_R}"),
    ("record_files_vs_scenes", f"UPDATE cei.scene SET record_sha256 = repeat('0', 64) WHERE scene_id = {SCENE_R}"),
    ("record_files_vs_scenes", f"DELETE FROM cei.scene WHERE scene_id = {SCENE_R}"),
])
def test_a_stored_value_that_differs_from_the_record_fails(record_case, check, statement):
    conn, directory, _, _ = record_case
    conn.execute(statement)
    results = record_results(conn, directory)
    assert results[check].failed and results[check].offending >= 1 and results[check].examples
    assert RECORD_SCENE in results[check].examples[0]


def test_a_condition_matched_in_the_database_but_not_in_the_record_fails(record_case):
    conn, directory, _, _ = record_case
    conn.execute(f"""UPDATE cei.scene_condition SET matched = true, value = 5, original_value = 5, original_unit = 'm/s',
                     matched_timestamp_utc = '2026-07-03T19:00:00Z', offset_minutes = 21.9
                     WHERE scene_id = {SCENE_R} AND variable = 'wind_speed'""")
    results = record_results(conn, directory)
    assert results["record_condition_values"].failed
    assert "wind_speed" in results["record_condition_values"].examples[0]


def test_record_file_and_scene_counts_must_agree(record_case, tmp_path):
    conn, directory, record, path = record_case
    # A second record with no scene row.
    extra = dict(record, selection={"rule": "SYNTHETIC", "scene": dict(record["selection"]["scene"],
                                                                      id="SYNTHETIC_TEST_S2_NOT_LOADED")})
    other = directory / "not_loaded" / validate.RECORD_FILE_NAME
    other.parent.mkdir()
    other.write_text(json.dumps(extra), encoding="utf-8")
    results = record_results(conn, directory)
    assert results["record_files_vs_scenes"].offending == 1
    assert "SYNTHETIC_TEST_S2_NOT_LOADED has a record file but no scene row" in results["record_files_vs_scenes"].examples
    other.unlink()
    # A scene row that names a record, with no file in the directory.
    empty = tmp_path / "empty"
    empty.mkdir()
    results = record_results(conn, empty)
    assert results["record_files_vs_scenes"].offending == 2            # nothing found, and one scene without its file
    assert f"{RECORD_SCENE} has a scene row loaded from a record but no file was found" in results["record_files_vs_scenes"].examples
    # An unreadable record file is an offending row, not a crash.
    path.write_text("{ not json", encoding="utf-8")
    assert record_results(conn, directory)["record_files_vs_scenes"].failed


def test_a_scene_from_another_folder_is_compared_with_the_file_it_names(record_case, tmp_path, monkeypatch):
    """README section 8 loads one from outputs/. scripts/cei start checks results/first_scenes and must still start."""
    conn, directory, record, path = record_case
    monkeypatch.setattr(validate, "REPO_ROOT", tmp_path)
    conn.execute("UPDATE cei.scene SET record_path = %s WHERE provider_scene_id = %s",
                 (path.relative_to(tmp_path).as_posix(), RECORD_SCENE))
    other = tmp_path / "other" / "S" / validate.RECORD_FILE_NAME             # the folder that is asked for has its own scene
    other.parent.mkdir(parents=True)
    other.write_text(json.dumps(dict(record, selection={"rule": "SYNTHETIC", "scene": dict(
        record["selection"]["scene"], id="SYNTHETIC_TEST_S2_NOT_LOADED")})), encoding="utf-8")
    results = record_results(conn, tmp_path / "other")
    assert results["record_files_vs_scenes"].examples == ["SYNTHETIC_TEST_S2_NOT_LOADED has a record file but no scene row"]
    assert "2 record file(s) read, 1 scene row(s) loaded from a record" in results["record_files_vs_scenes"].description
    conn.execute(f"UPDATE cei.scene_feature SET water_pixel_count = 499999 WHERE scene_id = {SCENE_R}")
    assert record_results(conn, tmp_path / "other")["record_feature_values"].failed        # it is compared, not skipped


@pytest.mark.parametrize("folder, content, way_out", [
    # README section 8: its first command run a second time; its folder cleaned up; a branch without the record.
    ("outputs/first_scene_dry_run", "another", "-m estuary_intelligence.pg load-scenes outputs/first_scene_dry_run"),
    ("outputs/first_scene_dry_run", None, "docs/iee505/README.md section 4, then both commands of its section 8"),
    ("results/first_scenes/one", None, "git switch main"),
    ("outputs/my own", "another", "load-scenes 'outputs/my own'"),
    ("outputs/my own", None, "Make it again and load it"),
])
def test_a_scene_that_differs_from_its_record_file_gets_a_way_out(scratch_url, tmp_path, monkeypatch, capsys, folder, content,
                                                                  way_out):
    """scripts/cei start shows these lines as warnings, and goes on when only checks named record_... fail."""
    import psycopg

    monkeypatch.setattr(validate, "REPO_ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    record, text = synthetic_record(), json.dumps(synthetic_record())
    path = tmp_path / folder / validate.RECORD_FILE_NAME
    with psycopg.connect(scratch_url) as conn:
        insert_scene_for(conn, record, hashlib.sha256(text.encode()).hexdigest())
        conn.execute("UPDATE cei.scene SET record_path = %s WHERE provider_scene_id = %s",
                     (path.relative_to(tmp_path).as_posix(), RECORD_SCENE))
    path.parent.mkdir(parents=True)
    checked = tmp_path / "results" / "first_scenes"
    checked.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    assert validate.main(["--database-url", scratch_url, "--records-dir", str(checked)]) == (0 if folder.startswith("results") else 1)
    capsys.readouterr()
    if content is None:
        path.unlink()
    else:
        path.write_text(json.dumps(dict(record, created_at_utc="2026-07-05T00:00:00+00:00")), encoding="utf-8")
    assert validate.main(["--database-url", scratch_url, "--records-dir", str(checked)]) == 1
    lines = capsys.readouterr().out.splitlines()
    failed = lines[-1].removeprefix("FAILED: ").split(", ")
    assert failed and all(name.startswith("record_") for name in failed)
    notes = [line for line in lines if line.startswith("NOTE: ")]
    assert len(notes) == 1 and RECORD_SCENE in notes[0] and way_out in notes[0], notes
    assert "scripts/cei start" not in notes[0]
    if folder == "results/first_scenes/one":
        assert "no longer in results/first_scenes: " in notes[0]             # an older branch lacks many: one line for all


def test_only_the_checks_against_record_files_are_named_record(record_case):
    """scripts/cei tells by this name which failures do not stop the start."""
    conn, directory, _, _ = record_case
    assert {r.name for r in validate.run_checks(conn, directory) if r.name.startswith("record_")} == RECORD_CHECKS


def test_numeric_tolerance_and_unit_conversion_helpers():
    assert validate.NUMERIC_TOLERANCE == 1e-9 and validate.FT3S_TO_M3S == 0.028316846592
    assert validate._close(1.0, 1.0 + 5e-10) and not validate._close(1.0, 1.0 + 5e-9)
    assert validate._close(7079.211648, 250000 * validate.FT3S_TO_M3S)
    assert validate._close(None, None) and not validate._close(None, 0.0) and not validate._close(0.0, None)
    assert validate._close(True, True) and not validate._close(True, False)
    assert validate._close("rising", "rising") and not validate._close("rising", "falling")
    assert validate._to_canonical(250000.0, "ft^3/s") == pytest.approx(7079.211648)
    assert validate._to_canonical(0.75, "m") == 0.75 and validate._to_canonical(None, "m") is None
