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
