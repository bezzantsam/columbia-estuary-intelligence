"""PgStore: the existing parsers and fixtures through ``run_source`` into PostgreSQL.

Offline. Provider responses are the captured fixtures in ``tests/ingest/fixtures``. Anything
this file makes up (the tiny source, its values, stub pages, secrets) is SYNTHETIC and is
written through a store labeled ``data_origin='synthetic'`` or carries a ``SYNTHETIC`` name.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import date
import hashlib
import json
import os
import subprocess
import sys

import pytest
import requests

from estuary_intelligence.ingest.core import (
    KEY_COLUMNS, OBSERVATION_COLUMNS, Fetcher, Observation, ParseResult, RawPayload, Request,
    SourceUnavailable, Station, Store, run_source, update_window)
from estuary_intelligence.ingest.sources.noaa_coops import NoaaCoops
from estuary_intelligence.ingest.sources.usgs_waterdata import UsgsWaterData
from estuary_intelligence.pg import DATABASE_URL_ENV
from estuary_intelligence.pg import cli
from estuary_intelligence.pg.store import PgStore, PgStoreError, connect, iso_z, redact_text

from ingest.conftest import FakeResponse, FakeSession, fixture_bytes

from .conftest import counts

DAY = date(2026, 11, 1)
# SYNTHETIC stub: an empty last page so the USGS cursor in the captured first page ends. No values.
USGS_EMPTY_LAST_PAGE = b'{"type": "FeatureCollection", "features": [], "links": []}'
SYNTHETIC_SECRET = "SYNTHETIC-NOT-A-KEY-0123456789"

WATER_LEVEL = {("9439040", "water_level"): [("water_level", "v")]}
WIND = {("9439040", "wind"): [("wind_speed", "s"), ("wind_direction", "d"), ("wind_gust", "g")]}
PREDICTIONS = {("9439040", "predictions"): [("water_level_predicted", "v")]}


def _coops(series):
    return NoaaCoops(dict(series))


def _usgs_continuous():
    return UsgsWaterData([("continuous", "USGS-14246900", "00060", None)])


def _usgs_daily():
    return UsgsWaterData([("daily", "USGS-14105700", "00060", "00003")])


def _session(case: str) -> FakeSession:
    routes = {
        "water_level": [("product=water_level", FakeResponse(fixture_bytes("coops_water_level_9439040_20261101.json")))],
        "wind": [("product=wind", FakeResponse(fixture_bytes("coops_wind_9439040_20261101.json")))],
        "predictions": [("product=predictions", FakeResponse(fixture_bytes("coops_predictions_9439040_20261101.json")))],
        "usgs_continuous": [("cursor=", FakeResponse(USGS_EMPTY_LAST_PAGE)),
                            ("continuous/items", FakeResponse(fixture_bytes("usgs_continuous_14246900_00060_page1.json")))],
        "usgs_daily": [("daily/items", FakeResponse(fixture_bytes("usgs_daily_14105700_00060.json")))],
    }
    return FakeSession(routes[case])


CASES = {
    "water_level": lambda: _coops(WATER_LEVEL),
    "wind": lambda: _coops(WIND),
    "predictions": lambda: _coops(PREDICTIONS),
    "usgs_continuous": _usgs_continuous,
    "usgs_daily": _usgs_daily,
}


def _run(case: str, store, start: date = DAY, end: date = DAY, **kwargs):
    return run_source(CASES[case](), start, end, store, Fetcher(None, session=_session(case)), **kwargs)


def _pg_rows(conn) -> list[tuple]:
    """Observation rows in column order of ``Observation``, timestamps as the SQLite text form."""
    rows = conn.execute(f"SELECT {', '.join(OBSERVATION_COLUMNS)} FROM cei.observation "
                        f"ORDER BY {', '.join(KEY_COLUMNS)}").fetchall()
    conn.rollback()
    index = OBSERVATION_COLUMNS.index("timestamp_utc")
    return [tuple(iso_z(v) if i == index else v for i, v in enumerate(row)) for row in rows]


def _sqlite_rows(store: Store) -> list[tuple]:
    return store.db.execute(f"SELECT {', '.join(OBSERVATION_COLUMNS)} FROM observations "
                            f"ORDER BY {', '.join(KEY_COLUMNS)}").fetchall()


# --- FR-11: parsers unchanged, same result as the SQLite store ----------------

@pytest.mark.parametrize("case", sorted(CASES))
def test_fixture_run_stores_the_same_rows_as_the_sqlite_store(case, pg_store, tmp_path):
    sqlite_store = Store(tmp_path / "cei.sqlite")
    try:
        expected_report = _run(case, sqlite_store)
        expected = _sqlite_rows(sqlite_store)
    finally:
        sqlite_store.close()
    report = _run(case, pg_store)
    stored = _pg_rows(pg_store.db)
    assert len(expected) > 0
    assert report.status == "succeeded"
    assert (report.observations, report.requests) == (expected_report.observations, expected_report.requests)
    assert len(stored) == len(expected) == report.observations
    assert stored == expected          # every column, value for value


def test_rows_carry_units_original_values_run_and_raw_hash(pg_store):
    _run("usgs_continuous", pg_store)
    rows = pg_store.db.execute(
        "SELECT o.value, o.unit, o.original_value, o.original_unit, o.quality_flag, o.raw_sha256,"
        " o.data_origin, r.status, r.mode, r.source_id, r.schema_version, o.ingested_at_utc >= r.started_at_utc"
        " FROM cei.observation o JOIN cei.ingest_run r USING (run_id)").fetchall()
    assert rows
    first_page = hashlib.sha256(fixture_bytes("usgs_continuous_14246900_00060_page1.json")).hexdigest()
    for value, unit, original, original_unit, flag, sha, origin, status, mode, source, version, ordered in rows:
        assert unit == "m3/s" and original_unit == "ft^3/s"
        assert value == pytest.approx(float(original) * 0.028316846592)
        assert flag and sha == first_page and origin == "real"
        assert (status, mode, source, version, ordered) == ("succeeded", "backfill", "usgs_waterdata", "1.3", True)


def test_raw_file_lineage_and_redacted_request(pg_store, monkeypatch):
    monkeypatch.setenv("USGS_API_KEY", SYNTHETIC_SECRET)
    _run("usgs_continuous", pg_store)
    rows = pg_store.db.execute(
        "SELECT sha256, source_id, dataset, station_id, request_url, request_params, http_status,"
        " retrieved_at_utc, bytes, observations FROM cei.raw_file ORDER BY raw_file_id").fetchall()
    body = fixture_bytes("usgs_continuous_14246900_00060_page1.json")
    assert len(rows) == 2                                   # captured page + the empty stub page
    sha, source, dataset, station, url, params, status, retrieved, size, n = rows[0]
    assert sha == hashlib.sha256(body).hexdigest() and size == len(body) and n == 2
    assert (source, dataset, station, status) == ("usgs_waterdata", "continuous", "USGS-14246900", 200)
    assert retrieved.utcoffset().total_seconds() == 0
    assert params["api_key"] == "REDACTED" and params["monitoring_location_id"] == "USGS-14246900"
    assert rows[1][5] is None and rows[1][9] == 0           # cursor page: no params, no rows
    everything = json.dumps([[str(v) for v in row] for row in rows])
    assert SYNTHETIC_SECRET not in everything


def test_a_request_is_stored_without_any_kind_of_key(pg_store):
    """The API shows what is stored (/raw-files), so a source that sends its key under another name must be safe too."""
    run_id = pg_store.start_run("usgs_waterdata", "backfill", date(2026, 7, 1), date(2026, 7, 2))
    names = ("api_key", "access_token", "client_secret", "X-Amz-Signature")
    url = f"https://user:{SYNTHETIC_SECRET}@x.test/a?" + "&".join(f"{name}={SYNTHETIC_SECRET}" for name in names) + "&station=1"
    request = Request(url, dict({name: SYNTHETIC_SECRET for name in names}, station="1"), "continuous")
    payload = RawPayload(request=request, content=b"{}", status=200, content_type="application/json", final_url=url,
                         sha256=hashlib.sha256(b"{}").hexdigest(), retrieved_at_utc="2026-07-02T00:00:00Z")
    pg_store.record_raw(payload, "usgs_waterdata", run_id, 0, None)
    stored_url, params = pg_store.db.execute("SELECT request_url, request_params FROM cei.raw_file").fetchone()
    assert SYNTHETIC_SECRET not in stored_url and "station=1" in stored_url
    assert params == dict({name: "REDACTED" for name in names}, station="1")


# --- FR-12 / NFR-01: idempotent, latest write wins -----------------------------

def test_second_run_adds_no_rows_and_changes_no_values(pg_store):
    for case in ("water_level", "wind", "predictions", "usgs_continuous"):
        _run(case, pg_store)
    before_rows, before_stations = _pg_rows(pg_store.db), _stations(pg_store.db)
    before = counts(pg_store.db, "observation", "station", "ingest_run", "raw_file")
    for case in ("water_level", "wind", "predictions", "usgs_continuous"):
        _run(case, pg_store)
    after = counts(pg_store.db, "observation", "station", "ingest_run", "raw_file")
    assert _pg_rows(pg_store.db) == before_rows and _stations(pg_store.db) == before_stations
    assert after["observation"] == before["observation"] and after["station"] == before["station"] == 2
    assert after["ingest_run"] == 2 * before["ingest_run"]       # lineage appends
    assert after["raw_file"] == 2 * before["raw_file"]
    runs = pg_store.db.execute("SELECT count(DISTINCT run_id) FROM cei.observation").fetchone()[0]
    assert runs == 4                                              # rows now point at the second runs


def _stations(conn):
    rows = conn.execute("SELECT source_id, station_id, name, latitude, longitude, horizontal_datum, extra,"
                        " metadata_status, data_origin FROM cei.station ORDER BY 1, 2").fetchall()
    conn.rollback()
    return rows


class SyntheticTinySource:
    """SYNTHETIC source for store behavior only; its values are made up."""
    source_id = "SYNTHETIC_TINY"
    title = "SYNTHETIC test source"
    max_chunk_days = 30
    update_overlap_days = 1

    def __init__(self, pages: list[list[tuple]], variable: str = "water_level", unit: str = "m",
                 fail_on_page: int | None = None, stations: bool = False):
        self.pages, self.variable, self.unit = pages, variable, unit
        self.fail_on_page, self.stations = fail_on_page, stations

    def plan(self, start, end, fetch):
        return [Request("https://example.test/tiny", {"page": i, "api_key": SYNTHETIC_SECRET}, "ds",
                        "SYNTHETIC_S1") for i in range(len(self.pages))]

    def parse(self, payload):
        page = json.loads(payload.content)["page"]
        if page == self.fail_on_page:
            raise ValueError(f"SYNTHETIC parse failure on page {page}")
        rows = [Observation(self.source_id, "ds", "SYNTHETIC_S1", stamp, "instant_utc", self.variable,
                            "instantaneous", value, self.unit, None if value is None else str(value),
                            self.unit, quality_flag="SYNTHETIC", raw_sha256=payload.sha256)
                for stamp, value in self.pages[page]]
        stations = [Station(self.source_id, "SYNTHETIC_S1", "SYNTHETIC station", 46.2, -123.8)] if self.stations else []
        return ParseResult(rows, stations)


def _tiny_fetcher(n_pages: int) -> Fetcher:
    session = FakeSession([(f"page={i}&", FakeResponse(json.dumps({"page": i}).encode())) for i in range(n_pages)])
    return Fetcher(None, session=session, sleep=lambda s: None)


def _tiny_run(store, pages, **kwargs):
    source = SyntheticTinySource(pages, **kwargs)
    return run_source(source, date(2026, 1, 1), date(2026, 1, 4), store, _tiny_fetcher(len(pages)))


@pytest.fixture
def synthetic_store(pg_url):
    store = PgStore(pg_url, data_origin="synthetic")
    yield store
    store.close()


def _tiny_values(conn):
    rows = conn.execute("SELECT timestamp_utc, value, original_value, run_id FROM cei.observation "
                        "WHERE source_id = 'SYNTHETIC_TINY' ORDER BY 1").fetchall()
    conn.rollback()
    return [(iso_z(t), v, o, r) for t, v, o, r in rows]


def test_latest_write_wins_including_a_later_null(synthetic_store):
    _tiny_run(synthetic_store, [[("2026-01-01T00:00:00Z", 1.0), ("2026-01-03T00:00:00Z", 2.0)]])
    first = _tiny_values(synthetic_store.db)
    # The provider revises one value and withdraws the other (NULL). Both replace the stored rows.
    _tiny_run(synthetic_store, [[("2026-01-01T00:00:00Z", 1.5), ("2026-01-03T00:00:00Z", None)]])
    second = _tiny_values(synthetic_store.db)
    assert [(t, v, o) for t, v, o, _ in first] == [("2026-01-01T00:00:00Z", 1.0, "1.0"),
                                                    ("2026-01-03T00:00:00Z", 2.0, "2.0")]
    assert [(t, v, o) for t, v, o, _ in second] == [("2026-01-01T00:00:00Z", 1.5, "1.5"),
                                                     ("2026-01-03T00:00:00Z", None, None)]
    assert {r for *_, r in first}.isdisjoint({r for *_, r in second})    # run_id follows the latest write
    flag = synthetic_store.db.execute(
        "SELECT screen_flag FROM cei.observations_screened WHERE value IS NULL").fetchone()[0]
    assert flag == "null_value"


def test_duplicate_keys_inside_one_batch_keep_the_last(synthetic_store):
    # The same instant written three ways; the last occurrence must be the stored one.
    pages = [[("2026-01-01T00:00:00Z", 1.0), ("2026-01-02T00:00:00Z", 5.0),
              ("2026-01-01T00:00:00+00:00", 2.0), ("2025-12-31T16:00:00-08:00", 3.0)]]
    report = _tiny_run(synthetic_store, pages)
    assert report.observations == 4                       # rows parsed, as the SQLite store counts them
    assert [(t, v) for t, v, *_ in _tiny_values(synthetic_store.db)] == [
        ("2026-01-01T00:00:00Z", 3.0), ("2026-01-02T00:00:00Z", 5.0)]


def test_timestamp_without_a_time_zone_is_refused_and_nothing_is_stored(synthetic_store):
    with pytest.raises(ValueError, match="no time zone"):
        _tiny_run(synthetic_store, [[("2026-01-01T00:00:00", 1.0)]])
    assert counts(synthetic_store.db, "observation")["observation"] == 0
    status, error = synthetic_store.db.execute("SELECT status, error FROM cei.ingest_run").fetchone()
    assert status == "failed" and "no time zone" in error


def test_data_origin_is_stamped_on_run_station_and_observations(synthetic_store):
    _tiny_run(synthetic_store, [[("2026-01-01T00:00:00Z", 1.0)]], stations=True)
    db = synthetic_store.db
    assert db.execute("SELECT DISTINCT data_origin FROM cei.observation").fetchall() == [("synthetic",)]
    assert db.execute("SELECT data_origin, metadata_status FROM cei.station").fetchall() == [("synthetic", "provider")]
    assert db.execute("SELECT data_origin FROM cei.ingest_run").fetchall() == [("synthetic",)]
    assert db.execute("SELECT data_origin FROM cei.source WHERE source_id = 'SYNTHETIC_TINY'").fetchall() == [("synthetic",)]
    with pytest.raises(ValueError):
        PgStore("postgresql://unused.invalid/x", data_origin="simulated")


# --- foreign-key traps (DATA_MODEL.md 5.2) -------------------------------------

def _observation(station="9439040", stamp="2026-11-01T00:00:00Z", value=1.0):
    return Observation("noaa_coops", "water_level", station, stamp, "instant_utc", "water_level",
                       "instantaneous", value, "m", str(value), "m")


def test_observations_before_stations_commit_and_metadata_replaces_the_placeholder(pg_store):
    run_id = pg_store.start_run("noaa_coops", "backfill", DAY, DAY)
    assert pg_store.upsert_observations([_observation()], run_id) == 1      # same order as run_source
    assert _stations(pg_store.db)[0][7] == "placeholder"
    pg_store.upsert_stations([Station("noaa_coops", "9439040", "Astoria", 46.2073, -123.7683)])
    pg_store.commit()
    (_, _, name, lat, lon, datum, extra, status, origin), = _stations(pg_store.db)
    assert (name, lat, lon, datum, extra, status, origin) == ("Astoria", 46.2073, -123.7683, "WGS84", {}, "provider", "real")


def test_predictions_without_station_metadata_get_a_placeholder_station(pg_store):
    report = _run("predictions", pg_store)
    assert report.status == "succeeded" and report.observations == 3
    (_, station_id, name, lat, lon, _, _, status, _), = _stations(pg_store.db)
    assert (station_id, name, lat, lon, status) == ("9439040", None, None, None, "placeholder")
    # Real metadata arrives later with the water-level response and overwrites the placeholder.
    _run("water_level", pg_store)
    (_, _, name, lat, lon, _, _, status, _), = _stations(pg_store.db)
    assert status == "provider" and name and lat == pytest.approx(46.2073, abs=0.01) and lon < 0
    assert counts(pg_store.db, "observation")["observation"] == 6       # predictions still reference it


def test_stations_are_updated_in_place_never_deleted(pg_store):
    _run("water_level", pg_store)
    pg_store.upsert_stations([Station("noaa_coops", "9439040", "SYNTHETIC renamed", 46.0, -123.0, extra={"k": 1})])
    pg_store.upsert_stations([])                         # nothing to do, nothing removed
    pg_store.commit()
    (_, _, name, _, _, _, extra, status, _), = _stations(pg_store.db)
    assert (name, extra, status) == ("SYNTHETIC renamed", {"k": 1}, "provider")
    assert counts(pg_store.db, "observation")["observation"] == 3


# --- FR-18 / NFR-03: failures -------------------------------------------------

def test_failing_parse_leaves_no_partial_rows_and_a_failed_run(synthetic_store):
    pages = [[("2026-01-01T00:00:00Z", 1.0)], [("2026-01-02T00:00:00Z", 2.0)]]
    with pytest.raises(ValueError, match="SYNTHETIC parse failure"):
        _tiny_run(synthetic_store, pages, fail_on_page=1, stations=True)
    left = counts(synthetic_store.db, "observation", "station", "raw_file", "ingest_run")
    assert left == {"observation": 0, "station": 0, "raw_file": 0, "ingest_run": 1}
    status, finished, requests_made, n, error = synthetic_store.db.execute(
        "SELECT status, finished_at_utc IS NOT NULL, requests, observations, error FROM cei.ingest_run").fetchone()
    assert (status, finished, requests_made) == ("failed", True, 2)
    assert error == "ValueError: SYNTHETIC parse failure on page 1"
    # The store is usable afterwards and the same window can be re-run.
    assert _tiny_run(synthetic_store, pages).status == "succeeded"
    assert counts(synthetic_store.db, "observation")["observation"] == 2


def test_database_refusal_fails_the_run_and_stores_nothing(synthetic_store):
    import psycopg
    with pytest.raises(psycopg.errors.ForeignKeyViolation):     # variable not in cei.variable
        _tiny_run(synthetic_store, [[("2026-01-01T00:00:00Z", 1.0)]], variable="synthetic_unknown_variable")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):     # known variable, non-canonical unit
        _tiny_run(synthetic_store, [[("2026-01-01T00:00:00Z", 1.0)]], unit="ft")
    assert counts(synthetic_store.db, "observation", "station") == {"observation": 0, "station": 0}
    assert synthetic_store.db.execute("SELECT status FROM cei.ingest_run").fetchall() == [("failed",), ("failed",)]


class _FailingSession:
    """Raises the way ``requests`` does: the message carries the full URL with its query string."""

    def get(self, url, params=None, timeout=None, headers=None):
        from urllib.parse import urlencode
        raise requests.ConnectionError(
            f"HTTPSConnectionPool(host='api.waterdata.usgs.gov', port=443): Max retries exceeded with url: "
            f"{url}?{urlencode(params)} (Caused by SYNTHETIC failure)")


def test_api_key_never_reaches_ingest_run_error(pg_store, monkeypatch):
    monkeypatch.setenv("USGS_API_KEY", SYNTHETIC_SECRET)
    fetcher = Fetcher(None, session=_FailingSession(), retries=0, sleep=lambda s: None)
    with pytest.raises(SourceUnavailable) as raised:
        run_source(_usgs_continuous(), DAY, DAY, pg_store, fetcher)
    assert SYNTHETIC_SECRET not in str(raised.value)      # Fetcher.get redacts first; the store redacts again below
    status, error = pg_store.db.execute("SELECT status, error FROM cei.ingest_run").fetchone()
    assert status == "failed" and error.startswith("SourceUnavailable:")
    assert SYNTHETIC_SECRET not in error and "api_key=REDACTED" in error
    assert "monitoring_location_id=USGS-14246900" in error          # the useful part is kept
    assert counts(pg_store.db, "observation", "raw_file") == {"observation": 0, "raw_file": 0}


def test_http_error_is_recorded_as_a_failed_run(pg_store):
    session = FakeSession([("", FakeResponse(b"SYNTHETIC bad request", 400))])
    with pytest.raises(SourceUnavailable):
        run_source(_coops(WATER_LEVEL), DAY, DAY, pg_store, Fetcher(None, session=session, sleep=lambda s: None))
    status, error = pg_store.db.execute("SELECT status, error FROM cei.ingest_run").fetchone()
    assert status == "failed" and "HTTP 400" in error


@pytest.mark.parametrize("text, absent, present", [
    (f"HTTP 403 from https://x.test/a?station=1&api_key={SYNTHETIC_SECRET}: b'no'", SYNTHETIC_SECRET, "api_key=REDACTED"),
    (f"url: /items?f=json&API_KEY={SYNTHETIC_SECRET}&limit=2 (Caused by X)", SYNTHETIC_SECRET, "limit=2"),
    (f"GET https://x.test/a?token={SYNTHETIC_SECRET}.", SYNTHETIC_SECRET, "token=REDACTED."),
    (f"connection to postgresql://someone:{SYNTHETIC_SECRET}@db.test:5432/cei failed", SYNTHETIC_SECRET, "db.test"),
    (f"signed https://x.test/d?X-Amz-Signature={SYNTHETIC_SECRET}&part=1", SYNTHETIC_SECRET, "part=1"),
])
def test_redact_text_removes_credentials_and_keeps_the_rest(text, absent, present):
    cleaned = redact_text(text)
    assert absent not in cleaned and present in cleaned
    assert redact_text(None) is None
    assert redact_text("KeyError: 'value' (primary key violated)") == "KeyError: 'value' (primary key violated)"


def test_missing_database_url_names_the_variable(monkeypatch):
    monkeypatch.delenv(DATABASE_URL_ENV, raising=False)
    with pytest.raises(PgStoreError) as raised:
        PgStore()
    assert DATABASE_URL_ENV in str(raised.value)
    assert cli.main(["load-scenes"]) == 2                 # the CLI reports it and exits non-zero


def test_wrong_database_url_names_the_variable_and_leaks_nothing(monkeypatch, capsys):
    pytest.importorskip("psycopg")
    bad = f"postgresql://synthetic_user:{SYNTHETIC_SECRET}@127.0.0.1:1/synthetic_db?connect_timeout=2"
    for url in (bad, f"not-a-url://{SYNTHETIC_SECRET}"):
        monkeypatch.setenv(DATABASE_URL_ENV, url)
        with pytest.raises(PgStoreError) as raised:
            PgStore()
        message = str(raised.value)
        assert DATABASE_URL_ENV in message
        assert raised.value.__cause__ is None and raised.value.__suppress_context__
        for fragment in (SYNTHETIC_SECRET, "synthetic_user", "synthetic_db", url):
            assert fragment not in message
    assert cli.main(["load-scenes"]) == 2
    printed = "".join(capsys.readouterr())
    assert DATABASE_URL_ENV in printed and SYNTHETIC_SECRET not in printed and "synthetic_user" not in printed


# --- session and lineage details ----------------------------------------------

def test_session_is_utc_and_stays_utc_after_a_rollback(pg_store):
    assert pg_store.db.execute("SHOW TIME ZONE").fetchone()[0] == "UTC"
    pg_store.db.rollback()
    assert pg_store.db.execute("SHOW TIME ZONE").fetchone()[0] == "UTC"
    conn = connect(None, environ={DATABASE_URL_ENV: pg_store.db.info.dsn})
    try:
        assert PgStore(conn=conn).db.execute("SHOW TIME ZONE").fetchone()[0] == "UTC"
    finally:
        conn.close()


def test_start_and_finish_run_record_the_whole_lifecycle(pg_store):
    run_id = pg_store.start_run("noaa_coops", "update", date(2026, 11, 1), date(2026, 11, 3))
    row = pg_store.db.execute("SELECT source_id, mode, window_start, window_end, status, finished_at_utc,"
                              " schema_version, data_origin FROM cei.ingest_run WHERE run_id = %s", (run_id,)).fetchone()
    assert row == ("noaa_coops", "update", date(2026, 11, 1), date(2026, 11, 3), "running", None, "1.3", "real")
    pg_store.db.rollback()                                # the run row was committed by start_run
    pg_store.finish_run(run_id, "succeeded", 7, 42)
    status, ordered, requests_made, n, error = pg_store.db.execute(
        "SELECT status, finished_at_utc >= started_at_utc, requests, observations, error "
        "FROM cei.ingest_run WHERE run_id = %s", (run_id,)).fetchone()
    assert (status, ordered, requests_made, n, error) == ("succeeded", True, 7, 42, None)


def test_latest_timestamp_and_update_window_match_the_sqlite_contract(pg_store):
    source = _coops(WATER_LEVEL)
    assert pg_store.latest_timestamp("noaa_coops") is None
    with pytest.raises(LookupError):
        update_window(pg_store, source)
    _run("water_level", pg_store)
    _run("predictions", pg_store)
    latest = pg_store.latest_timestamp("noaa_coops", "water_level")
    assert latest == max(row[OBSERVATION_COLUMNS.index("timestamp_utc")] for row in _pg_rows(pg_store.db)
                         if row[OBSERVATION_COLUMNS.index("dataset")] == "water_level")
    assert latest.endswith("Z") and latest.startswith("2026-11-01T")
    assert update_window(pg_store, source, today=date(2026, 11, 10)) == (date(2026, 10, 29), date(2026, 11, 10))


# --- CLI: ingest (offline) and copy-sqlite -------------------------------------

def test_cli_ingest_function_runs_a_registered_source_offline(pg_url):
    fetcher = Fetcher(None, session=_session("water_level"))
    report = cli.ingest("noaa_coops", DAY, DAY, database_url=pg_url, fetcher=fetcher, source=_coops(WATER_LEVEL))
    assert asdict(report)["status"] == "succeeded" and report.observations == 3
    with PgStore(pg_url) as store:
        assert counts(store.db, "observation", "ingest_run") == {"observation": 3, "ingest_run": 1}
    with pytest.raises(ValueError, match="--start and --end"):
        cli.ingest("noaa_coops", None, None, database_url=pg_url, fetcher=fetcher, source=_coops(WATER_LEVEL))
    update = cli.ingest("noaa_coops", None, None, mode="update", database_url=pg_url,
                        fetcher=Fetcher(None, session=_session("water_level")), source=_coops(WATER_LEVEL))
    assert update.mode == "update" and update.status == "succeeded"


def test_cli_lists_commands_and_refuses_unknown_ones(capsys):
    assert cli.main([]) == 2 and cli.main(["--help"]) == 0
    assert cli.main(["no-such-command"]) == 2
    out = "".join(capsys.readouterr())
    for name in ("migrate", "load-scenes", "ingest", "copy-sqlite"):
        assert name in out


def _sqlite_store_with_fixtures(path) -> tuple[int, int]:
    """A small SQLite store built with the existing Store class: captured fixtures plus two
    SYNTHETIC rows PostgreSQL cannot hold. Returns (good rows, stations)."""
    store = Store(path)
    try:
        for case in ("water_level", "wind", "usgs_continuous", "usgs_daily"):
            _run(case, store)
        good = store.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        run_id = store.start_run("noaa_coops", "backfill", DAY, DAY)
        store.upsert_observations([
            Observation("noaa_coops", "SYNTHETIC", "9439040", "2026-11-01T00:00:00Z", "instant_utc",
                        "synthetic_unknown_variable", "instantaneous", 1.0, "m", "1.0", "m",
                        quality_flag="SYNTHETIC"),
            Observation("noaa_coops", "SYNTHETIC", "9439040", "2026-11-01T00:06:00Z", "instant_utc",
                        "water_level", "instantaneous", 3.0, "ft", "3.0", "ft", quality_flag="SYNTHETIC"),
            Observation("noaa_coops", "SYNTHETIC", "9439040", "2026-11-01T00:12:00Z", "synthetic_basis",
                        "water_level", "instantaneous", 1.0, "m", "1.0", "m", quality_flag="SYNTHETIC"),
        ], run_id)
        store.finish_run(run_id, "succeeded", 0, 3)
        stations = store.db.execute("SELECT COUNT(*) FROM stations").fetchone()[0]
        return good, stations
    finally:
        store.close()


def test_copy_sqlite_copies_reports_what_it_cannot_hold_and_is_idempotent(pg_url, tmp_path, capsys):
    path = tmp_path / "cei.sqlite"
    good, stations = _sqlite_store_with_fixtures(path)
    sqlite_store = Store(path)        # opening with Store may write, so read before hashing
    try:
        expected = [r for r in _sqlite_rows(sqlite_store) if r[OBSERVATION_COLUMNS.index("dataset")] != "SYNTHETIC"]
    finally:
        sqlite_store.close()
    assert len(expected) == good
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    args = ["copy-sqlite", "--sqlite", str(path), "--database-url", pg_url, "--batch-size", "4", "--quiet"]

    assert cli.main(args) == 0
    first = {r["source_id"]: r for r in json.loads(capsys.readouterr().out)}
    assert set(first) == {"noaa_coops", "usgs_waterdata"}
    assert sum(r["rows_written"] for r in first.values()) == good == sum(r["rows_new"] for r in first.values())
    assert sum(r["stations_copied"] for r in first.values()) == stations
    coops = first["noaa_coops"]
    assert coops["status"] == "succeeded" and coops["rows_read"] == coops["rows_written"] + 3
    assert coops["unknown_vocabulary"] == {"synthetic_unknown_variable [m]": 1, "water_level [ft]": 1}
    assert coops["invalid"] == {"unknown time_basis 'synthetic_basis'": 1}

    with PgStore(pg_url) as store:
        assert _pg_rows(store.db) == expected
        modes = store.db.execute("SELECT DISTINCT mode, status FROM cei.ingest_run").fetchall()
        assert modes == [(cli.SQLITE_COPY_MODE, "succeeded")] == [("sqlite_copy", "succeeded")]
        assert store.db.execute("SELECT count(*) FROM cei.station WHERE metadata_status = 'provider'").fetchone()[0] == stations

        assert cli.main(args) == 0                        # again: nothing new, so nothing is written
        second = {r["source_id"]: r for r in json.loads(capsys.readouterr().out)}
        assert all(r["rows_new"] == r["rows_written"] == 0 for r in second.values())
        # Only the run with refused rows is read again, and it is reported as before.
        assert second["usgs_waterdata"]["rows_read"] == 0 and second["noaa_coops"]["rows_read"] == 3
        for name in ("unknown_vocabulary", "invalid", "rows_skipped_unknown_vocabulary", "rows_skipped_invalid"):
            assert second["noaa_coops"][name] == coops[name]
        assert _pg_rows(store.db) == expected
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest       # the SQLite file is untouched


def test_copy_sqlite_window_source_and_variable_filters(pg_url, tmp_path, capsys):
    path = tmp_path / "cei.sqlite"
    _sqlite_store_with_fixtures(path)
    base = ["copy-sqlite", "--sqlite", str(path), "--database-url", pg_url, "--quiet"]
    assert cli.main(base + ["--source", "noaa_coops", "--variable", "wind_speed",
                            "--start", "2026-11-01", "--end", "2026-11-01"]) == 0
    report, = json.loads(capsys.readouterr().out)
    assert report["rows_written"] == 3 and report["window_start"] == report["window_end"] == "2026-11-01"
    assert cli.main(base + ["--source", "noaa_coops", "--start", "2020-01-01", "--end", "2020-01-02"]) == 0
    empty, = json.loads(capsys.readouterr().out)
    assert empty["status"] == "skipped" and empty["run_id"] is None and empty["rows_written"] == 0
    with PgStore(pg_url) as store:
        assert store.db.execute("SELECT DISTINCT variable FROM cei.observation").fetchall() == [("wind_speed",)]
        assert counts(store.db, "ingest_run")["ingest_run"] == 1
    assert cli.main(base[:1] + ["--sqlite", str(tmp_path / "missing.sqlite"), "--database-url", pg_url]) == 2


# --- packaging -----------------------------------------------------------------

def test_package_imports_without_psycopg_installed():
    """The pg extra is optional: importing the package and the pg modules must not need psycopg."""
    code = ("import sys; sys.modules['psycopg'] = None\n"
            "import estuary_intelligence, estuary_intelligence.ingest.cli\n"
            "import estuary_intelligence.pg.store, estuary_intelligence.pg.scenes, estuary_intelligence.pg.cli\n"
            "from estuary_intelligence.pg.store import PgStore, PgStoreError\n"
            "try:\n    PgStore('postgresql://unused.invalid/x')\n"
            "except PgStoreError as exc:\n    assert 'psycopg is not installed' in str(exc); print('ok')\n")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          env={**os.environ, DATABASE_URL_ENV: ""})
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr
