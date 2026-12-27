from datetime import date, datetime, timezone
import json

import pytest

from estuary_intelligence.ingest.core import (
    OBSERVATION_COLUMNS, Fetcher, Observation, ParseResult, RawArchive, Request, SourceUnavailable,
    chunk_windows, iso_utc, parse_number, run_source, update_window)
from estuary_intelligence.ingest.units import to_canonical

from .conftest import FakeResponse, FakeSession


def test_chunk_windows_are_inclusive_and_contiguous():
    w = chunk_windows(date(2024, 1, 1), date(2024, 3, 1), 30)
    assert w[0] == (date(2024, 1, 1), date(2024, 1, 30))
    assert w[-1][1] == date(2024, 3, 1)
    for (a, b), (c, _) in zip(w, w[1:]):
        assert (c - b).days == 1
    with pytest.raises(ValueError):
        chunk_windows(date(2024, 2, 1), date(2024, 1, 1), 30)


def test_iso_utc_rejects_naive_and_normalizes_offsets():
    from datetime import timedelta
    aware = datetime(2026, 7, 1, 1, 0, tzinfo=timezone(timedelta(hours=-7)))
    assert iso_utc(aware) == "2026-07-01T08:00:00Z"
    with pytest.raises(ValueError):
        iso_utc(datetime(2026, 7, 1))


def test_parse_number_preserves_missing_as_none():
    assert parse_number("1.5") == 1.5
    for blank in (None, "", "MM", "NaN", " "):
        assert parse_number(blank) is None
    assert parse_number("999.0", missing=("999.0",)) is None


def test_unit_conversion_is_exact_and_refuses_unknown_units():
    v, u = to_canonical("discharge", 100000.0, "ft^3/s")
    assert u == "m3/s" and v == pytest.approx(2831.6846592)
    assert to_canonical("gage_height", 10.0, "ft") == (pytest.approx(3.048), "m")
    assert to_canonical("turbidity", 3.0, "_FNU") == (3.0, "FNU")
    with pytest.raises(ValueError):
        to_canonical("discharge", 1.0, "acre-ft/day")
    with pytest.raises(KeyError):
        to_canonical("made_up_variable", 1.0, "m")


def test_fetcher_retries_transient_errors_then_archives_raw(tmp_path):
    req = Request("https://example.test/data", {"a": 1}, "ds", "st")
    session = FakeSession([])
    responses = [FakeResponse(b"busy", 503), FakeResponse(b'{"ok": true}', 200)]
    session.get = lambda url, params=None, timeout=None, headers=None: responses.pop(0)
    sleeps = []
    payload = Fetcher(RawArchive(tmp_path, "src"), session=session, sleep=sleeps.append).get(req)
    assert payload.content == b'{"ok": true}' and len(sleeps) == 1
    folder = tmp_path / "src" / "ds" / payload.retrieved_at_utc[:10]
    assert (folder / f"{payload.sha256}.json").read_bytes() == b'{"ok": true}'   # byte-for-byte
    meta = json.loads((folder / f"{payload.sha256}.meta.json").read_text())
    assert meta["request_params"] == {"a": 1} and meta["http_status"] == 200
    assert meta["sha256"] == payload.sha256 and payload.archive_path.endswith(".json")


def test_fetcher_fails_closed_on_client_error():
    req = Request("https://example.test/x", None, "ds")
    session = FakeSession([("", FakeResponse(b"bad request", 400))])
    with pytest.raises(SourceUnavailable):
        Fetcher(None, session=session, sleep=lambda s: None).get(req)
    assert len(session.calls) == 1   # 400 is not retried


def test_allowed_status_is_returned_not_raised():
    req = Request("https://example.test/missing", None, "ds", allow_status=(404,))
    session = FakeSession([("", FakeResponse(b"nope", 404))])
    assert Fetcher(None, session=session).get(req).status == 404


class TinySource:
    source_id = "tiny"
    title = "test"
    max_chunk_days = 2
    update_overlap_days = 1

    def __init__(self, values):
        self.values = values

    def plan(self, start, end, fetch):
        return [Request("https://example.test/tiny", {"start": start.isoformat()}, "ds", "S1")]

    def parse(self, payload):
        day = json.loads(payload.content)["day"]
        return ParseResult([Observation("tiny", "ds", "S1", f"{day}T00:00:00Z", "instant_utc",
                                        "water_level", "instantaneous", self.values[day], "m",
                                        str(self.values[day]), "m", raw_sha256=payload.sha256)])


def _tiny_session(days):
    responses = [FakeResponse(json.dumps({"day": d}).encode()) for d in days]
    s = FakeSession([])
    s.get = lambda url, params=None, timeout=None, headers=None: responses.pop(0)
    return s


