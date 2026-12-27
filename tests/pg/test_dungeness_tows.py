"""One row per survey tow, with the tows that caught no Dungeness crab (migration 0008).

The NWFSC catch table lists only tows that caught crab, so an average over the stored catch rows
leaves out every empty tow. ``cei.nwfsc_dungeness_per_tow`` is the PostgreSQL port of the SQLite
view of the same name (``ingest/core.py``); these tests hold the two to identical rows.

The hauls and catches are the captured 2022 responses of ``tests/ingest/test_nwfsc_trawl.py``.
Rows added here for other years and the synthetic rows are SYNTHETIC and are not survey data.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from _readlayer_fixtures import call  # noqa: E402

pytest.importorskip("psycopg")
from estuary_intelligence.ingest.core import Store  # noqa: E402
from estuary_intelligence.pg import api, query  # noqa: E402
from estuary_intelligence.pg.query import QueryParameterError  # noqa: E402
from estuary_intelligence.pg.store import PgStore, iso_z  # noqa: E402

from ingest.test_nwfsc_trawl import IN_BOX, _parsed  # noqa: E402

SOURCE = "nwfsc_trawl"
VIEW = "nwfsc_dungeness_per_tow"
CAUGHT = {"202203008033", "202203008002", "202203017029"}
EMPTY = IN_BOX - CAUGHT


def _moved(rows, year: int, suffix: str):
    """The same rows as if towed in another year. SYNTHETIC: made for the year rule only."""
    return [replace(r, station_id=f"{r.station_id}-{suffix}", quality_flag="SYNTHETIC",
                    timestamp_utc=f"{year}{r.timestamp_utc[4:]}") for r in rows]


@pytest.fixture(scope="module")
def survey():
    """2022 hauls and catches as captured, and 2019 hauls whose catch file was never fetched."""
    _, hauls, catches = _parsed()
    return [*hauls.observations, *catches.observations, *_moved(hauls.observations, 2019, "2019")]


def _load_pg(url, rows, origin="real"):
    with PgStore(url, data_origin=origin) as store:
        run_id = store.start_run(SOURCE, "backfill", date(2019, 1, 1), date(2022, 12, 31))
        store.upsert_observations(rows, run_id)
        store.commit()
        store.finish_run(run_id, "succeeded", 2, len(rows))        # a fetch: one haul and one catch request


@pytest.fixture
def both(pg_url, tmp_path, survey):
    """The same observations in a SQLite store and in PostgreSQL: ``(sqlite store, pg url)``."""
    lite = Store(tmp_path / "cei.sqlite")
    lite.upsert_observations(survey, "run-test")
    lite.commit()
    _load_pg(pg_url, survey)
    yield lite, pg_url
    lite.close()


def _sqlite_view(lite) -> tuple[list[str], list[tuple]]:
    cur = lite.db.execute(f"SELECT * FROM {VIEW} ORDER BY trawl_id")
    return [d[0] for d in cur.description], cur.fetchall()


def _pg_view(url, columns) -> list[tuple]:
    with PgStore(url) as store:
        rows = store.db.execute(f"SELECT {', '.join(columns)} FROM cei.{VIEW} ORDER BY trawl_id").fetchall()
    at = columns.index("tow_date")
    return [(*r[:at], iso_z(r[at]), *r[at + 1:]) for r in rows]


def _all_tows(url, **filters) -> list[dict]:
    conn = query.connect_readonly(url)
    try:
        items, total = [], None
        while total is None or len(items) < total:
            page = query.list_dungeness_tows(conn, limit=2, offset=len(items), **filters)
            total = page["total"]
            assert page["items"] or not total
            items += page["items"]
        return items
    finally:
        conn.close()


def _mean(values) -> float:
    known = [v for v in values if v is not None]
    return sum(known) / len(known)


# ----------------------------------------------------------------- the view

def test_the_view_gives_the_rows_of_the_sqlite_view(both):
    lite, url = both
    columns, expected = _sqlite_view(lite)
    assert len(expected) == 10
    assert _pg_view(url, columns) == expected
    status = {r[0]: r[columns.index("catch_status")] for r in expected}
    assert {t for t, s in status.items() if s == "caught"} == CAUGHT
    assert {t for t, s in status.items() if s == "zero_inferred"} == EMPTY
    assert {t for t, s in status.items() if s == "unknown"} == {f"{t}-2019" for t in IN_BOX}


def test_synthetic_catches_never_turn_a_real_unknown_tow_into_a_zero(both, survey):
    """A year counts as fetched only on catches of the same origin."""
    _, url = both
    catches = [r for r in survey if r.dataset == "catch"]
    hauls = [r for r in survey if r.dataset == "haul" and r.station_id in CAUGHT]
    _load_pg(url, [replace(r, station_id=f"SYNTHETIC_{r.station_id}") for r in _moved(hauls + catches, 2019, "S")],
             origin="synthetic")
    real = {t["trawl_id"]: t for t in _all_tows(url, year=2019)}
    assert {t["catch_status"] for t in real.values()} == {"unknown"} and len(real) == 5
    everything = _all_tows(url, year=2019, include_synthetic=True)
    assert {(t["data_origin"], t["catch_status"]) for t in everything} == {("real", "unknown"), ("synthetic", "caught")}


@pytest.mark.parametrize("select", ["*", "catch_status, count(*)"])
def test_the_view_reads_the_observations_three_times_not_once_per_tow(both, select):
    """After a small copy into a large table the planner expects one tow and picks nested loops.

    On the real table that recomputed every catch for each of 972 tows, 2 seconds a page.
    """
    _, url = both
    group = " GROUP BY catch_status" if "count" in select else ""
    with PgStore(url) as store:
        store.db.execute("SET enable_hashjoin = off")            # what the planner chooses when it expects one row
        store.db.execute("SET enable_mergejoin = off")
        plan = store.db.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) SELECT {select} FROM cei.{VIEW}{group}").fetchone()[0]

    def scans(node):
        if node.get("Relation Name") == "observation":
            yield node["Actual Loops"]
        for child in node.get("Plans", ()):
            yield from scans(child)

    assert list(scans(plan[0]["Plan"])) == [1, 1, 1]


# ----------------------------------------------------------------- what was never copied is not a zero

FILLED = ("crab_count_filled", "crab_weight_kg_filled", "crab_cpue_kg_per_ha_filled")


@pytest.fixture
def lite_2022(tmp_path):
    """A SQLite store with one finished run holding the captured 2022 hauls and catches."""
    _, hauls, catches = _parsed()
    path = tmp_path / "cei.sqlite"
    lite = Store(path)
    run_id = lite.start_run(SOURCE, "backfill", date(2022, 1, 1), date(2022, 12, 31))
    lite.upsert_stations(hauls.stations)
    lite.upsert_observations([*hauls.observations, *catches.observations], run_id)
    lite.finish_run(run_id, "succeeded", 2, len(hauls.observations) + len(catches.observations))
    lite.close()
    return path


def _copy(path, url, *arguments) -> None:
    from estuary_intelligence.pg import cli

    assert cli.main(["copy-sqlite", "--sqlite", str(path), "--source", SOURCE, "--database-url", url, *arguments]) == 0


def test_a_catch_variable_that_was_never_copied_is_unknown_not_zero(pg_url, lite_2022):
    _copy(lite_2022, pg_url, "--variable", "bottom_temperature", "--variable", "dungeness_crab_count")
    tows = {t["trawl_id"]: t for t in _all_tows(pg_url)}
    assert set(tows) == IN_BOX
    for trawl_id in EMPTY:
        assert [tows[trawl_id][c] for c in FILLED] == [0, None, None]
        assert tows[trawl_id]["catch_status"] == "zero_inferred"
    _copy(lite_2022, pg_url)                                         # everything: now each column is known
    tows = {t["trawl_id"]: t for t in _all_tows(pg_url)}
    assert all([tows[t][c] for c in FILLED] == [0, 0, 0] for t in EMPTY)


def test_a_part_of_the_year_whose_catches_were_never_copied_is_unknown_not_zero(pg_url, lite_2022):
    """All hauls of 2022, but the catches from 1 September on only: the tows of August are unknown."""
    crab = [a for v in ("count", "weight", "cpue") for a in ("--variable", f"dungeness_crab_{v}")]
    _copy(lite_2022, pg_url, "--variable", "bottom_temperature")
    _copy(lite_2022, pg_url, "--start", "2022-09-01", "--end", "2022-12-31", *crab)
    tows = _all_tows(pg_url)
    august = {t["trawl_id"] for t in tows if t["tow_date"] < "2022-09-01"}
    assert {t["trawl_id"] for t in tows} == IN_BOX and EMPTY <= august
    assert {(t["catch_status"], *(t[c] for c in FILLED)) for t in tows if t["trawl_id"] in august} == {
        ("unknown", None, None, None)}
    assert {t["trawl_id"] for t in tows if t["catch_status"] == "caught"} == CAUGHT - august != set()
    _copy(lite_2022, pg_url, "--start", "2022-01-01", "--end", "2022-08-31", *crab)      # now August as well
    assert {t["trawl_id"] for t in _all_tows(pg_url) if t["catch_status"] == "zero_inferred"} == EMPTY


def test_a_tow_that_came_after_the_full_copy_is_unknown_not_zero(pg_url, tmp_path):
    """Seen with the real tows of August 2019, four of which caught crab and were shown as 0.

    The store is copied whole, gains the next tows, and then only a haul variable is copied. The full
    copy cannot have covered tows that were not in the store yet. Here with the tows of 2022.
    """
    _, hauls, catches = _parsed()
    path = tmp_path / "cei.sqlite"

    def store_gains(kept, ingested_at):
        rows = [r for r in [*hauls.observations, *catches.observations] if kept(r.timestamp_utc)]
        lite = Store(path)
        run_id = lite.start_run(SOURCE, "backfill", date(2022, 1, 1), date(2022, 12, 31))
        lite.upsert_stations(hauls.stations)
        lite.upsert_observations(rows, run_id)
        lite.db.execute("UPDATE observations SET ingested_at_utc = ? WHERE run_id = ?", (ingested_at, run_id))
        lite.finish_run(run_id, "succeeded", 2, len(rows))
        lite.close()
        return {r.station_id for r in rows if r.dataset == "haul"}

    now = datetime.now(timezone.utc)
    august = store_gains(lambda when: when < "2022-09-01", iso_z(now - timedelta(days=1)))
    _copy(path, pg_url)
    before = {t["trawl_id"]: t for t in _all_tows(pg_url)}
    assert set(before) == august and {before[t]["catch_status"] for t in EMPTY} == {"zero_inferred"}
    september = store_gains(lambda when: when >= "2022-09-01", iso_z(now + timedelta(minutes=5)))
    assert september and september <= CAUGHT
    _copy(path, pg_url, "--variable", "bottom_temperature")
    tows = {t["trawl_id"]: t for t in _all_tows(pg_url)}
    assert {(tows[t]["catch_status"], *(tows[t][c] for c in FILLED)) for t in september} == {("unknown", None, None, None)}
    assert {t: tows[t] for t in august} == before                    # what the full copy did cover stays known
    _copy(path, pg_url)
    assert {t["trawl_id"] for t in _all_tows(pg_url) if t["catch_status"] == "caught"} == CAUGHT


def test_a_catch_of_another_species_does_not_make_the_crab_zero(pg_url, survey):
    hauls = [r for r in survey if r.dataset == "haul"]
    other = [replace(r, variable="bottom_temperature", unit="degC", value=1.0) for r in survey
             if r.dataset == "catch" and r.variable == "dungeness_crab_weight"]
    _load_pg(pg_url, [*hauls, *other])                               # SYNTHETIC stand-in for a second species
    assert {t["catch_status"] for t in _all_tows(pg_url)} == {"unknown"}


def test_the_sqlite_loader_never_stores_hauls_without_the_catches_of_their_days(tmp_path):
    """Why the SQLite view needs no such rule: one window is one transaction, hauls and catches together."""
    from estuary_intelligence.ingest.core import run_source
    from estuary_intelligence.ingest.sources.nwfsc_trawl import NwfscTrawl
    from ingest.test_nwfsc_trawl import HAUL_FIX, fetch_one, fixture_bytes

    class CatchesFail:
        def get(self, request):
            if request.dataset == "catch":
                raise RuntimeError("SYNTHETIC test failure of the catch request")
            return fetch_one(NwfscTrawl(), request, fixture_bytes(HAUL_FIX))[0]

    lite = Store(tmp_path / "cei.sqlite")
    with pytest.raises(RuntimeError, match="SYNTHETIC test failure"):
        run_source(NwfscTrawl(), date(2022, 1, 1), date(2022, 12, 31), lite, CatchesFail())
    assert lite.db.execute("SELECT count(*) FROM observations").fetchone()[0] == 0
    assert _sqlite_view(lite)[1] == []
    lite.close()
    _, _, catches = _parsed()                                        # and a stored catch always has all three
    by_tow = {}
    for row in catches.observations:
        by_tow.setdefault(row.station_id, set()).add(row.variable)
    assert set(by_tow) == CAUGHT and all(len(v) == 3 for v in by_tow.values())


# ----------------------------------------------------------------- the route

def test_unknown_is_null_never_zero_and_the_response_says_so(both):
    _, url = both
    body = call(api.create_app(url), "/dungeness-tows").json()
    assert body["total"] == 10 and body["tows_by_catch_status"] == {"caught": 3, "zero_inferred": 2, "unknown": 5}
    assert body["units"] == {"crab_count": "count", "crab_weight_kg": "kg", "crab_cpue_kg_per_ha": "kg/ha", "depth_m": "m"}
    assert "unknown" in body["note"] and "not zero" in body["note"]
    for tow in body["items"]:
        filled = (tow["crab_count_filled"], tow["crab_weight_kg_filled"], tow["crab_cpue_kg_per_ha_filled"])
        raw = (tow["crab_count"], tow["crab_weight_kg"], tow["crab_cpue_kg_per_ha"])
        if tow["catch_status"] == "unknown":
            assert filled == raw == (None, None, None)
        elif tow["catch_status"] == "zero_inferred":
            assert filled == (0, 0, 0) and raw == (None, None, None)
        else:
            assert filled == raw and tow["crab_weight_kg"] > 0
    by_id = {t["trawl_id"]: t for t in body["items"]}
    # A caught tow whose count was left blank by the provider stays unknown in that one column.
    assert by_id["202203017029"]["catch_status"] == "caught" and by_id["202203017029"]["crab_count_filled"] is None
    assert by_id["202203008033"] == {
        "trawl_id": "202203008033", "tow_date": "2022-09-03", "latitude": 45.99305556, "longitude": -124.07,
        "depth_m": 66.9, "performance": "Satisfactory", "catch_status": "caught", "crab_count": 362,
        "crab_weight_kg": 187.05, "crab_cpue_kg_per_ha": by_id["202203008033"]["crab_cpue_kg_per_ha"],
        "crab_count_filled": 362, "crab_weight_kg_filled": 187.05,
        "crab_cpue_kg_per_ha_filled": by_id["202203008033"]["crab_cpue_kg_per_ha"], "data_origin": "real"}


def test_the_mean_from_the_route_is_the_mean_from_sqlite(both):
    lite, url = both
    caught_only, with_zeros = lite.db.execute(
        f"SELECT avg(crab_cpue_kg_per_ha), avg(crab_cpue_kg_per_ha_filled) FROM {VIEW}").fetchone()
    tows = _all_tows(url)
    assert _mean(t["crab_cpue_kg_per_ha_filled"] for t in tows) == pytest.approx(with_zeros, rel=1e-12)
    assert _mean(t["crab_cpue_kg_per_ha"] for t in tows) == pytest.approx(caught_only, rel=1e-12)
    assert caught_only == pytest.approx(with_zeros * 5 / 3)         # what leaving out the two empty tows does


def test_year_box_and_paging_filters(both):
    _, url = both
    assert {t["trawl_id"] for t in _all_tows(url, year=2022)} == IN_BOX
    assert _all_tows(url, year=2021) == []
    every = _all_tows(url)
    assert [(t["tow_date"], t["trawl_id"]) for t in every] == sorted((t["tow_date"], t["trawl_id"]) for t in every)
    assert len({t["trawl_id"] for t in every}) == 10
    lat, lon = 46.0, -124.2
    inside = {t["trawl_id"] for t in every if t["latitude"] >= lat and t["longitude"] <= lon}
    assert 0 < len(inside) < 10
    assert {t["trawl_id"] for t in _all_tows(url, min_lat=lat, max_lon=lon)} == inside
    one = every[0]
    exact = _all_tows(url, min_lat=one["latitude"], max_lat=one["latitude"], min_lon=one["longitude"],
                      max_lon=one["longitude"])
    assert one in exact                                                     # bounds are inclusive


def test_counts_cover_every_match_not_the_page(both):
    _, url = both
    page = call(api.create_app(url), "/dungeness-tows", "year=2022&limit=1").json()
    assert len(page["items"]) == 1 and page["total"] == 5
    assert page["tows_by_catch_status"] == {"caught": 3, "zero_inferred": 2, "unknown": 0}
    none = call(api.create_app(url), "/dungeness-tows", "year=1999").json()
    assert none["total"] == 0 and none["tows_by_catch_status"] == {"caught": 0, "zero_inferred": 0, "unknown": 0}


@pytest.mark.parametrize("arguments, parameter", [
    ({"year": 0}, "year"), ({"year": 10000}, "year"), ({"year": 10 ** 30}, "year"), ({"year": "2022a"}, "year"),
    ({"year": "2022.5"}, "year"), ({"min_lat": -91}, "min_lat"), ({"max_lat": 90.5}, "max_lat"),
    ({"min_lon": -181}, "min_lon"), ({"max_lon": "west"}, "max_lon"), ({"max_lon": "nan"}, "max_lon"),
    ({"min_lat": 47, "max_lat": 46}, "min_lat"), ({"min_lon": -123, "max_lon": -124}, "min_lon"),
    ({"limit": 201}, "limit"), ({"offset": -1}, "offset"), ({"include_synthetic": "yes"}, "include_synthetic"),
    ({"bbox": "1,2,3,4"}, "bbox"), ({"catch_status": "unknown"}, "catch_status"),
])
def test_bad_parameters_are_400_naming_the_parameter(pg_url, arguments, parameter):
    response = call(api.create_app(pg_url), "/dungeness-tows", urlencode(arguments))
    assert response.status == 400, response.text
    error = response.json()["error"]
    assert (error["code"], error["parameter"]) == ("invalid_parameter", parameter) and error["message"]


@pytest.mark.parametrize("arguments, parameter", [({"year": True}, "year"), ({"year": 2022.0}, "year"),
                                                  ({"min_lat": float("inf")}, "min_lat")])
def test_the_query_module_refuses_wrong_python_types(pg_url, arguments, parameter):
    conn = query.connect_readonly(pg_url)
    try:
        with pytest.raises(QueryParameterError) as caught:
            query.list_dungeness_tows(conn, **arguments)
    finally:
        conn.close()
    assert caught.value.parameter == parameter
