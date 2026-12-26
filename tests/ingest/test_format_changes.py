"""A field that is absent from a provider's records fails the run; a field that is present but
empty is a gap and is stored as null.

Every case starts from a recorded real response (see fixtures/README.md) and renames one field, as a
provider would. Before 2026-12-26 a renamed value field was read with ``.get``: the run said
"succeeded" and good stored numbers were replaced with null.
"""
from datetime import date
import json

import pytest

from estuary_intelligence.ingest.core import Fetcher, run_source
from estuary_intelligence.ingest.sources.cmop_saturn import CmopSaturn
from estuary_intelligence.ingest.sources.erddap_oisst import ErddapOisst
from estuary_intelligence.ingest.sources.ncei_ghcnd import NceiGhcnd
from estuary_intelligence.ingest.sources.ndbc import Ndbc
from estuary_intelligence.ingest.sources.noaa_coops import NoaaCoops
from estuary_intelligence.ingest.sources.noaa_currents import NoaaCurrents
from estuary_intelligence.ingest.sources.nwfsc_trawl import NwfscTrawl
from estuary_intelligence.ingest.sources.usgs_waterdata import UsgsWaterData

from .conftest import FakeResponse, FakeSession, fetch_one, fixture_bytes

DAY = date(2026, 11, 1)


def _usgs():
    return UsgsWaterData([("continuous", "USGS-14246900", "00060", None)])


def _coops(product, fields):
    return NoaaCoops({("9439040", product): fields})


def _coops_level():
    return _coops("water_level", [("water_level", "v")])


def _coops_wind():
    return _coops("wind", [("wind_speed", "s"), ("wind_direction", "d"), ("wind_gust", "g")])


def _coops_predictions():
    return _coops("predictions", [("water_level_predicted", "v")])


def _currents():
    return NoaaCurrents({"PCT1106": ("Sand Island Tower", 46.25283, -123.99083)})


# source, fixture, window, how to reach the list of records in the document
JSON_CASES = {
    "usgs": (_usgs, "usgs_continuous_14246900_00060_page1.json", (DAY, DAY),
             lambda doc: [f["properties"] for f in doc["features"]]),
    "water_level": (_coops_level, "coops_water_level_9439040_20261101.json", (DAY, DAY), lambda doc: doc["data"]),
    "wind": (_coops_wind, "coops_wind_9439040_20261101.json", (DAY, DAY), lambda doc: doc["data"]),
    "predictions": (_coops_predictions, "coops_predictions_9439040_20261101.json", (DAY, DAY),
                    lambda doc: doc["predictions"]),
    "currents": (_currents, "coops_currents_predictions_PCT1106_20261201.json",
                 (date(2026, 12, 1), date(2026, 12, 1)), lambda doc: doc["current_predictions"]["cp"]),
    "ncei": (NceiGhcnd, "ncei_ghcnd_USW00094224_20261101.json", (DAY, date(2026, 11, 2)), lambda doc: doc),
}


def _rename(records, field):
    for record in records:
        record[f"{field}_new"] = record.pop(field)


def _parse(case, doc):
    make, _, (start, end), _ = JSON_CASES[case]
    source = make()
    _, result = fetch_one(source, source.plan(start, end)[0], json.dumps(doc).encode())
    return result


@pytest.mark.parametrize("case, names, field", [
    *[("usgs", "usgs_waterdata continuous", f)
      for f in ("value", "unit_of_measure", "time", "statistic_id", "approval_status", "qualifier")],
    *[("water_level", "noaa_coops water_level", f) for f in ("t", "v", "q", "f")],
    *[("wind", "noaa_coops wind", f) for f in ("t", "s", "d", "g", "f")],
    *[("predictions", "noaa_coops predictions", f) for f in ("t", "v")],
    *[("currents", "noaa_currents currents_predictions", f)
      for f in ("Time", "Type", "Velocity_Major", "Depth", "Bin", "meanFloodDir", "meanEbbDir")],
    *[("ncei", "ncei_ghcnd daily-summaries", f)
      for f in ("STATION", "DATE", "NAME", "LATITUDE", "LONGITUDE", "ELEVATION", "TMAX", "PRCP",
                "TMAX_ATTRIBUTES")],
])
def test_renamed_field_raises_and_names_source_dataset_and_field(case, names, field):
    _, fixture, _, records = JSON_CASES[case]
    doc = json.loads(fixture_bytes(fixture))
    _rename(records(doc), field)
    with pytest.raises(ValueError, match=rf"{names}: .*'{field}'"):
        _parse(case, doc)


