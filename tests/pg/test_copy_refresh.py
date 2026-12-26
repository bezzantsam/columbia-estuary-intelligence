"""``copy-sqlite`` as a refresh: it never goes backwards, repeats cheaply and survives a failure.

Offline. The SQLite store is built in ``tmp_path`` with the existing ``Store`` class. Every
source, station, value and ingest time here is SYNTHETIC and is copied through a store labelled
``data_origin='synthetic'``.
"""
from __future__ import annotations

from datetime import date
import sqlite3

import pytest

from estuary_intelligence.ingest.core import OBSERVATION_COLUMNS, Observation, Station, Store
from estuary_intelligence.pg import cli
from estuary_intelligence.pg.store import PgStore, aware_utc, iso_z

SOURCE = "SYNTHETIC_copy_source"
A, B = "SYNTHETIC_A", "SYNTHETIC_B"
DAY = date(2026, 7, 1)
COLUMNS = [*OBSERVATION_COLUMNS, "ingested_at_utc"]
MONDAY, TUESDAY, WEDNESDAY = "2026-07-06T06:00:00Z", "2026-07-07T06:00:00Z", "2026-07-08T06:00:00Z"


def row(hour: int, value: float | None, *, day="2026-07-01", station=A, variable="water_level", unit="m", **over):
    fields = dict(source_id=SOURCE, dataset="synthetic", station_id=station, timestamp_utc=f"{day}T{hour:02d}:00:00Z",
                  time_basis="instant_utc", variable=variable, aggregation="instantaneous", value=value, unit=unit,
                  original_value=str(value), original_unit=unit, latitude=46.2, longitude=-123.9, depth_m=2.4,
                  quality_flag="SYNTHETIC", qualifier="made for a test")
    return Observation(**{**fields, **over})


def ingest(path, rows, at: str, *, finish: bool = True, stations=()) -> str:
    """One SQLite ingest run that wrote ``rows`` at the time ``at``; ``finish=False`` leaves it running."""
    store = Store(path)
    try:
        run_id = store.start_run(SOURCE, "update", DAY, DAY)
        store.upsert_observations(rows, run_id)
        store.upsert_stations(list(stations))
        store.db.execute("UPDATE observations SET ingested_at_utc = ? WHERE run_id = ?", (at, run_id))
        store.db.execute("UPDATE stations SET updated_at_utc = ? WHERE station_id IN (SELECT value FROM json_each(?))",
                         (at, "[%s]" % ",".join(f'"{s.station_id}"' for s in stations)))
        store.commit()
        if finish:
            store.finish_run(run_id, "succeeded", 1, len(rows))
        return run_id
    finally:
        store.close()


def finish(path, run_id: str) -> None:
    store = Store(path)
    store.finish_run(run_id, "succeeded", 1, 0)
    store.close()


def edit(path, sql: str, args=()) -> None:
    db = sqlite3.connect(path)
    with db:
        db.execute(sql, args)
    db.close()


@pytest.fixture
def path(tmp_path):
    return tmp_path / "cei.sqlite"


@pytest.fixture
def pg(pg_url):
    with PgStore(pg_url, data_origin="synthetic") as store:
        yield store


def copy(path, pg, **selection):
    report, = cli.copy_sqlite(path, pg, sources=[SOURCE], **selection)
    return report


def in_sqlite(path) -> list[tuple]:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return sorted(db.execute(f"SELECT {', '.join(COLUMNS)} FROM observations"), key=repr)
    finally:
        db.close()


def in_pg(pg) -> list[tuple]:
    rows = pg.db.execute(f"SELECT {', '.join(COLUMNS)} FROM cei.observation").fetchall()
    pg.db.rollback()
    at = [COLUMNS.index("timestamp_utc"), COLUMNS.index("ingested_at_utc")]
    return sorted((tuple(iso_z(v) if i in at else v for i, v in enumerate(r)) for r in rows), key=repr)


def value_of(pg, hour: int):
    found = pg.db.execute("SELECT value, ingested_at_utc, run_id FROM cei.observation WHERE station_id = %s "
                          "AND timestamp_utc = %s", (A, f"2026-07-01T{hour:02d}:00:00Z")).fetchone()
    pg.db.rollback()
    return found


