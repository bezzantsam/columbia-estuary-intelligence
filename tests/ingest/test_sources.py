"""Per-pipeline parser tests against real, trimmed provider responses."""
import dataclasses
from datetime import date
import json

import pytest

from estuary_intelligence.ingest.core import Fetcher, Request, run_source, update_window
from estuary_intelligence.ingest.sources import REGISTRY, get_source
from estuary_intelligence.ingest.sources.erddap_oisst import ErddapOisst
from estuary_intelligence.ingest.sources.ncei_ghcnd import NceiGhcnd
from estuary_intelligence.ingest.sources.ndbc import Ndbc
from estuary_intelligence.ingest.sources.noaa_coops import NoaaCoops
from estuary_intelligence.ingest.sources.usgs_waterdata import UsgsWaterData
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fetch_one, fixture_bytes


def _by(rows, variable):
    return [r for r in rows if r.variable == variable]


def _check_common(rows):
    for r in rows:
        assert r.timestamp_utc.endswith("Z") and len(r.timestamp_utc) == 20
        assert r.unit == CANONICAL_UNITS[r.variable]
        assert r.raw_sha256


# --- NOAA CO-OPS -----------------------------------------------------------

def _coops_request(src, product, station="9439040"):
    return next(r for r in src.plan(date(2026, 11, 1), date(2026, 11, 1))
                if r.dataset == product and r.station_id == station)


def test_coops_plan_uses_utc_metric_and_datum():
    reqs = NoaaCoops().plan(date(2026, 11, 1), date(2026, 11, 30))
    wl = next(r for r in reqs if r.dataset == "water_level")
    assert wl.params["time_zone"] == "gmt" and wl.params["units"] == "metric"
    assert wl.params["datum"] == "MLLW" and wl.params["begin_date"] == "20261101"
    assert "datum" not in next(r for r in reqs if r.dataset == "wind").params


def test_coops_predictions_reach_three_days_past_the_window():
    reqs = {r.dataset: r for r in NoaaCoops().plan(date(2026, 12, 1), date(2026, 12, 21))
            if r.station_id == "9439040"}
    assert reqs["predictions"].params["end_date"] == "20261224"
    assert reqs["water_level"].params["end_date"] == "20261221"   # observations stop at the window


def test_coops_water_level_keeps_flags_datum_and_coordinates():
    src = NoaaCoops()
    payload, res = fetch_one(src, _coops_request(src, "water_level"),
                             fixture_bytes("coops_water_level_9439040_20261101.json"))
    raw = json.loads(payload.content)["data"][0]
    row = res.observations[0]
    assert row.timestamp_utc == "2026-11-01T00:00:00Z"
    assert row.value == float(raw["v"]) and row.original_value == raw["v"]
    assert row.vertical_datum == "MLLW" and row.quality_flag == raw["q"] and row.qualifier == raw["f"]
    assert (row.latitude, row.longitude) == (46.2073, -123.7683)
    assert res.stations[0].name == "Astoria"
    _check_common(res.observations)


def test_coops_wind_splits_speed_direction_gust():
    src = NoaaCoops()
    _, res = fetch_one(src, _coops_request(src, "wind"), fixture_bytes("coops_wind_9439040_20261101.json"))
    assert {r.variable for r in res.observations} == {"wind_speed", "wind_direction", "wind_gust"}
    assert len(res.observations) == 9
    _check_common(res.observations)


def test_coops_predictions_inherit_coordinates_from_station_metadata():
    src = NoaaCoops()
    fetch_one(src, _coops_request(src, "water_level"), fixture_bytes("coops_water_level_9439040_20261101.json"))
    _, res = fetch_one(src, _coops_request(src, "predictions"),
                       fixture_bytes("coops_predictions_9439040_20261101.json"))
    assert res.observations and all(r.variable == "water_level_predicted" for r in res.observations)
    assert res.observations[0].latitude == 46.2073 and res.observations[0].vertical_datum == "MLLW"


def test_coops_no_data_is_a_note_not_an_error_or_zero():
    src = NoaaCoops({("9440581", "salinity"): [("water_temperature", "v")]})
    req = Request("https://api.tidesandcurrents.noaa.gov/api/prod/datagetter", {}, "salinity", "9440581")
    _, res = fetch_one(src, req, fixture_bytes("coops_nodata_salinity_9440581.json"))
    assert res.observations == [] and "no data" in res.note


