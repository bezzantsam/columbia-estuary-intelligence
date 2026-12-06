"""Exercise the station pilot with synthetic acquisition and API response data."""
from datetime import date, timedelta
import json
from pathlib import Path

import pytest
from requests import ConnectionError

from estuary_intelligence import station_match
from estuary_intelligence.insitu import NOAA_URL, USGS_URL

DAY = date(2026, 7, 1)
ACQUISITIONS = Path(__file__).parent / "fixtures" / "synthetic_acquisitions.json"
WEEK_ACQUISITIONS = ACQUISITIONS.with_name("synthetic_acquisitions_week.json")
END_DAY = date(2026, 7, 7)


class Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


@pytest.mark.parametrize("num_days", [1, 7])
def test_cli_fetches_same_utc_range_and_preserves_source_metadata(monkeypatch, tmp_path, num_days):
    requests = []

    def get(url, *, params, timeout):
        requests.append((url, params))
        if url == NOAA_URL and params["product"] == "water_level":
            return Response({"data": [
                {"t": "2026-07-01 12:06", "v": "2.1", "q": "v", "f": "0,0,0,0"},
                {"t": "2026-07-01 12:00", "v": "2.0", "q": "v", "f": "1,0,0,0"},
                {"t": "2026-07-01 12:18", "v": "", "q": "p", "f": "0,0,0,0"},
            ]})
        if url == NOAA_URL:
            return Response({"data": [
                {"t": "2026-07-01 12:00", "s": "3.2", "d": "180", "g": "4.2", "f": "0,0"},
            ]})
        parameter = params["parameter_code"]
        return Response({"features": [{"properties": {
            "monitoring_location_id": "USGS-14246900",
            "parameter_code": parameter,
            "time": "2026-07-01T05:05:00-07:00",
            "value": None if parameter == "63680" else "180000",
            "unit_of_measure": "FNU" if parameter == "63680" else "ft^3/s",
            "time_series_id": "synthetic-" + parameter,
            "approval_status": "Provisional",
            "qualifier": "test-qualifier",
        }}]})

    monkeypatch.delenv("USGS_API_KEY", raising=False)
    monkeypatch.setattr("estuary_intelligence.insitu.requests.get", get)
    output = tmp_path / "coverage.json"
    end = DAY + timedelta(days=num_days - 1)
    args = ["--day", DAY.isoformat(), "--acquisitions", str(ACQUISITIONS), "--output", str(output)]
    if num_days > 1:
        args += ["--end", end.isoformat()]
    station_match.main(args)

    noaa, usgs = requests[:2], requests[2:]
    assert len(noaa) == 2 and {url for url, _ in noaa} == {NOAA_URL}
    assert all(p["begin_date"] == "20260701" and p["end_date"] == end.strftime("%Y%m%d")
               and p["time_zone"] == "gmt" for _, p in noaa)
    assert len(usgs) == 3 and {url for url, _ in usgs} == {USGS_URL}
    assert {p["parameter_code"] for _, p in usgs} == {"00060", "63680", "72137"}
    assert all(p["time"] == f"2026-07-01T00:00:00Z/{end.isoformat()}T23:59:59Z" for _, p in usgs)

    report = json.loads(output.read_text())
    assert report["start_utc"] == "2026-07-01T00:00:00+00:00"
    assert report["end_utc_exclusive"] == f"{end + timedelta(days=1)}T00:00:00+00:00"
    water = report["coverage"]["noaa-water"]
    assert (water["rows"], water["expected_slots"], water["missing_slots"]) == (
        3, 240 * num_days, 240 * num_days - 3,
    )
    assert water["null_counts"] == {"value": 1}
    assert water["observed_interval_counts"] == {"360.0": 1, "720.0": 1}
    assert water["datums"] == ["MLLW"]

    match, unmatched = report["matches"]
    assert match["id"] == "synthetic-midday"
    water_match = match["stations"]["noaa-water"]
    assert water_match["status"] == "matched"
    assert water_match["offset_seconds"] == -180
    assert water_match["observation"]["datum"] == "MLLW"
    assert water_match["observation"]["quality_level"] == "v"
    assert water_match["observation"]["quality"] == "1,0,0,0"
    assert match["stations"]["noaa-wind"]["observation"]["wind_gust"] == 4.2
    turbidity = match["stations"]["usgs-turbidity"]
    assert (turbidity["status"], turbidity["offset_seconds"]) == ("null_value", 120)
    assert turbidity["observation"]["value"] is None
    assert turbidity["observation"]["units"] == "FNU"
    assert turbidity["observation"]["timeseries_id"] == "synthetic-63680"
    assert turbidity["observation"]["quality"] == "Provisional"
    assert turbidity["observation"]["qualifier"] == "test-qualifier"
    assert unmatched["acquired_utc"] == "2026-07-01T18:01:00+00:00"
    assert all(result["status"] == "no_match" and result["observation"] is None
               for result in unmatched["stations"].values())


