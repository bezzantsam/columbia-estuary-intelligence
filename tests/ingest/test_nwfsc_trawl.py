"""NWFSC trawl survey parser tests against real, trimmed responses captured 2026-12-20
(7 of 660 hauls for 2022: 5 inside the Columbia-mouth box, 2 outside; 4 of 228 Dungeness rows)."""
from datetime import date
import json

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.sources.nwfsc_trawl import BOX, NwfscTrawl, in_box
from estuary_intelligence.ingest.units import CANONICAL_UNITS, O2_ML_PER_L_TO_MG_PER_L

from .conftest import FakeResponse, FakeSession, fetch_one, fixture_bytes

HAUL_FIX = "nwfsc_haul_2022_excerpt.json"
CATCH_FIX = "nwfsc_catch_cancer_magister_2022_excerpt.csv"
IN_BOX = {"202203008033", "202203008002", "202203017029", "202203008006", "202203008005"}


def _reqs(src, start=date(2022, 1, 1), end=date(2022, 12, 31)):
    haul, catch = src.plan(start, end)
    return haul, catch


def _parsed(src=None, haul_bytes=None, catch_bytes=None, start=date(2022, 1, 1), end=date(2022, 12, 31)):
    src = src or NwfscTrawl()
    haul, catch = _reqs(src, start, end)
    _, hres = fetch_one(src, haul, haul_bytes or fixture_bytes(HAUL_FIX))
    _, cres = fetch_one(src, catch, catch_bytes or fixture_bytes(CATCH_FIX), ctype="text/csv")
    return src, hres, cres


def test_plan_one_haul_then_one_catch_request_per_year():
    reqs = NwfscTrawl().plan(date(2022, 6, 1), date(2023, 5, 31))
    assert [(r.dataset, r.context["year"]) for r in reqs] == [
        ("haul", 2022), ("catch", 2022), ("haul", 2023), ("catch", 2023)]
    assert reqs[0].params == {"filters": "date_dim$year=2022"}
    assert reqs[1].params == {
        "filters": "field_identified_taxonomy_dim$scientific_name=Cancer magister,date_dim$year=2022"}
    assert reqs[0].url.endswith("/trawl.operation_haul_fact/selection.json")
    assert reqs[1].url.endswith("/trawl.catch_fact/selection.csv")


def test_box_constant_and_filter():
    assert BOX == {"lat_min": 45.8, "lat_max": 46.8, "lon_min": -125.0, "lon_max": -123.8}
    assert in_box(46.2, -124.5) and not in_box(43.25, -124.6) and not in_box(46.2, -123.5)
    assert not in_box(None, -124.5)


def test_haul_rows_bottom_variables_units_time_and_flags():
    _, hres, _ = _parsed()
    assert {s.station_id for s in hres.stations} == IN_BOX
    assert {r.station_id for r in hres.observations} == IN_BOX
    assert len(hres.observations) == 5 * 3
    by = {(r.station_id, r.variable): r for r in hres.observations}
    t = by[("202203008033", "bottom_temperature")]
    assert (t.value, t.unit, t.original_unit) == (8.012, "degC", "degC")
    assert t.timestamp_utc == "2022-09-03T00:00:00Z" and t.time_basis == "local_day"
    assert (t.latitude, t.longitude, t.depth_m) == (45.99305556, -124.07, 66.9)
    assert t.quality_flag == "Satisfactory" and "sampling_start_hhmmss=184931" in t.qualifier
    o2 = by[("202203008033", "bottom_dissolved_oxygen")]
    assert o2.value == pytest.approx(0.835 * O2_ML_PER_L_TO_MG_PER_L) and o2.unit == "mg/L"
    assert o2.original_value == "0.835" and o2.original_unit == "ml/L"
    assert by[("202203008033", "bottom_salinity")].value == 33.655
    bad = by[("202203008006", "bottom_temperature")]
    assert bad.quality_flag == "Unsatisfactory" and bad.depth_m is None and bad.value == 4.122
    for r in hres.observations:
        assert r.unit == CANONICAL_UNITS[r.variable] and r.dataset == "haul" and r.raw_sha256
    assert "5 hauls in box of 7 coastwide" in hres.note


