"""Sentinel first-scene path on synthetic arrays and synthetic station rows; no network."""
from datetime import date
import json

import numpy as np
import pytest

from estuary_intelligence import first_scene, first_scene_sentinel as fss, sentinel

AOI = {"type": "Polygon", "coordinates": [[[-124.2, 46.1], [-123.9, 46.1], [-123.9, 46.4], [-124.2, 46.4], [-124.2, 46.1]]]}
ACQUIRED = "2025-08-22T19:22:01.484000Z"


def item(scene_id="SYNTHETIC_S2_A"):
    return {"id": scene_id, "geometry": {"type": "Polygon", "coordinates": [[[-125, 45], [-123, 45], [-123, 47], [-125, 47], [-125, 45]]]},
            "properties": {"datetime": ACQUIRED, "eo:cloud_cover": 1.5, "platform": "sentinel-2c", "grid:code": "MGRS-10TDS"}}


def level(stamp, value):
    return {"timestamp_utc": stamp, "value": value, "units": "m", "station": "synthetic"}


def synthetic_layers():
    scl = np.full((4, 5), 6, dtype="uint8")
    scl[0, :] = 9                      # cloud
    scl[1, 0] = 4                      # vegetation
    inside = np.ones((4, 5), dtype=bool)
    inside[:, 4] = False
    valid = inside & np.isin(scl, sentinel.CLEAR_SCL)
    valid[3, 0] = False                # kept class, reflectance out of range
    water = valid & (scl == 6)
    ndwi = np.where(water, 0.4, np.nan).astype("float32")
    row = {"scene_id": "SYNTHETIC_S2_A", "pixel_count_in_aoi": int(inside.sum()), "ndwi_water_pixel_count": int(water.sum()),
           "median_red_reflectance_ndwi_water": 0.02, "median_green_reflectance_ndwi_water": 0.03}
    return row, ndwi, water, {"scl": scl, "inside": inside, "valid": valid}


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(sentinel, "search_scenes", lambda *a, **k: [item("SYNTHETIC_S2_B"), item()])
    monkeypatch.setattr(sentinel, "process_item_with_masks", lambda *a, **k: synthetic_layers())
    monkeypatch.setattr(first_scene, "collect_station_context", lambda acquired, session=None: {
        name: {"matched": True, "observation": {"value": 1.0}} for name in
        ("noaa_water_level", "noaa_wind", "usgs_tidally_filtered_discharge", "usgs_instantaneous_discharge")})
    monkeypatch.setattr(fss, "fetch_noaa", lambda *a, **k: [level("2025-08-22T16:24:00+00:00", 0.5),
                                                              level("2025-08-22T19:24:00+00:00", 1.75)])


def run(tmp_path, **kwargs):
    return fss.run_sentinel_scene(aoi=AOI, start=date(2025, 8, 22), end=date(2025, 8, 23), max_cloud=0.25, limit=10,
                                  output_dir=tmp_path, min_clear_water_fraction=0.05, min_water_pixels=5, **kwargs)


def test_record_holds_scene_mask_counts_stations_and_tide(tmp_path, offline):
    record, path = run(tmp_path, scene_id="SYNTHETIC_S2_A")
    saved = json.loads(path.read_text())
    assert saved == record and record["provider"] == "sentinel-2-l2a" and record["mode"] == "live"
    mask = record["quality_mask"]
    assert mask["pixels_in_aoi"] == 16 and mask["scl_class_pixel_counts_in_aoi"]["cloud_high_probability"] == 4
    assert mask["excluded_by_scene_classification"] == 4
    assert mask["excluded_by_band_presence_or_reflectance_range"] == 1
    assert mask["excluded_pixels"] == 5 and mask["clear_valid_pixels"] == 11 and mask["clear_ndwi_water_pixels"] == 10
    tide = record["tide_context"]["cape_disappointment_9440581"]
    assert tide["change_m"] == 1.25 and tide["direction"] == "rising"
    assert record["usability"]["usable_by_automated_criteria"] is True
    assert "pending" in record["usability"]["manual_review"]
    assert "not turbidity" in record["scientific_caveat"].lower()
    for name in record["outputs"]:
        assert (path.parent / name).stat().st_size > 0
    assert not list(path.parent.glob("*.tif"))


def test_existing_record_is_not_overwritten_and_unknown_scene_is_refused(tmp_path, offline):
    run(tmp_path, scene_id="SYNTHETIC_S2_A")
    with pytest.raises(first_scene.FirstSceneError, match="not overwritten"):
        run(tmp_path, scene_id="SYNTHETIC_S2_A")
    with pytest.raises(first_scene.FirstSceneError, match="not in the search results"):
        run(tmp_path, scene_id="SYNTHETIC_S2_MISSING")


def test_tide_change_is_never_interpolated():
    rows = [level("2025-08-22T16:00:00+00:00", 0.5), level("2025-08-22T19:24:00+00:00", 1.75)]
    result = fss.tide_change(rows, "2025-08-22T19:22:01+00:00")
    assert result["before"] is None and result["change_m"] is None and result["direction"] is None
    rows[0] = level("2025-08-22T16:24:00+00:00", None)
    assert fss.tide_change(rows, "2025-08-22T19:22:01+00:00")["change_m"] is None
    falling = [level("2025-08-22T16:24:00+00:00", 2.0), level("2025-08-22T19:24:00+00:00", 1.4)]
    assert fss.tide_change(falling, "2025-08-22T19:22:01+00:00")["direction"] == "falling"


def test_command_routes_to_sentinel_and_rejects_dry_run(tmp_path, offline, capsys):
    first_scene.main(["--provider", "sentinel", "--start", "2025-08-22", "--end", "2025-08-23",
                      "--aoi", "config/aoi.geojson", "--output-dir", str(tmp_path), "--min-water-pixels", "5"])
    out = capsys.readouterr().out
    assert "Sentinel-2, open data" in out and "not turbidity" in out
    with pytest.raises(SystemExit):
        first_scene.main(["--provider", "sentinel", "--start", "2025-08-22", "--end", "2025-08-23", "--dry-run"])
