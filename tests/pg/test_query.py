"""Query module tests on the SYNTHETIC seed (AC-12, AC-13, AC-14, AC-18, AC-19, AC-26, AC-30).

Every row read here is fabricated seed data (db/seeds/synthetic_seed.sql). The assertions are
about filtering, ordering, paging and the shape of the result; none is a finding about the
estuary. Expected sets are the seed's scene ids or come from an independent plain-SQL query
on the base tables.
"""
from __future__ import annotations

from pathlib import Path
import re
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from _readlayer_fixtures import (ACQUISITION_ORDER, SCENE_A, SCENE_B, SCENE_C, SCENE_D,  # noqa: E402
                                 ro_conn, scratch_url, seeded_url, sql_conn, table_counts)  # noqa: F401

pytest.importorskip("psycopg")
from estuary_intelligence.pg import query  # noqa: E402
from estuary_intelligence.pg.query import QueryParameterError  # noqa: E402

TIDE_A, TIDE_B, RIVER_A = "SYNTHETIC_SEED_TIDE_A", "SYNTHETIC_SEED_TIDE_B", "SYNTHETIC_SEED_RIVER_A"
FT3S_TO_M3S = 0.028316846592


def ids(result: dict) -> list[str]:
    return [item["provider_scene_id"] for item in result["items"]]


def scenes(conn, **filters) -> list[str]:
    return ids(query.list_scenes(conn, include_synthetic=True, **filters))


def sql_ids(conn, where: str, params=()) -> list[str]:
    """Independent expectation: plain SQL on the base tables, not on the view the module uses."""
    rows = conn.execute("SELECT s.provider_scene_id FROM cei.scene s WHERE " + where
                        + " ORDER BY s.acquired_utc, s.provider_scene_id", params).fetchall()
    return [row[0] for row in rows]


# ----------------------------------------------------------------- synthetic handling

def test_synthetic_rows_are_excluded_by_default(ro_conn):
    result = query.list_scenes(ro_conn)
    assert result == {"total": 0, "limit": query.DEFAULT_LIMIT, "offset": 0, "items": []}
    assert query.get_scene(ro_conn, "planetscope", SCENE_A) is None
    assert query.list_stations(ro_conn)["total"] == 0
    observations = query.list_observations(ro_conn, station_id=TIDE_A, variable="water_level",
                                           start="2026-07-01", end="2026-07-03")
    assert observations["total"] == 0 and observations["items"] == []


def test_include_synthetic_returns_every_seed_scene_in_acquisition_order(ro_conn):
    result = query.list_scenes(ro_conn, include_synthetic=True)
    assert ids(result) == ACQUISITION_ORDER and result["total"] == 4
    assert {item["data_origin"] for item in result["items"]} == {"synthetic"}


# ----------------------------------------------------------------- single filters

def test_date_range_and_provider(ro_conn, sql_conn):                       # AC-12
    got = scenes(ro_conn, start="2026-07-01", end="2026-07-02", provider="planetscope")
    assert got == [SCENE_A, SCENE_B]
    assert got == sql_ids(sql_conn, "s.provider = %s AND s.acquired_utc >= %s AND s.acquired_utc < %s",
                          ("planetscope", "2026-07-01T00:00:00Z", "2026-07-03T00:00:00Z"))


def test_date_only_end_includes_the_day_and_timestamp_end_is_exclusive(ro_conn):
    assert scenes(ro_conn, start="2026-07-03", end="2026-07-03") == [SCENE_D]
    assert scenes(ro_conn, start="2026-07-01T19:20:05Z", end="2026-07-02T19:10:00Z") == [SCENE_A]
    assert scenes(ro_conn, end="2026-07-01T19:20:05Z") == []
    assert scenes(ro_conn, start="2026-07-02T12:10:00-07:00") == [SCENE_B, SCENE_D, SCENE_C]


@pytest.mark.parametrize("provider, expected", [("planetscope", [SCENE_A, SCENE_B, SCENE_C]),
                                                ("sentinel-2-l2a", [SCENE_D])])
def test_provider(ro_conn, provider, expected):
    assert scenes(ro_conn, provider=provider) == expected


def test_automated_usability_and_manual_review(ro_conn, sql_conn):
    assert scenes(ro_conn, usable=True) == [SCENE_A, SCENE_D]
    assert scenes(ro_conn, usable=False) == [SCENE_B, SCENE_C]
    assert scenes(ro_conn, usable=True) == sql_ids(sql_conn, "s.usable_by_automated_criteria")
    assert scenes(ro_conn, manual_review_status="pending") == ACQUISITION_ORDER
    assert scenes(ro_conn, manual_review_status="accepted") == []