def test_coops_other_errors_fail_loudly():
    src = NoaaCoops()
    with pytest.raises(ValueError):
        fetch_one(src, _coops_request(src, "wind"), b'{"error": {"message": "Invalid station"}}')


# --- USGS ------------------------------------------------------------------

def test_usgs_continuous_converts_units_keeps_original_and_follows_cursor():
    src = UsgsWaterData([("continuous", "USGS-14246900", "00060", None)])
    req = src.plan(date(2026, 11, 1), date(2026, 11, 1))[0]
    assert req.params["time"] == "2026-11-01T00:00:00Z/2026-11-01T23:59:59Z"
    payload, res = fetch_one(src, req, fixture_bytes("usgs_continuous_14246900_00060_page1.json"))
    first = json.loads(payload.content)["features"][0]["properties"]
    row = res.observations[0]
    assert row.original_value == first["value"] and row.original_unit == "ft^3/s"
    assert row.value == pytest.approx(float(first["value"]) * 0.028316846592)
    assert row.unit == "m3/s" and row.quality_flag == "Provisional" and row.aggregation == "instantaneous"
    assert row.longitude == pytest.approx(-123.1834539) and row.latitude == pytest.approx(46.1812214)
    nxt = res.next_request
    assert nxt is not None and "cursor=" in nxt.url and nxt.params is None
    _check_common(res.observations)


def test_usgs_daily_is_marked_local_standard_day():
    src = UsgsWaterData([("daily", "USGS-14105700", "00060", "00003")])
    req = src.plan(date(2026, 11, 1), date(2026, 11, 2))[0]
    assert req.params["statistic_id"] == "00003" and req.params["time"] == "2026-11-01/2026-11-02"
    _, res = fetch_one(src, req, fixture_bytes("usgs_daily_14105700_00060.json"))
    assert {r.aggregation for r in res.observations} == {"daily_mean"}
    assert {r.time_basis for r in res.observations} == {"local_standard_day"}
    assert res.next_request is None
    _check_common(res.observations)


def test_usgs_rejects_foreign_pagination_host_and_wrong_site():
    src = UsgsWaterData([("continuous", "USGS-14246900", "00060", None)])
    req = src.plan(date(2026, 11, 1), date(2026, 11, 1))[0]
    doc = json.loads(fixture_bytes("usgs_continuous_14246900_00060_page1.json"))
    doc["links"] = [{"rel": "next", "href": "https://evil.example/items"}]
    with pytest.raises(ValueError):
        fetch_one(src, req, json.dumps(doc).encode())
    doc = json.loads(fixture_bytes("usgs_continuous_14246900_00060_page1.json"))
    doc["features"][0]["properties"]["monitoring_location_id"] = "USGS-00000000"
    with pytest.raises(ValueError):
        fetch_one(src, req, json.dumps(doc).encode())


# --- NDBC ------------------------------------------------------------------

def test_ndbc_plan_mixes_annual_monthly_and_realtime_files():
    src = Ndbc({"46029": ("bar", 46.148, -124.508)}, today=date(2026, 12, 20))
    urls = [r.url for r in src.plan(date(2025, 12, 1), date(2026, 12, 19))]
    assert urls[0].endswith("realtime2/46029.txt")                 # first, so archives override it
    assert any(u.endswith("historical/stdmet/46029h2025.txt.gz") for u in urls)
    assert any(u.endswith("stdmet/Nov/46029.txt") for u in urls)
    assert any(u.endswith("stdmet/Nov/46029b2026.txt.gz") for u in urls)
    assert any(u.endswith("stdmet/Jun/4602962026.txt.gz") for u in urls)   # real file name seen 2026-12-21
    assert any(u.endswith("stdmet/Oct/46029a2026.txt.gz") for u in urls)
    assert not any("stdmet/Dec/" in u for u in urls)               # current month: realtime only
    old = [r.url for r in src.plan(date(2010, 1, 1), date(2010, 12, 31))]
    assert old == ["https://www.ndbc.noaa.gov/data/historical/stdmet/46029h2010.txt.gz"]


