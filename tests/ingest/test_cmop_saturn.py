"""CMOP SATURN (OHSU/CRITFC ERDDAP) parser tests against real, trimmed responses captured 2026-12-19."""
from datetime import date
from urllib.parse import unquote

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.sources.cmop_saturn import DATASETS, CmopSaturn
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fetch_one, fixture_bytes

CT_FIX = "cmop_saturn04_30_B_CT_20250701.csv"
OX_FIX = "cmop_saturn03_240_A_Oxygen_20250601.csv"
NODATA_FIX = "cmop_nodata_404_saturn09_50_F_CT.txt"


def _req(src, dataset, day):
    return next(r for r in src.plan(day, day) if r.dataset == dataset)


def test_plan_encodes_time_constraints_and_skips_pre_coverage_windows():
    src = CmopSaturn()
    reqs = src.plan(date(2025, 7, 1), date(2025, 7, 3))
    assert {r.dataset for r in reqs} == set(DATASETS)
    r = next(r for r in reqs if r.dataset == "saturn04_30_B_CT")
    assert "%3E=2025-07-01T00:00:00Z" in r.url and "%3C2025-07-04T00:00:00Z" in r.url
    assert unquote(r.url).endswith("salinity,salinity_qc&time>=2025-07-01T00:00:00Z&time<2025-07-04T00:00:00Z")
    assert r.station_id == "saturn04" and 404 in r.allow_status
    old = src.plan(date(2010, 1, 1), date(2010, 1, 31))
    assert [r.dataset for r in old] == ["saturn04_30_F_Oxygen"]   # only dataset reaching back to 2009
    with pytest.raises(KeyError):
        CmopSaturn(["saturn99_made_up"])


def test_ct_rows_temperature_salinity_depth_and_flags():
    src = CmopSaturn()
    _, res = fetch_one(src, _req(src, "saturn04_30_B_CT", date(2025, 7, 1)),
                       fixture_bytes(CT_FIX), ctype="text/csv")
    assert len(res.observations) == 10
    t = [r for r in res.observations if r.variable == "water_temperature"]
    s = [r for r in res.observations if r.variable == "salinity"]
    assert t[0].timestamp_utc == "2025-07-01T00:00:25Z" and t[0].value == 20.4347 and t[0].unit == "degC"
    assert s[0].value == 0.2606 and s[0].unit == "PSU" and s[0].original_unit == "1"
    for r in res.observations:
        assert r.depth_m == pytest.approx(0.30)          # depth2 30.0 cm
        assert (r.latitude, r.longitude) == (46.20361, -123.75857)
        assert r.quality_flag == "2" and r.time_basis == "instant_utc" and r.aggregation == "instantaneous"
        assert r.station_id == "saturn04" and r.dataset == "saturn04_30_B_CT"
        assert r.unit == CANONICAL_UNITS[r.variable] and r.raw_sha256
    assert res.stations[0].station_id == "saturn04" and res.stations[0].latitude == 46.20361


def test_oxygen_ml_per_l_converted_to_mg_per_l_and_per_variable_qc():
    src = CmopSaturn()
    _, res = fetch_one(src, _req(src, "saturn03_240_A_Oxygen", date(2025, 6, 1)),
                       fixture_bytes(OX_FIX), ctype="text/csv")
    do = [r for r in res.observations if r.variable == "dissolved_oxygen"]
    sat = [r for r in res.observations if r.variable == "dissolved_oxygen_saturation"]
    assert len(do) == len(sat) == 5
    assert do[0].original_value == "6.26605551914431" and do[0].original_unit == "ml/l"
    assert do[0].value == pytest.approx(6.26605551914431 * 1.42905) and do[0].unit == "mg/L"
    assert do[0].quality_flag == "0" and sat[0].quality_flag == "2"   # flags kept per variable
    assert sat[0].value == pytest.approx(94.1017901690669) and sat[0].unit == "%"
    assert do[0].depth_m == pytest.approx(2.40) and do[0].station_id == "saturn03"


