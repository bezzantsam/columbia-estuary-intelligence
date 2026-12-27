"""Contract tests for the read-only WSGI API (AC-15 ... AC-19, AC-26, AC-30, NFR-03).

The WSGI callable is invoked directly: no socket is opened and no network is used. All data
is the SYNTHETIC seed, so every list request passes ``include_synthetic=true``.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import inspect
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import quote, urlencode, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from _readlayer_fixtures import (ACQUISITION_ORDER, SCENE_A, SCENE_B, SCENE_D,  # noqa: E402
                                 call, ro_conn, scratch_url, seeded_url, table_counts)  # noqa: F401

pytest.importorskip("psycopg")
from estuary_intelligence.pg import api, query  # noqa: E402

JSON_TYPE = "application/json; charset=utf-8"
TIDE_A = "SYNTHETIC_SEED_TIDE_A"
DETAIL_D = f"/scenes/sentinel-2-l2a/{SCENE_D}"
OBSERVATIONS = urlencode({"station_id": TIDE_A, "variable": "water_level", "start": "2026-07-01T19:00:00Z",
                          "end": "2026-07-01T20:00:00Z", "include_synthetic": "true"})
SERIES = urlencode({"station_id": TIDE_A, "include_synthetic": "true"})
PICTURE = urlencode({"provider": "sentinel-2-l2a", "provider_scene_id": SCENE_D, "include_synthetic": "true"})
# One concrete request per routed path.
CONCRETE = {
    "/": ("/", ""),
    "/openapi.json": ("/openapi.json", ""),
    "/health": ("/health", ""),
    "/scenes": ("/scenes", "include_synthetic=true"),
    "/scenes/{provider}/{provider_scene_id}": (DETAIL_D, "include_synthetic=true"),
    "/sources": ("/sources", "include_synthetic=true"),
    "/stations": ("/stations", "include_synthetic=true"),
    "/variables": ("/variables", ""),
    "/runs": ("/runs", "include_synthetic=true"),
    "/raw-files": ("/raw-files", "run_id=SYNTHETIC_SEED_RUN_tide_met&include_synthetic=true"),
    "/series": ("/series", SERIES),
    "/observations": ("/observations", OBSERVATIONS),
    "/dungeness-tows": ("/dungeness-tows", "include_synthetic=true"),
    "/app": ("/app", ""),
    "/app/dashboard": ("/app/dashboard", ""),
    "/app/plume": ("/app/plume", ""),
    "/app/scene-preview": ("/app/scene-preview", PICTURE),
    "/app/scene-mask": ("/app/scene-mask", PICTURE),
}
# The pages and pictures have their own tests (test_explorer_page.py); every other route answers JSON.
JSON_ROUTES = sorted(set(CONCRETE) - set(api.PAGE_ROUTES) - set(api.PICTURE_ROUTES))
UTC_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")


@pytest.fixture(scope="module")
def app(seeded_url):
    return api.create_app(seeded_url)


def get(app, path, **params):
    return call(app, path, urlencode(params))


def scene_ids(response):
    return [item["provider_scene_id"] for item in response.json()["items"]]


def walk(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key, inner
            yield from walk(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from walk(inner)


# ----------------------------------------------------------------- every endpoint answers JSON

def test_every_routed_path_is_exercised_here():
    assert set(CONCRETE) == set(api.ROUTES)


@pytest.mark.parametrize("route", JSON_ROUTES)
def test_endpoint_returns_200_json(app, route):
    path, query_string = CONCRETE[route]
    response = call(app, path, query_string)
    assert response.status == 200, response.text
    assert response.headers["content-type"] == JSON_TYPE
    assert int(response.headers["content-length"]) == len(response.body)
    assert isinstance(response.json(), dict)
    if route in ("/", "/openapi.json"):
        return                                   # there the *_utc keys are schema properties, not instants
    for key, value in walk(response.json()):
        if key.endswith("_utc") and value is not None:
            assert UTC_Z.match(value), (key, value)


@pytest.mark.parametrize("route", JSON_ROUTES)
def test_head_has_the_headers_and_no_body(app, route):
    path, query_string = CONCRETE[route]
    head, full = call(app, path, query_string, method="HEAD"), call(app, path, query_string)
    assert head.status == 200 and head.body == b""
    assert head.headers["content-length"] == full.headers["content-length"]


def test_health_reports_database_and_migrations_without_secrets(app, seeded_url):
    body = call(app, "/health").json()
    migrations = sorted(p.name for p in (Path(__file__).parents[2] / "db" / "migrations").glob("*.sql"))
    assert body == {"status": "ok", "api_version": api.API_VERSION, "read_only": True,
                    "database": {"reachable": True, "migrations_applied": len(migrations),
                                 "latest_migration": migrations[-1]}}


# ----------------------------------------------------------------- scene list and detail contract (AC-15)

def test_scene_list_excludes_synthetic_by_default(app):
    body = call(app, "/scenes").json()
    assert body == {"total": 0, "limit": query.DEFAULT_LIMIT, "offset": 0, "items": []}
    assert get(app, "/scenes", include_synthetic="false").json()["total"] == 0


def test_scene_list_contract(app):
    response = get(app, "/scenes", include_synthetic="true")
    body = response.json()
    assert set(body) == {"total", "limit", "offset", "items"} and body["total"] == 4
    assert scene_ids(response) == ACQUISITION_ORDER
    required = set(api.openapi_document()["components"]["schemas"]["Scene"]["required"])
    for item in body["items"]:
        assert required <= set(item)
        assert item["data_origin"] == "synthetic"                       # synthetic marker
        assert isinstance(item["usable_by_automated_criteria"], bool)   # usability
        assert isinstance(item["failed_checks"], list)
        assert item["manual_review_status"] in query.MANUAL_REVIEW_STATUSES
        assert item["attribution"] and item["scientific_caveat"]
        assert item["features"]["validation_status"] == "unvalidated"
        assert UTC_Z.match(item["acquired_utc"])
        assert item["cloud_cover"]["unit"] == "fraction"
        for condition in item["conditions"]:                            # a unit beside every value
            assert {"variable", "matched", "value", "unit", "original_value", "original_unit", "station_id",
                    "matched_timestamp_utc", "offset_minutes", "tolerance_minutes"} <= set(condition)
            assert condition["unit"]
        for measure in item["features"]["values"].values():
            assert set(measure) == {"value", "unit"} and measure["unit"]
    units = {c["variable"]: c["unit"] for c in body["items"][0]["conditions"]}
    assert units == {"water_level": "m", "discharge": "m3/s", "discharge_tidally_filtered": "m3/s",
                     "wind_speed": "m/s", "wind_gust": "m/s", "wind_direction": "deg_true"}


def test_scene_detail_contract(app):
    response = get(app, DETAIL_D, include_synthetic="true")
    scene = response.json()
    assert response.status == 200
    assert (scene["provider"], scene["provider_scene_id"]) == ("sentinel-2-l2a", SCENE_D)
    assert scene["acquired_utc"] == "2026-07-03T19:21:54Z" and scene["data_origin"] == "synthetic"
    assert len(scene["checks"]) == 7 and scene["failed_checks"] == []
    assert len(scene["conditions"]) == 6 and len(scene["tide_changes"]) == 2
    assert all(change["direction"] == "falling" and change["change"]["unit"] == "m"
               for change in scene["tide_changes"])
    assert scene["features"]["validation_status"] == "unvalidated"
    assert scene["attribution"] and scene["scientific_caveat"]
    assert scene["provenance"]["load_run_id"] == "SYNTHETIC_SEED_RUN_scenes"
    assert {"catalog", "aoi_geojson", "usability_thresholds"} <= set(scene)


def test_every_field_of_features_is_described(app):
    """The description is written by hand: a field that is added to the answer has to be added there too."""
    described = call(app, "/openapi.json").json()["components"]["schemas"]["Scene"]["properties"]["features"]["properties"]
    detail = get(app, DETAIL_D, include_synthetic="true").json()["features"]
    assert set(described) == set(detail)
    for item in get(app, "/scenes", include_synthetic="true").json()["items"]:
        only_detail = {name for name, field in described.items() if "Single-scene response only." in field.get("description", "")}
        assert set(item["features"]) == set(described) - only_detail


CASES = [
    ({}, ACQUISITION_ORDER),
    ({"start": "2026-07-01", "end": "2026-07-02", "provider": "planetscope"}, [SCENE_A, SCENE_B]),
    ({"provider": "sentinel-2-l2a"}, [SCENE_D]),
    ({"usable": "true"}, [SCENE_A, SCENE_D]),
    ({"usable": "false", "season": "summer"}, [SCENE_B]),
    ({"manual_review_status": "accepted"}, []),
    ({"season": "autumn"}, ["SYNTHETIC_SEED_PS_20261130_C"]),
    ({"tide_direction": "falling", "discharge_tidally_filtered_min": "6000"}, [SCENE_D]),
    ({"tide_direction": "falling", "tide_station_id": "SYNTHETIC_SEED_TIDE_B"}, [SCENE_D]),
    ({"water_level_min": "0.9", "water_level_max": "1"}, [SCENE_B]),
    ({"discharge_min": "7100", "discharge_max": "7250"}, [SCENE_B]),
    ({"wind_speed_min": "0", "wind_speed_max": "10"}, [SCENE_A, SCENE_D]),
    ({"max_cloud_cover_fraction": "0.1"}, [SCENE_A, SCENE_D]),
    ({"start": "2026-07-01T00:00:00Z", "end": "2026-07-04T00:00:00Z", "limit": "2", "offset": "1"}, [SCENE_B, SCENE_D]),
]


@pytest.mark.parametrize("params, expected", CASES)
def test_scene_filters_as_query_parameters(app, ro_conn, params, expected):
    response = get(app, "/scenes", include_synthetic="true", **params)
    assert response.status == 200, response.text
    assert scene_ids(response) == expected
    # The API returns exactly what the query module returns for the same arguments.
    typed = {}
    for name, value in params.items():
        kind = {n: k for n, k, _ in api.SCENE_PARAMETERS}[name]
        typed[name] = api._parse_value(name, kind, value)
    assert response.json() == query.list_scenes(ro_conn, include_synthetic=True, **typed)


def test_every_scene_filter_of_the_query_module_is_a_query_parameter():
    accepted = {name for name, _, _ in api.SCENE_PARAMETERS}
    assert accepted == set(inspect.signature(query.list_scenes).parameters) - {"conn"}


def test_pages_do_not_overlap_and_report_the_same_total(app):                # AC-18
    pages = [get(app, "/scenes", include_synthetic="true", limit=1, offset=n) for n in range(4)]
    assert [scene_ids(page) for page in pages] == [[i] for i in ACQUISITION_ORDER]
    assert {page.json()["total"] for page in pages} == {4}
    at_maximum = get(app, "/scenes", include_synthetic="true", limit=query.MAX_LIMIT)
    assert at_maximum.status == 200 and at_maximum.json()["limit"] == query.MAX_LIMIT
    refused = get(app, "/scenes", include_synthetic="true", limit=query.MAX_LIMIT + 1)
    assert refused.status == 400 and refused.json()["error"]["parameter"] == "limit"


# ----------------------------------------------------------------- stations, variables, observations

def test_stations_variables_and_observations(app):
    stations = get(app, "/stations", include_synthetic="true").json()
    assert stations["total"] == 3 and all(s["data_origin"] == "synthetic" for s in stations["items"])
    assert call(app, "/stations").json()["total"] == 0
    variables = call(app, "/variables").json()
    assert variables["total"] == 88 and all(v["canonical_unit"] for v in variables["items"])
    observations = call(app, "/observations", OBSERVATIONS).json()                # AC-30
    assert observations["total"] == 10 and observations["unit"] == "m"
    assert (observations["station_id"], observations["variable"]) == (TIDE_A, "water_level")
    for item in observations["items"]:
        assert item["unit"] == "m" and "value" in item and item["data_origin"] == "synthetic"
        assert "2026-07-01T19:00:00Z" <= item["timestamp_utc"] < "2026-07-01T20:00:00Z"


def test_an_observation_can_be_followed_to_its_run_and_its_raw_file(app, seeded_url):          # FR-30, FR-32
    import psycopg

    items = call(app, "/observations", OBSERVATIONS).json()["items"]
    runs = {r["run_id"]: r for r in get(app, "/runs", include_synthetic="true").json()["items"]}
    with psycopg.connect(seeded_url) as conn:
        for item in items:
            run_id, sha, ingested = conn.execute(
                "SELECT run_id, raw_sha256, ingested_at_utc FROM cei.observation WHERE station_id = %s"
                " AND variable = 'water_level' AND timestamp_utc = %s", (TIDE_A, item["timestamp_utc"])).fetchone()
            assert (item["run_id"], item["raw_sha256"]) == (run_id, sha) and sha
            assert datetime.fromisoformat(item["ingested_at_utc"].replace("Z", "+00:00")) == ingested
            assert runs[item["run_id"]]["source_id"] == item["source_id"]
            assert get(app, "/runs", run_id=item["run_id"], include_synthetic="true").json()["items"] == [runs[run_id]]
            (file,) = get(app, "/raw-files", sha256=sha, include_synthetic="true").json()["items"]
            assert (file["sha256"], file["run_id"], file["source_id"]) == (sha, run_id, item["source_id"])
    documented = api.openapi_document()["components"]["schemas"]
    assert set(items[0]) == set(documented["Observation"]["properties"])


def test_runs_come_newest_first_with_filters_and_pages(scratch_url):
    import psycopg

    with psycopg.connect(scratch_url) as conn:
        conn.execute("DELETE FROM cei.scene")
        conn.execute("DELETE FROM cei.observation")
        conn.execute("DELETE FROM cei.raw_file")
        conn.execute("DELETE FROM cei.ingest_run")
        for name, source, hour, status, error, origin in (
                ("a", "noaa_coops", 1, "succeeded", None, "real"), ("b", "noaa_coops", 3, "failed", "SYNTHETIC error", "real"),
                ("c", "usgs_waterdata", 2, "running", None, "real"), ("d", "usgs_waterdata", 2, "succeeded", None, "real"),
                ("SYNTHETIC_e", "noaa_coops", 4, "succeeded", None, "synthetic")):
            conn.execute(
                "INSERT INTO cei.ingest_run (run_id, source_id, mode, window_start, window_end, started_at_utc,"
                " finished_at_utc, status, requests, observations, error, schema_version, data_origin) VALUES"
                " (%s, %s, 'update', '2026-07-01', '2026-07-02', %s, %s, %s, 3, 40, %s, '1.3', %s)",
                (name, source, f"2026-07-03T0{hour}:00:00Z", None if status == "running" else f"2026-07-03T0{hour}:30:00Z",
                 status, error, origin))
    app = api.create_app(scratch_url)

    def ids(**params):
        return [r["run_id"] for r in get(app, "/runs", **params).json()["items"]]

    assert ids() == ["b", "c", "d", "a"]                             # equal start times: by run_id
    assert ids(include_synthetic="true") == ["SYNTHETIC_e", "b", "c", "d", "a"]
    assert ids(source_id="noaa_coops") == ["b", "a"] and ids(status="succeeded") == ["d", "a"]
    assert ids(source_id="noaa_coops", status="failed") == ["b"] and ids(source_id="nobody") == []
    assert ids(run_id="c") == ["c"] and ids(run_id="C") == [] and ids(run_id="SYNTHETIC_e") == []
    page = get(app, "/runs", limit=2, offset=1).json()
    assert [r["run_id"] for r in page.pop("items")] == ["c", "d"] and page == {"total": 4, "limit": 2, "offset": 1}
    failed = get(app, "/runs", status="failed").json()["items"][0]
    assert failed == {"run_id": "b", "source_id": "noaa_coops", "mode": "update", "status": "failed",
                      "window_start": "2026-07-01", "window_end": "2026-07-02",
                      "started_at_utc": "2026-07-03T03:00:00Z", "finished_at_utc": "2026-07-03T03:30:00Z",
                      "requests": 3, "observations": 40, "error": "SYNTHETIC error", "schema_version": "1.3",
                      "data_origin": "real"}
    assert get(app, "/runs", status="running").json()["items"][0]["finished_at_utc"] is None
    assert set(failed) == set(api.openapi_document()["components"]["schemas"]["Run"]["properties"])


@pytest.fixture
def raw_files(scratch_url):
    """``(app, add)``: one real and one synthetic run without files; ``add`` stores the row of one."""
    import psycopg

    conn = psycopg.connect(scratch_url, autocommit=True)
    for run_id, origin in (("one", "real"), ("two", "real"), ("SYNTHETIC_run", "synthetic")):
        conn.execute("INSERT INTO cei.ingest_run (run_id, source_id, mode, window_start, window_end, started_at_utc, status,"
                     " requests, observations, schema_version, data_origin) VALUES (%s, 'noaa_coops', 'update', '2026-07-01',"
                     " '2026-07-02', '2026-07-03T00:00:00Z', 'running', 0, 0, '1.3', %s)", (run_id, origin))

    def add(sha, run_id, hour, url="https://example.invalid/data", params=None):
        conn.execute("INSERT INTO cei.raw_file (sha256, source_id, dataset, station_id, request_url, request_params, http_status,"
                     " retrieved_at_utc, archive_path, bytes, run_id, observations, note) VALUES (%s, 'noaa_coops', 'water_level',"
                     " 'S1', %s, %s::jsonb, 200, %s, '/Users/someone/private/file.json', 12, %s, 3, NULL)",
                     (sha, url, None if params is None else json.dumps(params), f"2026-07-03T0{hour}:00:00Z", run_id))

    yield api.create_app(scratch_url), add
    conn.close()


def test_raw_files_of_a_hash_or_a_run_come_newest_first_with_pages(raw_files):
    app, add = raw_files
    a, b = "a" * 64, "b" * 64
    for sha, run_id, hour in ((a, "one", 1), (b, "one", 2), (a, "two", 3), (a, "SYNTHETIC_run", 4)):
        add(sha, run_id, hour, params={"station": "S1", "days": 2})

    def found(**params):
        return [(f["sha256"][0], f["run_id"]) for f in get(app, "/raw-files", **params).json()["items"]]

    assert found(sha256=a) == [("a", "two"), ("a", "one")]                       # received twice: two rows
    assert found(run_id="one") == [("b", "one"), ("a", "one")] and found(run_id="one", sha256=b) == [("b", "one")]
    assert found(sha256=a, include_synthetic="true")[0] == ("a", "SYNTHETIC_run") and found(run_id="SYNTHETIC_run") == []
    assert found(sha256="c" * 64) == found(run_id="nobody") == []
    page = get(app, "/raw-files", sha256=a, limit=1, offset=1).json()
    (last,) = page.pop("items")
    assert page == {"total": 2, "limit": 1, "offset": 1}
    assert last == {"sha256": a, "source_id": "noaa_coops", "dataset": "water_level", "station_id": "S1",
                    "request_url": "https://example.invalid/data", "request_params": {"station": "S1", "days": 2},
                    "http_status": 200, "retrieved_at_utc": "2026-07-03T01:00:00Z", "bytes": 12, "observations": 3,
                    "note": None, "run_id": "one", "data_origin": "real"}
    assert set(last) == set(api.openapi_document()["components"]["schemas"]["RawFile"]["properties"])


@pytest.mark.parametrize("name", ["api_key", "apikey", "token", "key", "KEY", "access_token", "$$app_token", "X-Amz-Signature",
                                  "client_secret", "password"])
def test_no_address_and_no_parameter_of_a_raw_file_shows_a_key(raw_files, name):
    """Keys are taken out before a row is stored. A row that came in another way must not show one either."""
    app, add = raw_files
    add("a" * 64, "one", 1, "https://user:SYNTHETIC-MARKER@example.invalid/data?" + urlencode({"station": "S1", name: "SYNTHETIC-MARKER"}),
        {"station": "S1", name: "SYNTHETIC-MARKER"})
    response = get(app, "/raw-files", run_id="one")
    (file,) = response.json()["items"]
    assert "SYNTHETIC-MARKER" not in response.text and "/Users/" not in response.text
    assert file["request_params"] == {"station": "S1", name: "REDACTED"}
    assert "station=S1" in file["request_url"] and "REDACTED" in file["request_url"]


# ----------------------------------------------------------------- read-only (AC-16)

@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def test_write_methods_are_405_and_change_nothing(app, seeded_url, method):
    before = table_counts(seeded_url)
    for route in api.ROUTES:
        path, query_string = CONCRETE[route]
        response = call(app, path, query_string, method=method)
        assert response.status == 405, (method, path)
        assert response.headers["allow"] == "GET, HEAD"
        assert response.headers["content-type"] == JSON_TYPE
        assert response.json()["error"]["code"] == "method_not_allowed"
    assert table_counts(seeded_url) == before


# ----------------------------------------------------------------- errors (AC-17)

BAD_REQUESTS = [
    ("/scenes", "start=yesterday", "start"),
    ("/scenes", "end=2026-02-30", "end"),
    ("/scenes", "start=2026-07-02&end=2026-07-01", "start"),
    ("/scenes", "provider=landsat", "provider"),
    ("/scenes", "water_level_min=2&water_level_max=1", "water_level_min"),
    ("/scenes", "discharge_tidally_filtered_min=9&discharge_tidally_filtered_max=1", "discharge_tidally_filtered_min"),
    ("/scenes", "wind_speed_min=fast", "wind_speed_min"),
    ("/scenes", "discharge_max=nan", "discharge_max"),
    ("/scenes", "max_cloud_cover_fraction=25", "max_cloud_cover_fraction"),
    ("/scenes", "limit=abc", "limit"),
    ("/scenes", "limit=0", "limit"),
    ("/scenes", "limit=201", "limit"),
    ("/scenes", "offset=-1", "offset"),
    ("/scenes", "usable=maybe", "usable"),
    ("/scenes", "include_synthetic=yes", "include_synthetic"),
    ("/scenes", "season=freshet", "season"),
    ("/scenes", "tide_direction=ebb", "tide_direction"),
    ("/scenes", "tide_station_id=X", "tide_station_id"),
    ("/scenes", "manual_review_status=maybe", "manual_review_status"),
    ("/runs", "status=done", "status"),
    ("/runs", "limit=201", "limit"),
    ("/runs", "source_id=", "source_id"),
    ("/runs", "mode=update", "mode"),
    ("/runs", "run_id=", "run_id"),
    ("/raw-files", "", "sha256"),
    ("/raw-files", "include_synthetic=true", "sha256"),
    ("/raw-files", "sha256=abc", "sha256"),
    ("/raw-files", "sha256=" + "A" * 64, "sha256"),
    ("/raw-files", "run_id=", "run_id"),
    ("/raw-files", "run_id=x&limit=201", "limit"),
    ("/raw-files", "source_id=noaa_coops&run_id=x", "source_id"),
    ("/scenes", "sort=acquired_utc", "sort"),
    ("/scenes", "provider=planetscope&provider=sentinel-2-l2a", "provider"),
    ("/scenes", "provider=", "provider"),
    ("/scenes/landsat/ANY", "", "provider"),
    (f"/scenes/planetscope/{SCENE_A}", "include_synthetic=perhaps", "include_synthetic"),
    ("/stations", "limit=9999", "limit"),
    ("/sources", "source_id=noaa_coops", "source_id"),
    ("/variables", "variable=water_level", "variable"),
    ("/health", "verbose=1", "verbose"),
    ("/observations", "", "station_id"),
    ("/observations", "station_id=X", "variable"),
    ("/observations", "station_id=X&variable=water_level", "start"),
    ("/observations", "station_id=X&variable=water_level&start=2026-07-01", "end"),
    ("/observations", "station_id=X&variable=nope&start=2026-07-01&end=2026-07-02", "variable"),
    ("/observations", "station_id=X&variable=water_level&start=2024-01-01&end=2026-07-02", "end"),
    ("/observations", "station_id=X%00Y&variable=water_level&start=2026-07-01&end=2026-07-02", "station_id"),
]


@pytest.mark.parametrize("path, query_string, parameter", BAD_REQUESTS)
def test_invalid_parameter_is_400_naming_the_parameter(app, path, query_string, parameter):
    response = call(app, path, query_string)
    assert response.status == 400, response.text
    assert response.headers["content-type"] == JSON_TYPE
    error = response.json()["error"]
    assert set(error) == {"code", "parameter", "message"}
    assert error["code"] == "invalid_parameter" and error["parameter"] == parameter and error["message"]


# Out-of-range input: well-formed values that no column, page or calendar can hold. Each must be a
# 400 naming the parameter; before the fix several of these reached the database or overflowed
# in date arithmetic and came back as 500 (docs/history/VERIFICATION.md S-3).
_OBS = "station_id=X&variable=water_level"
OUT_OF_RANGE = [
    ("/scenes", "end=9999-12-31", "end"),                                   # the following day does not exist
    ("/scenes", "end=9999-12-31T00:00:01Z", "end"),
    ("/scenes", "start=9999-12-31T23:59:59-01:00", "start"),                # past year 9999 once in UTC
    ("/scenes", "start=0001-01-01T00:00:00%2B14:00", "start"),              # before year 1 once in UTC
    ("/scenes", "start=0000-01-01", "start"),
    ("/scenes", "start=10000-01-01", "start"),
    ("/scenes", "start=" + "2026-07-01T00:00:00" + "0" * 60, "start"),
    ("/scenes", "offset=99999999999999999999999", "offset"),
    ("/scenes", "offset=9223372036854775808", "offset"),                    # bigint + 1
    ("/scenes", f"offset={10**9 + 1}", "offset"),
    ("/scenes", "offset=" + "9" * 5000, "offset"),
    ("/scenes", "limit=99999999999999999999999", "limit"),
    ("/scenes", "limit=" + "9" * 5000, "limit"),
    ("/scenes", "limit=-99999999999999999999999", "limit"),
    ("/scenes", "water_level_min=1e999", "water_level_min"),
    ("/scenes", "water_level_max=-inf", "water_level_max"),
    ("/scenes", "discharge_min=1e300", "discharge_min"),
    ("/scenes", "discharge_max=-1e16", "discharge_max"),
    ("/scenes", "discharge_tidally_filtered_max=1e16", "discharge_tidally_filtered_max"),
    ("/scenes", "wind_speed_max=" + "9" * 400, "wind_speed_max"),
    ("/scenes", "max_cloud_cover_fraction=1e300", "max_cloud_cover_fraction"),
    ("/scenes", "max_cloud_cover_fraction=-1e-300", "max_cloud_cover_fraction"),
    ("/scenes", "tide_direction=falling&tide_station_id=" + "S" * 201, "tide_station_id"),
    ("/scenes", "tide_direction=falling&tide_station_id=" + "S" * 100000, "tide_station_id"),
    ("/scenes", "provider=" + "p" * 100000, "provider"),
    ("/scenes/sentinel-2-l2a/" + "X" * 201, "", "provider_scene_id"),
    ("/stations", "source_id=" + "s" * 201, "source_id"),
    ("/stations", "offset=99999999999999999999999", "offset"),
    ("/stations", "limit=99999999999999999999999", "limit"),
    ("/observations", _OBS + "&start=2026-07-01&end=9999-12-31", "end"),
    ("/observations", _OBS + "&start=0001-01-01T00:00:00%2B14:00&end=0001-01-02", "start"),
    ("/observations", _OBS + "&start=9999-12-30&end=9999-12-31", "end"),
    ("/observations", _OBS + "&start=2026-07-01&end=2026-07-02&offset=99999999999999999999999", "offset"),
    ("/observations", _OBS + "&start=2026-07-01&end=2026-07-02&limit=99999999999999999999999", "limit"),
    ("/observations", "station_id=" + "X" * 201 + "&variable=water_level&start=2026-07-01&end=2026-07-02",
     "station_id"),
    ("/observations", "station_id=X&variable=" + "v" * 201 + "&start=2026-07-01&end=2026-07-02", "variable"),
    ("/observations", _OBS + "&start=2026-07-01&end=2026-07-02&source_id=" + "s" * 201, "source_id"),
]


@pytest.mark.parametrize("path, query_string, parameter", OUT_OF_RANGE,
                         ids=[f"{p.split('/')[1]}-{name}-{i}" for i, (p, _, name) in enumerate(OUT_OF_RANGE)])
def test_out_of_range_input_is_400_naming_the_parameter_never_500(app, path, query_string, parameter):
    response = call(app, path, query_string)
    assert response.status == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "invalid_parameter" and error["parameter"] == parameter and error["message"]
    assert len(response.body) < 1000                       # the message does not echo an over-long value


# The widest values that ARE accepted reach the database and come back as an (empty) 200: the
# limits above are the real edges, not a margin in front of a 500.
AT_THE_LIMIT = [
    ("/scenes", "start=0001-01-01&end=9999-12-30"),
    ("/scenes", "start=0001-01-01T00:00:00Z&end=9999-12-31T00:00:00Z"),
    ("/scenes", f"offset={10**9}"),
    ("/scenes", "water_level_min=-1e15&water_level_max=1e15&discharge_min=-1e15&discharge_max=1e15"),
    ("/scenes", "discharge_tidally_filtered_min=-1e15&wind_speed_max=1e15&max_cloud_cover_fraction=1"),
    ("/scenes", "tide_direction=falling&tide_station_id=" + "S" * 200),
    ("/scenes/sentinel-2-l2a/" + "X" * 200, None),
    ("/stations", "source_id=" + "s" * 200 + f"&offset={10**9}"),
    ("/observations", _OBS + "&start=0001-01-01&end=0001-12-31"),
    ("/observations", _OBS + f"&start=9999-01-01&end=9999-12-30&offset={10**9}"),
]


@pytest.mark.parametrize("path, query_string", AT_THE_LIMIT)
def test_the_widest_accepted_values_are_answered_by_the_database(app, path, query_string):
    if query_string is None:                               # a 200-character scene id that does not exist
        assert call(app, path, "").status == 404
        return
    response = call(app, path, query_string)
    assert response.status == 200, response.text
    assert response.json()["total"] == 0 and response.json()["items"] == []


@pytest.mark.parametrize("arguments, parameter", [
    ({"end": date(9999, 12, 31)}, "end"),
    ({"start": datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=14)))}, "start"),
    ({"offset": 2 ** 63}, "offset"),
    ({"water_level_min": 10 ** 400}, "water_level_min"),
    ({"wind_speed_max": float("inf")}, "wind_speed_max"),
])
def test_query_module_refuses_out_of_range_python_values(ro_conn, arguments, parameter):
    """The same limits hold for a caller that passes Python values instead of query-string text."""
    with pytest.raises(query.QueryParameterError) as caught:
        query.list_scenes(ro_conn, include_synthetic=True, **arguments)
    assert caught.value.parameter == parameter


@pytest.mark.parametrize("path, query_string", [
    ("/scenes/planetscope/NO_SUCH_SCENE", "include_synthetic=true"),
    (f"/scenes/planetscope/{SCENE_A}", ""),                 # synthetic, not asked for
    (f"/scenes/planetscope/{SCENE_D}", "include_synthetic=true"),   # right id, wrong provider
    ("/nope", ""), ("/scenes/planetscope", ""), ("/scenes/planetscope/a/b", ""), ("/scenes/", ""),
    ("/Scenes", ""), ("/health/", ""),
])
def test_unknown_scene_or_path_is_404(app, path, query_string):
    response = call(app, path, query_string)
    assert response.status == 404
    assert response.headers["content-type"] == JSON_TYPE
    assert response.json()["error"]["code"] == "not_found"


# ----------------------------------------------------------------- hostile input (AC-19)

HOSTILE = ["'; DROP TABLE cei.scene; --", "' OR '1'='1", "1; DELETE FROM cei.observation", "%' OR 1=1 --",
           '"; TRUNCATE cei.scene CASCADE; --', "$$; DROP SCHEMA cei CASCADE; $$", "../../etc/passwd"]


@pytest.mark.parametrize("hostile", HOSTILE)
def test_sql_metacharacters_give_400_or_an_empty_result_and_change_nothing(app, seeded_url, hostile):
    before = table_counts(seeded_url)
    responses = [
        get(app, "/scenes", include_synthetic="true", **{name: hostile})
        for name, _, _ in api.SCENE_PARAMETERS if name != "include_synthetic"
    ]
    responses.append(get(app, "/scenes", include_synthetic="true", tide_direction="falling", tide_station_id=hostile))
    responses.append(get(app, "/stations", include_synthetic="true", source_id=hostile))
    responses.append(get(app, "/observations", station_id=hostile, variable="water_level", start="2026-07-01",
                         end="2026-07-02", include_synthetic="true"))
    responses.append(get(app, "/observations", station_id=TIDE_A, variable=hostile, start="2026-07-01",
                         end="2026-07-02", include_synthetic="true"))
    responses.append(get(app, "/scenes", **{hostile: "1"}))
    # PATH_INFO arrives percent-decoded, as a WSGI server delivers it. A "/" in it changes the route.
    responses.append(call(app, "/scenes/planetscope/" + hostile, "include_synthetic=true"))
    responses.append(call(app, "/scenes/" + hostile + "/" + SCENE_A, "include_synthetic=true"))
    for response in responses:
        assert response.status in (200, 400, 404), response.text
        assert response.headers["content-type"] == JSON_TYPE
        body = response.json()
        if response.status == 200:
            assert body["items"] == [] and body["total"] == 0
        else:
            assert set(body) == {"error"}
    assert table_counts(seeded_url) == before
    assert scene_ids(get(app, "/scenes", include_synthetic="true")) == ACQUISITION_ORDER


def test_undecodable_query_string_is_400(app):
    response = call(app, "/scenes", "provider=%ff%fe")
    assert response.status == 400 and response.json()["error"]["code"] == "invalid_parameter"


# ----------------------------------------------------------------- OpenAPI stays accurate

def test_openapi_lists_exactly_the_routed_paths(app):
    document = call(app, "/openapi.json").json()
    assert document == call(app, "/").json() == api.openapi_document()
    assert document["openapi"].startswith("3.")
    assert set(document["paths"]) == set(api.ROUTES)
    for path, item in document["paths"].items():
        assert set(item) == {"get"}, f"{path} documents a method other than GET"
        assert "200" in item["get"]["responses"]


@pytest.mark.parametrize("path, table", [
    ("/scenes", api.SCENE_PARAMETERS), ("/stations", api.STATION_PARAMETERS), ("/sources", api.SOURCE_PARAMETERS),
    ("/observations", api.OBSERVATION_PARAMETERS), ("/series", api.SERIES_PARAMETERS), ("/runs", api.RUN_PARAMETERS),
    ("/raw-files", api.RAW_FILE_PARAMETERS),
    ("/dungeness-tows", api.TOW_PARAMETERS),
    ("/app/scene-preview", api.PICTURE_PARAMETERS), ("/app/scene-mask", api.PICTURE_PARAMETERS),
    ("/scenes/{provider}/{provider_scene_id}", api.SCENE_DETAIL_PARAMETERS), ("/variables", ()),
])
def test_openapi_documents_every_accepted_query_parameter(path, table):
    documented = api.openapi_document()["paths"][path]["get"]["parameters"]
    in_query = {p["name"] for p in documented if p["in"] == "query"}
    assert in_query == {name for name, _, _ in table}
    assert all(p["description"] for p in documented if p["in"] == "query")
    if "{" in path:
        assert {p["name"] for p in documented if p["in"] == "path"} == {"provider", "provider_scene_id"}
    required = {p["name"] for p in documented if p["in"] == "query" and p["required"]}
    assert required == set(api._REQUIRED.get(path, ()))


def test_openapi_references_resolve_and_claim_no_derived_product():
    document = api.openapi_document()
    schemas = document["components"]["schemas"]
    # "/app/plume" is the address of a page, not a statement about a scene.
    text = repr(document).replace("'/app/plume'", "")
    for reference in set(re.findall(r"#/components/schemas/(\w+)", text)):
        assert reference in schemas
    for word in ("turbid", "sediment", "plume"):
        assert word not in text.lower()
    assert "unvalidated" in document["info"]["description"]


# ----------------------------------------------------------------- secrets and failure paths (NFR-03)

def test_no_response_body_contains_the_database_url(app, seeded_url):
    database_name = urlsplit(seeded_url).path.lstrip("/")
    requests = [CONCRETE[route] for route in api.ROUTES]
    requests += [(path, query_string) for path, query_string, _ in BAD_REQUESTS]
    requests += [("/nope", ""), ("/scenes/planetscope/NO_SUCH_SCENE", "include_synthetic=true")]
    for method in ("GET", "POST"):
        for path, query_string in requests:
            response = call(app, path, query_string, method=method)
            for fragment in (seeded_url, database_name, "postgresql://", "postgres://"):
                assert fragment not in response.text, (method, path)
                assert fragment not in response.errors, (method, path)


def test_unexpected_error_is_a_generic_500(app, seeded_url, monkeypatch):
    def explode(conn, **kwargs):
        raise RuntimeError(f"SELECT secret FROM cei.scene -- {seeded_url}")

    monkeypatch.setattr(query, "list_scenes", explode)
    response = call(app, "/scenes", "include_synthetic=true")
    assert response.status == 500 and response.headers["content-type"] == JSON_TYPE
    assert response.json() == {"error": {"code": "internal_error", "message": "The request could not be completed."}}
    for leaked in (seeded_url, "SELECT", "cei.scene", "secret"):
        assert leaked not in response.text and leaked not in response.errors
    assert "RuntimeError" in response.errors                 # the log names the error class only


def test_a_value_json_cannot_hold_is_a_generic_500(app, monkeypatch):
    """The answer is encoded after the handler returned: that has to be inside the last line of defence."""
    monkeypatch.setattr(query, "list_variables", lambda conn: {"total": 1, "items": [{"plausible_max": float("nan")}]})
    response = call(app, "/variables")
    assert response.status == 500 and response.headers["content-type"] == JSON_TYPE
    assert response.json() == {"error": {"code": "internal_error", "message": "The request could not be completed."}}
    assert "ValueError" in response.errors


def test_database_error_is_a_generic_500(seeded_url):
    """A real driver error: the maintenance database has no cei schema."""
    import psycopg

    parts = urlsplit(seeded_url)
    other = parts._replace(path="/postgres").geturl()
    with psycopg.connect(other) as conn:
        if conn.execute("SELECT to_regclass('cei.scene')").fetchone()[0] is not None:
            pytest.skip("the maintenance database unexpectedly has a cei schema")
    response = call(api.create_app(other), "/scenes", "include_synthetic=true")
    assert response.status == 500
    assert response.json() == {"error": {"code": "internal_error", "message": "The request could not be completed."}}
    for leaked in ("relation", "does not exist", "v_scene_conditions", "SELECT", other):
        assert leaked not in response.text


def test_unreachable_database_is_503_without_the_url():
    unreachable_url = "postgresql://marker_user@127.0.0.1:1/marker_database"
    app = api.create_app(unreachable_url)
    health = call(app, "/health")
    assert health.status == 503
    assert health.json()["database"] == {"reachable": False, "migrations_applied": None, "latest_migration": None}
    scenes = call(app, "/scenes")
    assert scenes.status == 503 and scenes.json()["error"]["code"] == "database_unavailable"
    assert call(app, "/openapi.json").status == 200          # needs no database
    for response in (health, scenes):
        for fragment in (unreachable_url, "marker_user", "marker_database"):
            assert fragment not in response.text and fragment not in response.errors


def test_missing_database_url_names_the_variable(monkeypatch, capsys):
    monkeypatch.delenv("CEI_DATABASE_URL", raising=False)
    with pytest.raises(api.ApiConfigError, match="CEI_DATABASE_URL"):
        api.create_app()
    assert api.main(["--port", "0"]) == 2
    assert "CEI_DATABASE_URL" in capsys.readouterr().err


def test_database_url_is_read_from_the_environment(monkeypatch, seeded_url):
    monkeypatch.setenv("CEI_DATABASE_URL", seeded_url)
    assert call(api.create_app(), "/health").json()["database"]["reachable"] is True


def test_server_binds_to_localhost_by_default():
    parameters = inspect.signature(api.serve).parameters
    assert parameters["host"].default == "127.0.0.1" and parameters["port"].default == 8765
    parser = __import__("argparse").ArgumentParser()
    api.register(parser.add_subparsers(dest="command"))
    arguments = parser.parse_args(["serve"])
    assert (arguments.host, arguments.port, arguments.func) == ("127.0.0.1", 8765, api.run)


# ----------------------------------------------------------------- speed (AC-26)

def test_filtered_scene_list_request_completes_within_one_second(app):
    call(app, "/scenes", "include_synthetic=true")
    started = time.perf_counter()
    response = get(app, "/scenes", include_synthetic="true", provider="planetscope", season="summer",
                   usable="true", discharge_tidally_filtered_min="6000")
    elapsed = time.perf_counter() - started
    assert scene_ids(response) == [SCENE_A]
    assert elapsed < 1.0, f"request took {elapsed:.3f} s on the seed"


def test_path_with_percent_encoded_scene_id_round_trips(app):
    # A WSGI server delivers PATH_INFO already decoded; quote() here only documents the client side.
    assert quote(SCENE_D) == SCENE_D
    assert get(app, f"/scenes/sentinel-2-l2a/{SCENE_D}", include_synthetic="true").status == 200
