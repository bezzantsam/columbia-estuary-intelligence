"""Sentinel first-scene path on synthetic arrays and synthetic station rows; no network."""
from datetime import date
import json
from pathlib import Path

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
           "aoi_pixels_full": int(inside.sum()), "tile_coverage_of_aoi": 1.0,
           "median_red_reflectance_ndwi_water": 0.02, "median_green_reflectance_ndwi_water": 0.03,
           "offshore_water_pixel_count": 8, "median_swir16_reflectance_offshore_water": 0.004,
           "offshore_water_fraction_above_haze_limit": 0.0}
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
    # 1.2: dark water with negative reflectance is kept, and the haze check exists.
    assert record["schema_version"] == "1.2" and "-0.0999" in record["quality_mask"]["reflectance_rule"]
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
    # A folder left by anything else is not written into either.
    (tmp_path / "SYNTHETIC_S2_B").mkdir()
    with pytest.raises(first_scene.FirstSceneError, match="not overwritten"):
        run(tmp_path, scene_id="SYNTHETIC_S2_B")
    with pytest.raises(first_scene.FirstSceneError, match="not in the search results"):
        run(tmp_path, scene_id="SYNTHETIC_S2_MISSING")


@pytest.mark.parametrize("scene_id", ["../outside/leaf", "{tmp}/outside/leaf", "..", ".", "", None, "a/b"])
def test_a_scene_id_that_is_not_a_plain_name_is_refused(tmp_path, offline, monkeypatch, scene_id):
    """The id comes from the catalog's answer and becomes a folder name."""
    scene_id = scene_id and scene_id.format(tmp=tmp_path)
    monkeypatch.setattr(sentinel, "search_scenes", lambda *a, **k: [item(scene_id)])
    output = tmp_path / "output"
    output.mkdir()
    with pytest.raises(first_scene.FirstSceneError, match="not a plain name"):
        run(output)
    assert [path.name for path in tmp_path.rglob("*")] == ["output"]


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


def test_partial_tile_cannot_inflate_the_clear_water_fraction(tmp_path, offline, monkeypatch):
    row, ndwi, water, masks = synthetic_layers()
    row = {**row, "aoi_pixels_full": row["pixel_count_in_aoi"] * 5, "tile_coverage_of_aoi": 0.2}
    monkeypatch.setattr(sentinel, "process_item_with_masks", lambda *a, **k: (row, ndwi, water, masks))
    record, _ = run(tmp_path, scene_id="SYNTHETIC_S2_A")
    usability = record["usability"]
    assert usability["clear_water_fraction"] == pytest.approx(10 / 80)
    assert "tile_covers_aoi" in usability["failed_checks"] and usability["usable_by_automated_criteria"] is False
    assert record["quality_mask"]["aoi_pixels_full"] == 80


@pytest.mark.parametrize("median, pixels, passes", [
    (0.0215, 8, True), (0.0216, 8, False), (None, 0, False),
    (0.001, 5, True), (0.001, 4, False)])      # the run asks for at least 5 water pixels: 4 offshore cannot vouch for a scene
def test_haze_or_too_little_offshore_water_makes_a_scene_unusable(tmp_path, offline, monkeypatch, median, pixels, passes):
    row, ndwi, water, masks = synthetic_layers()
    row = {**row, "median_swir16_reflectance_offshore_water": median, "offshore_water_pixel_count": pixels}
    monkeypatch.setattr(sentinel, "process_item_with_masks", lambda *a, **k: (row, ndwi, water, masks))
    record, _ = run(tmp_path, scene_id="SYNTHETIC_S2_A")
    usability = record["usability"]
    assert usability["checks"]["offshore_haze_measure_within_limit"] is passes
    assert usability["usable_by_automated_criteria"] is passes
    assert usability["failed_checks"] == ([] if passes else ["offshore_haze_measure_within_limit"])
    assert usability["haze_check"]["median_swir16_reflectance_offshore_water"] == median
    assert usability["haze_check"]["limit"] == 0.0215
    assert "pending" in usability["manual_review"]


def test_committed_records_were_made_with_the_current_rules():
    """The records in results/first_scenes are this code's own output, not older results under new rules."""
    paths = sorted((Path(__file__).resolve().parents[1] / "results" / "first_scenes").glob("*/first_scene_record.json"))
    assert len(paths) >= 30
    for path in paths:
        record = json.loads(path.read_text(encoding="utf-8"))
        usability, features = record["usability"], record["features"]
        assert record["schema_version"] == "1.2" and path.parent.name == features["scene_id"], path
        measure = features["median_swir16_reflectance_offshore_water"]
        assert usability["haze_check"]["limit"] == sentinel.HAZE_SWIR16_LIMIT
        assert usability["checks"]["offshore_haze_measure_within_limit"] is (
            measure is not None and measure <= sentinel.HAZE_SWIR16_LIMIT
            and features["offshore_water_pixel_count"] >= usability["min_water_pixels"]), path
        assert usability["usable_by_automated_criteria"] is all(usability["checks"].values()), path
        assert usability["manual_review"].startswith("pending"), path


def test_failed_write_leaves_no_folder(tmp_path, offline, monkeypatch):
    monkeypatch.setattr(fss, "save_mask_image", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        run(tmp_path, scene_id="SYNTHETIC_S2_A")
    assert list(tmp_path.iterdir()) == []


def test_tide_window_spans_utc_midnight(monkeypatch):
    calls = []
    monkeypatch.setattr(fss, "fetch_noaa", lambda start, end, **k: calls.append((start, end)) or [])
    fss.collect_tide_context("2025-08-22T23:55:00+00:00")
    assert calls[0] == (date(2025, 8, 22), date(2025, 8, 23))


def test_unknown_scene_classes_are_counted():
    row, ndwi, water, masks = synthetic_layers()
    masks["scl"][2, 2] = 255
    summary = fss.mask_summary(masks, water)
    assert summary["scl_class_pixel_counts_in_aoi"]["unknown_class"] == 1
    assert sum(summary["scl_class_pixel_counts_in_aoi"].values()) == summary["pixels_in_aoi"]
