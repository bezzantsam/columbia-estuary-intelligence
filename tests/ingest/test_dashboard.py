"""Dashboard builder: reads only what is in the store, never fills gaps."""
from datetime import date, datetime, timezone
import json
import re

from estuary_intelligence.ingest.core import Fetcher, Observation, ParseResult, Request, run_source
from estuary_intelligence.ingest.dashboard import (
    DATA_MARKER, TEMPLATE, build_dashboard, build_payload, render)

from .conftest import FakeResponse, FakeSession

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


class Flow:
    """Three daily river-flow values with a missing day and one impossible reading."""
    source_id = "usgs_waterdata"
    title = "test flow"
    max_chunk_days = 30
    update_overlap_days = 1

    def plan(self, start, end, fetch):
        return [Request("https://example.test/flow", None, "daily", "USGS-14144700")]

    def parse(self, payload):
        def obs(day, value, variable="discharge", aggregation="daily_mean", dataset="daily"):
            return Observation(self.source_id, dataset, "USGS-14144700", f"{day}T00:00:00Z", "local_standard_day",
                               variable, aggregation, value, "m3/s", str(value), "m3/s",
                               raw_sha256=payload.sha256)
        return ParseResult([obs("2026-12-17", 4000.0), obs("2026-12-18", 4200.0), obs("2026-12-20", 4600.0),
                            obs("2026-12-19", 9e9)])


def _filled(store):
    session = FakeSession([("", FakeResponse(b"{}"))])
    run_source(Flow(), date(2026, 12, 17), date(2026, 12, 20), store, Fetcher(None, session=session))
    return store


def test_payload_plots_stored_values_only_and_leaves_gaps(store):
    payload = build_payload(_filled(store).db, NOW, titles={"usgs_waterdata": "USGS"})
    flow = next(c for c in payload["charts"] if c["id"] == "flow")
    vancouver = next(s for s in flow["series"] if s["name"] == "Vancouver")
    # The out-of-range reading on the 19th is screened out and the day stays empty.
    assert vancouver["points"] == [["2026-12-17", 4000.0], ["2026-12-18", 4200.0], ["2026-12-20", 4600.0]]
    assert payload["flagged_rows"] == 1
    assert next(s for s in flow["series"] if s["name"] == "The Dalles")["points"] == []
    (health,) = payload["health"]
    assert (health["state"], health["rows"], health["days_behind"]) == ("current", 4, 1)
    assert all(t["value"] is None for t in payload["tiles"])   # nothing stored for the tile series


def test_health_marks_stale_and_seasonal_sources(store):
    db = _filled(store).db
    late = datetime(2027, 1, 15, tzinfo=timezone.utc)
    assert build_payload(db, late, titles={})["health"][0]["state"] == "behind"
    db.execute("UPDATE observations SET source_id = 'wdfw_creel'")
    db.execute("UPDATE ingest_runs SET source_id = 'wdfw_creel'")
    assert build_payload(db, late, titles={})["health"][0]["state"] == "seasonal"


def test_render_embeds_data_and_writes_one_file(store, tmp_path):
    _filled(store)
    store.db.commit()
    path = next(row[2] for row in store.db.execute("PRAGMA database_list"))
    out = tmp_path / "dash" / "index.html"
    payload = build_dashboard(type(out)(path), out, NOW)
    html = out.read_text(encoding="utf-8")
    assert DATA_MARKER not in html and '"generated_utc":"2026-12-21T12:00:00Z"' in html
    assert "http://" not in html.replace("http://www.w3.org/2000/svg", "") and "https://" not in html
    assert json.loads(json.dumps(payload))["total_rows"] == 4
    assert "<\\/script>" in render({"x": "</script>"})


def _oxygen(store, readings, dataset="saturn04_30_F_Oxygen", station="saturn04"):
    """Store made-up oxygen readings: (timestamp, mg/L, provider flag)."""
    store.upsert_observations([
        Observation("cmop_saturn", dataset, station, at, "instant_utc", "dissolved_oxygen", "instantaneous",
                    value, "mg/L", str(value), "ml/l", quality_flag=flag)
        for at, value, flag in readings], "test-run")


def _points(payload, chart_id, series):
    chart = next(c for c in payload["charts"] if c["id"] == chart_id)
    return next(s for s in chart["series"] if s["name"] == series)["points"]


def _tile(payload, label):
    return next(t for t in payload["tiles"] if t["label"] == label)


def test_readings_the_provider_marked_bad_are_not_plotted(store):
    # CMOP flags: 2 probably good, 0 not checked, 4 bad but maybe useful, 5 bad.
    _oxygen(store, [("2026-12-18T01:00:00Z", 8.0, "2"), ("2026-12-18T02:00:00Z", 9.0, "0"),
                    ("2026-12-18T03:00:00Z", 21.0, "5"), ("2026-12-18T04:00:00Z", 20.0, "4")])
    payload = build_payload(store.db, NOW, titles={})
    assert _points(payload, "oxygen", "Mott Basin, 0.3 m") == [["2026-12-18", 8.5]]