def test_one_record_without_the_field_is_enough_to_fail():
    doc = json.loads(fixture_bytes("coops_water_level_9439040_20261101.json"))
    del doc["data"][-1]["v"]
    with pytest.raises(ValueError, match="noaa_coops water_level: .*'v'"):
        _parse("water_level", doc)


@pytest.mark.parametrize("case, field, empty", [
    ("usgs", "value", None), ("water_level", "v", ""), ("wind", "s", ""), ("currents", "Velocity_Major", None),
    ("ncei", "TMAX", ""),
])
def test_field_that_is_present_but_empty_is_a_gap_stored_as_null(case, field, empty):
    _, fixture, _, records = JSON_CASES[case]
    doc = json.loads(fixture_bytes(fixture))
    whole = _parse(case, doc).observations
    records(doc)[0][field] = empty
    gap = _parse(case, doc).observations
    assert len(gap) == len(whole)
    assert sum(r.value is None for r in gap) == sum(r.value is None for r in whole) + 1


@pytest.mark.parametrize("case, field", [("usgs", "value"), ("water_level", "v"), ("wind", "s"),
                                         ("predictions", "v"), ("currents", "Velocity_Major")])
def test_failed_run_leaves_the_stored_numbers_alone(store, case, field):
    make, fixture, (start, end), records = JSON_CASES[case]
    good = json.loads(fixture_bytes(fixture))
    for link in good.get("links", []):       # one page is enough here
        link["rel"] = "self"
    renamed = json.loads(json.dumps(good))
    _rename(records(renamed), field)

    def run(doc):
        session = FakeSession([("", FakeResponse(json.dumps(doc).encode()))])
        return run_source(make(), start, end, store, Fetcher(None, session=session))

    def rows():
        return store.db.execute("SELECT * FROM observations ORDER BY station_id, variable, timestamp_utc").fetchall()

    run(good)
    before = rows()
    assert before and all(value is not None for (value,) in store.db.execute("SELECT value FROM observations"))
    with pytest.raises(ValueError):
        run(renamed)
    assert rows() == before
    runs = store.db.execute("SELECT status, error FROM ingest_runs ORDER BY rowid").fetchall()
    assert runs[0] == ("succeeded", None)
    assert runs[1][0] == "failed" and f"'{field}'" in runs[1][1]


# --- the parts of a document around the records -------------------------------

def test_usgs_page_without_links_fails_because_later_pages_would_be_lost():
    doc = json.loads(fixture_bytes("usgs_continuous_14246900_00060_page1.json"))
    doc["pagination"] = doc.pop("links")
    with pytest.raises(ValueError, match="usgs_waterdata continuous: .*'links'"):
        _parse("usgs", doc)


def test_usgs_feature_without_geometry_fails_because_coordinates_would_be_lost():
    doc = json.loads(fixture_bytes("usgs_continuous_14246900_00060_page1.json"))
    _rename(doc["features"], "geometry")
    with pytest.raises(ValueError, match="usgs_waterdata continuous: .*'geometry'"):
        _parse("usgs", doc)


def test_coops_observations_without_station_metadata_fail_but_predictions_never_carry_it():
    doc = json.loads(fixture_bytes("coops_water_level_9439040_20261101.json"))
    _rename([doc], "metadata")
    with pytest.raises(ValueError, match="noaa_coops water_level: .*'metadata'"):
        _parse("water_level", doc)
    doc = json.loads(fixture_bytes("coops_water_level_9439040_20261101.json"))
    _rename([doc["metadata"]], "lat")
    with pytest.raises(ValueError, match="noaa_coops water_level: .*'lat'"):
        _parse("water_level", doc)
    predictions = json.loads(fixture_bytes("coops_predictions_9439040_20261101.json"))
    assert "metadata" not in predictions and _parse("predictions", predictions).observations


# --- NCEI leaves an element out of a day it has no value for ---------------------

def test_ncei_day_without_an_element_is_a_gap_and_an_element_missing_every_day_is_noted():
    doc = json.loads(fixture_bytes("ncei_ghcnd_USW00094224_20261101.json"))
    assert len(doc) > 1
    whole = _parse("ncei", doc)
    assert whole.note is None
    for name in ("AWND", "AWND_ATTRIBUTES"):
        del doc[0][name]
    one_gap = _parse("ncei", doc)
    assert len(one_gap.observations) == len(whole.observations) - 1 and one_gap.note is None
    for record in doc[1:]:
        del record["AWND"], record["AWND_ATTRIBUTES"]
    never = _parse("ncei", doc)
    assert len(never.observations) == len(whole.observations) - len(doc)
    assert never.note == f"no AWND in any of the {len(doc)} daily records"