def recorded(pg) -> set[str]:
    rows = pg.db.execute("SELECT unnest(sqlite_run_ids) FROM cei.sqlite_copy").fetchall()
    pg.db.rollback()
    return {r[0] for r in rows}


# ----------------------------------------------------------------- it cannot go backwards

def test_a_copy_keeps_every_column_and_the_original_ingest_time(path, pg):
    ingest(path, [row(h, h / 10) for h in range(5)] + [row(6, None, depth_m=None, latitude=None, longitude=None)], MONDAY)
    ingest(path, [row(h, h / 20, station=B) for h in range(3)], TUESDAY)
    report = copy(path, pg, batch_size=4)
    assert (report.rows_read, report.rows_written, report.rows_new) == (9, 9, 9)
    assert in_pg(pg) == in_sqlite(path) and len(in_pg(pg)) == 9


def test_a_newer_stored_row_is_never_replaced_by_an_older_one(path, pg):
    ingest(path, [row(0, 1.0), row(1, 1.1)], MONDAY)
    newer = pg.start_run(SOURCE, "update", DAY, DAY)
    pg.upsert_observations([row(0, 9.9)], newer)             # a provider fetch, stamped now
    pg.commit()
    before = value_of(pg, 0)
    report = copy(path, pg)
    assert value_of(pg, 0) == before and before[0] == 9.9 and before[2] == newer
    assert value_of(pg, 1)[0] == 1.1
    assert (report.rows_read, report.rows_written, report.rows_kept, report.rows_new) == (2, 1, 1, 1)


def test_an_older_stored_row_is_replaced_and_takes_the_newer_ingest_time(path, pg):
    ingest(path, [row(0, 1.0), row(1, 1.1)], MONDAY)
    copy(path, pg)
    ingest(path, [row(0, 2.0), row(1, None)], TUESDAY)       # a revision, and a value withdrawn
    report = copy(path, pg)
    assert (report.rows_written, report.rows_kept, report.rows_new) == (2, 0, 0)
    assert in_pg(pg) == in_sqlite(path)
    assert value_of(pg, 0) == (2.0, aware_utc(TUESDAY), report.run_id) and value_of(pg, 1)[0] is None


def test_an_older_store_copied_later_changes_nothing(path, pg, tmp_path):
    """The reported defect: refreshing from a store that was left behind put old values back as fresh."""
    old = tmp_path / "old.sqlite"
    ingest(old, [row(0, 1.0)], MONDAY)
    ingest(path, [row(0, 2.0)], TUESDAY)
    copy(path, pg)
    before = value_of(pg, 0)
    report = copy(old, pg)
    assert value_of(pg, 0) == before and before[:2] == (2.0, aware_utc(TUESDAY))
    assert (report.status, report.rows_read, report.rows_written, report.rows_kept) == ("succeeded", 1, 0, 1)


def test_a_provider_fetch_after_a_copy_still_wins(path, pg):
    ingest(path, [row(0, 1.0)], MONDAY)
    copy(path, pg)
    run_id = pg.start_run(SOURCE, "update", DAY, DAY)
    pg.upsert_observations([row(0, 3.0)], run_id)
    pg.upsert_observations([row(0, 4.0)], run_id)            # latest write wins, whatever the clock says
    pg.commit()
    assert value_of(pg, 0)[0] == 4.0


def test_station_metadata_does_not_go_backwards_either(path, pg):
    ingest(path, [row(0, 1.0), row(0, 1.0, station=B)], MONDAY,
           stations=[Station(SOURCE, A, "SYNTHETIC old name", 46.1, -123.9),
                     Station(SOURCE, B, "SYNTHETIC B", 46.2, -123.8)])
    pg.start_run(SOURCE, "update", DAY, DAY)
    pg.upsert_stations([Station(SOURCE, A, "SYNTHETIC new name", 46.3, -123.7)])      # newer, from the provider
    pg.ensure_stations([(SOURCE, B)])                                                 # only a placeholder
    pg.commit()
    report = copy(path, pg)
    rows = pg.db.execute("SELECT station_id, name, latitude, metadata_status, updated_at_utc = %s "
                         "FROM cei.station ORDER BY 1", (MONDAY,)).fetchall()
    assert rows == [(A, "SYNTHETIC new name", 46.3, "provider", False), (B, "SYNTHETIC B", 46.2, "provider", True)]
    assert report.stations_copied == 1


