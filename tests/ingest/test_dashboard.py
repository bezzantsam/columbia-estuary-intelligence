"""Dashboard builder: reads only what is in the store, never fills gaps."""
from datetime import date, datetime, timezone
import json
import re

from estuary_intelligence.ingest.core import Fetcher, Observation, ParseResult, Request, Station, run_source
from estuary_intelligence.ingest.dashboard import (
    DATA_MARKER, EXPECTED_LAG_DAYS, TEMPLATE, build_dashboard, build_payload, render)
from estuary_intelligence.ingest.sources import REGISTRY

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


def test_oxygen_is_bad_when_the_same_reading_s_saturation_is_marked_bad(store):
    """One instrument gives both numbers; the provider sometimes flags only the saturation."""
    _oxygen(store, [("2026-12-18T01:00:00Z", 8.0, "2"), ("2026-12-18T02:00:00Z", 9.0, "2"),
                    ("2026-12-18T03:00:00Z", 15.0, "2"), ("2026-12-18T04:00:00Z", 16.0, "2")])
    store.upsert_observations([
        Observation("cmop_saturn", dataset, "saturn04", f"2026-12-18T0{hour}:00:00Z", "instant_utc",
                    "dissolved_oxygen_saturation", "instantaneous", 90.0, "%", "90", "percent", quality_flag=flag)
        for dataset, hour, flag in [
            ("saturn04_30_F_Oxygen", 1, "2"), ("saturn04_30_F_Oxygen", 3, "5"), ("saturn04_30_F_Oxygen", 4, "4"),
            ("saturn04_620_A_Oxygen", 2, "5")]], "test-run")       # another instrument at the same moment
    payload = build_payload(store.db, NOW, titles={})
    assert _points(payload, "oxygen", "Mott Basin, 0.3 m") == [["2026-12-18", 8.5]]
    assert _tile(payload, "Dissolved oxygen, Mott Basin")["value"] == 9.0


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


def test_a_mostly_bad_day_is_left_blank_beside_a_good_day_with_more_readings(store):
    """Over the days together most readings are good; the bad day must be judged on its own as well."""
    _oxygen(store, _day("2026-12-10", [8.0] * 12) + _day("2026-12-11", [-1.5, -1.5, 0.7]))
    points = _points(build_payload(store.db, NOW, titles={}), "oxygen", "Mott Basin, 0.3 m")
    assert points == [["2026-12-10", 8.0]]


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


def test_the_page_draws_the_freshness_notes_and_the_age_of_a_late_tile():
    page = TEMPLATE.read_text(encoding="utf-8")
    assert "st.append(wrap, ...h.notes.map(n => $('small', {}, n)));" in page
    assert re.search(r"if \(t\.late_days\) el\.append\(.*\$\{t\.late_days\} days old", page)


def _reading(store, source, station, at, variable="salinity", value=1.0, dataset="d", depth=None):
    store.upsert_observations([Observation(source, dataset, station, at, "instant_utc", variable, "instantaneous",
                                           value, "PSU", str(value), "1", depth_m=depth)], "test-run")


def _station(store, source, station, name):
    store.upsert_stations([Station(source, station, name, None, None)])


def _run(store, source, started, status, error=None, start="2026-12-20", end=None, mode="update"):
    """A row of ``ingest_runs``; the window ends on the day of the run unless ``end`` says otherwise."""
    store.db.execute("INSERT INTO ingest_runs (run_id, source_id, mode, window_start, window_end, started_at_utc,"
                     " status, error, schema_version) VALUES (?,?,?,?,?,?,?,?,'1.3')",
                     (source + started, source, mode, start, end or started[:10], started, status, error))


def _health(store, source, now=NOW):
    return next(h for h in build_payload(store.db, now, titles={})["health"] if h["source_id"] == source)


def test_a_source_with_stopped_stations_is_not_current(store):
    _reading(store, "cmop_saturn", "saturn04", "2026-12-20T00:00:00Z")
    _reading(store, "cmop_saturn", "saturn02", "2025-10-23T18:51:04Z")
    _reading(store, "cmop_saturn", "saturn03", "2025-11-14T21:39:59Z")
    _reading(store, "cmop_saturn", "saturn07", "2025-11-14T22:01:56Z")
    _station(store, "cmop_saturn", "saturn07", "SATURN-07")
    health = _health(store, "cmop_saturn")
    assert health["state"] == "partial"
    assert health["notes"] == ["1 of 4 stations up to date.",
                               "SATURN-03 and SATURN-07 stopped reporting Nov 14, 2025.",
                               "SATURN-02 (offshore buoy) stopped reporting Oct 23, 2025."]