def test_season_uses_the_local_calendar_date(ro_conn, sql_conn):           # AC-14
    assert scenes(ro_conn, season="summer") == [SCENE_A, SCENE_B, SCENE_D]
    # Scene C is 2026-12-01T03:00Z, which is 30 November in America/Los_Angeles: autumn, not winter.
    assert scenes(ro_conn, season="autumn") == [SCENE_C]
    assert scenes(ro_conn, season="winter") == [] and scenes(ro_conn, season="spring") == []
    for season in query.SEASONS:
        expected = sql_ids(sql_conn, """
            CASE WHEN extract(month FROM s.acquired_utc AT TIME ZONE 'America/Los_Angeles') IN (12, 1, 2) THEN 'winter'
                 WHEN extract(month FROM s.acquired_utc AT TIME ZONE 'America/Los_Angeles') IN (3, 4, 5) THEN 'spring'
                 WHEN extract(month FROM s.acquired_utc AT TIME ZONE 'America/Los_Angeles') IN (6, 7, 8) THEN 'summer'
                 ELSE 'autumn' END = %s""", (season,))
        assert scenes(ro_conn, season=season) == expected


def test_tide_direction(ro_conn):
    assert scenes(ro_conn, tide_direction="falling") == [SCENE_D]
    assert scenes(ro_conn, tide_direction="rising") == []
    assert scenes(ro_conn, tide_direction="falling", tide_station_id=TIDE_B) == [SCENE_D]
    assert scenes(ro_conn, tide_direction="falling", tide_station_id="NO_SUCH_STATION") == []


_FLIP_TIDE_CHANGE = """
    UPDATE cei.scene_tide_change t
    SET at_value_m = t.before_value_m, before_value_m = t.at_value_m, change_m = -t.change_m,
        direction = CASE t.direction WHEN 'falling' THEN 'rising' WHEN 'rising' THEN 'falling' END
    FROM cei.scene s
    WHERE s.scene_id = t.scene_id AND s.provider_scene_id = %s AND t.station_id = ANY(%s)"""


def _tide_filter_results(url: str) -> dict:
    """``{(direction, station or None): scene ids}`` for every direction at the default and both stations."""
    conn = query.connect_readonly(url)
    try:
        out = {}
        for direction in query.TIDE_DIRECTIONS:
            out[direction, None] = scenes(conn, tide_direction=direction)
            for station in (TIDE_A, TIDE_B):
                out[direction, station] = scenes(conn, tide_direction=direction, tide_station_id=station)
        detail = query.get_scene(conn, "sentinel-2-l2a", SCENE_D, include_synthetic=True)
        out["recorded"] = {t["station_id"]: t["direction"] for t in detail["tide_changes"]}
        out["water_level_station"] = next(c["station_id"] for c in detail["conditions"]
                                          if c["variable"] == "water_level")
        return out
    finally:
        conn.rollback()
        conn.close()


def test_tide_direction_defaults_to_the_water_level_station_and_another_only_by_tide_station_id(scratch_url):
    """FR-20 (working-papers/VERIFICATION.md M-5): one scene, two tide stations whose recorded directions DIFFER.

    Without ``tide_station_id`` the filter tests the direction at the station of the scene's
    water-level condition and nothing else; the other station's direction counts only when
    ``tide_station_id`` names it. SYNTHETIC rows: in a scratch copy of the seed the two readings of
    one station's tide-change row are swapped, so that station reads "rising" while the other
    still reads "falling". Then both rows are swapped, to show the rule follows the data.
    """
    import psycopg

    with psycopg.connect(scratch_url) as conn:
        assert conn.execute(_FLIP_TIDE_CHANGE, (SCENE_D, [TIDE_B])).rowcount == 1
        conn.commit()
    first = _tide_filter_results(scratch_url)
    assert first["water_level_station"] == TIDE_A
    assert first["recorded"] == {TIDE_A: "falling", TIDE_B: "rising"}
    assert first["falling", None] == [SCENE_D]              # default: the water-level station (A)
    assert first["rising", None] == []                      # B is rising, but B is not the default station
    assert first["falling", TIDE_A] == [SCENE_D] and first["rising", TIDE_A] == []
    assert first["rising", TIDE_B] == [SCENE_D] and first["falling", TIDE_B] == []      # only when named
    assert all(first["steady", station] == [] for station in (None, TIDE_A, TIDE_B))

    with psycopg.connect(scratch_url) as conn:               # now A rising, B falling
        assert conn.execute(_FLIP_TIDE_CHANGE, (SCENE_D, [TIDE_A, TIDE_B])).rowcount == 2
        conn.commit()
    second = _tide_filter_results(scratch_url)
    assert second["recorded"] == {TIDE_A: "rising", TIDE_B: "falling"}
    assert second["rising", None] == [SCENE_D] and second["falling", None] == []
    assert second["rising", TIDE_A] == [SCENE_D] and second["falling", TIDE_A] == []
    assert second["falling", TIDE_B] == [SCENE_D] and second["rising", TIDE_B] == []


