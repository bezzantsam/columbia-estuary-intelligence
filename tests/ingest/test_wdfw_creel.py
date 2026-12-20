"""WDFW Buoy 10 creel parser tests against a trimmed excerpt of the real page
(retrieved 2026-12-19; site navigation removed, table rows kept verbatim)."""
from datetime import date

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.sources.wdfw_creel import URL, WdfwCreel
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fetch_one, fixture_bytes

FIXTURE = "wdfw_buoy10_excerpt_20261219.html"


def _parse(start, end, content=None):
    src = WdfwCreel()
    req, = src.plan(start, end)
    return fetch_one(src, req, content if content is not None else fixture_bytes(FIXTURE),
                     ctype="text/html; charset=utf-8")


def _get(rows, day, variable, station="buoy10"):
    hit = [r for r in rows if r.timestamp_utc == f"{day}T00:00:00Z" and r.variable == variable
           and r.station_id == station]
    assert len(hit) == 1, (day, variable, station, hit)
    return hit[0]


def test_plan_is_one_unparameterized_page_request():
    req, = WdfwCreel().plan(date(2025, 8, 1), date(2025, 9, 15))
    assert req.url == URL and req.params is None
    assert req.context == {"start": "2025-08-01", "end": "2025-09-15"}


def test_parses_counts_with_standard_fields():
    _, res = _parse(date(2026, 1, 1), date(2026, 12, 31))
    rows = res.observations
    assert {r.variable for r in rows} == {"boats_sampled", "anglers_sampled", "chinook_kept", "coho_kept"}
    aug1 = {v: _get(rows, "2026-08-01", v) for v in ("boats_sampled", "anglers_sampled",
                                                     "chinook_kept", "coho_kept")}
    assert [aug1[v].value for v in aug1] == [53, 166, 38, 34]
    assert aug1["chinook_kept"].original_value == "38"
    assert aug1["chinook_kept"].qualifier == "Chinook and hatchery coho"   # 2026 "Retention allowed"
    # "Aug 4." (typo on the page) still parses to Aug 4
    assert _get(rows, "2026-08-04", "anglers_sampled").value == 253
    for r in rows:
        assert r.source_id == "wdfw_creel" and r.dataset == "buoy10_creel"
        assert r.time_basis == "local_day" and r.aggregation == "daily_count"
        assert r.unit == CANONICAL_UNITS[r.variable] == "count"
        assert r.latitude is None and r.longitude is None and r.raw_sha256
    assert res.stations[0].latitude is None


def test_blank_dash_and_no_sample_are_never_zero():
    _, res = _parse(date(2014, 1, 1), date(2026, 12, 31))
    rows = res.observations
    dash = _get(rows, "2026-09-29", "chinook_kept")            # "—" / "No sample"
    assert dash.value is None and dash.original_value == "—" and dash.quality_flag == "not_sampled"
    zero_placeholder = _get(rows, "2025-08-15", "coho_kept")   # 0 typed, comment "No Sample"
    assert zero_placeholder.value is None and zero_placeholder.original_value == "0"
    assert zero_placeholder.quality_flag == "not_sampled"
    not_sampled = _get(rows, "2019-08-07", "anglers_sampled")  # 0 typed, "Not  sampled"
    assert not_sampled.value is None and not_sampled.quality_flag == "not_sampled"
    blank = _get(rows, "2014-09-11", "boats_sampled")          # blank cell, "No sampling"
    assert blank.value is None and blank.original_value == ""
    closed = _get(rows, "2014-09-10", "chinook_kept")          # "CLOSED" cell
    assert closed.value is None and closed.quality_flag == "retention_closed"
    assert _get(rows, "2014-09-10", "coho_kept").value == 71
    closed_day = _get(rows, "2023-07-31", "anglers_sampled")   # 0 typed, comment "Closed"
    assert closed_day.value is None and closed_day.quality_flag == "fishery_closed"
    # literal zeros with no comment stay 0 but are flagged
    quiet = _get(rows, "2020-08-10", "anglers_sampled")
    assert quiet.value == 0 and quiet.quality_flag == "zero_effort"
    assert _get(rows, "2020-08-14", "anglers_sampled").quality_flag is None


def test_asterisk_keeps_number_and_footnote():
    _, res = _parse(date(2019, 8, 21), date(2019, 8, 21))
    row = _get(res.observations, "2019-08-21", "chinook_kept")
    assert row.value == 2 and row.original_value == "2*" and row.quality_flag == "asterisk_footnote"
    assert "Illegal Chinook retention reported to enforcement" in row.qualifier


def test_split_private_and_charter_rows_get_separate_stations():
    _, res = _parse(date(2015, 8, 18), date(2015, 8, 18))   # rowspan="2" on the date cell
    rows = res.observations
    assert _get(rows, "2015-08-18", "anglers_sampled", "buoy10_private").value == 150
    assert _get(rows, "2015-08-18", "anglers_sampled", "buoy10_charter").value == 20
    assert not [r for r in rows if r.station_id == "buoy10"]
    _, res = _parse(date(2014, 9, 20), date(2014, 9, 20))   # duplicated date rows, no rowspan
    assert _get(res.observations, "2014-09-20", "boats_sampled", "buoy10_charter").value == 4


def test_window_filter():
    _, res = _parse(date(2025, 8, 1), date(2025, 9, 15))
    assert {r.timestamp_utc[:10] for r in res.observations} == {"2025-08-14", "2025-08-15"}
    _, res = _parse(date(2025, 1, 1), date(2025, 7, 31))
    assert res.observations == [] and "no creel rows" in res.note


def test_unexpected_table_structure_raises():
    page = fixture_bytes(FIXTURE).decode()
    with pytest.raises(ValueError, match="columns"):
        _parse(date(2026, 1, 1), date(2026, 12, 31),
               page.replace("<th>Coho kept</th>", "<th>Coho released</th>").encode())
    with pytest.raises(ValueError, match="date"):
        _parse(date(2026, 1, 1), date(2026, 12, 31),
               page.replace("<td>Aug. 1</td>", "<td>sometime</td>").encode())
    with pytest.raises(ValueError, match="count cell"):
        _parse(date(2026, 1, 1), date(2026, 12, 31),
               page.replace("<td>166</td>", "<td>lots</td>").encode())
    with pytest.raises(ValueError, match="no year-headed"):
        _parse(date(2026, 1, 1), date(2026, 12, 31), b"<html><body><p>Page moved</p></body></html>")


def test_run_through_store_archives_raw_html(tmp_path, store):
    src = WdfwCreel()
    session = FakeSession([("buoy10", FakeResponse(fixture_bytes(FIXTURE), ctype="text/html"))])
    report = run_source(src, date(2015, 8, 1), date(2015, 8, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session))
    assert report.observations == store.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] > 0
    raw_path, = store.db.execute("SELECT archive_path FROM raw_files").fetchone()
    assert open(raw_path, "rb").read() == fixture_bytes(FIXTURE)