def test_a_listed_station_that_never_sent_a_reading_is_named(store):
    _reading(store, "ndbc", "46243", "2026-12-21T06:00:00Z")
    _station(store, "ndbc", "46243", "Clatsop Spit, OR (162)")
    _station(store, "ndbc", "46099", "New buoy")
    health = _health(store, "ndbc")
    assert health["state"] == "partial"
    assert health["notes"] == ["1 of 2 stations up to date.", "New buoy: no readings stored."]


def test_a_sensor_that_stopped_at_a_live_station_is_named_without_changing_the_status(store):
    for at, variable, dataset, depth in [
            ("2026-12-21T06:00:00Z", "salinity", "top_CT", 0.3), ("2026-11-03T20:41:51Z", "salinity", "low_CT", 6.2),
            ("2026-11-03T20:41:51Z", "water_temperature", "low_CT", 6.2),
            ("2026-10-27T19:03:00Z", "dissolved_oxygen", "low_Oxygen", 6.2),
            ("2026-10-27T19:03:00Z", "dissolved_oxygen_saturation", "low_Oxygen", 6.2),
            ("2026-10-27T19:03:47Z", "turbidity_ntu", "low_Turbidity", 6.2),
            ("2026-12-01T00:00:00Z", "chlorophyll_fluorescence", "top_Fluorometer", 0.3)]:   # late, not stopped
        _reading(store, "cmop_saturn", "saturn04", at, variable, dataset=dataset, depth=depth)
    _station(store, "cmop_saturn", "saturn04", "Mott Basin")
    health = _health(store, "cmop_saturn")
    assert health["state"] == "current"
    assert health["notes"] == ["Mott Basin, 6.2 m: no salinity or water temperature since Nov 3, 2026.",
                               "Mott Basin, 6.2 m: no dissolved oxygen or turbidity since Oct 27, 2026."]
    # Once the whole station has stopped, that says it all.
    late = _health(store, "cmop_saturn", datetime(2027, 3, 1, tzinfo=timezone.utc))
    assert late["notes"] == ["Mott Basin stopped reporting Dec 21, 2026."]


def test_a_measurement_still_arriving_by_another_route_is_not_called_silent(store):
    """USGS sends flow as single readings and as daily means; one of them stopping is not a dead sensor."""
    _reading(store, "usgs_waterdata", "USGS-14246900", "2026-12-21T06:00:00Z", "discharge", dataset="continuous")
    _reading(store, "usgs_waterdata", "USGS-14246900", "2026-06-01T00:00:00Z", "discharge", dataset="daily")
    _reading(store, "usgs_waterdata", "USGS-14246900", "2026-12-21T06:00:00Z", "gage_height", dataset="continuous")
    assert _health(store, "usgs_waterdata")["notes"] == []


def test_a_station_a_few_days_late_is_told_apart_from_one_that_stopped(store):
    _reading(store, "ndbc", "46029", "2026-12-12T06:00:00Z")
    _reading(store, "ndbc", "46243", "2026-12-21T06:00:00Z")
    health = _health(store, "ndbc")
    assert health["state"] == "partial"
    assert health["notes"] == ["1 of 2 stations up to date.", "Bar buoy: no data since Dec 12, 2026."]


def test_a_source_with_no_live_station_is_behind_or_stopped(store):
    _reading(store, "ndbc", "46029", "2026-12-12T06:00:00Z")
    _reading(store, "ndbc", "46243", "2026-02-01T06:00:00Z")
    assert _health(store, "ndbc")["state"] == "behind"          # one buoy is only days late
    assert _health(store, "ndbc", datetime(2027, 6, 1, tzinfo=timezone.utc))["state"] == "stopped"


def test_predictions_and_future_times_are_not_fresh_data(store):
    _reading(store, "noaa_coops", "9439040", "2026-12-10T00:00:00Z", "water_level")
    _reading(store, "noaa_coops", "9439040", "2026-12-24T00:00:00Z", "water_level_predicted")
    _reading(store, "noaa_coops", "9439040", "2026-12-21T06:00:00Z", "water_level_predicted")
    _reading(store, "noaa_coops", "9439040", "2030-01-01T00:00:00Z", "air_temperature")   # a bad clock
    health = _health(store, "noaa_coops")
    assert (health["state"], health["latest"], health["days_behind"]) == ("behind", "2026-12-10T00:00:00Z", 11)
    assert health["notes"] == ["Astoria: no data since Dec 10, 2026."]


