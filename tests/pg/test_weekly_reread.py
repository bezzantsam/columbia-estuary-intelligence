"""The PostgreSQL route does the weekly 60-day re-read too, by the same rule as the SQLite store.

The rule itself is tested in tests/ingest/test_weekly_reread.py. The rows below are invented.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from estuary_intelligence.ingest import core, sources
from estuary_intelligence.ingest.core import Fetcher, Observation, ParseResult, Request, Store
from estuary_intelligence.pg import cli
from estuary_intelligence.pg.store import PgStore

SOURCE = "noaa_coops"
WIDE = ("2026-10-01", "2026-12-01")        # 61 days, read on the day it ends

# name -> (runs as (mode, first day, last day, started, status), what last_reread must say)
HISTORIES = {
    "none": ([], None),
    "wide run": ([("update", *WIDE, "2026-12-01T14:15:00Z", "succeeded")], date(2026, 12, 1)),
    "exactly 60 days": ([("update", "2026-10-02", "2026-12-01", "2026-12-01T00:00:00Z", "succeeded")], date(2026, 12, 1)),
    "one day short": ([("update", "2026-10-03", "2026-12-01", "2026-12-01T14:15:00Z", "succeeded")], None),
    "ends the day before": ([("backfill", "2024-01-01", "2026-11-30", "2026-12-01T14:15:00Z", "succeeded")], date(2026, 12, 1)),
    "ends two days before": ([("backfill", "2024-01-01", "2026-11-29", "2026-12-01T14:15:00Z", "succeeded")], None),
    "failed": ([("update", *WIDE, "2026-12-01T14:15:00Z", "failed")], None),
    "still running": ([("update", *WIDE, "2026-12-01T14:15:00Z", "running")], None),
    "newest of several, late in the UTC day": (
        [("update", *WIDE, "2026-12-01T14:15:00Z", "succeeded"),
         ("update", "2026-10-09", "2026-12-08", "2026-12-08T23:59:59Z", "succeeded"),
         ("update", "2026-12-06", "2026-12-09", "2026-12-09T14:15:00Z", "succeeded")], date(2026, 12, 8)),
}


def _add_pg_run(store, run_id, mode, first, last, started, status, requests=3, source=SOURCE):
    store.ensure_source(source)
    store.db.execute(
        "INSERT INTO cei.ingest_run (run_id, source_id, mode, window_start, window_end, started_at_utc, finished_at_utc,"
        " status, error, requests, schema_version, data_origin) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'test', 'real')",
        (run_id, source, mode, first, last, started, None if status == "running" else started, status,
         "test" if status == "failed" else None, requests))
    store.db.commit()


@pytest.mark.parametrize("name", HISTORIES)
def test_last_reread_is_what_the_sqlite_store_says(name, pg_store, tmp_path):
    runs, expected = HISTORIES[name]
    lite = Store(tmp_path / "cei.sqlite")
    for i, (mode, first, last, started, status) in enumerate(runs):
        _add_pg_run(pg_store, f"run{i}", mode, first, last, started, status)
        lite.db.execute("INSERT INTO ingest_runs (run_id, source_id, mode, window_start, window_end, started_at_utc, status, "
                        "schema_version) VALUES (?, ?, ?, ?, ?, ?, ?, 'test')", (f"run{i}", SOURCE, mode, first, last, started, status))
    assert lite.last_reread(SOURCE, 60) == expected
    assert pg_store.last_reread(SOURCE, 60) == expected
    lite.close()


@pytest.mark.parametrize("mode", ["sqlite_copy", "backfill"])      # until migration 0006 a copy was called backfill
def test_a_copy_from_the_sqlite_store_is_no_reread(mode, pg_store):
    _add_pg_run(pg_store, "copy", mode, *WIDE, "2026-12-01T14:15:00Z", "succeeded", requests=0)
    assert pg_store.last_reread(SOURCE, 60) is None


def test_another_source_s_reread_does_not_count(pg_store):
    _add_pg_run(pg_store, "other", "update", *WIDE, "2026-12-01T14:15:00Z", "succeeded", source="ndbc")
    assert pg_store.last_reread(SOURCE, 60) is None


# --- the command -------------------------------------------------------------------

class Invented:
    source_id, title = SOURCE, "test"
    max_chunk_days, update_overlap_days, reread_days = 400, 3, 60
    days: dict[str, float] = {}
    note = None

    def plan(self, start, end, fetch=None):
        return [Request("https://example.test/a", {"start": start.isoformat(), "end": end.isoformat()}, "ds")]

    def parse(self, payload):
        lo, hi = payload.request.params["start"], payload.request.params["end"]
        return ParseResult([Observation(SOURCE, "ds", "A", f"{day}T00:00:00Z", "instant_utc", "water_level",
                                        "instantaneous", value, "m", str(value), "m", raw_sha256=payload.sha256)
                            for day, value in self.days.items() if lo <= day <= hi], note=self.note)


@pytest.fixture
def update(pg_url, tmp_path, monkeypatch, capsys):
    """Run ``pg ingest`` over an invented source that has yesterday stored already."""
    today = datetime.now(timezone.utc).date()
    source = Invented()
    source.days = {(today - timedelta(days=n)).isoformat(): float(n) for n in (0, 1, 30)}
    fetchers = []

    def run(*args, bad=None):
        """Exit code, reports, stderr lines, and (first day, last day, status) of each run this added."""
        class Provider:
            def get(self, url, params=None, timeout=None, headers=None):
                hit = bad and params["start"] <= bad.isoformat() <= params["end"]
                return SimpleNamespace(status_code=400 if hit else 200, content=b"{}", headers={}, url=url)

        def fetcher(archive, min_interval=0.0):
            fetchers.append(archive)
            return Fetcher(None, session=Provider(), sleep=lambda s: None)

        monkeypatch.setattr(core, "Fetcher", fetcher)
        began = datetime.now(timezone.utc)
        code = cli.main(["ingest", SOURCE, "--data-dir", str(tmp_path), "--database-url", pg_url, *args])
        out, err = capsys.readouterr()
        with PgStore(pg_url) as store:
            runs = store.db.execute("SELECT window_start, window_end, status FROM cei.ingest_run "
                                    "WHERE started_at_utc >= %s ORDER BY started_at_utc", (began,)).fetchall()
        return code, [json.loads(line) for line in out.splitlines()], err.splitlines(), runs

    monkeypatch.setattr(sources, "get_source", lambda _: source)
    yesterday = (today - timedelta(days=1)).isoformat()
    assert run("--start", yesterday, "--end", yesterday)[0] == 0
    fetchers.clear()
    run.today, run.source, run.fetchers = today, source, fetchers
    return run


def test_update_reads_the_new_days_first_and_then_the_last_60_days(update):
    usual, wide = update.today - timedelta(days=4), update.today - timedelta(days=60)
    code, reports, err, runs = update("--mode", "update")
    assert code == 0 and err == []
    assert runs == [(usual, update.today, "succeeded"), (wide, update.today, "succeeded")]
    assert [r["observations"] for r in reports] == [2, 3]            # the day 30 days ago was missing
    assert len(update.fetchers) == 1                                 # so the pause between requests holds
    assert update("--mode", "update")[3] == [(update.today - timedelta(days=3), update.today, "succeeded")]


def test_an_old_day_that_fails_does_not_keep_the_new_days_out(update):
    wide = update.today - timedelta(days=60)
    code, reports, err, runs = update("--mode", "update", bad=update.today - timedelta(days=30))
    assert code == 1 and len(reports) == 1
    assert [status for *_, status in runs] == ["succeeded", "failed"]
    assert len(err) == 1 and err[0].startswith(f"[fail] {SOURCE} {wide}..{update.today} (weekly re-read): SourceUnavailable")


def test_no_reread_after_a_failed_usual_run_or_for_a_window_given_by_hand(update):
    code, reports, err, runs = update("--mode", "update", bad=update.today)
    assert code == 1 and reports == [] and len(err) == 1 and "re-read" not in err[0]
    assert [status for *_, status in runs] == ["failed"]
    day = update.today.isoformat()
    assert len(update("--mode", "update", "--start", day, "--end", day)[3]) == 1


def test_a_document_that_was_not_used_is_named_on_stderr(update):
    update.source.note = "SKIPPED week 17: not published"
    day = update.today.isoformat()
    code, _, err, _ = update("--start", day, "--end", day)
    assert code == 0 and len(err) == 1
    assert err[0].startswith(f"[note] {SOURCE} {day}..{day}: ") and "SKIPPED week 17" in err[0]


def test_a_parser_error_is_a_failure_and_not_a_skipped_source(update, monkeypatch):
    def parse(payload):
        raise KeyError("sea_level")

    monkeypatch.setattr(update.source, "parse", parse, raising=False)
    code, _, err, runs = update("--mode", "update")
    assert code == 1 and [status for *_, status in runs] == ["failed"]
    assert len(err) == 1 and err[0].startswith(f"[fail] {SOURCE} ") and "KeyError" in err[0]


def test_update_of_a_source_with_nothing_stored_is_skipped(update, pg_url):
    with PgStore(pg_url) as store:
        store.db.execute("DELETE FROM cei.observation")
        store.db.commit()
    code, reports, err, runs = update("--mode", "update")
    assert (code, reports, runs) == (1, [], []) and len(err) == 1 and err[0].startswith("[skip] ")