# ----------------------------------------------------------------- a repeat is cheap

def test_a_repeat_copy_reads_no_observation_and_is_recorded(path, pg, monkeypatch):
    ingest(path, [row(h, h / 10) for h in range(5)], MONDAY)
    first = copy(path, pg)
    before = in_pg(pg)
    statements = []
    real = cli.open_sqlite_readonly

    def traced(p):
        lite = real(p)
        lite.set_trace_callback(statements.append)
        return lite

    monkeypatch.setattr(cli, "open_sqlite_readonly", traced)
    second = copy(path, pg)
    assert (second.status, second.rows_read, second.rows_written, second.rows_new) == ("succeeded", 0, 0, 0)
    assert "nothing new" in second.note and second.run_id not in (None, first.run_id)
    assert statements and not [s for s in statements if "FROM observations" in s]
    assert in_pg(pg) == before
    assert pg.db.execute("SELECT status, observations, window_start, window_end FROM cei.ingest_run WHERE run_id = %s",
                         (second.run_id,)).fetchone() == ("succeeded", 0, DAY, DAY)


def test_only_rows_of_new_runs_are_read(path, pg):
    ingest(path, [row(h, h / 10) for h in range(10)], MONDAY)
    copy(path, pg)
    ingest(path, [row(9, 5.0), row(10, 5.1), row(11, 5.2)], TUESDAY)     # one revision, two new hours
    report = copy(path, pg)
    assert (report.rows_read, report.rows_written, report.rows_new) == (3, 3, 2)
    assert in_pg(pg) == in_sqlite(path) and len(in_pg(pg)) == 12
    assert copy(path, pg).rows_read == 0


@pytest.mark.parametrize("batch_size", [1, 3, 7, 1000])
def test_the_result_does_not_depend_on_the_batch_size(path, pg, batch_size):
    ingest(path, [row(h, h / 10) for h in range(20)] + [row(h, h / 10, station=B) for h in range(3)]
           + [row(h, 1.0 + h, variable="water_temperature", unit="degC") for h in range(7)], MONDAY)
    assert copy(path, pg, batch_size=batch_size).rows_written == 30
    assert in_pg(pg) == in_sqlite(path)


def test_a_narrow_copy_does_not_hide_rows_from_a_wider_one(path, pg):
    ingest(path, [row(0, 1.0), row(0, 1.5, day="2026-07-02"), row(0, 9.0, variable="water_temperature", unit="degC"),
                  row(0, 9.5, day="2026-07-02", variable="water_temperature", unit="degC")], MONDAY)
    narrow = {"variables": ["water_level"], "start": DAY, "end": DAY}
    assert copy(path, pg, **narrow).rows_written == 1
    assert copy(path, pg, **narrow).rows_read == 0
    assert copy(path, pg, start=DAY, end=DAY).rows_written == 1              # every variable of that day
    assert copy(path, pg, variables=["water_level"]).rows_written == 1       # every day of that variable
    assert copy(path, pg).rows_written == 1                                  # the last of the four
    assert in_pg(pg) == in_sqlite(path)
    # Now everything is there, so any narrower selection is covered as well.
    assert copy(path, pg, **narrow).rows_read == 0 and copy(path, pg, start=DAY).rows_read == 0


# ----------------------------------------------------------------- failures and unfinished runs

def test_the_copy_after_a_failed_one_completes_it(path, pg, monkeypatch):
    run_id = ingest(path, [row(h, h / 10) for h in range(10)], MONDAY)
    real, calls = PgStore.copy_observations, []

    def fails_on_the_third_batch(self, *args, **kwargs):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("SYNTHETIC failure in the middle of a copy")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(PgStore, "copy_observations", fails_on_the_third_batch)
    with pytest.raises(RuntimeError, match="SYNTHETIC failure"):
        copy(path, pg, batch_size=3)
    monkeypatch.undo()
    assert len(in_pg(pg)) == 6 and recorded(pg) == set()         # two batches are kept, nothing is claimed
    assert pg.db.execute("SELECT status, observations FROM cei.ingest_run").fetchall() == [("failed", 6)]
    report = copy(path, pg, batch_size=3)
    assert (report.rows_read, report.rows_written, report.rows_kept, report.rows_new) == (10, 4, 6, 4)
    assert in_pg(pg) == in_sqlite(path) and recorded(pg) == {run_id}