def test_latest_tile_skips_readings_the_provider_marked_bad(store):
    _oxygen(store, [("2026-12-20T01:00:00Z", 8.0, "2"), ("2026-12-20T02:00:00Z", 8.2, "2"),
                    ("2026-12-20T03:00:00Z", 21.0, "5")])
    tile = _tile(build_payload(store.db, NOW, titles={}), "Dissolved oxygen, Mott Basin")
    assert (tile["at"], tile["value"]) == ("2026-12-20T02:00:00Z", 8.2)


def test_flags_that_do_not_mean_bad_leave_the_reading_in(store):
    """Provisional or estimated flow, and unchecked buoy data, are still the provider's readings."""
    store.upsert_observations([
        Observation("usgs_waterdata", "daily", "USGS-14144700", "2026-12-18T00:00:00Z", "local_standard_day",
                    "discharge", "daily_mean", 4000.0, "m3/s", "4000", "m3/s",
                    quality_flag="Provisional", qualifier='["ESTIMATED"]'),
        Observation("ndbc", "stdmet", "46029", "2026-12-18T00:00:00Z", "instant_utc", "wave_height_significant",
                    "instantaneous", 2.5, "m", "2.5", "m", quality_flag="realtime_unqc")], "test-run")
    payload = build_payload(store.db, NOW, titles={})
    assert _points(payload, "flow", "Vancouver") == [["2026-12-18", 4000.0]]
    assert _points(payload, "waves", "Bar buoy, 20 nm out") == [["2026-12-18", 2.5]]


def _day(day, values, flag="2"):
    """One reading an hour from midnight, all with the same provider flag."""
    return [(f"{day}T{hour:02d}:00:00Z", value, flag) for hour, value in enumerate(values)]


def test_a_day_when_most_readings_are_bad_is_left_blank(store):
    # -1.5 mg/L fails our plausibility screen; 21 mg/L passes it but carries the provider's bad flag.
    _oxygen(store, _day("2026-12-10", [8.0] * 6)
            + _day("2026-12-13", [-1.5, -1.5, 0.7]) + _day("2026-12-16", [21.0, 21.0], "5")
            + [("2026-12-16T09:00:00Z", 9.0, "2")]
            + _day("2026-12-19", [-1.5, 8.4]))
    points = _points(build_payload(store.db, NOW, titles={}), "oxygen", "Mott Basin, 0.3 m")
    # The 13th and 16th kept one reading in three. The 19th kept exactly half, so it stays.
    assert points == [["2026-12-10", 8.0], ["2026-12-19", 8.4]]


def test_a_broken_sensor_that_briefly_reads_above_zero_is_left_blank(store):
    """SATURN-07, August 2025: weeks below zero, then one day when 60% of readings crept above it."""
    _oxygen(store, _day("2026-12-10", [-1.5] * 10) + _day("2026-12-11", [-1.4] * 4 + [0.7] * 6)
            + _day("2026-12-12", [-1.1] * 10))
    assert _points(build_payload(store.db, NOW, titles={}), "oxygen", "Mott Basin, 0.3 m") == []


def test_a_real_low_oxygen_event_stays(store):
    """Low but possible readings are data, also on a day that starts with a few bad ones."""
    _oxygen(store, _day("2026-12-10", [9.0, 8.0], "5") + [("2026-12-10T05:00:00Z", 3.4, "1"),
                                                         ("2026-12-10T06:00:00Z", 3.0, "1")]
            + _day("2026-12-11", [2.5] * 12) + _day("2026-12-12", [1.3] * 12))
    points = _points(build_payload(store.db, NOW, titles={}), "oxygen", "Mott Basin, 0.3 m")
    assert points == [["2026-12-10", 3.2], ["2026-12-11", 2.5], ["2026-12-12", 1.3]]


def test_latest_tile_skips_a_day_that_is_left_blank(store):
    _oxygen(store, _day("2026-12-17", [8.0, 8.1]) + _day("2026-12-19", [-1.5, -1.5, -1.5, 0.4]))
    tile = _tile(build_payload(store.db, NOW, titles={}), "Dissolved oxygen, Mott Basin")
    assert (tile["at"], tile["value"]) == ("2026-12-17T01:00:00Z", 8.1)


def test_one_blank_day_breaks_the_line():
    """The page must not draw a line across a day that was left out."""
    gap_days = float(re.search(r"gapMs: ([\d.]+) \* DAY", TEMPLATE.read_text(encoding="utf-8")).group(1))
    assert 1 < gap_days < 2
