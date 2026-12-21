"""WDFW ocean sport salmon quota report (Columbia River Area) parser tests against
trimmed excerpts of the real current and archives pages (retrieved 2026-12-20;
site chrome and other seasons removed, Columbia River Area markup kept verbatim)."""
from datetime import date

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.sources.wdfw_ocean_creel import (ARCHIVE_URL, URL, WdfwOceanCreel,
                                                                  parse_period)
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fetch_one, fixture_bytes

CURRENT = "wdfw_ocean_current_excerpt_20261220.html"
ARCHIVES = "wdfw_ocean_archives_excerpt_20261220.html"


def _parse(start, end, fixture=CURRENT, content=None):
    src = WdfwOceanCreel()
    req = src.plan(start, end)[0 if fixture == CURRENT else 1]
    return fetch_one(src, req, content if content is not None else fixture_bytes(fixture),
                     ctype="text/html; charset=utf-8")


def _get(rows, day, variable):
    hit = [r for r in rows if r.timestamp_utc == f"{day}T00:00:00Z" and r.variable == variable]
    assert len(hit) == 1, (day, variable, hit)
    return hit[0]


def test_plan_requests_current_and_archive_pages_without_parameters():
    reqs = WdfwOceanCreel().plan(date(2024, 6, 1), date(2026, 10, 1))
    assert [r.url for r in reqs] == [URL, ARCHIVE_URL]
    assert all(r.params is None and r.context == {"start": "2024-06-01", "end": "2026-10-01"}
               for r in reqs)


def test_current_page_weekly_rows_with_standard_fields():
    _, res = _parse(date(2026, 1, 1), date(2026, 12, 31))
    rows = res.observations
    assert {r.variable for r in rows} == {"anglers", "chinook_landed", "coho_landed", "pink_landed",
                                         "chinook_landed_cumulative", "coho_landed_cumulative"}
    assert len({r.timestamp_utc for r in rows}) == 13          # stat weeks 25-37 of 2026
    wk27 = {v: _get(rows, "2026-06-29", v).value for v in ("anglers", "chinook_landed", "coho_landed",
                                                          "coho_landed_cumulative")}
    assert wk27 == {"anglers": 2652, "chinook_landed": 1570, "coho_landed": 2291,
                    "coho_landed_cumulative": 2599}
    a = _get(rows, "2026-06-29", "anglers")
    assert a.original_value == "2,652" and a.qualifier == "stat_week=27; period=2026-06-29/2026-07-05"
    first = _get(rows, "2026-06-20", "chinook_landed")          # partial opening week Jun 20-21
    assert first.value == 240 and "period=2026-06-20/2026-06-21" in first.qualifier
    cum = _get(rows, "2026-09-07", "chinook_landed_cumulative")
    assert cum.value == 16048 and cum.aggregation == "season_cumulative"
    assert "731 landed-catch-equivalent Chinook non-retention mortalities" in cum.qualifier
    assert "731" not in _get(rows, "2026-09-07", "chinook_landed").qualifier
    for r in rows:
        assert r.source_id == "wdfw_ocean_creel" and r.dataset == "ocean_salmon_quota_report"
        assert r.station_id == "ocean_ma1_columbia" and r.time_basis == "local_stat_week"
        assert r.aggregation in ("stat_week_total", "season_cumulative")
        assert r.unit == CANONICAL_UNITS[r.variable] == "count"
        assert r.latitude is None and r.longitude is None and r.raw_sha256
    station, = res.stations
    assert station.station_id == "ocean_ma1_columbia" and station.latitude is None


def test_only_columbia_river_area_is_ingested():
    # Westport's first 2026 week had 292 anglers; Columbia's had 333.
    _, res = _parse(date(2026, 6, 20), date(2026, 6, 21))
    assert _get(res.observations, "2026-06-20", "anglers").value == 333
    _, res = _parse(date(2024, 6, 22), date(2024, 6, 23), ARCHIVES)
    assert _get(res.observations, "2024-06-22", "anglers").value == 696


def test_archive_seasons_and_odd_date_formats():
    _, res = _parse(date(2016, 1, 1), date(2025, 12, 31), ARCHIVES)
    rows = res.observations
    assert {r.timestamp_utc[:4] for r in rows} == {"2018", "2019", "2022", "2024"}
    # 2019 week 40 is written "30-Sep" (spreadsheet style); 2018 week 36 is one day "Sep 3"
    assert _get(rows, "2019-09-30", "anglers").qualifier == "stat_week=40; period=2019-09-30/2019-09-30"
    assert _get(rows, "2018-09-03", "anglers").value == 207
    # 2018 has no pink column: no pink rows invented
    assert not [r for r in rows if r.timestamp_utc.startswith("2018") and r.variable == "pink_landed"]
    assert "**Includes landed catch equivalent" in _get(rows, "2022-09-26",
                                                        "chinook_landed_cumulative").qualifier


def test_dash_is_null_and_zero_rows_are_flagged():
    _, res = _parse(date(2024, 1, 1), date(2024, 12, 31), ARCHIVES)
    rows = res.observations
    dash = _get(rows, "2024-08-12", "coho_landed")               # "-" for the whole week
    assert dash.value is None and dash.original_value == "-" and dash.quality_flag == "not_reported"
    assert _get(rows, "2024-08-12", "coho_landed_cumulative").value == 36079   # cumulative still given
    zero = _get(rows, "2024-08-26", "anglers")                   # literal zeros, no comment
    assert zero.value == 0 and zero.quality_flag == "zero_effort"
    assert _get(rows, "2024-08-26", "coho_landed_cumulative").quality_flag is None
    assert _get(rows, "2024-08-19", "anglers").quality_flag is None


def test_window_filter_uses_period_start():
    _, res = _parse(date(2026, 7, 1), date(2026, 7, 31))
    assert {r.timestamp_utc[:10] for r in res.observations} == {
        "2026-07-06", "2026-07-13", "2026-07-20", "2026-07-27"}
    _, res = _parse(date(2026, 1, 1), date(2026, 5, 31))
    assert res.observations == [] and "no Columbia River Area rows" in res.note


def test_period_parser_rejects_wrong_year():
    assert parse_period("Jun 29-  Jul 5", 2026) == (date(2026, 6, 29), date(2026, 7, 5))
    with pytest.raises(ValueError, match="Monday-Sunday"):
        parse_period("Jun 22-28", 2025)       # Mon-Sun in 2026, Sun-Sat in 2025


def test_unexpected_structure_raises():
    page = fixture_bytes(CURRENT).decode()
    with pytest.raises(ValueError, match="columns"):
        _parse(date(2026, 1, 1), date(2026, 12, 31),
               content=page.replace("Number of coho</th>", "Coho released</th>", 1).encode())
    with pytest.raises(ValueError, match="period date"):
        _parse(date(2026, 1, 1), date(2026, 12, 31),
               content=page.replace("<td>Jun 22-28</td>", "<td>late June</td>", 1).encode())
    with pytest.raises(ValueError, match="count cell"):
        _parse(date(2026, 1, 1), date(2026, 12, 31),
               content=page.replace("<td>921</td>", "<td>lots</td>", 1).encode())
    with pytest.raises(ValueError, match="Monday-Sunday"):     # season year mislabelled
        _parse(date(2026, 1, 1), date(2026, 12, 31),
               content=page.replace("October 6, 2026", "October 6, 2025").encode())
    with pytest.raises(ValueError, match="no season year"):
        _parse(date(2026, 1, 1), date(2026, 12, 31),
               content=page.replace("Updated: October 6, 2026", "Updated recently").encode())
    with pytest.raises(ValueError, match="no Columbia River Area table"):
        _parse(date(2026, 1, 1), date(2026, 12, 31), content=b"<html><body><p>Page moved</p></body></html>")


def test_run_through_store_archives_both_pages(tmp_path, store):
    src = WdfwOceanCreel()
    session = FakeSession([("archives", FakeResponse(fixture_bytes(ARCHIVES), ctype="text/html")),
                           ("creel/ocean", FakeResponse(fixture_bytes(CURRENT), ctype="text/html"))])
    report = run_source(src, date(2024, 1, 1), date(2026, 12, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session))
    assert report.requests == 2
    n, = store.db.execute("SELECT COUNT(*) FROM observations").fetchone()
    assert report.observations == n == 13 * 6 + 12 * 6
    paths = [p for p, in store.db.execute("SELECT archive_path FROM raw_files ORDER BY request_url")]
    assert [open(p, "rb").read() for p in paths] == [fixture_bytes(CURRENT), fixture_bytes(ARCHIVES)]