def test_different_series_and_duplicates_are_visible_and_not_matched():
    acquisitions = station_match.parse_acquisitions(
        {"scenes": [{"id": "synthetic", "acquired": "2026-07-01T12:00:00Z"}]}, DAY
    )
    timestamp = "2026-07-01T12:00:00+00:00"
    row = {"timestamp_utc": timestamp, "value": 2.0, "timeseries_id": "a"}
    observations = {source: [] for source in station_match.TOLERANCE_SECONDS}
    observations["usgs-turbidity"] = [row, dict(row, value=3.0)]
    observations["usgs-discharge"] = [row, dict(row, timeseries_id="b", timestamp_utc="2026-07-01T12:05:00Z")]

    report = station_match.build_report(DAY, acquisitions, observations)
    assert report["coverage"]["usgs-turbidity"]["duplicate_timestamps"] == 1
    assert report["coverage"]["usgs-discharge"]["timeseries_ids"] == ["a", "b"]
    stations = report["matches"][0]["stations"]
    assert stations["usgs-turbidity"]["status"] == "ambiguous_series"
    assert stations["usgs-discharge"]["status"] == "ambiguous_series"
    assert stations["noaa-water"]["status"] == "no_match"


@pytest.mark.parametrize("stamp, reason", [
    ("2026-07-01", "include a timezone"),
    ("2026-07-01T12:00:00", "include a timezone"),
    ("2026-07-01T23:59:59-07:00", "outside"),
])
def test_invalid_acquisition_time(stamp, reason):
    with pytest.raises(ValueError, match=reason):
        station_match.parse_acquisitions([{"id": "synthetic", "acquired": stamp}], DAY)


def test_retrieval_failure_reports_sources_and_writes_no_report(monkeypatch, tmp_path, capsys):
    def get(*args, **kwargs):
        raise ConnectionError("DNS failed")

    monkeypatch.setattr("estuary_intelligence.insitu.requests.get", get)
    output = tmp_path / "coverage.json"
    with pytest.raises(SystemExit, match="1"):
        station_match.main(["--day", DAY.isoformat(), "--acquisitions", str(ACQUISITIONS), "--output", str(output)])
    error = capsys.readouterr().err
    assert "noaa-water (ConnectionError)" in error and "usgs-tidal-flow (ConnectionError)" in error
    assert not output.exists()


def test_week_accepts_datetime_from_stac_and_checks_utc_end_date():
    scene = {"id": "synthetic-stac", "properties": {"datetime": "2026-07-07T16:59:59.125-07:00"}}
    document = {"type": "FeatureCollection", "features": [scene]}
    (scene_id, time), = station_match.parse_acquisitions(document, DAY, END_DAY)
    assert scene_id == "synthetic-stac"
    assert time.isoformat() == "2026-07-07T23:59:59.125000+00:00"
    scene["properties"]["datetime"] = "2026-07-07T17:00:00-07:00"
    with pytest.raises(ValueError, match="outside"):
        station_match.parse_acquisitions(document, DAY, END_DAY)