def test_range_filters_match_only_matched_conditions(ro_conn, sql_conn):
    assert scenes(ro_conn, water_level_min=0.9) == [SCENE_B]
    assert scenes(ro_conn, water_level_max=0.85) == [SCENE_A, SCENE_D]
    # Scene C has no matched water level: even an all-inclusive range does not return it.
    assert scenes(ro_conn, water_level_min=-100, water_level_max=100) == [SCENE_A, SCENE_B, SCENE_D]
    assert scenes(ro_conn, discharge_min=7100, discharge_max=7250) == [SCENE_B]
    assert scenes(ro_conn, discharge_tidally_filtered_max=6000) == []
    # Scene B has no wind within tolerance, scene C has no observations at all.
    assert scenes(ro_conn, wind_speed_min=0) == [SCENE_A, SCENE_D]
    assert scenes(ro_conn, wind_speed_min=0) == sql_ids(sql_conn, """
        EXISTS (SELECT 1 FROM cei.scene_condition c WHERE c.scene_id = s.scene_id
                AND c.variable = 'wind_speed' AND c.matched AND c.value >= 0)""")
    assert scenes(ro_conn, max_cloud_cover_fraction=0.1) == [SCENE_A, SCENE_D]


# ----------------------------------------------------------------- combined filters

def test_falling_tide_and_minimum_filtered_discharge(ro_conn, sql_conn):   # AC-13
    minimum = 6000.0
    result = query.list_scenes(ro_conn, include_synthetic=True, tide_direction="falling",
                               discharge_tidally_filtered_min=minimum)
    assert ids(result) == [SCENE_D]
    for item in result["items"]:
        level = next(c for c in item["conditions"] if c["variable"] == "water_level")
        change = next(t for t in item["tide_changes"] if t["station_id"] == level["station_id"])
        assert change["direction"] == "falling" and change["change"]["value"] < 0
        assert change["lookback_hours"] == 3
        filtered = next(c for c in item["conditions"] if c["variable"] == "discharge_tidally_filtered")
        assert filtered["matched"] and filtered["value"] >= minimum and filtered["unit"] == "m3/s"
    # No seed scene meeting both is missing: the same question asked of the base tables.
    assert ids(result) == sql_ids(sql_conn, """
        EXISTS (SELECT 1 FROM cei.scene_tide_change t
                JOIN cei.scene_condition w ON w.scene_id = t.scene_id AND w.variable = 'water_level'
                     AND w.station_id = t.station_id AND w.source_id = t.source_id
                WHERE t.scene_id = s.scene_id AND t.direction = 'falling')
        AND EXISTS (SELECT 1 FROM cei.scene_condition c WHERE c.scene_id = s.scene_id
                    AND c.variable = 'discharge_tidally_filtered' AND c.matched AND c.value >= %s)""", (minimum,))
    assert scenes(ro_conn, tide_direction="falling", discharge_tidally_filtered_min=7000) == []


def test_filters_combine_with_and(ro_conn):
    assert scenes(ro_conn, season="summer", usable=True, provider="planetscope") == [SCENE_A]
    assert scenes(ro_conn, season="summer", usable=False) == [SCENE_B]
    assert scenes(ro_conn, season="autumn", usable=True) == []
    assert scenes(ro_conn, start="2026-07-01", end="2026-07-03", provider="planetscope", usable=True,
                  manual_review_status="pending", season="summer", water_level_min=0.8, water_level_max=0.9,
                  discharge_tidally_filtered_min=6000, discharge_min=7000, wind_speed_min=5, wind_speed_max=8,
                  max_cloud_cover_fraction=0.05) == [SCENE_A]