def test_catch_joined_to_hauls_out_of_box_dropped_and_blank_count_kept_null():
    _, _, cres = _parsed()
    assert {r.station_id for r in cres.observations} == {"202203008033", "202203008002", "202203017029"}
    by = {(r.station_id, r.variable): r for r in cres.observations}
    c = by[("202203008033", "dungeness_crab_count")]
    assert (c.value, c.unit, c.aggregation) == (362, "count", "haul_total")
    assert (c.latitude, c.longitude, c.depth_m, c.timestamp_utc) == (45.99305556, -124.07, 66.9,
                                                                     "2022-09-03T00:00:00Z")
    w = by[("202203008033", "dungeness_crab_weight")]
    assert (w.value, w.unit) == (187.05, "kg")
    assert by[("202203008033", "dungeness_crab_cpue")].unit == "kg/ha"
    blank = by[("202203017029", "dungeness_crab_count")]
    assert blank.value is None and blank.original_value is None
    assert by[("202203017029", "dungeness_crab_weight")].value == 13.4
    # hauls in the box without a catch row get no fabricated zero
    assert not any(r.station_id in {"202203008005", "202203008006"} for r in cres.observations)
    assert "3 of 4 Cancer magister catch rows in box" in cres.note
    for r in cres.observations:
        assert r.unit == CANONICAL_UNITS[r.variable] and r.dataset == "catch"


def test_window_limits_hauls_and_catch():
    _, hres, cres = _parsed(start=date(2022, 9, 1), end=date(2022, 12, 31))
    assert {s.station_id for s in hres.stations} == {"202203008033", "202203017029"}
    assert {r.station_id for r in cres.observations} == {"202203008033", "202203017029"}


def test_other_survey_projects_skipped():
    docs = json.loads(fixture_bytes(HAUL_FIX))
    for d in docs:
        d["project"] = "AFSC/RACE Slope Survey"
    _, hres, cres = _parsed(haul_bytes=json.dumps(docs).encode())
    assert hres.observations == [] and cres.observations == []
    assert "7 hauls from other survey projects skipped" in hres.note


def test_empty_year_is_a_note_not_an_error():
    src = NwfscTrawl()
    haul, catch = _reqs(src, date(2026, 1, 1), date(2026, 12, 31))
    _, hres = fetch_one(src, haul, b"[]")
    assert hres.observations == [] and "no hauls" in hres.note
    header = fixture_bytes(CATCH_FIX).splitlines()[0] + b"\n"
    _, cres = fetch_one(src, catch, header, ctype="text/csv")
    assert cres.observations == []


def test_unexpected_schema_raises():
    docs = json.loads(fixture_bytes(HAUL_FIX))
    del docs[0]["temperature_at_gear_c_der"]
    src = NwfscTrawl()
    haul, catch = _reqs(src)
    with pytest.raises(ValueError, match="lacks fields"):
        fetch_one(src, haul, json.dumps(docs).encode())
    with pytest.raises(ValueError, match="not a list"):
        fetch_one(src, haul, b'{"error": "x"}')
    # catch parsed before any haul of that year is a plan-order bug
    with pytest.raises(RuntimeError, match="before the hauls"):
        fetch_one(NwfscTrawl(), catch, fixture_bytes(CATCH_FIX), ctype="text/csv")
    bad_csv = fixture_bytes(CATCH_FIX).replace(b"total_catch_wt_kg", b"wt")
    src2 = NwfscTrawl()
    h2, c2 = _reqs(src2)
    fetch_one(src2, h2, fixture_bytes(HAUL_FIX))
    with pytest.raises(ValueError, match="lacks columns"):
        fetch_one(src2, c2, bad_csv, ctype="text/csv")


def test_full_run_through_store(tmp_path, store):
    src = NwfscTrawl()
    session = FakeSession([
        ("operation_haul_fact", FakeResponse(fixture_bytes(HAUL_FIX))),
        ("catch_fact", FakeResponse(fixture_bytes(CATCH_FIX), ctype="text/csv")),
    ])
    report = run_source(src, date(2022, 1, 1), date(2022, 12, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session,
                                sleep=lambda s: None))
    assert report.status == "succeeded" and report.requests == 2
    assert report.observations == 15 + 9
    n_st = store.db.execute("SELECT COUNT(*) FROM stations WHERE source_id='nwfsc_trawl'").fetchone()[0]
    assert n_st == 5
    # re-running replaces, never duplicates
    run_source(NwfscTrawl(), date(2022, 1, 1), date(2022, 12, 31), store,
               Fetcher(None, session=session, sleep=lambda s: None))
    assert store.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 24
