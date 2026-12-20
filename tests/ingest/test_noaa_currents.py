from datetime import date
import json

import pytest

from estuary_intelligence.ingest.sources.noaa_currents import STATIONS, NoaaCurrents

from .conftest import fetch_one, fixture_bytes


def test_plan_one_request_per_station_within_31_days():
    reqs = NoaaCurrents().plan(date(2026, 12, 1), date(2026, 12, 31))
    assert len(reqs) == len(STATIONS) == 19
    assert {r.params["product"] for r in reqs} == {"currents_predictions"}
    assert reqs[0].params["time_zone"] == "gmt" and reqs[0].params["units"] == "metric"
    assert NoaaCurrents.max_chunk_days == 31


def test_events_keep_sign_and_convert_cm_per_s():
    src = NoaaCurrents()
    req = src.plan(date(2026, 12, 1), date(2026, 12, 1))[0]
    _, res = fetch_one(src, req, fixture_bytes("coops_currents_predictions_PCT1106_20261201.json"))
    got = [(r.timestamp_utc, r.aggregation, r.value) for r in res.observations]
    assert got == [("2026-12-01T02:11:00Z", "event_slack", 0.0),
                   ("2026-12-01T05:24:00Z", "event_max_ebb", pytest.approx(-2.324)),
                   ("2026-12-01T09:43:00Z", "event_slack", 0.0),
                   ("2026-12-01T13:12:00Z", "event_max_flood", pytest.approx(1.741))]
    r = res.observations[1]
    assert r.unit == "m/s" and r.original_value == "-232.4" and r.depth_m == 4.6
    assert json.loads(r.qualifier)["mean_ebb_dir_deg"] == 275
    assert (r.latitude, r.longitude) == (46.25283, -123.99083)


def test_range_error_fails_loudly_and_unknown_event_rejected():
    src = NoaaCurrents()
    req = src.plan(date(2026, 12, 1), date(2026, 12, 1))[0]
    with pytest.raises(ValueError):
        fetch_one(src, req, b'{"error": {"message": "Range Limit Exceeded: 31 days"}}')
    doc = json.loads(fixture_bytes("coops_currents_predictions_PCT1106_20261201.json"))
    doc["current_predictions"]["cp"][0]["Type"] = "weird"
    with pytest.raises(ValueError):
        fetch_one(src, req, json.dumps(doc).encode())