# ----------------------------------------------------------------- paging

def test_pages_do_not_overlap_cover_everything_and_agree_on_total(ro_conn):   # AC-18
    pages = [query.list_scenes(ro_conn, include_synthetic=True, limit=1, offset=n) for n in range(5)]
    assert [ids(page) for page in pages] == [[i] for i in ACQUISITION_ORDER] + [[]]
    assert {page["total"] for page in pages} == {4}
    assert all(page["limit"] == 1 for page in pages) and [page["offset"] for page in pages] == list(range(5))
    two = [ids(query.list_scenes(ro_conn, include_synthetic=True, limit=3, offset=n)) for n in (0, 3)]
    assert two[0] + two[1] == ACQUISITION_ORDER


def test_limit_above_the_maximum_is_refused(ro_conn):
    assert ids(query.list_scenes(ro_conn, include_synthetic=True, limit=query.MAX_LIMIT)) == ACQUISITION_ORDER
    for bad in (query.MAX_LIMIT + 1, 0, -1, 1.5, "10", True):
        with pytest.raises(QueryParameterError) as caught:
            query.list_scenes(ro_conn, limit=bad)
        assert caught.value.parameter == "limit"
    with pytest.raises(QueryParameterError) as caught:
        query.list_scenes(ro_conn, offset=-1)
    assert caught.value.parameter == "offset"


# ----------------------------------------------------------------- validation errors

@pytest.mark.parametrize("arguments, parameter", [
    ({"start": "yesterday"}, "start"),
    ({"end": "2026-13-45"}, "end"),
    ({"start": "2026-07-02", "end": "2026-07-01"}, "start"),
    ({"provider": "landsat"}, "provider"),
    ({"provider": "planetscope' OR '1'='1"}, "provider"),
    ({"manual_review_status": "maybe"}, "manual_review_status"),
    ({"season": "freshet"}, "season"),
    ({"tide_direction": "ebb"}, "tide_direction"),
    ({"tide_station_id": "X"}, "tide_station_id"),
    ({"usable": "true"}, "usable"),
    ({"water_level_min": 2, "water_level_max": 1}, "water_level_min"),
    ({"discharge_tidally_filtered_min": 9, "discharge_tidally_filtered_max": 1}, "discharge_tidally_filtered_min"),
    ({"discharge_min": float("nan")}, "discharge_min"),
    ({"wind_speed_max": "fast"}, "wind_speed_max"),
    ({"max_cloud_cover_fraction": 25}, "max_cloud_cover_fraction"),
    ({"include_synthetic": "yes"}, "include_synthetic"),
])
def test_invalid_arguments_name_the_parameter(ro_conn, arguments, parameter):
    with pytest.raises(QueryParameterError) as caught:
        query.list_scenes(ro_conn, **arguments)
    assert caught.value.parameter == parameter
    assert parameter in str(caught.value)


# ----------------------------------------------------------------- shape of a scene

REQUIRED_SCENE_KEYS = {
    "provider", "provider_scene_id", "acquired_utc", "acquired_local_date", "season", "season_start_year",
    "data_origin", "record_mode", "cloud_cover", "clear_fraction", "aoi_bbox",
    "usable_by_automated_criteria", "failed_checks", "manual_review_status", "attribution",
    "scientific_caveat", "conditions", "conditions_recorded", "conditions_matched", "tide_changes", "features"}
UTC_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")


def walk(value, path=""):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield f"{path}/{key}", key, inner
            yield from walk(inner, f"{path}/{key}")
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            yield from walk(inner, f"{path}/{index}")