def _ndbc_req(station, start, end, dataset="stdmet_monthly"):
    return Request("https://www.ndbc.noaa.gov/x", None, dataset, station,
                   {"start": start.isoformat(), "end": end.isoformat()}, allow_status=(404,))


def test_ndbc_modern_file_parses_missing_markers_as_null():
    src = Ndbc()
    _, res = fetch_one(src, _ndbc_req("46029", date(2026, 11, 1), date(2026, 11, 30)),
                       fixture_bytes("ndbc_monthly_46029_nov2026_excerpt.txt"), ctype="text/plain")
    assert res.observations and all(r.dataset == "stdmet" for r in res.observations)
    sst = _by(res.observations, "sea_surface_temperature")
    assert sst and all(r.unit == "degC" for r in sst)
    assert all(r.quality_flag == "ndbc_archive_qc" for r in res.observations)
    _check_common(res.observations)


def test_ndbc_1990s_two_digit_year_header():
    src = Ndbc()
    _, res = fetch_one(src, _ndbc_req("46029", date(1995, 1, 1), date(1995, 12, 31), "stdmet_annual"),
                       fixture_bytes("ndbc_annual_46029_1995_excerpt.txt"), ctype="text/plain")
    assert res.observations[0].timestamp_utc == "1995-01-01T01:00:00Z"
    assert [r.value for r in _by(res.observations, "wave_height_significant")] == [2.5, 2.3, 2.2]
    assert [r.value for r in _by(res.observations, "air_pressure")] == [1019.1, 1018.8, 1018.6]
    assert not _by(res.observations, "wind_speed")          # 99.0 on every row: sensor absent, dropped
    assert not _by(res.observations, "dewpoint_temperature")


def test_ndbc_realtime_window_filter_and_unqc_flag():
    src = Ndbc()
    _, res = fetch_one(src, _ndbc_req("46243", date(2026, 12, 20), date(2026, 12, 20), "realtime2"),
                       fixture_bytes("ndbc_realtime2_46243_excerpt.txt"), ctype="text/plain")
    assert {r.quality_flag for r in res.observations} == {"realtime_unqc"}
    assert not _by(res.observations, "wind_speed")   # CDIP wave buoy: no anemometer
    _, none = fetch_one(src, _ndbc_req("46243", date(2026, 1, 1), date(2026, 1, 2), "realtime2"),
                        fixture_bytes("ndbc_realtime2_46243_excerpt.txt"), ctype="text/plain")
    assert none.observations == []


def test_ndbc_unpublished_archive_is_a_note():
    _, res = fetch_one(Ndbc(), _ndbc_req("46029", date(2026, 1, 1), date(2026, 1, 31)),
                       b"<html>404</html>", status=404, ctype="text/html")
    assert res.observations == [] and "404" in res.note


# --- NCEI GHCN-Daily -------------------------------------------------------

def test_ncei_daily_elements_flags_and_location():
    src = NceiGhcnd()
    req = src.plan(date(2026, 11, 1), date(2026, 11, 2))[0]
    assert req.params["units"] == "metric" and req.params["includeAttributes"] == "true"
    _, res = fetch_one(src, req, fixture_bytes("ncei_ghcnd_USW00094224_20261101.json"))
    tmax = _by(res.observations, "air_temperature_max")
    assert tmax[0].timestamp_utc == "2026-11-01T00:00:00Z" and tmax[0].time_basis == "local_standard_day"
    assert {r.aggregation for r in _by(res.observations, "wind_speed")} == {"daily_mean", "daily_fastest_2min"}
    assert res.stations[0].latitude == pytest.approx(46.15694)
    assert all(r.quality_flag is None for r in res.observations)   # blank NCEI quality flags
    _check_common(res.observations)


def test_ncei_empty_window_is_a_note():
    src = NceiGhcnd()
    _, res = fetch_one(src, src.plan(date(2026, 11, 1), date(2026, 11, 1))[0], b"[]")
    assert res.observations == [] and res.note


# --- ERDDAP OISST ----------------------------------------------------------

def _oisst_session():
    return FakeSession([
        ("info/ncdcOisst21Agg_LonPM180", FakeResponse(fixture_bytes("erddap_oisst_info_excerpt.csv"), ctype="text/csv")),
        ("info/ncdcOisst21NrtAgg_LonPM180", FakeResponse(fixture_bytes("erddap_oisst_nrt_info_excerpt.csv"), ctype="text/csv")),
    ])