def test_empty_rows_are_not_fresh_data(store):
    """CO-OPS and NDBC send rows with no value while a sensor is down."""
    _reading(store, "ndbc", "46029", "2026-12-10T00:00:00Z", "wind_speed")
    _reading(store, "ndbc", "46029", "2026-12-21T00:00:00Z", "wind_speed", value=None)
    _reading(store, "ndbc", "46029", "2026-12-20T00:00:00Z", "wave_height_significant", value=None)
    assert _health(store, "ndbc")["latest"] == "2026-12-10T00:00:00Z"


def test_a_prediction_only_source_says_so_and_still_goes_behind(store):
    _reading(store, "noaa_currents", "PCT1106", "2026-12-21T22:00:00Z", "current_velocity_major_predicted")
    health = _health(store, "noaa_currents")
    assert (health["state"], health["notes"]) == ("predictions", ["Predictions, not measurements."])
    late = _health(store, "noaa_currents", datetime(2027, 1, 10, tzinfo=timezone.utc))
    assert (late["state"], late["notes"]) == ("behind", ["Predictions, not measurements.",
                                                         "They end Dec 21, 2026."])


def test_every_source_has_a_deliberate_schedule_and_an_unknown_one_is_called_out(store):
    assert set(EXPECTED_LAG_DAYS) == set(REGISTRY)
    _reading(store, "brand_new_source", "x", "2026-12-21T00:00:00Z")
    health = _health(store, "brand_new_source")
    assert health["state"] == "unknown"
    assert health["notes"] == ["No reporting schedule is set for this source, so its age is not judged."]


def test_seasonal_sources_and_past_reports_are_not_judged_by_age(store):
    _reading(store, "wdfw_creel", "b10", "2026-09-30T00:00:00Z")
    _reading(store, "wdfw_crc", "area1", "2022-03-01T00:00:00Z")
    assert _health(store, "wdfw_creel")["state"] == "seasonal"
    assert _health(store, "wdfw_crc")["state"] == "reports"


def test_a_failed_run_stays_visible_beside_the_quiet_stations(store):
    _reading(store, "cmop_saturn", "saturn04", "2026-12-20T00:00:00Z")
    _reading(store, "cmop_saturn", "saturn07", "2025-11-14T22:01:56Z")
    _station(store, "cmop_saturn", "saturn07", "SATURN-07")
    _run(store, "cmop_saturn", "2026-12-20T14:00:00Z", "succeeded")
    _run(store, "cmop_saturn", "2026-12-21T06:00:00Z", "failed", "SourceUnavailable: HTTP 503")
    expected = ["The last update failed on Dec 21, 2026, so newer data may be missing.",
                "1 of 2 stations up to date.", "SATURN-07 stopped reporting Nov 14, 2025."]
    health = _health(store, "cmop_saturn")
    assert (health["state"], health["notes"]) == ("failed", expected)
    # A run that is still going, or was killed half way, has not repaired anything yet.
    _run(store, "cmop_saturn", "2026-12-21T11:00:00Z", "running")
    health = _health(store, "cmop_saturn")
    assert (health["state"], health["notes"]) == ("failed", expected)


REREAD_FAILED = ("The usual update worked, but the weekly re-read of older days failed on {}, "
                 "so older gaps may stay open.")


def test_a_failed_weekly_reread_is_not_reported_as_missing_new_data(store):
    """``update`` reads the newest days first, then once a week the last 60 days again as a second run."""
    _reading(store, "ndbc", "46029", "2026-12-21T06:00:00Z")
    _run(store, "ndbc", "2026-12-21T06:00:00Z", "succeeded")
    _run(store, "ndbc", "2026-12-21T06:10:00Z", "failed", "SourceUnavailable: HTTP 400", start="2026-10-22")
    health = _health(store, "ndbc")
    assert (health["state"], health["notes"]) == ("reread", [REREAD_FAILED.format("Dec 21, 2026")])
    assert (health["last_run"], health["last_run_status"]) == ("2026-12-21T06:00:00Z", "succeeded")
    # A quiet station is the bigger problem, so it keeps the status; both are said.
    _reading(store, "ndbc", "46243", "2026-02-01T06:00:00Z")
    health = _health(store, "ndbc")
    assert health["state"] == "partial"
    assert health["notes"] == [REREAD_FAILED.format("Dec 21, 2026"), "1 of 2 stations up to date.",
                               "Clatsop Spit buoy stopped reporting Feb 1, 2026."]