def test_every_scene_carries_usability_origin_attribution_caveat_and_units(ro_conn):
    result = query.list_scenes(ro_conn, include_synthetic=True)
    by_id = {item["provider_scene_id"]: item for item in result["items"]}
    for item in result["items"]:
        assert REQUIRED_SCENE_KEYS <= set(item)
        assert item["data_origin"] == "synthetic" and item["manual_review_status"] == "pending"
        assert item["attribution"] and item["scientific_caveat"]
        assert isinstance(item["failed_checks"], list)
        assert item["cloud_cover"]["unit"] == "fraction" and 0 <= item["cloud_cover"]["value"] <= 1
        assert item["features"]["validation_status"] == "unvalidated" and item["features"]["note"]
        for measure in item["features"]["values"].values():
            assert set(measure) == {"value", "unit"} and measure["unit"]
        assert item["conditions_recorded"] == len(item["conditions"]) == 6
        for condition in item["conditions"]:
            assert condition["unit"] and condition["station_id"] and condition["tolerance_minutes"] > 0
            if condition["matched"]:
                assert condition["value"] is not None and UTC_Z.match(condition["matched_timestamp_utc"])
                assert condition["offset_minutes"] <= condition["tolerance_minutes"]
            else:
                assert condition["value"] is None and condition["matched_timestamp_utc"] is None
        for path, key, value in walk(item):
            if key.endswith("_utc") and value is not None:
                assert UTC_Z.match(value), path
    assert by_id[SCENE_A]["acquired_utc"] == "2026-07-01T19:20:05Z"
    assert by_id[SCENE_A]["failed_checks"] == [] and by_id[SCENE_A]["usable_by_automated_criteria"] is True
    assert by_id[SCENE_B]["failed_checks"] == ["wind_matched"]
    assert by_id[SCENE_B]["usable_by_automated_criteria"] is False
    assert by_id[SCENE_C]["conditions_matched"] == 0 and by_id[SCENE_C]["acquired_local_date"] == "2026-11-30"
    assert by_id[SCENE_D]["cloud_cover"] == {"value": 0.065, "unit": "fraction",
                                              "original_value": 6.5, "original_unit": "percent"}


def test_discharge_is_canonical_with_the_original_value_and_unit_beside_it(ro_conn):
    scene = query.get_scene(ro_conn, "planetscope", SCENE_A, include_synthetic=True)
    discharge = next(c for c in scene["conditions"] if c["variable"] == "discharge")
    assert discharge["unit"] == "m3/s" and discharge["original_unit"] == "ft^3/s"
    assert discharge["original_value"] == 258000
    assert discharge["value"] == pytest.approx(258000 * FT3S_TO_M3S, rel=1e-12)
    level = next(c for c in scene["conditions"] if c["variable"] == "water_level")
    assert (level["unit"], level["vertical_datum"], level["value"]) == ("m", "MLLW", 0.831)
    assert level["station_id"] == TIDE_A and level["tolerance_minutes"] == 10


def test_no_field_name_claims_a_derived_water_quality_product(ro_conn):       # NFR-07
    scene = query.get_scene(ro_conn, "sentinel-2-l2a", SCENE_D, include_synthetic=True)
    names = {key.lower() for _, key, _ in walk(scene)}
    for word in ("turbid", "sediment", "plume"):
        assert not [name for name in names if word in name]
    for word in ("turbid", "sediment", "plume", "correlat"):
        assert word not in query.FEATURE_NOTE.lower()


def test_get_scene_returns_features_conditions_tide_change_and_checks(ro_conn):
    scene = query.get_scene(ro_conn, "sentinel-2-l2a", SCENE_D, include_synthetic=True)
    assert REQUIRED_SCENE_KEYS <= set(scene)
    assert {"checks", "usability_thresholds", "catalog", "aoi_geojson", "provenance"} <= set(scene)
    assert len(scene["checks"]) == 7 and all(check["passed"] for check in scene["checks"])
    assert {t["station_id"] for t in scene["tide_changes"]} == {TIDE_A, TIDE_B}
    for change in scene["tide_changes"]:
        assert change["change"]["unit"] == "m" and change["at_overpass"]["unit"] == "m"
        assert change["change"]["value"] == pytest.approx(
            change["at_overpass"]["value"] - change["before"]["value"], abs=0.00051)
    assert scene["features"]["feature_extent"] == "aoi"
    assert scene["features"]["values"]["median_red_reflectance_water"] == {"value": 0.05, "unit": "reflectance"}
    assert scene["features"]["values"]["water_pixel_count"] == {"value": 500000, "unit": "pixels"}
    assert scene["aoi_geojson"]["type"] == "Polygon"
    assert scene["usability_thresholds"]["min_water_pixels"] == {"value": 10000, "unit": "pixels"}


def test_get_scene_absent_and_invalid(ro_conn):
    assert query.get_scene(ro_conn, "planetscope", "NO_SUCH_SCENE", include_synthetic=True) is None
    # Right id, wrong provider: the key is (provider, provider_scene_id).
    assert query.get_scene(ro_conn, "planetscope", SCENE_D, include_synthetic=True) is None
    with pytest.raises(QueryParameterError) as caught:
        query.get_scene(ro_conn, "landsat", SCENE_A)
    assert caught.value.parameter == "provider"
    with pytest.raises(QueryParameterError) as caught:
        query.get_scene(ro_conn, "planetscope", "")
    assert caught.value.parameter == "provider_scene_id"