def _oisst_src():
    return ErddapOisst(coverage_end=date(2026, 11, 28), prelim_coverage_end=date(2026, 12, 20),
                       prelim_coverage_start=date(2020, 5, 4))


def test_oisst_plan_reads_coverage_end_and_clips_each_product():
    src = ErddapOisst()
    reqs = src.plan(date(2026, 11, 20), date(2026, 12, 15), Fetcher(None, session=_oisst_session()))
    assert [r.dataset for r in reqs] == ["oisst_v21_daily", "oisst_v21_daily_preliminary"]
    final, prelim = reqs
    assert "griddap/ncdcOisst21Agg_LonPM180.csv" in final.url
    assert "2026-11-28T12" in final.url and "2026-12-15" not in final.url
    assert "griddap/ncdcOisst21NrtAgg_LonPM180.csv" in prelim.url
    assert "2026-12-15T12" in prelim.url                       # preliminary reaches past the final's end
    # a window entirely after the final's end only asks for the preliminary product
    only = src.plan(date(2026, 12, 1), date(2026, 12, 15), None)
    assert [r.dataset for r in only] == ["oisst_v21_daily_preliminary"]
    # before the preliminary product starts (2020-05-04) only the final is requested
    old = src.plan(date(2019, 1, 1), date(2019, 1, 31), None)
    assert [r.dataset for r in old] == ["oisst_v21_daily"]


def test_oisst_cells_become_stations_with_daily_utc_values():
    src = _oisst_src()
    req = src.plan(date(2026, 11, 1), date(2026, 11, 1))[0]
    _, res = fetch_one(src, req, fixture_bytes("erddap_oisst_20261101.csv"), ctype="text/csv")
    assert len(res.observations) == 6 and len(res.stations) == 6
    assert res.observations[0].timestamp_utc == "2026-11-01T00:00:00Z"
    assert res.observations[0].time_basis == "utc_day"
    assert res.observations[0].station_id == "oisst_46.125_-124.625"
    assert {o.dataset for o in res.observations} == {"oisst_v21_daily"}
    _check_common(res.observations)


def test_oisst_preliminary_rows_parse_with_separate_dataset_key():
    # Real ERDDAP response for ncdcOisst21NrtAgg_LonPM180, captured 2026-12-21.
    src = _oisst_src()
    req = src.plan(date(2026, 11, 1), date(2026, 11, 1))[1]
    _, res = fetch_one(src, req, fixture_bytes("erddap_oisst_nrt_20261101.csv"), ctype="text/csv")
    assert len(res.observations) == 6 and len(res.stations) == 6
    assert {o.dataset for o in res.observations} == {"oisst_v21_daily_preliminary"}
    assert {o.source_id for o in res.observations} == {"erddap_oisst"}
    first = res.observations[0]
    assert first.station_id == "oisst_46.125_-124.625" and first.timestamp_utc == "2026-11-01T00:00:00Z"
    assert first.value == 12.58 and first.original_value == "12.58" and first.time_basis == "utc_day"
    _check_common(res.observations)


def test_oisst_preliminary_and_final_do_not_collide(store):
    src = _oisst_src()
    final_req, prelim_req = src.plan(date(2026, 11, 1), date(2026, 11, 1))
    _, final = fetch_one(src, final_req, fixture_bytes("erddap_oisst_20261101.csv"), ctype="text/csv")
    _, prelim = fetch_one(src, prelim_req, fixture_bytes("erddap_oisst_nrt_20261101.csv"), ctype="text/csv")
    # same source, cell, variable, aggregation and day: only the dataset key tells them apart
    f, p = final.observations[0], prelim.observations[0]
    assert (f.source_id, f.station_id, f.variable, f.aggregation, f.timestamp_utc) == \
           (p.source_id, p.station_id, p.variable, p.aggregation, p.timestamp_utc)
    assert f.dataset != p.dataset and f.value != p.value
    run_id = store.start_run("erddap_oisst", "backfill", date(2026, 11, 1), date(2026, 11, 1))
    store.upsert_observations(final.observations + prelim.observations, run_id)
    store.commit()
    rows = store.db.execute("SELECT dataset, COUNT(*) FROM observations GROUP BY dataset ORDER BY dataset").fetchall()
    assert [tuple(r) for r in rows] == [("oisst_v21_daily", 6), ("oisst_v21_daily_preliminary", 6)]