def test_a_run_that_is_still_writing_is_read_again_next_time(path, pg):
    done = ingest(path, [row(0, 1.0)], MONDAY)
    running = ingest(path, [row(1, 1.1)], TUESDAY, finish=False)
    assert copy(path, pg).rows_written == 2
    assert recorded(pg) == {done}
    store = Store(path)
    store.upsert_observations([row(2, 1.2)], running)            # the same run goes on writing
    store.commit()
    store.close()
    finish(path, running)
    report = copy(path, pg)
    assert (report.rows_read, report.rows_written) == (2, 1)
    assert in_pg(pg) == in_sqlite(path) and recorded(pg) == {done, running}


def test_rows_of_a_run_the_store_does_not_list_are_never_assumed_copied(path, pg):
    ingest(path, [row(0, 1.0)], MONDAY)
    edit(path, "DELETE FROM ingest_runs")
    assert copy(path, pg).rows_written == 1 and recorded(pg) == set()
    ingest(path, [row(1, 1.1)], TUESDAY)
    assert copy(path, pg).rows_read == 2 and recorded(pg) == set()
    assert in_pg(pg) == in_sqlite(path)


def test_the_scheduled_ingest_can_commit_while_a_copy_runs(path, pg):
    """The store is read in short pieces. One open cursor for a whole copy blocks every SQLite writer."""
    ingest(path, [row(h, h / 10) for h in range(12)], MONDAY)
    writes = []

    def write_now(text):
        db = sqlite3.connect(path, timeout=0)                    # do not wait: a lock is an error here
        with db:
            db.execute("UPDATE stations SET name = ?", (text,))
        db.close()
        writes.append(text)

    copy(path, pg, batch_size=3, out=write_now)
    assert len(writes) >= 4 and in_pg(pg) == in_sqlite(path)


# ----------------------------------------------------------------- refusals

def test_refused_rows_are_counted_every_time_and_copied_once_they_are_accepted(path, pg):
    bad = ingest(path, [row(0, 1.0), row(1, 2.0, variable="synthetic_new_variable")], MONDAY)
    good = ingest(path, [row(2, 3.0)], TUESDAY)
    for expected_written in (2, 0):
        report = copy(path, pg)
        assert report.unknown_vocabulary == {"synthetic_new_variable [m]": 1}
        assert (report.rows_skipped_unknown_vocabulary, report.rows_written) == (1, expected_written)
    assert recorded(pg) == {good}
    pg.db.execute("INSERT INTO cei.variable (variable, canonical_unit) VALUES ('synthetic_new_variable', 'm')")
    pg.commit()
    try:
        report = copy(path, pg)
        assert (report.rows_skipped_unknown_vocabulary, report.rows_written) == (0, 1)
        assert recorded(pg) == {good, bad} and in_pg(pg) == in_sqlite(path)
    finally:
        pg.db.execute("DELETE FROM cei.observation")
        pg.db.execute("DELETE FROM cei.variable WHERE variable = 'synthetic_new_variable'")
        pg.commit()


