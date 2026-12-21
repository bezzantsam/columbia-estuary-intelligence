"""First-scene run on synthetic responses only; never calls Planet, NOAA or USGS."""
from datetime import date
import json

import pytest
import requests

from estuary_intelligence import first_scene
from estuary_intelligence.first_scene import (
    FirstSceneError, assess_usability, check_account, download_asset, main,
    match_station, rank_candidates, resolve_api_key, run_first_scene,
)
from estuary_intelligence.synthetic import DOWNLOAD_ROOT, SyntheticResponse, SyntheticSession

AOI = {"type": "Polygon", "coordinates": [[
    [-124.17, 46.175], [-123.91, 46.175], [-123.91, 46.345],
    [-124.17, 46.345], [-124.17, 46.175],
]]}
START, END = date(2026, 7, 1), date(2026, 8, 1)
KEY = "TEST_KEY_NEVER_PERSIST"


def run(tmp_path, **kwargs):
    options = dict(aoi=AOI, start=START, end=END, output_dir=tmp_path / "out",
                   raw_dir=tmp_path / "raw", poll_seconds=0.0)
    options.update(kwargs)
    return run_first_scene(**options)


def downloads(session):
    return [url for method, url in session.calls if url.startswith(DOWNLOAD_ROOT)]


def test_dry_run_covers_whole_path_and_is_labelled_synthetic(tmp_path):
    record, path = run(tmp_path, dry_run=True)
    saved = json.loads(path.read_text())
    assert saved == record
    assert record["mode"] == "dry_run_synthetic"
    assert "SYNTHETIC" in record["data_origin"]
    # The clearest catalog scene lacks download permission and must be skipped.
    assert [c["readiness"] for c in record["selection"]["considered"]] == [
        "download_not_authorized", "permissions_confirmed_activation_needed"]
    scene_id = record["selection"]["scene"]["id"]
    assert scene_id == "SYNTHETIC_20260701_B"
    assert record["account_check"]["verified"] is True
    features = record["scene_provenance"]["features"]
    assert features["pixel_count"] == 90000
    assert features["water_pixel_count"] == 60600  # 66,000 water pixels minus 5,400 under cloud
    assert features["clear_valid_fraction"] == pytest.approx(0.94)
    assert set(record["scene_provenance"]["inputs"]) == {"surface_reflectance", "udm2"}
    stations = record["station_context"]
    assert stations["noaa_water_level"]["observation"]["timestamp_utc"] == "2026-07-01T19:18:00+00:00"
    assert stations["noaa_wind"]["matched"] and stations["usgs_tidally_filtered_discharge"]["matched"]
    assert record["usability"]["usable_by_automated_criteria"] is True
    assert record["usability"]["manual_review"].startswith("pending")
    for name in ("scene_features.csv", "scene_preview.png", "scene_provenance.json"):
        assert (path.parent / name).exists()
    assert "token=" not in path.read_text() and "location" not in path.read_text()


def test_dry_run_command_can_be_repeated(tmp_path, capsys):
    args = ["--start", "2026-07-01", "--end", "2026-08-01", "--dry-run", "--output-dir", str(tmp_path / "o")]
    main(args)
    main(args)
    assert "SYNTHETIC DRY RUN (no real data)" in capsys.readouterr().out


