"""Depth of an observation in the query module and the API, and discovery of what a station has.

A SATURN-02 style mooring reports the same variable at six depths at the same instants. Without
the depth a caller sees one series with six values per instant. All rows here are SYNTHETIC: the
station id, the values and the datasets are made up in this file; only the depths (1 to 35 m) are
those of the real mooring.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path
import sys
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from _readlayer_fixtures import call  # noqa: E402

pytest.importorskip("psycopg")
from estuary_intelligence.ingest.core import Observation  # noqa: E402
from estuary_intelligence.pg import api, query  # noqa: E402
from estuary_intelligence.pg.query import QueryParameterError  # noqa: E402
from estuary_intelligence.pg.store import PgStore  # noqa: E402

MOORING, OTHER = "SYNTHETIC_MOORING", "SYNTHETIC_OTHER"
SOURCE = "SYNTHETIC_depth_source"
DEPTHS_M = (1.0, 6.0, 11.0, 16.0, 21.0, 35.0)
STAMPS = tuple(f"2026-07-01T{hour:02d}:00:00Z" for hour in range(4))
WINDOW = {"start": "2026-07-01", "end": "2026-07-01"}


def dataset_of(depth: float) -> str:
    return f"synthetic_{int(depth * 100)}_CT"


def _observation(stamp, *, dataset, depth, value, station=MOORING, variable="salinity", unit="PSU"):
    return Observation(SOURCE, dataset, station, stamp, "instant_utc", variable, "instantaneous", value, unit,
                       str(value), unit, depth_m=depth, quality_flag="SYNTHETIC")


@pytest.fixture
def mooring_url(pg_url) -> str:
    """Six depths and one series of unknown depth at the same four instants, plus one more variable."""
    rows = []
    # Written deepest first, so an order that follows the table instead of the ORDER BY shows.
    for depth in reversed(DEPTHS_M):
        rows += [_observation(t, dataset=dataset_of(depth), depth=depth, value=20.0 + depth / 10) for t in STAMPS]
    rows += [_observation(t, dataset="synthetic_unknown_depth", depth=None, value=9.0) for t in STAMPS[:2]]
    rows += [_observation(t, dataset=dataset_of(1.0), depth=1.0, value=12.0, variable="water_temperature",
                          unit="degC") for t in STAMPS[1:3]]
    rows += [_observation(STAMPS[0], dataset=dataset_of(1.0), depth=1.0, value=1.0, station=OTHER)]
    with PgStore(pg_url, data_origin="synthetic") as store:
        run_id = store.start_run(SOURCE, "backfill", date(2026, 7, 1), date(2026, 7, 1))
        store.upsert_observations(rows, run_id)
        store.commit()
        store.finish_run(run_id, "succeeded", 0, len(rows))
    return pg_url


@pytest.fixture
def conn(mooring_url):
    conn = query.connect_readonly(mooring_url)
    yield conn
    conn.rollback()
    conn.close()


@pytest.fixture
def app(mooring_url):
    return api.create_app(mooring_url)


def observations(conn, **over) -> dict:
    return query.list_observations(conn, **{"station_id": MOORING, "variable": "salinity", **WINDOW,
                                            "include_synthetic": True, **over})


# ----------------------------------------------------------------- depth of every observation

def test_every_observation_says_its_depth_and_null_means_unknown(conn):
    result = observations(conn)
    assert result["total"] == len(result["items"]) == len(DEPTHS_M) * len(STAMPS) + 2
    assert all("depth_m" in item for item in result["items"])
    assert {item["dataset"]: item["depth_m"] for item in result["items"]} == {
        **{dataset_of(d): d for d in DEPTHS_M}, "synthetic_unknown_depth": None}


def test_depth_and_dataset_filters_select_one_series(conn):
    one = observations(conn, depth_min=11, depth_max=11)
    assert one["total"] == 4 and {i["depth_m"] for i in one["items"]} == {11.0}
    assert [i["timestamp_utc"] for i in one["items"]] == list(STAMPS)
    assert observations(conn, dataset=dataset_of(11.0))["items"] == one["items"]
    assert {i["depth_m"] for i in observations(conn, depth_min=6, depth_max=21)["items"]} == {6.0, 11.0, 16.0, 21.0}
    assert {i["depth_m"] for i in observations(conn, depth_max=1.0)["items"]} == {1.0}       # inclusive
    # A row of unknown depth is not "at every depth": no depth filter returns it.
    assert None not in {i["depth_m"] for i in observations(conn, depth_min=-1000, depth_max=1000)["items"]}
    assert {i["depth_m"] for i in observations(conn, depth_min=-1000)["items"]} == set(DEPTHS_M)
    assert {i["depth_m"] for i in observations(conn, depth_max=1000)["items"]} == set(DEPTHS_M)
    assert observations(conn, dataset="synthetic_unknown_depth")["total"] == 2
    assert observations(conn, dataset=dataset_of(6.0), depth_min=11)["total"] == 0           # filters combine with AND
    assert observations(conn, dataset="no_such_dataset")["items"] == []


def test_order_is_total_across_depths_so_pages_never_overlap_or_miss(conn):
    """Six depths share each instant. The documented order (instant, source, dataset, aggregation) is
    the primary key without its fixed parts, so it is total: every page size gives the same sequence."""
    full = observations(conn)["items"]
    keys = [(i["timestamp_utc"], i["source_id"], i["dataset"], i["aggregation"]) for i in full]
    assert keys == sorted(keys) and len(set(keys)) == len(keys)
    for size in (1, 4, 5):
        paged = [item for offset in range(0, len(full), size)
                 for item in observations(conn, limit=size, offset=offset)["items"]]
        assert paged == full


@pytest.mark.parametrize("arguments, parameter", [
    ({"depth_min": 5, "depth_max": 1}, "depth_min"),
    ({"depth_min": "deep"}, "depth_min"),
    ({"depth_max": float("nan")}, "depth_max"),
    ({"depth_max": True}, "depth_max"),
    ({"dataset": "x" * 201}, "dataset"),
    ({"dataset": "bad\x00id"}, "dataset"),
    ({"dataset": 7}, "dataset"),
])
def test_invalid_depth_and_dataset_arguments_name_the_parameter(conn, arguments, parameter):
    with pytest.raises(QueryParameterError) as caught:
        observations(conn, **arguments)
    assert caught.value.parameter == parameter


def test_the_route_takes_the_same_filters_and_answers_bad_ones_with_400(app):
    base = {"station_id": MOORING, "variable": "salinity", **WINDOW, "include_synthetic": "true"}

    def get(**over):
        return call(app, "/observations", urlencode({**base, **over}))

    body = get(depth_min="20", depth_max="40").json()
    assert body["total"] == 8 and {i["depth_m"] for i in body["items"]} == {21.0, 35.0}
    assert get(dataset=dataset_of(35.0)).json()["total"] == 4
    for over, parameter in (({"depth_min": "deep"}, "depth_min"), ({"depth_max": "inf"}, "depth_max"),
                            ({"depth_max": "1e16"}, "depth_max"), ({"depth_min": "2", "depth_max": "1"}, "depth_min"),
                            ({"dataset": ""}, "dataset"), ({"depth": "5"}, "depth")):
        response = get(**over)
        assert response.status == 400, response.text
        error = response.json()["error"]
        assert (error["code"], error["parameter"]) == ("invalid_parameter", parameter) and error["message"]


# ----------------------------------------------------------------- which series exist

def test_series_lists_each_dataset_and_depth_of_a_station_and_variable(conn):
    result = query.list_series(conn, station_id=MOORING, variable="salinity", include_synthetic=True)
    assert result["station_id"] == MOORING and result["total"] == len(result["items"]) == 7
    by_dataset = {item["dataset"]: item for item in result["items"]}
    assert {name: item["depth_m"] for name, item in by_dataset.items()} == {
        **{dataset_of(d): d for d in DEPTHS_M}, "synthetic_unknown_depth": None}
    assert by_dataset[dataset_of(35.0)] == {
        "source_id": SOURCE, "dataset": dataset_of(35.0), "variable": "salinity", "unit": "PSU",
        "aggregation": "instantaneous", "time_basis": "instant_utc", "depth_m": 35.0, "observations": 4,
        "first_timestamp_utc": STAMPS[0], "last_timestamp_utc": STAMPS[-1], "data_origin": "synthetic"}
    # What it lists is what /observations returns for that series.
    for item in result["items"]:
        assert observations(conn, dataset=item["dataset"])["total"] == item["observations"]


def test_series_without_a_variable_lists_every_variable_of_the_station(conn):
    result = query.list_series(conn, station_id=MOORING, include_synthetic=True)
    assert {item["variable"] for item in result["items"]} == {"salinity", "water_temperature"}
    assert result["total"] == 8
    order = [(i["variable"], i["source_id"], i["dataset"], i["aggregation"]) for i in result["items"]]
    assert order == sorted(order)
    assert query.list_series(conn, station_id=OTHER, include_synthetic=True)["total"] == 1


def test_series_keeps_two_depths_of_one_dataset_apart(mooring_url, conn):
    """Today every dataset has one depth. Nothing in the schema promises that, so depth is a group of its own."""
    with PgStore(mooring_url, data_origin="synthetic") as store:
        run_id = store.start_run(SOURCE, "backfill", date(2026, 7, 2), date(2026, 7, 2))
        store.upsert_observations([_observation("2026-07-02T00:00:00Z", dataset=dataset_of(1.0), depth=2.5, value=3.0)],
                                  run_id)
        store.commit()
    items = [i for i in query.list_series(conn, station_id=MOORING, variable="salinity",
                                          include_synthetic=True)["items"] if i["dataset"] == dataset_of(1.0)]
    assert [(i["depth_m"], i["observations"]) for i in items] == [(1.0, 4), (2.5, 1)]


def test_series_and_sources_equal_a_count_over_every_row(mooring_url, conn):
    """Both jump from series to series through indexes instead of reading the table. Checked here against reading
    every row, with all that could be lost on the way: depths, time bases and origins mixed inside one dataset,
    rows without a value at the end, predictions, and one dataset name at two stations."""
    def row(stamp, value=1.0, *, depth=None, basis="instant_utc", kind="instantaneous", **over):
        base = _observation(stamp, **{"dataset": "mixed", "depth": depth, "value": value, **over})
        return replace(base, source_id="noaa_coops", time_basis=basis, aggregation=kind)

    for origin, rows in {
        "real": [row(STAMPS[0], depth=5.0), row(STAMPS[1]), row(STAMPS[2], depth=2.0), row(STAMPS[3], None, depth=5.0),
                 row("2026-07-05T00:00:00Z", basis="utc_day"), row(STAMPS[0], kind="daily_mean"),
                 row(STAMPS[2], station=OTHER), row("2026-07-09T00:00:00Z", None, station=OTHER),
                 row("2027-01-01T00:00:00Z", variable="water_level_predicted", unit="m")],
        "synthetic": [row("2026-07-06T00:00:00Z", depth=5.0), row("2026-06-01T00:00:00Z")],
    }.items():
        with PgStore(mooring_url, data_origin=origin) as store:
            run_id = store.start_run("noaa_coops", "backfill", date(2026, 7, 1), date(2026, 7, 9))
            store.upsert_observations(rows, run_id)
            store.commit()

    names = ("station_id", "variable", "source_id", "dataset", "aggregation", "time_basis", "depth_m", "unit", "data_origin")
    stored = conn.execute(f"SELECT {', '.join(names)}, timestamp_utc, value FROM cei.observation").fetchall()
    assert {r[8] for r in stored} == {"real", "synthetic"}
    for synthetic in (True, False):
        rows = [r for r in stored if synthetic or r[8] == "real"]
        for station in (MOORING, OTHER):
            for variable in (None, "salinity"):
                groups = defaultdict(list)
                for r in rows:
                    if r[0] == station and variable in (None, r[1]):
                        groups[r[:9]].append(query._iso(r[9]))
                items = query.list_series(conn, station_id=station, variable=variable, include_synthetic=synthetic)["items"]
                assert {(station, *(i[n] for n in names[1:])): (i["observations"], i["first_timestamp_utc"], i["last_timestamp_utc"])
                        for i in items} == {k: (len(v), min(v), max(v)) for k, v in groups.items()}
                assert len(items) == len(groups)
        sources = {s["source_id"]: s for s in query.list_sources(conn, include_synthetic=synthetic)["items"]}
        assert {r[2] for r in rows} <= set(sources)
        for name, source in sources.items():
            newest = max((r[9] for r in rows if r[2] == name and r[10] is not None and not r[1].endswith("_predicted")), default=None)
            assert (source["observations"], source["newest_reading_utc"]) == (sum(r[2] == name for r in rows), query._iso(newest))


def test_the_index_behind_series_and_sources_holds_no_float(conn):
    """PostgreSQL stores equal entries once, but not in an index with a floating-point column: with depth_m this one
    was 777 MB instead of 50 MB on 6.6 million rows, and as slow to read as the table."""
    columns = conn.execute("SELECT attname, atttypid::regtype::text FROM pg_attribute "
                           "WHERE attrelid = 'cei.observation_series'::regclass ORDER BY attnum").fetchall()
    assert [name for name, _ in columns] == ["station_id", "source_id", "dataset", "variable", "aggregation", "time_basis", "data_origin"]
    assert {kind for _, kind in columns} == {"text"}


def test_series_hides_synthetic_rows_and_an_unknown_station_is_an_empty_list(conn):
    assert query.list_series(conn, station_id=MOORING, variable="salinity")["items"] == []
    empty = query.list_series(conn, station_id="NO_SUCH_STATION", include_synthetic=True)
    assert empty == {"station_id": "NO_SUCH_STATION", "total": 0, "items": []}


@pytest.mark.parametrize("query_string, parameter", [
    ("", "station_id"), ("station_id=", "station_id"), ("station_id=X&variable=nope", "variable"),
    ("station_id=" + "X" * 201, "station_id"), ("station_id=X%00Y", "station_id"),
    ("station_id=X&depth_min=1", "depth_min"), ("station_id=X&include_synthetic=perhaps", "include_synthetic"),
])
def test_series_route_answers_bad_parameters_with_400(app, query_string, parameter):
    response = call(app, "/series", query_string)
    assert response.status == 400, response.text
    error = response.json()["error"]
    assert (error["code"], error["parameter"]) == ("invalid_parameter", parameter) and error["message"]


def test_a_depth_that_json_cannot_carry_is_refused_by_the_table(mooring_url):
    """The API writes strict JSON, which has no NaN or Infinity; ``value`` already had this rule."""
    import psycopg

    for bad in (float("nan"), float("inf"), float("-inf")):
        with PgStore(mooring_url, data_origin="synthetic") as store:
            run_id = store.start_run(SOURCE, "backfill", date(2026, 7, 3), date(2026, 7, 3))
            with pytest.raises(psycopg.errors.CheckViolation, match="observation_depth_finite"):
                store.upsert_observations([_observation("2026-07-03T00:00:00Z", dataset="synthetic_bad", depth=bad,
                                                        value=1.0)], run_id)
            store.db.rollback()