def test_week_reports_missing_runs_and_series_changes_without_assuming_tidal_grid():
    observations = {source: [] for source in station_match.SOURCE_FETCHERS}
    jul01 = {"timestamp_utc": "2026-07-01T00:00:00Z", "value": 1.0}
    observations["noaa-water"] = [jul01, dict(jul01, timestamp_utc="2026-07-01T00:12:00Z", value=None)]
    observations["usgs-tidal-flow"] = [
        dict(jul01, timeseries_id="synthetic-a"),
        dict(jul01, timestamp_utc="2026-07-01T01:00:00Z", timeseries_id="synthetic-a"),
        dict(jul01, timestamp_utc="2026-07-07T23:00:00Z", timeseries_id="synthetic-b"),
    ]
    report = station_match.build_report(DAY, [], observations, end_day=END_DAY)
    water = report["coverage"]["noaa-water"]
    assert water["expected_slots"] == 1680
    assert water["missing_slots"] == 1678
    assert water["null_counts"] == {"value": 1}
    assert water["missing_runs"][0] == {
        "first_missing_utc": "2026-07-01T00:06:00+00:00",
        "last_missing_utc": "2026-07-01T00:06:00+00:00",
        "missing_slots": 1,
    }
    assert water["missing_runs"][1]["last_missing_utc"] == "2026-07-07T23:54:00+00:00"
    tidal = report["coverage"]["usgs-tidal-flow"]
    assert tidal["observed_interval_counts"] == {3600.0: 1, 597600.0: 1}
    assert tidal["reference_interval_seconds"] is None and tidal["missing_slots"] is None
    assert tidal["rows_by_utc_day"]["2026-07-02"] == 0
    assert [(series["timeseries_id"], series["rows"]) for series in tidal["series_coverage"]] == [
        ("synthetic-a", 2), ("synthetic-b", 1),
    ]


def test_snapshot_replay_distinguishes_unverified_days_from_observed_gaps(monkeypatch, tmp_path):
    def get(*args, **kwargs):
        pytest.fail("Replay must not call either provider")

    monkeypatch.setattr("estuary_intelligence.insitu.requests.get", get)
    snapshot = tmp_path / "july01.json"
    observations = {source: [] for source in station_match.SOURCE_FETCHERS}
    observations["noaa-water"] = [{"timestamp_utc": "2026-07-01T12:06:00Z", "value": 2.0}]
    snapshot.write_text(json.dumps({
        "start_utc": "2026-07-01T00:00:00+00:00",
        "end_utc_exclusive": "2026-07-02T00:00:00+00:00",
        "observations": observations,
    }))
    output = tmp_path / "july01-07.json"
    station_match.main(["--start", DAY.isoformat(), "--end", END_DAY.isoformat(),
                        "--acquisitions", str(WEEK_ACQUISITIONS), "--acquisition-kind", "synthetic",
                        "--observations-from", str(snapshot), "--output", str(output)])
    report = json.loads(output.read_text())
    assert report["complete_observation_window"] is False
    assert report["end_utc_exclusive"] == "2026-07-08T00:00:00+00:00"
    assert report["observation_window"]["end_utc_exclusive"] == "2026-07-02T00:00:00+00:00"
    assert report["coverage"]["noaa-water"]["expected_slots"] == 240
    water = report["match_summary"]["noaa-water"]
    assert water["status_counts"] == {"matched": 1, "no_match": 2, "outside_observation_window": 2}
    assert water["min_offset_seconds"] == water["max_offset_seconds"] == 180
    assert report["acquisition_input"]["kind"] == "synthetic"
    assert report["station_input"]["kind"] == "replay"


def test_partial_snapshot_across_midnight_preserves_grids_and_daily_counts(tmp_path):
    first = "2026-07-01T23:57:00Z"
    after_last = "2026-07-02T00:08:00Z"
    observations = {source: [] for source in station_match.SOURCE_FETCHERS}
    observations["noaa-water"] = [{"timestamp_utc": "2026-07-02T00:06:00Z", "value": 2.0}]
    observations["usgs-discharge"] = [{"timestamp_utc": first, "value": 10.0}]
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps({
        "observation_window": {"start_utc": first, "end_utc_exclusive": after_last},
        "observations": observations,
    }))
    scenes = tmp_path / "synthetic.json"
    scenes.write_text(json.dumps([{"id": "end", "acquired": after_last}]))
    output = tmp_path / "report.json"
    station_match.main(["--start", DAY.isoformat(), "--end", "2026-07-02",
                        "--acquisitions", str(scenes), "--observations-from", str(snapshot),
                        "--output", str(output)])
    report = json.loads(output.read_text())
    water = report["coverage"]["noaa-water"]
    assert water["rows_by_utc_day"] == {"2026-07-01": 0, "2026-07-02": 1}
    assert (water["expected_slots"], water["missing_slots"], water["off_grid_slots"]) == (2, 1, 0)
    assert water["missing_runs"][0]["first_missing_utc"] == "2026-07-02T00:00:00+00:00"
    discharge = report["coverage"]["usgs-discharge"]
    assert (discharge["expected_slots"], discharge["missing_slots"]) == (3, 2)
    assert report["matches"][0]["stations"]["noaa-water"]["status"] == "outside_observation_window"