def test_a_reread_that_starts_after_midnight_utc_is_still_the_reread(store):
    """Its window then ends one day after that of the usual run, as when the Mac slept in between."""
    _reading(store, "ndbc", "46029", "2026-12-21T06:00:00Z")
    _run(store, "ndbc", "2026-12-20T23:50:00Z", "succeeded", start="2026-12-17", end="2026-12-20")
    _run(store, "ndbc", "2026-12-21T00:10:00Z", "failed", start="2026-10-22", end="2026-12-21")
    health = _health(store, "ndbc")
    assert (health["state"], health["notes"]) == ("reread", [REREAD_FAILED.format("Dec 21, 2026")])


def test_a_failed_reread_planned_before_midnight_utc_and_started_after_it_can_be_made_good(store):
    """Its first day is then 61 days before its start, and every later re-read goes back only 60."""
    _reading(store, "ndbc", "46029", "2026-12-21T06:00:00Z")
    _run(store, "ndbc", "2026-12-19T23:50:00Z", "succeeded", start="2026-12-16", end="2026-12-19")
    _run(store, "ndbc", "2026-12-20T00:00:05Z", "failed", start="2026-10-20", end="2026-12-19")
    assert _health(store, "ndbc")["notes"] == [REREAD_FAILED.format("Dec 20, 2026")]
    _run(store, "ndbc", "2026-12-21T06:00:00Z", "succeeded", start="2026-12-18")
    assert _health(store, "ndbc")["state"] == "reread"
    _run(store, "ndbc", "2026-12-21T06:10:00Z", "succeeded", start="2026-10-22")
    assert (_health(store, "ndbc")["state"], _health(store, "ndbc")["notes"]) == ("current", [])


def test_the_next_days_usual_run_is_not_taken_for_a_reread(store):
    """After a gap the usual run starts from the newest stored day, so it can reach further back."""
    _reading(store, "ndbc", "46029", "2026-12-21T06:00:00Z")
    _run(store, "ndbc", "2026-12-20T06:00:00Z", "succeeded", start="2026-12-17", end="2026-12-20")
    _run(store, "ndbc", "2026-12-21T06:00:00Z", "failed", start="2026-12-16", end="2026-12-21")
    assert _health(store, "ndbc")["state"] == "failed"


def test_a_failed_reread_stays_visible_until_a_later_run_reads_as_far_back(store):
    _reading(store, "ndbc", "46029", "2026-12-21T06:00:00Z")
    _run(store, "ndbc", "2026-12-20T06:00:00Z", "succeeded", start="2026-12-17")
    _run(store, "ndbc", "2026-12-20T06:10:00Z", "failed", start="2026-10-21")
    _run(store, "ndbc", "2026-12-21T06:00:00Z", "succeeded", start="2026-12-18")
    _run(store, "ndbc", "2026-12-21T06:10:00Z", "running", start="2026-10-22")            # killed half way
    _run(store, "ndbc", "2026-12-21T07:00:00Z", "succeeded", start="2020-01-01", end="2020-12-31", mode="backfill")
    assert _health(store, "ndbc")["notes"] == [REREAD_FAILED.format("Dec 20, 2026")]
    _run(store, "ndbc", "2026-12-21T08:00:00Z", "succeeded", start="2026-10-22")
    assert _health(store, "ndbc")["state"] == "current"


def test_a_backfill_over_the_same_days_repairs_a_failed_reread(store):
    _reading(store, "ndbc", "46029", "2026-12-21T06:00:00Z")
    _run(store, "ndbc", "2026-12-21T06:00:00Z", "succeeded")
    _run(store, "ndbc", "2026-12-21T06:10:00Z", "failed", start="2026-10-22")
    _run(store, "ndbc", "2026-12-21T07:00:00Z", "succeeded", start="2026-10-01", end="2026-12-20", mode="backfill")
    assert (_health(store, "ndbc")["state"], _health(store, "ndbc")["notes"]) == ("current", [])


def test_a_failed_usual_run_still_says_newer_data_may_be_missing(store):
    """Also when an earlier update of the same day worked, and when an old re-read is still open."""
    _reading(store, "ndbc", "46029", "2026-12-21T06:00:00Z")
    _run(store, "ndbc", "2026-12-21T06:00:00Z", "succeeded", start="2026-12-18")
    _run(store, "ndbc", "2026-12-21T06:10:00Z", "failed", start="2026-10-22")
    _run(store, "ndbc", "2026-12-21T09:00:00Z", "failed", start="2026-12-18")
    missing = "The last update failed on Dec 21, 2026, so newer data may be missing."
    assert (_health(store, "ndbc")["state"], _health(store, "ndbc")["notes"]) == ("failed", [missing])


