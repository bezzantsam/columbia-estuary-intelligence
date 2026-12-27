"""``copy-sqlite`` raw-file lineage: copied observations' ``raw_sha256`` resolves in ``cei.raw_file``.

Offline. The SQLite store is built in ``tmp_path`` with the existing ``Store`` class from the
captured fixtures in ``tests/ingest/fixtures``. Edits made to that temporary store below (a
credential in a URL, archive paths, a deleted raw-file row) are SYNTHETIC test inputs.
"""
from __future__ import annotations

from datetime import date
import hashlib
import json
import sqlite3

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, Store, run_source
from estuary_intelligence.ingest.sources.noaa_coops import NoaaCoops
from estuary_intelligence.ingest.sources.usgs_waterdata import UsgsWaterData
from estuary_intelligence.pg import cli
from estuary_intelligence.pg.store import PgStore

from ingest.conftest import FakeResponse, FakeSession, fixture_bytes

DAY = date(2026, 11, 1)
SYNTHETIC_SECRET = "SYNTHETIC-NOT-A-KEY-0123456789"
# SYNTHETIC stub: an empty last page so the USGS cursor in the captured first page ends. No values.
USGS_EMPTY_LAST_PAGE = b'{"type": "FeatureCollection", "features": [], "links": []}'
WATER_LEVEL_SHA = hashlib.sha256(fixture_bytes("coops_water_level_9439040_20261101.json")).hexdigest()
WIND_SHA = hashlib.sha256(fixture_bytes("coops_wind_9439040_20261101.json")).hexdigest()
USGS_SHA = hashlib.sha256(fixture_bytes("usgs_continuous_14246900_00060_page1.json")).hexdigest()


@pytest.fixture
def sqlite_path(tmp_path):
    """A small SQLite store with raw-file rows, made by the existing pipeline code."""
    path = tmp_path / "cei.sqlite"
    store = Store(path)
    try:
        coops = NoaaCoops({("9439040", "water_level"): [("water_level", "v")],
                           ("9439040", "wind"): [("wind_speed", "s"), ("wind_direction", "d"), ("wind_gust", "g")]})
        session = FakeSession([
            ("product=water_level", FakeResponse(fixture_bytes("coops_water_level_9439040_20261101.json"))),
            ("product=wind", FakeResponse(fixture_bytes("coops_wind_9439040_20261101.json")))])
        run_source(coops, DAY, DAY, store, Fetcher(RawArchive(tmp_path / "raw", "noaa_coops"), session=session))
        usgs = UsgsWaterData([("continuous", "USGS-14246900", "00060", None)])
        session = FakeSession([
            ("cursor=", FakeResponse(USGS_EMPTY_LAST_PAGE)),
            ("continuous/items", FakeResponse(fixture_bytes("usgs_continuous_14246900_00060_page1.json")))])
        run_source(usgs, DAY, DAY, store, Fetcher(RawArchive(tmp_path / "raw", "usgs_waterdata"), session=session))
    finally:
        store.close()
    return path


def _edit(path, sql: str, args=()):
    db = sqlite3.connect(path)
    try:
        db.execute(sql, args)
        db.commit()
    finally:
        db.close()


def _copy(path, pg_url, capsys, *extra) -> dict:
    assert cli.main(["copy-sqlite", "--sqlite", str(path), "--database-url", pg_url, "--quiet", *extra]) == 0
    return {r["source_id"]: r for r in json.loads(capsys.readouterr().out)}


def _raw_rows(pg_url):
    with PgStore(pg_url) as store:
        return store.db.execute(
            "SELECT sha256, source_id, dataset, station_id, request_url, request_params, http_status,"
            " retrieved_at_utc, archive_path, bytes, observations, note, run_id FROM cei.raw_file "
            "ORDER BY source_id, dataset, sha256").fetchall()