def test_404_no_matching_results_is_a_note():
    src = CmopSaturn()
    _, res = fetch_one(src, _req(src, "saturn09_50_F_CT", date(2025, 7, 1)),
                       fixture_bytes(NODATA_FIX), status=404, ctype="text/plain")
    assert res.observations == [] and "no data" in res.note


def test_other_404_fails_loudly():
    src = CmopSaturn()
    with pytest.raises(ValueError):
        fetch_one(src, _req(src, "saturn09_50_F_CT", date(2025, 7, 1)),
                  b"Error { code=404; message=\"Not Found: dataset gone\"; }", status=404)


def test_unexpected_columns_or_units_raise():
    src = CmopSaturn()
    req = _req(src, "saturn04_30_B_CT", date(2025, 7, 1))
    with pytest.raises(ValueError):
        fetch_one(src, req, b"time,temperature\nUTC,degree_C\n", ctype="text/csv")
    changed = fixture_bytes(CT_FIX).replace(b"UTC,degrees_north,degrees_east,cm,",
                                            b"UTC,degrees_north,degrees_east,m,", 1)
    with pytest.raises(ValueError):
        fetch_one(src, req, changed, ctype="text/csv")


def test_nan_value_stored_as_null_with_original_text():
    src = CmopSaturn()
    body = fixture_bytes(CT_FIX).replace(b"20.4347,2", b"NaN,9", 1)
    _, res = fetch_one(src, _req(src, "saturn04_30_B_CT", date(2025, 7, 1)), body, ctype="text/csv")
    first = res.observations[0]
    assert first.value is None and first.original_value == "NaN" and first.quality_flag == "9"


def test_run_mixes_data_and_no_data_windows(tmp_path, store):
    src = CmopSaturn(["saturn04_30_B_CT", "saturn09_50_F_CT"])
    session = FakeSession([
        ("saturn04_30_B_CT", FakeResponse(fixture_bytes(CT_FIX), ctype="text/csv")),
        ("saturn09_50_F_CT", FakeResponse(fixture_bytes(NODATA_FIX), status=404, ctype="text/plain")),
    ])
    report = run_source(src, date(2025, 7, 1), date(2025, 7, 1), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session))
    assert report.status == "succeeded" and report.observations == 10 and len(report.notes) == 1
    again = run_source(src, date(2025, 7, 1), date(2025, 7, 1), store, Fetcher(None, session=session))
    assert again.observations == 10
    assert store.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 10   # idempotent


# --- SATURN-04 6.2 m pair and the December 2026 "still live" check. Whole responses, byte for
# --- byte as a hosted runner received them on 2026-12-21 (fixtures/README.md).
CT620_FIX = "cmop_saturn04_620_A_CT_20261103.csv"
OX620_FIX = "cmop_saturn04_620_A_Oxygen_20261027.csv"
NODATA620_FIX = "cmop_nodata_404_saturn04_620_A_CT_20261201.txt"
CT30_DEC_FIX = "cmop_saturn04_30_B_CT_20261219.csv"
OX30_DEC_FIX = "cmop_saturn04_30_F_Oxygen_20261219.csv"


def test_plan_requests_the_6m_pair_only_from_their_first_day():
    src = CmopSaturn(["saturn04_620_A_CT", "saturn04_620_A_Oxygen"])
    assert src.plan(date(2023, 6, 1), date(2023, 6, 29)) == []
    assert [r.dataset for r in src.plan(date(2023, 6, 30), date(2023, 8, 31))] == ["saturn04_620_A_Oxygen"]
    reqs = src.plan(date(2026, 11, 3), date(2026, 11, 3))
    assert [r.dataset for r in reqs] == ["saturn04_620_A_CT", "saturn04_620_A_Oxygen"]
    assert all(r.station_id == "saturn04" for r in reqs)
    # the fixture was captured with exactly the request the pipeline makes for that day
    assert unquote(reqs[0].url) == ("https://critfcweb.ohsu.edu/erddap/tabledap/saturn04_620_A_CT.csv?"
                                    "time,latitude,longitude,depth2,temperature,temperature_qc,salinity,salinity_qc"
                                    "&time>=2026-11-03T00:00:00Z&time<2026-11-04T00:00:00Z")


