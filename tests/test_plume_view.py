"""Plume viewer: image maths and scene bookkeeping (offline; arrays here are test inputs, not observations)."""
import numpy as np

from estuary_intelligence import plume_view as pv


def _bands():
    red = np.array([[0.00, 0.03, 0.06, 0.20], [np.nan, 0.03, 0.03, 0.03]], "float32")
    scl = np.array([[6, 6, 6, 6], [0, 4, 9, 6]], "uint8")   # water x4 / none, land, cloud, water
    return {"red": red, "green": red.copy(), "blue": red.copy(), "scl": scl}


def test_ramp_is_clipped_to_the_fixed_range_and_monotonic_in_brightness():
    cols = pv.ramp_colours(np.array([[-1.0, 0.0, 0.03, 0.06, 9.0]], "float32"))[0]
    assert tuple(cols[0]) == tuple(cols[1]) == pv.PROXY_RAMP[0][1]
    assert tuple(cols[3]) == tuple(cols[4]) == pv.PROXY_RAMP[-1][1]
    brightness = cols.astype(int).sum(axis=1)
    assert list(brightness) == sorted(brightness)


def test_water_colour_only_paints_classified_water_with_positive_reflectance():
    bands = _bands()
    base = pv.true_colour(bands)
    img, stats = pv.water_colour(bands, base)
    assert tuple(img[1, 0]) == (16, 18, 22)                       # no tile data
    assert tuple(img[1, 2]) == (118, 124, 134)                    # cloud stays flat grey
    assert img[1, 1, 0] == img[1, 1, 1] == img[1, 1, 2]           # land is grey, never on the colour scale
    assert tuple(img[0, 2]) == pv.PROXY_RAMP[-1][1] == tuple(img[0, 3])
    # red == 0 is not a usable reflectance, so that water pixel is not counted or painted.
    assert stats["water_pixels"] == 4 and stats["cloud_pixels"] == 1 and stats["data_pixels"] == 7
    assert abs(stats["red_median_water"] - 0.045) < 1e-6


def test_same_pass_keeps_only_tiles_of_that_acquisition_inshore_first():
    items = [{"id": "S2C_T10TCS_20250414T191846_L2A"}, {"id": "S2C_T10TDS_20250414T191846_L2A"},
             {"id": "S2A_T10TDS_20250414T191846_L2A"}, {"id": "S2C_T10TDS_20250415T191846_L2A"}]
    got = [i["id"] for i in pv.same_pass(items, "S2C_T10TDS_20250414T191846_L2A")]
    assert got == ["S2C_T10TDS_20250414T191846_L2A", "S2C_T10TCS_20250414T191846_L2A"]


def test_scene_context_copies_matched_readings_and_leaves_missing_ones_empty():
    record = {
        "station_context": {
            "noaa_water_level": {"matched": True, "observation": {"value": 1.069}},
            "noaa_wind": {"matched": False, "observation": None},
            "usgs_tidally_filtered_discharge": {"matched": True, "observation": {"value": 310000.0}},
            "usgs_instantaneous_discharge": {"matched": True, "observation": {"value": -97600.0}},
        },
        "tide_context": {"astoria_9439040": {"change_m": 1.129, "direction": "rising", "lookback_hours": 3}},
    }
    ctx = pv.scene_context(record)
    assert ctx["water_level_m"] == 1.069 and ctx["tide_direction"] == "rising"
    assert ctx["flow_ft3s"] == 310000.0 and ctx["flow_m3s"] == 8778
    assert ctx["flow_instant_m3s"] == -2764          # upstream flow on a flood tide stays negative
    assert ctx["wind_ms"] is None and ctx["wind_direction_deg"] is None


def test_recorded_scenes_reads_the_committed_records_in_time_order():
    from pathlib import Path
    scenes = pv.recorded_scenes(Path(__file__).resolve().parents[1] / "results" / "first_scenes")
    assert len(scenes) >= 5
    stamps = [s["acquired_utc"] for s in scenes]
    assert stamps == sorted(stamps) and all("T10TDS" in s["scene_id"] for s in scenes)
