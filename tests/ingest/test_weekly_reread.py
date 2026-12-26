"""Once a week the sensor sources read their last 60 days again.

``update`` resumes from the newest stored day of the whole source, so a station that was silent
for longer than the overlap and delivers late would keep its gap for good. The re-read is a run of
its own after the usual one, so a fault in an old day cannot hold back new data. The rows below are
invented; only the recorded NDBC lines come from a real file.
"""
from datetime import date, datetime, timedelta, timezone
import json

import pytest

from estuary_intelligence.ingest import cli, core
from estuary_intelligence.ingest.core import (Fetcher, Observation, ParseResult, Request, SourceUnavailable,
                                              reread_window, run_source, update_window)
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


def test_due_when_no_wide_run_ever_succeeded_and_the_usual_window_stays_short(store, clock):
    source = _source_with_history(store, clock)
    assert reread_window(store, source) == (SIXTY_BACK, TODAY)
    assert update_window(store, source) == (date(2026, 12, 22), TODAY)


def test_due_again_on_the_seventh_day_after_a_wide_run(store, clock):
    source = _source_with_history(store, clock)
    _run(store, source, *reread_window(store, source))
    due = []
    for n in range(1, 15):
        day = TODAY + timedelta(days=n)
        clock(day)
        source.delivered[("A", day.isoformat())] = 1.0
        _run(store, source, *update_window(store, source))
        window = reread_window(store, source)
        if window:
            assert window == (day - timedelta(days=60), day)
            due.append(n)
            _run(store, source, *window)
    assert due == [7, 14]


def test_the_usual_short_run_never_counts_as_the_reread(store, clock):
    source = _source_with_history(store, clock)
    for n in range(10):
        day = TODAY + timedelta(days=n)
        clock(day)
        source.delivered[("A", day.isoformat())] = 1.0
        assert _run(store, source, *update_window(store, source)).status == "succeeded"
        assert reread_window(store, source) == (day - timedelta(days=60), day)


@pytest.mark.parametrize("ending", ["failed", "interrupted"])
def test_wide_run_that_did_not_succeed_is_tried_again_the_next_day(store, clock, ending):
    source = _source_with_history(store, clock)
    if ending == "failed":
        with pytest.raises(SourceUnavailable):
            _run(store, source, *reread_window(store, source), status=400)
    else:
        store.start_run(source.source_id, "update", *reread_window(store, source))    # never finished
    clock(TODAY + timedelta(days=1))
    assert reread_window(store, source) == (SIXTY_BACK + timedelta(days=1), TODAY + timedelta(days=1))


def test_a_backfill_counts_only_if_it_covered_the_last_60_days(store, clock):
    source = _source_with_history(store, clock)
    _run(store, source, date(2020, 1, 1), date(2020, 12, 31))      # reaches back, but not over recent days
    _run(store, source, date(2026, 10, 28), date(2026, 12, 25))    # one day short
    assert reread_window(store, source) == (SIXTY_BACK, TODAY)
    _run(store, source, date(2024, 1, 1), date(2026, 12, 25))      # ends yesterday, as backfills do
    assert reread_window(store, source) is None


def test_usual_run_of_a_long_silent_source_that_covered_the_60_days_counts(store, clock):
    source = TwoStations()
    source.delivered[("A", "2026-08-01")] = 1.0
    clock(TODAY)
    _run(store, source, date(2026, 8, 1), date(2026, 8, 1))
    usual = update_window(store, source)
    assert usual == (date(2026, 7, 29), TODAY)
    _run(store, source, *usual)
    assert reread_window(store, source) is None


def test_another_source_s_wide_run_does_not_count(store, clock):
    source = _source_with_history(store, clock)
    other = TwoStations()
    other.source_id = "other"
    other.delivered[("A", "2026-12-25")] = 1.0
    _run(store, other, SIXTY_BACK, TODAY)
    assert reread_window(store, source) == (SIXTY_BACK, TODAY)


def test_exactly_the_sensor_sources_reread():
    """The current predictions are computed, not measured, so no late data exists to pick up."""
    assert {sid for sid, cls in REGISTRY.items() if getattr(cls, "reread_days", 0)} == SENSORS
    assert {REGISTRY[sid].reread_days for sid in SENSORS} == {60}


# --- the update command: usual run first, re-read after it -------------------------

class Provider:
    """Answers every request, except one that covers a day in ``bad``: that gets HTTP 400."""

    def __init__(self, bad=()):
        self.bad = {day.isoformat() for day in bad}

    def get(self, url, params=None, timeout=None, headers=None):
        hit = any(params["start"] <= day <= params["end"] for day in self.bad)
        return FakeResponse(b"{}", 400 if hit else 200)