def test_copied_observations_resolve_to_a_raw_file_row(sqlite_path, pg_url, capsys):
    report = _copy(sqlite_path, pg_url, capsys)
    coops, usgs = report["noaa_coops"], report["usgs_waterdata"]
    assert (coops["raw_files_copied"], coops["raw_sha256_distinct"], coops["raw_sha256_unresolved"]) == (2, 2, 0)
    assert (usgs["raw_files_copied"], usgs["raw_sha256_distinct"], usgs["raw_sha256_unresolved"]) == (1, 1, 0)
    assert coops["rows_with_unresolved_raw_sha256"] == coops["rows_without_raw_sha256"] == 0
    with PgStore(pg_url) as store:
        total, with_hash, resolved = store.db.execute(
            "SELECT count(*), count(o.raw_sha256), count(*) FILTER (WHERE EXISTS ("
            " SELECT 1 FROM cei.raw_file f WHERE f.sha256 = o.raw_sha256 AND f.source_id = o.source_id))"
            " FROM cei.observation o").fetchone()
        assert total == with_hash == resolved == coops["rows_written"] + usgs["rows_written"] > 0
        # FR-30 / FR-32: every copied raw-file row belongs to the copy run of its source and keeps its facts.
        runs = dict(store.db.execute("SELECT source_id, run_id FROM cei.ingest_run").fetchall())
    rows = _raw_rows(pg_url)
    assert [r[0] for r in rows] == sorted([WATER_LEVEL_SHA, WIND_SHA]) + [USGS_SHA]   # the empty stub page is not referenced
    lite = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    try:
        for sha, source, dataset, station, url, params, status, retrieved, archive, size, n, note, run_id in rows:
            s_url, s_params, s_status, s_retrieved, s_bytes, s_n, s_station = lite.execute(
                "SELECT request_url, request_params_json, http_status, retrieved_at_utc, bytes, observations,"
                " station_id FROM raw_files WHERE sha256 = ?", (sha,)).fetchone()
            assert (url, params, status, size, n, station) == (s_url, json.loads(s_params), s_status, s_bytes, s_n, s_station)
            assert retrieved.strftime("%Y-%m-%dT%H:%M:%SZ") == s_retrieved and run_id == runs[source]
    finally:
        lite.close()
    usgs_row = rows[-1]
    assert usgs_row[9] == len(fixture_bytes("usgs_continuous_14246900_00060_page1.json")) and usgs_row[10] == 2


def test_second_copy_adds_no_raw_file_rows(sqlite_path, pg_url, capsys):
    first = _copy(sqlite_path, pg_url, capsys)
    before = [row[:-1] for row in _raw_rows(pg_url)]
    second = _copy(sqlite_path, pg_url, capsys)
    assert [row[:-1] for row in _raw_rows(pg_url)] == before and len(before) == 3
    for source_id in first:
        assert second[source_id]["raw_files_copied"] == 0
        assert second[source_id]["raw_files_already_present"] == first[source_id]["raw_files_copied"] > 0
        assert second[source_id]["raw_sha256_unresolved"] == 0
    # A re-fetch of the same body (same hash, later retrieval time) is a new fact and is appended once.
    _edit(sqlite_path, "INSERT INTO raw_files SELECT sha256, source_id, dataset, station_id, request_url,"
                       " request_params_json, http_status, '2026-12-25T00:00:00Z', archive_path, bytes, run_id,"
                       " observations, note FROM raw_files WHERE sha256 = ?", (WIND_SHA,))
    third = _copy(sqlite_path, pg_url, capsys)
    assert third["noaa_coops"]["raw_files_copied"] == 1 and third["noaa_coops"]["raw_files_already_present"] == 2
    fourth = _copy(sqlite_path, pg_url, capsys)
    assert fourth["noaa_coops"]["raw_files_copied"] == 0 and len(_raw_rows(pg_url)) == 4


def _record_again(path, observations: str) -> None:
    """The fetch of the wind file is in the SQLite store once more: same second, `observations` rows stored from it."""
    _edit(path, "INSERT INTO raw_files SELECT sha256, source_id, dataset, station_id, request_url, request_params_json,"
                f" http_status, retrieved_at_utc, archive_path, bytes, run_id, {observations}, note FROM raw_files"
                " WHERE sha256 = ? ORDER BY rowid LIMIT 1", (WIND_SHA,))