def test_6m_ct_last_day_on_record_keeps_depth_units_and_flags():
    src = CmopSaturn()
    _, res = fetch_one(src, _req(src, "saturn04_620_A_CT", date(2026, 11, 3)),
                       fixture_bytes(CT620_FIX), ctype="text/csv")
    sal = [r for r in res.observations if r.variable == "salinity"]
    temp = [r for r in res.observations if r.variable == "water_temperature"]
    assert len(sal) == len(temp) == 6
    assert [r.timestamp_utc for r in sal][::5] == ["2026-11-03T20:11:51Z", "2026-11-03T20:41:51Z"]
    assert [r.value for r in sal] == [7.4644, 6.2616, 6.5281, 6.4631, 3.5582, 3.6066]
    assert sal[0].original_value == "7.4644" and sal[0].original_unit == "1" and sal[0].unit == "PSU"
    assert temp[0].value == 12.6268 and temp[0].unit == "degC" and temp[0].original_unit == "degree_C"
    for r in res.observations:
        assert r.depth_m == pytest.approx(6.20) and r.quality_flag == "2"
        assert r.station_id == "saturn04" and r.dataset == "saturn04_620_A_CT"
        assert (r.latitude, r.longitude) == (46.20361, -123.75857)


def test_6m_oxygen_day_converts_ml_per_l_and_keeps_original():
    src = CmopSaturn()
    _, res = fetch_one(src, _req(src, "saturn04_620_A_Oxygen", date(2026, 10, 27)),
                       fixture_bytes(OX620_FIX), ctype="text/csv")
    do = [r for r in res.observations if r.variable == "dissolved_oxygen"]
    sat = [r for r in res.observations if r.variable == "dissolved_oxygen_saturation"]
    assert len(do) == len(sat) == 38
    assert do[0].timestamp_utc == "2026-10-27T00:08:00Z" and do[-1].timestamp_utc == "2026-10-27T19:03:00Z"
    assert do[0].original_value == "5.22434428311431" and do[0].original_unit == "ml/l"
    assert do[0].value == pytest.approx(5.22434428311431 * 1.42905) and do[0].unit == "mg/L"
    assert sat[0].value == pytest.approx(75.8459300771587) and sat[0].unit == "%"
    assert {r.quality_flag for r in res.observations} == {"1"}
    assert {r.depth_m for r in res.observations} == {6.2}


def test_6m_december_2026_window_is_a_real_no_data_answer():
    src = CmopSaturn()
    body = fixture_bytes(NODATA620_FIX)
    assert b"actual_range: 2023-09-01T08:00:04Z to 2026-11-03T20:41:51Z" in body
    _, res = fetch_one(src, _req(src, "saturn04_620_A_CT", date(2026, 12, 1)), body,
                       status=404, ctype="text/plain")
    assert res.observations == [] and "no data" in res.note


def test_30cm_pair_was_still_reporting_on_2026_12_19():
    src = CmopSaturn()
    _, ct = fetch_one(src, _req(src, "saturn04_30_B_CT", date(2026, 12, 19)),
                      fixture_bytes(CT30_DEC_FIX), ctype="text/csv")
    sal = [r for r in ct.observations if r.variable == "salinity"]
    assert len(sal) == 147 and len(ct.observations) == 294
    assert sal[0].timestamp_utc == "2026-12-19T00:00:49Z" and sal[0].value == 0.7972
    assert sal[-1].timestamp_utc == "2026-12-19T23:56:51Z" and sal[-1].value == 0.9158
    assert {r.depth_m for r in ct.observations} == {0.3}
    _, ox = fetch_one(src, _req(src, "saturn04_30_F_Oxygen", date(2026, 12, 19)),
                      fixture_bytes(OX30_DEC_FIX), ctype="text/csv")
    do = [r for r in ox.observations if r.variable == "dissolved_oxygen"]
    assert len(do) == 8 and do[-1].timestamp_utc == "2026-12-19T23:43:00Z"
    assert do[-1].value == pytest.approx(6.40830386023757 * 1.42905)