def test_oisst_update_window_follows_final_not_preliminary(store):
    src = _oisst_src()
    run_id = store.start_run("erddap_oisst", "backfill", date(2026, 11, 1), date(2026, 11, 1))
    prelim = dataclasses.replace(
        fetch_one(src, src.plan(date(2026, 11, 1), date(2026, 11, 1))[1],
                  fixture_bytes("erddap_oisst_nrt_20261101.csv"), ctype="text/csv")[1].observations[0],
        timestamp_utc="2026-12-20T00:00:00Z")
    final = fetch_one(src, src.plan(date(2026, 11, 1), date(2026, 11, 1))[0],
                      fixture_bytes("erddap_oisst_20261101.csv"), ctype="text/csv")[1].observations[0]
    final = dataclasses.replace(final, timestamp_utc="2026-11-28T00:00:00Z")
    store.upsert_observations([prelim, final], run_id)
    store.commit()
    # newest stored day is 12-20 (preliminary) but updates must restart from the final's 11-28
    assert update_window(store, src, today=date(2026, 12, 21)) == (date(2026, 11, 14), date(2026, 12, 21))


def test_oisst_rejects_unexpected_columns():
    src = _oisst_src()
    req = src.plan(date(2026, 11, 1), date(2026, 11, 1))[0]
    with pytest.raises(ValueError):
        fetch_one(src, req, b"time,sst\nUTC,K\n", ctype="text/csv")


# --- end to end ------------------------------------------------------------

def test_registry_has_every_pipeline():
    assert set(REGISTRY) == {"noaa_coops", "noaa_currents", "usgs_waterdata", "ndbc", "ncei_ghcnd",
                             "erddap_oisst", "cmop_saturn", "wdfw_creel", "wdfw_ocean_creel",
                             "nwfsc_trawl", "odfw_buoy10", "odfw_lcr_summary", "odfw_halibut",
                             "wdfw_crc", "odfw_ocean_salmon", "odfw_ocean_sport"}
    for sid in REGISTRY:
        assert get_source(sid).source_id == sid


def test_full_run_through_store_with_archive(tmp_path, store):
    from estuary_intelligence.ingest.core import RawArchive
    src = UsgsWaterData([("daily", "USGS-14105700", "00060", "00003")])
    session = FakeSession([("daily/items", FakeResponse(fixture_bytes("usgs_daily_14105700_00060.json")))])
    report = run_source(src, date(2026, 11, 1), date(2026, 11, 2), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session))
    n = store.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    assert report.observations == n > 0
    raw_path, = store.db.execute("SELECT archive_path FROM raw_files").fetchone()
    assert open(raw_path, "rb").read() == fixture_bytes("usgs_daily_14105700_00060.json")


# --- 2026-12-21 estuary salinity / dissolved-oxygen survey: the negative answers, as received ---
def test_coops_salinity_at_astoria_december_2026_is_no_data():
    src = NoaaCoops({("9439040", "salinity"): [("water_temperature", "v")]})
    req = Request("https://api.tidesandcurrents.noaa.gov/api/prod/datagetter", {}, "salinity", "9439040")
    _, res = fetch_one(src, req, fixture_bytes("coops_nodata_salinity_9439040_20261201.json"))
    assert res.observations == [] and "no data" in res.note


@pytest.mark.parametrize("code, unit", [("00095", "uS/cm"), ("00300", "mg/l")])
def test_usgs_has_no_current_conductance_or_oxygen_series_in_the_estuary_box(code, unit):
    """USGS time-series-metadata for bbox -124.4,46.0,-123.2,46.4: every series ended in 2014."""
    doc = json.loads(fixture_bytes(f"usgs_series_in_estuary_box_{code}_20261221.json"))
    props = [f["properties"] for f in doc["features"]]
    assert len(props) == 8 and not [l for l in doc.get("links", []) if l.get("rel") == "next"]
    assert {p["parameter_code"] for p in props} == {code} and {p["unit_of_measure"] for p in props} == {unit}
    assert {p["monitoring_location_id"] for p in props} == {"USGS-460939123201600", "USGS-461518123285700"}
    assert max(p["end"] for p in props) < "2014-08-06"