def test_rerun_replaces_rows_instead_of_duplicating(store):
    src = TinySource({"2026-01-01": 1.0, "2026-01-03": 2.0})
    days = ["2026-01-01", "2026-01-03"]
    run_source(src, date(2026, 1, 1), date(2026, 1, 4), store, Fetcher(None, session=_tiny_session(days)))
    src.values["2026-01-01"] = 1.5   # provider revised a provisional value
    report = run_source(src, date(2026, 1, 1), date(2026, 1, 4), store,
                        Fetcher(None, session=_tiny_session(days)))
    assert report.status == "succeeded" and report.requests == 2
    rows = store.db.execute("SELECT timestamp_utc, value FROM observations ORDER BY 1").fetchall()
    assert rows == [("2026-01-01T00:00:00Z", 1.5), ("2026-01-03T00:00:00Z", 2.0)]
    runs = store.db.execute("SELECT status FROM ingest_runs").fetchall()
    assert runs == [("succeeded",), ("succeeded",)]
    assert store.db.execute("SELECT COUNT(*) FROM raw_files").fetchone()[0] == 4


def test_failed_run_is_recorded_and_raised(store):
    session = FakeSession([("", FakeResponse(b"no", 400))])
    with pytest.raises(SourceUnavailable):
        run_source(TinySource({}), date(2026, 1, 1), date(2026, 1, 1), store,
                   Fetcher(None, session=session, sleep=lambda s: None))
    status, error = store.db.execute("SELECT status, error FROM ingest_runs").fetchone()
    assert status == "failed" and "SourceUnavailable" in error


def test_failed_run_counts_only_the_rows_that_were_kept(store):
    class TwoRequests(TinySource):
        def plan(self, start, end, fetch):
            return super().plan(start, end, fetch) * 2

    # Two chunks of two requests. The last request fails, which undoes the one before it as well.
    session = _tiny_session(["2026-01-01", "2026-01-02", "2026-01-03", "no such day"])
    src = TwoRequests({"2026-01-01": 1.0, "2026-01-02": 1.1, "2026-01-03": 1.2})
    with pytest.raises(KeyError):
        run_source(src, date(2026, 1, 1), date(2026, 1, 4), store, Fetcher(None, session=session))
    assert store.db.execute("SELECT COUNT(*) FROM observations").fetchone() == (2,)
    assert store.db.execute("SELECT status, requests, observations FROM ingest_runs").fetchone() == ("failed", 4, 2)


def test_update_window_starts_from_latest_minus_overlap(store):
    src = TinySource({"2026-01-03": 2.0})
    with pytest.raises(LookupError):
        update_window(store, src)
    run_source(src, date(2026, 1, 3), date(2026, 1, 3), store,
               Fetcher(None, session=_tiny_session(["2026-01-03"])))
    assert update_window(store, src, today=date(2026, 1, 10)) == (date(2026, 1, 2), date(2026, 1, 10))
    # Stored predictions dated after today must not push the window forward.
    assert update_window(store, src, today=date(2026, 1, 1)) == (date(2025, 12, 31), date(2026, 1, 1))


def test_rate_limit_honours_retry_after_and_waits_at_least_a_minute():
    req = Request("https://example.test/data", None, "ds")
    responses = [FakeResponse(b"slow down", 429), FakeResponse(b"busy", 503), FakeResponse(b"{}", 200)]
    responses[1].headers["Retry-After"] = "120"
    session = FakeSession([])
    session.get = lambda url, params=None, timeout=None, headers=None: responses.pop(0)
    sleeps = []
    Fetcher(None, session=session, sleep=sleeps.append).get(req)
    assert sleeps == [60.0, 120.0]


def test_erddap_dataset_reload_404_is_retried_but_plain_404_is_not():
    req = Request("https://example.test/erddap/info/x/index.csv", None, "ds")
    reload_body = b'Error {\n    code=404;\n    message="Not Found: Currently unknown datasetID=x";\n}\n'
    responses = [FakeResponse(reload_body, 404), FakeResponse(b"{}", 200)]
    session = FakeSession([])
    session.get = lambda url, params=None, timeout=None, headers=None: responses.pop(0)
    sleeps = []
    assert Fetcher(None, session=session, sleep=sleeps.append).get(req).status == 200
    assert sleeps == [60.0]

    plain = FakeSession([("", FakeResponse(b"Not Found", 404))])
    with pytest.raises(SourceUnavailable):
        Fetcher(None, session=plain, sleep=lambda s: None).get(req)
    assert len(plain.calls) == 1


def test_min_interval_spaces_requests():
    now = [0.0]
    sleeps = []
    session = FakeSession([("", FakeResponse(b"{}"))])
    f = Fetcher(None, session=session, sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)),
                min_interval=4.0, clock=lambda: now[0])
    f.get(Request("https://example.test/a", None, "ds"))
    now[0] += 1.0
    f.get(Request("https://example.test/b", None, "ds"))
    assert sleeps == [3.0]


def test_api_key_never_reaches_archive_or_store(tmp_path, store):
    from estuary_intelligence.ingest.core import RawArchive
    secret = "s3cr3t-key-value"
    req = Request("https://example.test/items", {"site": "X", "api_key": secret}, "ds", "X")
    session = FakeSession([("", FakeResponse(b"{}", url=f"https://example.test/items?site=X&api_key={secret}"))])
    payload = Fetcher(RawArchive(tmp_path, "src"), session=session).get(req)
    store.start_run("src", "backfill", date(2026, 1, 1), date(2026, 1, 1))
    store.record_raw(payload, "src", "run", 0, None)
    store.commit()
    on_disk = "".join(p.read_text() for p in tmp_path.rglob("*.meta.json"))
    in_db = repr(store.db.execute("SELECT * FROM raw_files").fetchall())
    assert secret not in on_disk and secret not in in_db and "REDACTED" in on_disk


