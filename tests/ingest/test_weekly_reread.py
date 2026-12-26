"""Once a week the sensor sources read their last 60 days again.

``update`` resumes from the newest stored day of the whole source, so a station that was silent
for longer than the overlap and delivers late would keep its gap for good. The rows below are
invented; only the recorded NDBC lines come from a real file.
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from estuary_intelligence.ingest import core
from estuary_intelligence.ingest.core import (Fetcher, Observation, ParseResult, Request, SourceUnavailable,
                                              run_source, update_window)
from estuary_intelligence.ingest.sources import REGISTRY
from estuary_intelligence.ingest.sources.ndbc import Ndbc

from .conftest import FakeResponse, FakeSession, fixture_bytes

TODAY = date(2026, 12, 26)
SIXTY_BACK = date(2026, 10, 27)
SENSORS = {"cmop_saturn", "ndbc", "noaa_coops", "usgs_waterdata", "ncei_ghcnd"}


class TwoStations:
    """``delivered`` maps (station, day) to a value: what the provider would answer now."""
    source_id = "two_stations"
    title = "test"
    max_chunk_days = 400
    update_overlap_days = 3
    reread_days = 60

    def __init__(self):
        self.delivered = {}

    def plan(self, start, end, fetch=None):
        return [Request("https://example.test/two", {"start": start.isoformat(), "end": end.isoformat()}, "ds")]

    def parse(self, payload):
        lo, hi = payload.request.params["start"], payload.request.params["end"]
        return ParseResult([Observation(self.source_id, "ds", station, f"{day}T00:00:00Z", "instant_utc",
                                        "water_level", "instantaneous", value, "m", str(value), "m",
                                        raw_sha256=payload.sha256)
                            for (station, day), value in self.delivered.items() if lo <= day <= hi])


@pytest.fixture
def clock(monkeypatch):
    """Set the day the store believes it is; runs start at 14:15 UTC like the daily job."""
    def at(day):
        monkeypatch.setattr(core, "utc_now", lambda: datetime(day.year, day.month, day.day, 14, 15,
                                                              tzinfo=timezone.utc))
    return at


def _run(store, source, start, end, status=200):
    session = FakeSession([("", FakeResponse(b"{}", status))])
    return run_source(source, start, end, store, Fetcher(None, session=session, sleep=lambda s: None))


def _source_with_history(store, clock):
    source = TwoStations()
    source.delivered[("A", "2026-12-25")] = 1.0
    clock(date(2026, 12, 25))
    _run(store, source, date(2026, 12, 20), date(2026, 12, 25))
    clock(TODAY)
    return source


def test_window_is_wide_when_no_wide_run_ever_succeeded(store, clock):
    source = _source_with_history(store, clock)
    assert update_window(store, source) == (SIXTY_BACK, TODAY)


def test_window_is_narrow_for_six_days_after_a_wide_run_and_wide_on_the_seventh(store, clock):
    source = _source_with_history(store, clock)
    _run(store, source, *update_window(store, source))
    starts = []
    for n in range(1, 15):
        day = TODAY + timedelta(days=n)
        clock(day)
        start, end = update_window(store, source)
        assert end == day
        starts.append((day - start).days)
        source.delivered[("A", day.isoformat())] = 1.0
        _run(store, source, start, end)
    assert [n for n, back in enumerate(starts, 1) if back == 60] == [7, 14]
    # On the other days: from the newest stored day (two days old at first) minus the 3-day overlap.
    assert [back for back in starts if back != 60] == [5] + [4] * 11


@pytest.mark.parametrize("ending", ["failed", "interrupted"])
def test_wide_run_that_did_not_succeed_is_tried_again_the_next_day(store, clock, ending):
    source = _source_with_history(store, clock)
    if ending == "failed":
        with pytest.raises(SourceUnavailable):
            _run(store, source, *update_window(store, source), status=400)
    else:
        store.start_run(source.source_id, "update", *update_window(store, source))    # never finished
    clock(TODAY + timedelta(days=1))
    assert update_window(store, source) == (SIXTY_BACK + timedelta(days=1), TODAY + timedelta(days=1))


def test_a_backfill_counts_only_if_it_covered_the_last_60_days(store, clock):
    source = _source_with_history(store, clock)
    _run(store, source, date(2020, 1, 1), date(2020, 12, 31))      # reaches back, but not over recent days
    _run(store, source, date(2026, 10, 28), date(2026, 12, 25))    # one day short
    assert update_window(store, source) == (SIXTY_BACK, TODAY)
    _run(store, source, date(2024, 1, 1), date(2026, 12, 25))      # ends yesterday, as backfills do
    assert update_window(store, source) == (date(2026, 12, 22), TODAY)


def test_another_source_s_wide_run_does_not_count(store, clock):
    source = _source_with_history(store, clock)
    other = TwoStations()
    other.source_id = "other"
    other.delivered[("A", "2026-12-25")] = 1.0
    _run(store, other, SIXTY_BACK, TODAY)
    assert update_window(store, source) == (SIXTY_BACK, TODAY)


def test_wide_run_never_shortens_a_window_that_already_reaches_further(store, clock):
    source = TwoStations()
    source.delivered[("A", "2026-08-01")] = 1.0
    clock(TODAY)
    _run(store, source, date(2026, 8, 1), date(2026, 8, 1))
    assert update_window(store, source) == (date(2026, 7, 29), TODAY)


def test_late_data_of_a_quiet_station_is_stored_within_a_week(store, clock):
    source = _source_with_history(store, clock)
    _run(store, source, *update_window(store, source))              # B is silent, so nothing of B is stored
    source.delivered[("B", "2026-12-10")] = 7.0                     # then B delivers what it had measured
    stored_on = None
    for n in range(1, 8):
        day = TODAY + timedelta(days=n)
        clock(day)
        source.delivered[("A", day.isoformat())] = 1.0
        _run(store, source, *update_window(store, source))
        if stored_on is None and store.db.execute("SELECT 1 FROM observations WHERE station_id='B'").fetchone():
            stored_on = n
    assert stored_on == 7


def test_exactly_the_sensor_sources_reread():
    """The current predictions are computed, not measured, so no late data exists to pick up."""
    assert {sid for sid, cls in REGISTRY.items() if getattr(cls, "reread_days", 0)} == SENSORS
    assert {REGISTRY[sid].reread_days for sid in SENSORS} == {60}


# --- NDBC in January: last year's annual file is not out yet --------------------

def test_ndbc_asks_for_last_year_s_monthly_files_until_the_annual_file_is_out():
    """NDBC published the annual files of 2022-2025 on 6-11 February of the next year. Until then
    the monthly files stay up (directory listings of 2025-01-09/10 and 2026-02-07)."""
    def urls(today):
        src = Ndbc({"46029": ("bar", 46.148, -124.508)}, today=today)
        return [r.url.removeprefix("https://www.ndbc.noaa.gov/data/")
                for r in src.plan(today - timedelta(days=60), today)]
    assert urls(date(2027, 1, 10)) == [
        "realtime2/46029.txt", "stdmet/Nov/46029b2026.txt.gz", "stdmet/Nov/46029.txt",
        "stdmet/Dec/46029c2026.txt.gz", "stdmet/Dec/46029.txt", "historical/stdmet/46029h2026.txt.gz"]
    assert urls(date(2027, 5, 1)) == [
        "realtime2/46029.txt", "stdmet/Mar/4602932027.txt.gz", "stdmet/Mar/46029.txt",
        "stdmet/Apr/4602942027.txt.gz", "stdmet/Apr/46029.txt"]


def test_ndbc_reread_in_january_keeps_the_checked_november_values(store):
    """Realtime lines also cover the end of November and would replace NDBC's checked values."""
    checked = fixture_bytes("ndbc_monthly_46029_nov2026_excerpt.txt").replace(b"2026 11 01", b"2026 11 30")
    session = FakeSession([("realtime2", FakeResponse(checked)), ("Nov/46029b2026", FakeResponse(b"", 404)),
                           ("Nov/46029.txt", FakeResponse(checked)), ("", FakeResponse(b"", 404))])
    today = date(2027, 1, 10)
    source = Ndbc({"46029": ("bar", 46.148, -124.508)}, today=today)
    run_source(source, today - timedelta(days=60), today, store,
               Fetcher(None, session=session, sleep=lambda s: None))
    flags = store.db.execute("SELECT DISTINCT quality_flag FROM observations").fetchall()
    assert flags == [("ndbc_archive_qc",)]