# ----------------------------------------------------------------- stations, variables, observations

def test_stations_and_variables(ro_conn):
    stations = query.list_stations(ro_conn, include_synthetic=True)
    assert [s["station_id"] for s in stations["items"]] == [RIVER_A, TIDE_A, TIDE_B] and stations["total"] == 3
    assert all(s["data_origin"] == "synthetic" and s["coordinate_unit"] == "degrees" for s in stations["items"])
    one = query.list_stations(ro_conn, include_synthetic=True, source_id="SYNTHETIC_SEED_river")
    assert [s["station_id"] for s in one["items"]] == [RIVER_A]
    variables = query.list_variables(ro_conn)
    units = {v["variable"]: v["canonical_unit"] for v in variables["items"]}
    assert variables["total"] == len(units) == 88
    assert (units["water_level"], units["discharge"], units["discharge_tidally_filtered"],
            units["wind_speed"], units["wind_direction"]) == ("m", "m3/s", "m3/s", "m/s", "deg_true")
    assert [v["variable"] for v in variables["items"]] == sorted(units)


def test_observations_for_a_station_variable_and_window(ro_conn, sql_conn):   # AC-30
    result = query.list_observations(ro_conn, station_id=TIDE_A, variable="water_level",
                                     start="2026-07-01T19:00:00Z", end="2026-07-01T20:00:00Z",
                                     include_synthetic=True)
    expected = sql_conn.execute(
        "SELECT count(*) FROM cei.observation WHERE station_id = %s AND variable = 'water_level' "
        "AND timestamp_utc >= '2026-07-01T19:00:00Z' AND timestamp_utc < '2026-07-01T20:00:00Z'", (TIDE_A,)).fetchone()[0]
    assert result["total"] == len(result["items"]) == expected == 10
    assert (result["station_id"], result["variable"], result["unit"]) == (TIDE_A, "water_level", "m")
    assert (result["start"], result["end"]) == ("2026-07-01T19:00:00Z", "2026-07-01T20:00:00Z")
    stamps = [item["timestamp_utc"] for item in result["items"]]
    assert stamps == sorted(stamps) and stamps[0] == "2026-07-01T19:00:00Z" and stamps[-1] == "2026-07-01T19:54:00Z"
    assert all(item["unit"] == "m" and item["data_origin"] == "synthetic" and item["time_basis"] == "instant_utc"
               for item in result["items"])
    # The seed's deliberate missing reading is returned as stored: NULL, flagged, not filled.
    missing = next(item for item in result["items"] if item["timestamp_utc"] == "2026-07-01T19:18:00Z")
    assert missing["value"] is None and missing["screen_flag"] == "null_value"


def test_observations_keep_date_labelled_rows_distinguishable_and_page(ro_conn):
    result = query.list_observations(ro_conn, station_id=RIVER_A, variable="discharge", start="2026-07-01",
                                     end="2026-07-01", include_synthetic=True)
    assert result["total"] == 97                          # 96 instants plus one daily mean (a date label)
    bases = {item["time_basis"] for item in result["items"]}
    assert bases == {"instant_utc", "local_standard_day"}
    assert all(item["unit"] == "m3/s" and item["original_unit"] == "ft^3/s" for item in result["items"])
    pages = [query.list_observations(ro_conn, station_id=RIVER_A, variable="discharge", start="2026-07-01",
                                     end="2026-07-01", include_synthetic=True, limit=40, offset=offset)
             for offset in (0, 40, 80)]
    keys = [(i["timestamp_utc"], i["aggregation"]) for page in pages for i in page["items"]]
    assert len(keys) == len(set(keys)) == 97 and {page["total"] for page in pages} == {97}
    other = query.list_observations(ro_conn, station_id=RIVER_A, variable="discharge", start="2026-07-01",
                                    end="2026-07-01", include_synthetic=True, source_id="SYNTHETIC_SEED_tide_met")
    assert other["total"] == 0
    assert query.list_observations(ro_conn, station_id="NO_SUCH_STATION", variable="discharge",
                                   start="2026-07-01", end="2026-07-01", include_synthetic=True)["items"] == []