def test_cli_rejects_twenty_nine_inclusive_dates_before_retrieval(tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        station_match.main(["--start", DAY.isoformat(), "--end", "2026-07-29",
                            "--acquisitions", str(ACQUISITIONS), "--output", str(tmp_path / "out.json")])
    assert error.value.code == 2
    assert "28 UTC dates" in capsys.readouterr().err


def test_join_tolerance_is_inclusive_and_equal_distance_goes_to_earlier_row():
    acquisitions = station_match.parse_acquisitions(
        [{"id": "synthetic-boundary", "acquired": "2026-07-01T12:03:00Z"}], DAY
    )
    observations = {source: [] for source in station_match.TOLERANCE_SECONDS}
    observations["noaa-water"] = [
        {"timestamp_utc": "2026-07-01T12:06:00Z", "value": 2.0},
        {"timestamp_utc": "2026-07-01T12:00:00Z", "value": 1.0},
    ]
    observations["usgs-turbidity"] = [{"timestamp_utc": "2026-07-01T12:05:31Z", "value": 4.0}]
    observations["usgs-discharge"] = [{"timestamp_utc": "2026-07-01T12:05:30Z", "value": 5.0}]
    stations = station_match.build_report(DAY, acquisitions, observations)["matches"][0]["stations"]
    assert stations["noaa-water"]["offset_seconds"] == -180
    assert stations["noaa-water"]["observation"]["value"] == 1.0
    assert stations["usgs-discharge"]["status"] == "matched"
    assert stations["usgs-discharge"]["offset_seconds"] == 150
    assert stations["usgs-turbidity"] == {"status": "no_match", "offset_seconds": None, "observation": None}


def test_local_offset_station_times_join_across_utc_midnight_only_inside_the_window():
    # 16:56 Pacific daylight time on July 1 is 23:56 UTC; 00:02 UTC falls on July 2.
    acquisitions = station_match.parse_acquisitions(
        [{"id": "synthetic-late", "acquired": "2026-07-01T16:59:30-07:00"}], DAY
    )
    observations = {source: [] for source in station_match.TOLERANCE_SECONDS}
    observations["noaa-water"] = [
        {"timestamp_utc": "2026-07-01T16:54:00-07:00", "value": 1.0},
        {"timestamp_utc": "2026-07-02T00:00:00+00:00", "value": 2.0},
    ]
    one_day = station_match.build_report(DAY, acquisitions, observations)
    assert one_day["coverage"]["noaa-water"]["outside_window_rows"] == 1
    assert one_day["matches"][0]["stations"]["noaa-water"]["status"] == "no_match"
    two_days = station_match.build_report(DAY, acquisitions, observations, end_day=date(2026, 7, 2))
    match = two_days["matches"][0]["stations"]["noaa-water"]
    assert (match["status"], match["offset_seconds"]) == ("matched", 30)
    assert two_days["coverage"]["noaa-water"]["rows_by_utc_day"] == {"2026-07-01": 1, "2026-07-02": 1}


def test_station_rows_without_a_timezone_are_rejected_rather_than_assumed_utc():
    observations = {source: [] for source in station_match.TOLERANCE_SECONDS}
    observations["noaa-wind"] = [{"timestamp_utc": "2026-07-01 12:00", "value": 3.0}]
    with pytest.raises(ValueError, match="include a timezone"):
        station_match.build_report(DAY, [], observations)


@pytest.mark.parametrize("document", [
    [],
    {"scenes": []},
    [{"id": "same", "acquired": "2026-07-01T12:00:00Z"}, {"id": "same", "acquired": "2026-07-01T13:00:00Z"}],
    [{"id": " ", "acquired": "2026-07-01T12:00:00Z"}],
    [{"id": "synthetic", "acquired": None}],
])
def test_empty_duplicate_or_untimed_acquisitions_are_rejected(document):
    with pytest.raises(ValueError):
        station_match.parse_acquisitions(document, DAY)