def test_missing_key_fails_loudly_before_any_request(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("PLANET_API_KEY", raising=False)
    monkeypatch.delenv("PL_API_KEY", raising=False)
    monkeypatch.setattr(first_scene.requests, "get", lambda *a, **k: pytest.fail("network used"))
    with pytest.raises(SystemExit) as exit_info:
        main(["--start", "2026-07-01", "--end", "2026-08-01", "--output-dir", str(tmp_path)])
    assert exit_info.value.code == 1
    assert "No Planet API key found" in capsys.readouterr().err


def test_key_variable_precedence():
    assert resolve_api_key({"PL_API_KEY": "old", "PLANET_API_KEY": " new "}) == "new"
    assert resolve_api_key({"PL_API_KEY": "old", "PLANET_API_KEY": ""}) == "old"
    assert resolve_api_key({}) == ""


def test_network_failure_is_reported_without_details(tmp_path):
    class Offline:
        def get(self, *args, **kwargs):
            raise requests.ConnectionError(f"proxy refused {KEY}")
    with pytest.raises(FirstSceneError, match="Cannot reach api.planet.com") as error:
        run(tmp_path, api_key=KEY, session=Offline())
    assert KEY not in str(error.value)
    assert not (tmp_path / "raw").exists()


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_key_stops_the_run(status):
    class Rejecting:
        def get(self, *args, **kwargs):
            return SyntheticResponse({"message": KEY}, status=status)
    with pytest.raises(FirstSceneError, match=f"HTTP {status}"):
        check_account(KEY, session=Rejecting())


class AccountSession(SyntheticSession):
    """Synthetic session with a replaceable account answer."""

    def __init__(self, account):
        super().__init__(START)
        self.account = account

    def get(self, url, params=None, **kwargs):
        if url.endswith("/my/subscriptions"):
            self.calls.append(("GET", url))
            return self.account
        return super().get(url, params=params, **kwargs)


def test_unreadable_quota_stops_before_catalog_unless_accepted(tmp_path):
    session = AccountSession(SyntheticResponse({"unexpected": True}))
    with pytest.raises(FirstSceneError, match="--accept-unverified-quota"):
        run(tmp_path, api_key=KEY, session=session)
    assert [method for method, _ in session.calls] == ["GET"] and not downloads(session)
    record, path = run(tmp_path, api_key=KEY, session=session, accept_unverified_quota=True)
    assert record["mode"] == "live"  # live code path, synthetic session
    assert record["account_check"] == {
        "endpoint": "auth/v1/experimental/public/my/subscriptions", "verified": False,
        "subscriptions": [], "active_quota_remaining_sqkm": None,
        "error_code": "account_response_unrecognized"}
    assert KEY not in path.read_text()


@pytest.mark.parametrize("subscription, message", [
    ({"state": "active", "quota_sqkm": 100, "quota_used": 100, "active_to": "2999-01-01T00:00:00Z"},
     "no remaining quota"),
    ({"state": "active", "quota_sqkm": 100, "quota_used": 1, "active_to": "2020-01-01T00:00:00Z"},
     "access period has ended"),
])
def test_exhausted_or_expired_access_stops_before_download(tmp_path, subscription, message):
    session = AccountSession(SyntheticResponse([subscription]))
    with pytest.raises(FirstSceneError, match=message):
        run(tmp_path, api_key=KEY, session=session, accept_unverified_quota=True)
    assert not downloads(session)


def test_account_fields_are_allowlisted():
    session = AccountSession(SyntheticResponse([{
        "state": "active", "quota_sqkm": 500, "quota_used": 120.5, "plan": {"name": "E&R"},
        "active_to": "2999-01-01T00:00:00Z", "organization": {"name": "PRIVATE"}, "url": "https://x/?k=PRIVATE"}]))
    account = check_account(KEY, session=session)
    assert account["verified"] and account["active_quota_remaining_sqkm"] == 379.5
    assert "PRIVATE" not in json.dumps(account)


def test_station_outage_fails_before_any_download(tmp_path):
    class StationOutage(SyntheticSession):
        def get(self, url, params=None, **kwargs):
            if "noaa.gov" in url:
                raise requests.ConnectionError("offline")
            return super().get(url, params=params, **kwargs)
    session = StationOutage(START)
    with pytest.raises(FirstSceneError, match="Station request failed for noaa_water_level"):
        run(tmp_path, api_key=KEY, session=session)
    assert not downloads(session) and not session.activated


def test_no_permitted_scene_is_an_entitlement_failure(tmp_path):
    session = SyntheticSession(START)
    for meta in session.scenes.values():
        meta["download"] = False
    with pytest.raises(FirstSceneError, match="entitlement"):
        run(tmp_path, api_key=KEY, session=session)
    assert not downloads(session)


def test_existing_live_record_is_never_overwritten(tmp_path):
    run(tmp_path, api_key=KEY, session=SyntheticSession(START))
    second = SyntheticSession(START)
    with pytest.raises(FirstSceneError, match="already exists"):
        run(tmp_path, api_key=KEY, session=second)
    assert not downloads(second)


def test_rank_prefers_clear_then_low_cloud_then_recent():
    scenes = [
        {"id": "a", "clear_percent": 80, "cloud_cover": 0.1, "acquired": "2026-07-02T19:00:00Z"},
        {"id": "b", "clear_percent": 95, "cloud_cover": 0.2, "acquired": "2026-07-01T19:00:00Z"},
        {"id": "c", "clear_percent": 95, "cloud_cover": 0.1, "acquired": "2026-07-01T19:00:00Z"},
        {"id": "d", "clear_percent": 95, "cloud_cover": 0.1, "acquired": "2026-07-05T19:00:00Z"},
        {"id": "e", "clear_percent": None, "cloud_cover": 0.0, "acquired": "2026-07-09T19:00:00Z"},
    ]
    assert [s["id"] for s in rank_candidates(scenes)] == ["d", "c", "b", "a", "e"]


def test_station_match_ignores_nulls_and_respects_tolerance():
    rows = [
        {"timestamp_utc": "2026-07-01T19:18:00+00:00", "value": None},
        {"timestamp_utc": "2026-07-01T19:00:00+00:00", "value": 1.5},
    ]
    near = match_station(rows, "2026-07-01T19:20:00+00:00", 30)
    assert near["matched"] and near["observation"]["value"] == 1.5 and near["nearest_offset_minutes"] == 20
    far = match_station(rows, "2026-07-01T19:20:00+00:00", 10)
    assert not far["matched"] and far["observation"] is None and far["non_null_records"] == 1
    assert match_station([], "2026-07-01T19:20:00+00:00", 10)["nearest_offset_minutes"] is None


def test_usability_reports_each_failed_check():
    features = {"water_pixel_count": 10, "pixel_count": 1000,
                "median_red_reflectance_water": 0.1, "median_green_reflectance_water": None}
    unmatched = {"matched": False}
    stations = {name: unmatched for name in (
        "noaa_water_level", "noaa_wind", "usgs_tidally_filtered_discharge", "usgs_instantaneous_discharge")}
    verdict = assess_usability(features, stations, min_clear_water_fraction=0.05, min_water_pixels=50000)
    assert verdict["usable_by_automated_criteria"] is False
    assert verdict["failed_checks"] == [
        "clear_water_fraction_at_least_minimum", "water_pixels_at_least_minimum",
        "red_and_green_medians_present", "water_level_matched", "wind_matched", "discharge_matched"]


def test_download_refuses_location_outside_planet(tmp_path):
    class Redirecting(SyntheticSession):
        def _asset(self, scene_id, name):
            return {"status": "active", "_permissions": ["download"],
                    "location": "https://example.com/steal?token=SECRET"}
    session = Redirecting(START)
    with pytest.raises(FirstSceneError, match="no valid download location") as error:
        download_asset(KEY, "SYNTHETIC_20260701_B", "ortho_udm2", tmp_path / "x.tif", session=session, poll_seconds=0)
    assert "SECRET" not in str(error.value) and not (tmp_path / "x.tif").exists()


def test_failed_activation_is_reported(tmp_path):
    class Failing(SyntheticSession):
        def _asset(self, scene_id, name):
            return {"status": "failed", "_permissions": ["download"]}
    with pytest.raises(FirstSceneError, match="activation of ortho_udm2 failed"):
        download_asset(KEY, "SYNTHETIC_20260701_B", "ortho_udm2", tmp_path / "x.tif",
                       session=Failing(START), poll_seconds=0)


def test_naive_expiry_date_is_read_as_utc_and_counts_as_expired():
    class Naive:
        def get(self, *a, **k):
            return SyntheticResponse([{"plan": {"name": "p"}, "state": "active", "active_to": "2020-01-01",
                                             "quota_sqkm": 100, "quota_used": 1}], 200)
    account = first_scene.check_account("k", session=Naive())
    assert account["subscriptions"][0]["expired"] is True and account["verified"] is False