# SQLite accepts all of these. (columns set, reason in the report, constraint of cei.observation it mirrors)
REFUSED = [
    ({"time_basis": "synthetic_basis"}, "unknown time_basis 'synthetic_basis'", "observation_time_basis_known"),
    ({"aggregation": ""}, "empty aggregation", "observation_aggregation_check"),
    ({"station_id": ""}, "empty station_id", "station_station_id_check"),
    ({"value": 9e999}, "non-finite or non-numeric value", "observation_value_finite"),
    ({"value": "calm"}, "non-finite or non-numeric value", None),
    ({"latitude": 90.5}, "latitude out of range", "observation_latitude_check"),
    ({"longitude": -9e999}, "longitude out of range", "observation_longitude_check"),
    ({"latitude": "north"}, "non-numeric latitude", None),
    ({"depth_m": 9e999}, "non-finite or non-numeric depth_m", "observation_depth_finite"),
    ({"depth_m": "deep"}, "non-finite or non-numeric depth_m", None),
    ({"raw_sha256": "abc"}, "raw_sha256 is not 64 hexadecimal characters", "observation_raw_sha256_check"),
    ({"qualifier": "a\x00b"}, "text PostgreSQL cannot store in qualifier", None),
    ({"original_value": b"\x01\x02"}, "text PostgreSQL cannot store in original_value", None),
    ({"timestamp_utc": "2026-07-01T00:00:00"}, "unreadable row (ValueError)", None),
    ({"timestamp_utc": "0001-01-01T00:00:00+14:00"}, "unreadable row (OverflowError)", None),
    ({"timestamp_utc": "after the others"}, "unreadable row (ValueError)", None),
    ({"ingested_at_utc": "yesterday"}, "unreadable ingested_at_utc", None),
]


@pytest.mark.parametrize("changes, reason, constraint", REFUSED, ids=[f"{next(iter(c))}-{i}" for i, (c, _, _)
                                                                      in enumerate(REFUSED)])
def test_one_bad_row_is_counted_and_does_not_sink_its_batch(path, pg, changes, reason, constraint):
    ingest(path, [row(0, 1.0), row(1, 1.1), row(2, 1.2)], MONDAY)
    (column, value), = changes.items()
    edit(path, f"UPDATE observations SET {column} = ? WHERE timestamp_utc = '2026-07-01T01:00:00Z'", (value,))
    report = copy(path, pg)
    assert report.status == "succeeded" and report.invalid == {reason: 1}
    assert (report.rows_read, report.rows_written, report.rows_skipped_invalid) == (3, 2, 1)
    assert [r[COLUMNS.index("value")] for r in in_pg(pg)] == [1.0, 1.2]


def test_a_copy_of_unreadable_rows_only_is_recorded_and_writes_nothing(path, pg):
    ingest(path, [row(0, 1.0)], MONDAY)
    edit(path, "UPDATE observations SET timestamp_utc = 'some time'")
    report = copy(path, pg)
    assert (report.status, report.rows_written, report.rows_skipped_invalid) == ("succeeded", 0, 1)
    assert recorded(pg) == set()


def test_a_bad_station_is_skipped_and_the_rest_is_copied(path, pg):
    ingest(path, [row(0, 1.0), row(0, 1.0, station=B)], MONDAY,
           stations=[Station(SOURCE, A, "SYNTHETIC A", 46.1, -123.9), Station(SOURCE, B, "SYNTHETIC B", 46.2, -123.8)])
    edit(path, "UPDATE stations SET latitude = 'north' WHERE station_id = ?", (A,))
    report = copy(path, pg)
    assert (report.stations_copied, report.stations_skipped, report.rows_written) == (1, 1, 2)
    assert pg.db.execute("SELECT station_id, metadata_status FROM cei.station ORDER BY 1").fetchall() == [
        (A, "placeholder"), (B, "provider")]


def test_every_check_on_an_observation_is_mirrored_by_a_refusal(pg):
    """A new CHECK would let one bad row stop a whole copy until ``_invalid_reason`` knows it."""
    checks = {r[0] for r in pg.db.execute("SELECT conname FROM pg_constraint WHERE contype = 'c' "
                                          "AND conrelid = 'cei.observation'::regclass")}
    # data_origin is fixed by the store and never read from SQLite.
    assert checks - {"observation_data_origin_check"} == {c for _, _, c in REFUSED if c} - {"station_station_id_check"}


def test_one_instant_written_two_ways_is_one_row_the_newest(path, pg):
    ingest(path, [row(0, 1.0, timestamp_utc="2026-07-01T00:00:00+00:00")], TUESDAY)
    ingest(path, [row(0, 2.0)], MONDAY)
    report = copy(path, pg)
    assert (report.rows_read, report.rows_written, report.rows_kept, report.rows_new) == (2, 1, 1, 1)
    assert value_of(pg, 0)[:2] == (1.0, aware_utc(TUESDAY))