@pytest.fixture
def update(tmp_path, monkeypatch, clock, capsys):
    """Run ``update --source all`` on a day over invented sources; return exit code, stdout reports,
    stderr lines and that day's runs from the store."""
    fetchers = []

    def run(day, *sources, bad=()):
        clock(day)
        by_id = {source.source_id: source for source in sources}
        monkeypatch.setattr(cli, "REGISTRY", by_id)
        monkeypatch.setattr(cli, "get_source", by_id.get)
        provider = Provider(bad)
        monkeypatch.setattr(cli, "Fetcher", lambda archive, min_interval: fetchers.append(archive) or Fetcher(
            None, session=provider, sleep=lambda s: None))
        code = cli.main(["--data-dir", str(tmp_path), "update", "--source", "all"])
        out, err = capsys.readouterr()
        with core.sqlite3.connect(tmp_path / "processed" / "cei.sqlite") as db:
            runs = db.execute("SELECT source_id, window_start, window_end, status FROM ingest_runs "
                              "WHERE date(started_at_utc)=? ORDER BY rowid", (day.isoformat(),)).fetchall()
            newest = dict(db.execute("SELECT source_id, MAX(timestamp_utc) FROM observations GROUP BY 1"))
        return code, [json.loads(line) for line in out.splitlines()], err.splitlines(), runs, newest

    run.fetchers = fetchers
    run.path = tmp_path / "processed" / "cei.sqlite"
    return run


def _named(source_id, update, clock):
    """A source whose newest stored day is 25 December."""
    source = TwoStations()
    source.source_id = source_id
    source.delivered[("A", "2026-12-25")] = 1.0
    clock(date(2026, 12, 25))
    store = core.Store(update.path)
    _run(store, source, date(2026, 12, 20), date(2026, 12, 25))
    store.close()
    return source


def test_today_is_stored_when_an_old_day_fails_every_time(update, clock):
    source = _named("a", update, clock)
    for n in range(5):
        day = TODAY + timedelta(days=n)
        source.delivered[("A", day.isoformat())] = 1.0
        code, reports, err, runs, newest = update(day, source, bad=[date(2026, 12, 5)])
        assert newest["a"] == f"{day}T00:00:00Z"                    # new data is in
        assert code == 1                                            # and the fault still shows
        assert [(r["source_id"], r["status"]) for r in reports] == [("a", "succeeded")]
        back = day - timedelta(days=60)
        assert len(err) == 1 and err[0].startswith(f"[fail] a {back}..{day} (weekly re-read): SourceUnavailable")
        assert [(start, status) for _, start, _, status in runs] == [
            (runs[0][1], "succeeded"), (back.isoformat(), "failed")]
        assert runs[0][1] >= "2026-12-22"


def test_reread_is_a_second_recorded_run_and_not_repeated_the_next_day(update, clock):
    source = _named("a", update, clock)
    source.delivered[("A", TODAY.isoformat())] = 1.0
    source.delivered[("B", "2026-11-20")] = 7.0                     # delivered late
    code, reports, err, runs, _ = update(TODAY, source)
    assert code == 0 and err == []
    assert [(r["start"], r["end"]) for r in reports] == [("2026-12-22", "2026-12-26"), ("2026-10-27", "2026-12-26")]
    assert [status for *_, status in runs] == ["succeeded", "succeeded"]
    assert reports[1]["observations"] == reports[0]["observations"] + 1
    assert len(update(TODAY + timedelta(days=1), source)[1]) == 1


def test_every_source_gets_its_new_days_before_any_reread(update, clock):
    a, b = _named("a", update, clock), _named("b", update, clock)
    runs = update(TODAY, a, b)[3]
    assert [(source, start) for source, start, *_ in runs] == [
        ("a", "2026-12-22"), ("b", "2026-12-22"), ("a", "2026-10-27"), ("b", "2026-10-27")]


def test_no_reread_on_a_day_the_usual_run_failed(update, clock):
    """It would ask for the same recent days again. It stays due, so the next good day does it."""
    source = _named("a", update, clock)
    code, reports, err, runs, _ = update(TODAY, source, bad=[TODAY])
    assert code == 1 and reports == [] and len(err) == 1 and "re-read" not in err[0]
    assert [status for *_, status in runs] == ["failed"]
    assert len(update(TODAY + timedelta(days=1), source)[1]) == 2


def test_both_runs_share_one_fetcher_so_the_pause_between_requests_holds(update, clock):
    a, b = _named("a", update, clock), _named("b", update, clock)
    update(TODAY, a, b)
    assert len(update.fetchers) == 2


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