def test_screened_view_flags_but_never_changes_values(store):
    rows = [Observation("s", "d", "st", f"2026-01-0{i}T00:00:00Z", "instant_utc", var, "instantaneous",
                        val, unit, None, None)
            for i, (var, val, unit) in enumerate([("dissolved_oxygen", -1.93, "mg/L"),
                                                  ("dissolved_oxygen", 8.1, "mg/L"),
                                                  ("salinity", None, "PSU"),
                                                  ("discharge", -5521.8, "m3/s")], start=1)]
    store.upsert_observations(rows, "run")
    flags = store.db.execute("SELECT value, screen_flag FROM observations_screened ORDER BY timestamp_utc").fetchall()
    assert flags == [(-1.93, "out_of_plausible_range"), (8.1, "pass"), (None, "null_value"),
                     (-5521.8, "pass")]   # tidal reversal at Port Westward is real


def test_site_range_flags_ocean_buoy_salinity_that_the_general_range_allows(store):
    rows = [Observation("cmop_saturn", ds, "saturn02", f"2026-01-0{i}T00:00:00Z", "instant_utc", "salinity",
                        "instantaneous", val, "PSU", None, None)
            for i, (ds, val) in enumerate([("saturn02_3500_P_CT", 0.0), ("saturn02_3500_P_CT", 33.6),
                                           ("saturn02_100_P_CT", 0.0), ("saturn02_100_P_CT", 14.8),
                                           ("saturn04_30_B_CT", 0.0)], start=1)]   # the last is in the river
    store.upsert_observations(rows, "run")
    flags = [f for (f,) in store.db.execute("SELECT screen_flag FROM observations_screened ORDER BY timestamp_utc")]
    assert flags == ["out_of_plausible_range", "pass", "out_of_plausible_range", "pass", "pass"]


def test_every_canonical_variable_has_a_plausible_range_or_is_a_count():
    from estuary_intelligence.ingest.units import CANONICAL_UNITS, PLAUSIBLE_RANGES
    missing = [v for v, u in CANONICAL_UNITS.items() if v not in PLAUSIBLE_RANGES and u != "count"]
    assert missing == []


def test_upsert_stores_every_field_and_reads_each_one_once(store):
    """Each row used to be turned into a whole dict once per column: 18 times per row."""
    class CountingObservation(Observation):
        reads = 0

        def __getattribute__(self, name):
            if name == "value":
                type(self).reads += 1
            return super().__getattribute__(name)

    fields = ("tiny", "ds", "S1", "2026-01-01T00:00:00Z", "instant_utc", "water_level", "instantaneous",
              1.5, "m", "4.9", "ft", 46.2, -123.8, "MLLW", 0.3, "p", "0,0,0,0", "abc123")
    assert store.upsert_observations([CountingObservation(*fields)], "run-1") == 1
    stored = store.db.execute(f"SELECT {', '.join(OBSERVATION_COLUMNS)}, run_id FROM observations").fetchall()
    assert stored == [(*fields, "run-1")]
    assert CountingObservation.reads == 1


class SilentSource(TinySource):
    """Answers every request, with no rows in it."""

    def parse(self, payload):
        return ParseResult()


def test_run_that_stores_nothing_says_so_and_still_succeeds(store):
    report = run_source(SilentSource({}), date(2026, 1, 1), date(2026, 1, 4), store,
                        Fetcher(None, session=_tiny_session(["2026-01-01", "2026-01-03"])))
    assert report.status == "succeeded"
    assert report.notes == ["0 observations stored; data requests made: 2"]
    src = TinySource({"2026-01-01": 1.0})
    report = run_source(src, date(2026, 1, 1), date(2026, 1, 1), store,
                        Fetcher(None, session=_tiny_session(["2026-01-01"])))
    assert report.observations == 1 and report.notes == []


def test_cli_prints_a_line_for_a_run_that_stored_nothing(tmp_path, monkeypatch, capsys):
    from estuary_intelligence.ingest import cli
    window = ["backfill", "--source", "ndbc", "--start", "2026-01-01", "--end", "2026-01-02"]
    for source, stored in ((SilentSource({}), 0), (TinySource({"2026-01-01": 1.0}), 1)):
        monkeypatch.setattr(cli, "get_source", lambda sid, source=source: source)
        monkeypatch.setattr(cli, "Fetcher", lambda archive, min_interval: Fetcher(
            None, session=_tiny_session(["2026-01-01"])))
        assert cli.main(["--data-dir", str(tmp_path), *window]) == 0        # not a failure by itself
        out, err = capsys.readouterr()
        assert json.loads(out)["observations"] == stored
        assert err == ("" if stored else "[note] tiny 2026-01-01..2026-01-02: 0 observations stored; "
                                         "data requests made: 1\n")