def test_fetches_of_one_second_that_stored_different_numbers_of_rows_are_all_copied(sqlite_path, pg_url, capsys):
    """One file, fetched in one second, read for two seasons: the row count is the only difference between the fetches."""
    first = _copy(sqlite_path, pg_url, capsys)["noaa_coops"]["raw_files_copied"]
    _record_again(sqlite_path, "observations + 7")
    _record_again(sqlite_path, "observations")            # the same fetch, recorded twice: still one row
    # PostgreSQL now holds what a copy with the earlier rule left there: one of the two fetches.
    second = _copy(sqlite_path, pg_url, capsys)["noaa_coops"]
    assert (second["raw_files_copied"], second["raw_files_already_present"]) == (1, first + 1)
    counts = [row[10] for row in _raw_rows(pg_url) if row[0] == WIND_SHA]
    assert len(counts) == 2 and abs(counts[0] - counts[1]) == 7
    assert _copy(sqlite_path, pg_url, capsys)["noaa_coops"]["raw_files_copied"] == 0 and len(_raw_rows(pg_url)) == 4


def test_a_first_copy_brings_every_fetch_of_one_second(sqlite_path, pg_url, capsys):
    _record_again(sqlite_path, "observations + 7")
    assert _copy(sqlite_path, pg_url, capsys)["noaa_coops"]["raw_files_copied"] == 3
    assert _copy(sqlite_path, pg_url, capsys)["noaa_coops"]["raw_files_copied"] == 0 and len(_raw_rows(pg_url)) == 4


def test_credentials_in_url_and_params_are_stored_redacted(sqlite_path, pg_url, capsys):
    # SYNTHETIC: an old store row that still holds a key, as if written before redaction existed.
    _edit(sqlite_path, "UPDATE raw_files SET request_url = request_url || ?, request_params_json = ? WHERE sha256 = ?",
          (f"?f=json&api_key={SYNTHETIC_SECRET}&limit=2",
           json.dumps({"f": "json", "api_key": SYNTHETIC_SECRET, "X-Access-Token": SYNTHETIC_SECRET}), USGS_SHA))
    for _ in range(2):                                    # the redacted form is also what makes it idempotent
        report = _copy(sqlite_path, pg_url, capsys)
    assert report["usgs_waterdata"]["raw_files_copied"] == 0 and report["usgs_waterdata"]["raw_files_already_present"] == 1
    rows = _raw_rows(pg_url)
    row, = [r for r in rows if r[0] == USGS_SHA]
    assert "api_key=REDACTED" in row[4] and "limit=2" in row[4]
    assert row[5] == {"f": "json", "api_key": "REDACTED", "X-Access-Token": "REDACTED"}
    assert SYNTHETIC_SECRET not in json.dumps([[str(v) for v in r] for r in rows])
    assert SYNTHETIC_SECRET not in "".join(capsys.readouterr())


def test_absolute_archive_paths_are_not_stored_and_relative_ones_are_kept(sqlite_path, pg_url, capsys, tmp_path):
    lite = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    stored = [r[0] for r in lite.execute("SELECT archive_path FROM raw_files")]
    lite.close()
    assert stored and all(p.startswith("/") for p in stored)          # RawArchive under tmp_path: absolute
    relative = f"data/raw/noaa_coops/wind/2026-12-20/{WIND_SHA}.json"
    _edit(sqlite_path, "UPDATE raw_files SET archive_path = ? WHERE sha256 = ?", (relative, WIND_SHA))
    _edit(sqlite_path, "UPDATE raw_files SET archive_path = '~/data/raw/x.json' WHERE sha256 = ?", (USGS_SHA,))
    report = _copy(sqlite_path, pg_url, capsys)
    assert report["noaa_coops"]["raw_archive_paths_not_stored"] == 1
    assert report["usgs_waterdata"]["raw_archive_paths_not_stored"] == 1
    paths = {row[0]: row[8] for row in _raw_rows(pg_url)}
    assert paths == {WATER_LEVEL_SHA: None, WIND_SHA: relative, USGS_SHA: None}
    assert str(tmp_path) not in json.dumps([[str(v) for v in r] for r in _raw_rows(pg_url)])