@pytest.mark.parametrize("arguments, parameter", [
    ({"station_id": None}, "station_id"),
    ({"variable": ""}, "variable"),
    ({"variable": "not_a_variable"}, "variable"),
    ({"start": None}, "start"),
    ({"end": None}, "end"),
    ({"start": "soon"}, "start"),
    ({"start": "2026-07-03", "end": "2026-07-01"}, "start"),
    ({"start": "2024-01-01", "end": "2026-07-01"}, "end"),
    ({"limit": query.MAX_OBSERVATION_LIMIT + 1}, "limit"),
    ({"station_id": "x" * 201}, "station_id"),
    ({"station_id": "bad\x00id"}, "station_id"),
])
def test_observation_arguments_are_validated(ro_conn, arguments, parameter):
    base = {"station_id": TIDE_A, "variable": "water_level", "start": "2026-07-01", "end": "2026-07-02"}
    with pytest.raises(QueryParameterError) as caught:
        query.list_observations(ro_conn, **{**base, **arguments})
    assert caught.value.parameter == parameter


# ----------------------------------------------------------------- safety and speed

HOSTILE = ["'; DROP TABLE cei.scene; --", "' OR '1'='1", "%' OR 1=1 --", '"; DELETE FROM cei.scene; --',
           "x\\'; TRUNCATE cei.observation; --", "$$; DROP SCHEMA cei CASCADE; $$"]


@pytest.mark.parametrize("hostile", HOSTILE)
def test_sql_metacharacters_are_data_not_sql(ro_conn, seeded_url, hostile):   # AC-19
    before = table_counts(seeded_url)
    assert query.get_scene(ro_conn, "planetscope", hostile, include_synthetic=True) is None
    assert scenes(ro_conn, tide_direction="falling", tide_station_id=hostile) == []
    assert query.list_stations(ro_conn, include_synthetic=True, source_id=hostile)["items"] == []
    assert query.list_observations(ro_conn, station_id=hostile, variable="water_level", start="2026-07-01",
                                   end="2026-07-02", include_synthetic=True)["items"] == []
    for call in (lambda: query.list_scenes(ro_conn, provider=hostile),
                 lambda: query.list_scenes(ro_conn, season=hostile),
                 lambda: query.list_observations(ro_conn, station_id=TIDE_A, variable=hostile,
                                                 start="2026-07-01", end="2026-07-02")):
        with pytest.raises(QueryParameterError):
            call()
    ro_conn.rollback()
    assert table_counts(seeded_url) == before
    assert scenes(ro_conn) == ACQUISITION_ORDER


def test_the_query_connection_cannot_write(ro_conn, seeded_url):
    import psycopg

    before = table_counts(seeded_url)
    for statement in ("DELETE FROM cei.scene", "UPDATE cei.scene SET manual_review_status = 'accepted'",
                      "INSERT INTO cei.season (season, sort_order, months, description) VALUES ('x', 1, '{1}', 'x')",
                      "CREATE TABLE cei.should_not_exist (a int)", "TRUNCATE cei.observation"):
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            ro_conn.execute(statement)
        ro_conn.rollback()
    assert table_counts(seeded_url) == before
    assert scenes(ro_conn) == ACQUISITION_ORDER           # still usable for reads


def test_connect_readonly_reports_failure_without_the_url():
    unreachable_url = "postgresql://marker_user@127.0.0.1:1/marker_database"
    with pytest.raises(query.QueryConnectionError) as caught:
        query.connect_readonly(unreachable_url)
    message = str(caught.value)
    assert "CEI_DATABASE_URL" in message
    for fragment in (unreachable_url, "marker_user", "marker_database"):
        assert fragment not in message
    with pytest.raises(query.QueryConnectionError, match="CEI_DATABASE_URL"):
        query.connect_readonly("")


def test_filtered_scene_list_completes_within_one_second(ro_conn):           # AC-26, regression guard on the seed
    query.list_scenes(ro_conn, include_synthetic=True)                        # connection warm-up
    started = time.perf_counter()
    result = query.list_scenes(ro_conn, include_synthetic=True, start="2026-07-01", end="2026-12-31",
                               provider="planetscope", season="summer", usable=True,
                               discharge_tidally_filtered_min=6000, wind_speed_min=1)
    elapsed = time.perf_counter() - started
    assert ids(result) == [SCENE_A]
    assert elapsed < 1.0, f"filtered scene list took {elapsed:.3f} s on the seed"