def test_ncei_new_unrelated_field_does_not_turn_a_gap_into_an_error():
    doc = json.loads(fixture_bytes("ncei_ghcnd_USW00094224_20261101.json"))
    del doc[0]["AWND"], doc[0]["AWND_ATTRIBUTES"]                  # a day without a value: normal
    expected = _parse("ncei", doc).observations
    for record in doc:
        record["COUNTRY"] = "US"
    result = _parse("ncei", doc)
    assert len(result.observations) == len(expected) and result.note is None


def test_ncei_unknown_field_and_an_element_missing_every_day_is_a_rename():
    doc = json.loads(fixture_bytes("ncei_ghcnd_USW00094224_20261101.json"))
    for record in doc:
        for name in ("AWND", "AWND_ATTRIBUTES"):
            record[name.replace("AWND", "WIND")] = record.pop(name)
    with pytest.raises(ValueError, match="ncei_ghcnd daily-summaries: .*'AWND'.*'WIND'"):
        _parse("ncei", doc)


# --- text and CSV files: the header names the columns -----------------------------

@pytest.mark.parametrize("fixture, old, new", [
    ("ndbc_monthly_46029_nov2026_excerpt.txt", b"WTMP", b"SSTM"),
    ("ndbc_monthly_46029_nov2026_excerpt.txt", b"WDIR", b"WDRN"),
    ("ndbc_annual_46029_1995_excerpt.txt", b"BAR ", b"BARO"),
])
def test_ndbc_renamed_column_raises_instead_of_dropping_the_variable(fixture, old, new):
    source = Ndbc()
    year = 1995 if "1995" in fixture else 2026
    request = next(r for r in source.plan(date(year, 1, 1), date(year, 11, 30)) if r.station_id == "46029")
    with pytest.raises(ValueError, match=f"ndbc stdmet: .*'{old.decode().strip()}'"):
        fetch_one(source, request, fixture_bytes(fixture).replace(old, new, 1), ctype="text/plain")


def test_erddap_csv_with_a_renamed_column_raises():
    cmop = CmopSaturn(["saturn04_30_B_CT"])
    body = fixture_bytes("cmop_saturn04_30_B_CT_20250701.csv").replace(b"temperature,", b"temp,", 1)
    with pytest.raises(ValueError, match="unexpected ERDDAP columns .* for saturn04_30_B_CT"):
        fetch_one(cmop, cmop.plan(date(2025, 7, 1), date(2025, 7, 1))[0], body, ctype="text/csv")
    oisst = ErddapOisst(coverage_end=date(2026, 11, 28), prelim_coverage_end=date(2026, 12, 20))
    body = fixture_bytes("erddap_oisst_20261101.csv").replace(b"sst", b"analysed_sst", 1)
    with pytest.raises(ValueError, match="unexpected ERDDAP columns"):
        fetch_one(oisst, oisst.plan(DAY, DAY)[0], body, ctype="text/csv")


@pytest.mark.parametrize("field", ["sampling_start_hhmmss", "sampling_end_hhmmss", "station_invalid", "vessel",
                                   "tow", "pass", "leg", "area_swept_ha_der", "gear_start_latitude_dd",
                                   "gear_start_longitude_dd", "gear_end_latitude_dd", "gear_end_longitude_dd"])
def test_nwfsc_haul_without_a_field_kept_as_metadata_raises(field):
    source = NwfscTrawl()
    docs = json.loads(fixture_bytes("nwfsc_haul_2022_excerpt.json"))
    _rename(docs, field)
    with pytest.raises(ValueError, match=f"haul record lacks fields .*'{field}'"):
        fetch_one(source, source.plan(date(2022, 1, 1), date(2022, 12, 31))[0], json.dumps(docs).encode())


def test_nwfsc_catch_without_the_partition_column_raises():
    """``partition`` tells a whole-haul row from a part of one; parts would overwrite each other."""
    source = NwfscTrawl()
    haul, catch = source.plan(date(2022, 1, 1), date(2022, 12, 31))
    fetch_one(source, haul, fixture_bytes("nwfsc_haul_2022_excerpt.json"))
    body = fixture_bytes("nwfsc_catch_cancer_magister_2022_excerpt.csv").replace(b",partition,", b",part,", 1)
    with pytest.raises(ValueError, match="catch CSV lacks columns .*'partition'"):
        fetch_one(source, catch, body, ctype="text/csv")