def test_missing_and_unusable_raw_file_rows_are_counted_not_fatal(sqlite_path, pg_url, capsys):
    _edit(sqlite_path, "DELETE FROM raw_files WHERE sha256 = ?", (WIND_SHA,))
    _edit(sqlite_path, "UPDATE raw_files SET http_status = 0 WHERE sha256 = ?", (WATER_LEVEL_SHA,))
    coops = _copy(sqlite_path, pg_url, capsys)["noaa_coops"]
    assert coops["status"] == "succeeded" and coops["rows_written"] == 12
    assert (coops["raw_sha256_distinct"], coops["raw_sha256_unresolved"], coops["rows_with_unresolved_raw_sha256"]) == (2, 1, 9)
    assert (coops["raw_files_copied"], coops["raw_files_skipped_invalid"]) == (0, 1)
    assert [r for r in _raw_rows(pg_url) if r[1] == "noaa_coops"] == []


def test_raw_files_follow_the_observation_selection(sqlite_path, pg_url, capsys):
    report = _copy(sqlite_path, pg_url, capsys, "--source", "noaa_coops", "--variable", "water_level")
    assert report["noaa_coops"]["raw_files_copied"] == 1
    assert [r[0] for r in _raw_rows(pg_url)] == [WATER_LEVEL_SHA]
    report = _copy(sqlite_path, pg_url, capsys, "--source", "noaa_coops", "--start", "2020-01-01", "--end", "2020-01-02")
    assert report["noaa_coops"]["raw_files_copied"] == 0 and len(_raw_rows(pg_url)) == 1


def test_copy_runs_are_recorded_with_mode_sqlite_copy_not_backfill(sqlite_path, pg_url, capsys):
    """M-3: a copy is told apart from a provider backfill by ``ingest_run.mode`` (migration 0006)."""
    first = _copy(sqlite_path, pg_url, capsys)
    second = _copy(sqlite_path, pg_url, capsys)
    assert cli.SQLITE_COPY_MODE == "sqlite_copy"
    with PgStore(pg_url) as store:
        runs = store.db.execute(
            "SELECT run_id, source_id, mode, status, requests, observations, data_origin FROM cei.ingest_run "
            "ORDER BY started_at_utc, source_id").fetchall()
        check = store.db.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ingest_run_mode_check' "
            "AND conrelid = 'cei.ingest_run'::regclass").fetchone()[0]
        # A provider fetch still records its own mode beside the copies.
        backfill = store.start_run("noaa_coops", "backfill", DAY, DAY)
        store.finish_run(backfill, "succeeded", 1, 0)
        modes = dict(store.db.execute("SELECT mode, count(*) FROM cei.ingest_run GROUP BY mode").fetchall())
    assert len(runs) == 4                                   # two sources, copied twice
    assert {r[0] for r in runs} == {r["run_id"] for r in (*first.values(), *second.values())}
    assert {r[2] for r in runs} == {"sqlite_copy"} and {r[3] for r in runs} == {"succeeded"}
    assert all(r[4] == 0 for r in runs)                     # no provider request is made by a copy
    by_run = {r[0]: r for r in runs}
    for report in (*first.values(), *second.values()):
        assert by_run[report["run_id"]][5] == report["rows_written"]
        assert by_run[report["run_id"]][6] == "real"
    assert all(r["rows_written"] > 0 for r in first.values())
    assert all(r["rows_written"] == 0 for r in second.values())          # recorded, although nothing was new
    assert "'sqlite_copy'" in check and "'backfill'" in check
    assert modes == {"sqlite_copy": 4, "backfill": 1}