def test_a_long_run_after_a_failed_one_is_an_ordinary_failure(store):
    """No new data came in before it, so it is not the weekly re-read, and the next good run settles it."""
    _reading(store, "ndbc", "46029", "2026-12-21T06:00:00Z")
    _run(store, "ndbc", "2026-12-20T06:00:00Z", "failed", start="2026-12-17")
    _run(store, "ndbc", "2026-12-20T06:10:00Z", "failed", start="2026-10-21")
    assert _health(store, "ndbc")["state"] == "failed"
    _run(store, "ndbc", "2026-12-21T06:00:00Z", "succeeded", start="2026-12-17")
    assert _health(store, "ndbc")["state"] == "current"


def test_every_health_state_has_a_label_and_a_style_on_the_page():
    page = TEMPLATE.read_text(encoding="utf-8")
    labels = re.search(r"const LABEL = \{(.*?)\};", page, re.DOTALL).group(1)
    for state in ("current", "partial", "behind", "stopped", "failed", "reread", "empty", "seasonal", "reports",
                  "predictions", "unknown"):
        assert re.search(rf"\b{state}: \[", labels), state
        assert f".st-{state} .ic" in page, state


def _note(payload, chart_id):
    return next(c for c in payload["charts"] if c["id"] == chart_id)["note"]


def test_each_chart_note_says_what_was_left_out(store):
    _oxygen(store, _day("2026-12-10", [8.0] * 6 + [-1.5]) + [("2026-12-10T09:00:00Z", 21.0, "5")]
            + _day("2026-12-13", [-1.5, -1.5, 0.7]))
    store.upsert_observations([
        Observation("ndbc", "stdmet", "46029", f"2026-12-18T0{hour}:00:00Z", "instant_utc",
                    "wave_height_significant", "instantaneous", value, "m", str(value), "m")
        for hour, value in enumerate([2.5, None])], "test-run")
    payload = build_payload(store.db, NOW, titles={})
    assert _note(payload, "oxygen").endswith(
        " Left out of the full record: 4 bad readings (outside the plausible range, or marked bad by the provider) and "
        "1 whole day with mostly bad readings on or around it.")
    assert _note(payload, "waves").endswith(" No readings were left out.")   # a row with no value is not a reading
    assert "outside the plausible range are left out" in payload["tide"]["note"]
    assert all("left blank" in chart["note"] for chart in payload["fishery"])


def test_the_oxygen_note_names_the_doubtful_days_that_stay(store):
    assert ("The SATURN-07 values on Sep 8, 9 and 10, 2025 sit between two stretches when the sensor had failed and "
            "are doubtful, although the provider rates them \"probably good\"."
            ) in _note(build_payload(store.db, NOW, titles={}), "oxygen")


def test_a_tile_says_how_old_a_late_reading_is(store):
    _oxygen(store, _day("2026-12-12", [8.0, 8.1]))
    _reading(store, "ndbc", "46029", "2026-12-21T06:00:00Z", "wave_height_significant", 2.0, dataset="stdmet")
    payload = build_payload(store.db, NOW, titles={})
    assert _tile(payload, "Dissolved oxygen, Mott Basin")["late_days"] == 9
    assert _tile(payload, "Wave height, bar buoy")["late_days"] is None      # within the source's normal lag
    assert _tile(payload, "Salinity, Mott Basin")["late_days"] is None       # nothing stored, nothing to age


def test_a_daily_mean_is_aged_from_the_end_of_its_day(store):
    store.upsert_observations([
        Observation("usgs_waterdata", "daily", "USGS-14246900", "2026-12-17T00:00:00Z", "local_standard_day",
                    "discharge_tidally_filtered", "daily_mean", 5000.0, "m3/s", "5000", "m3/s")], "test-run")
    # At noon on the 21st the mean for the 17th is 3 days past the end of its day, inside the 3 allowed.
    label = "River flow, Port Westward"
    assert _tile(build_payload(store.db, NOW, titles={}), label)["late_days"] is None
    assert _tile(build_payload(store.db, NOW.replace(day=22), titles={}), label)["late_days"] == 4
