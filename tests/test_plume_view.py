"""Plume viewer: image maths and scene bookkeeping (offline; arrays here are test inputs, not observations).

What the page does with the reviews is in tests/pg/test_plume_page_script.py."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from estuary_intelligence import plume_view as pv
from estuary_intelligence.pg.scenes import find_record_files, read_record_file


def _bands():
    red = np.array([[-0.002, 0.03, 0.06, 0.20], [np.nan, 0.03, 0.03, 0.03]], "float32")
    scl = np.array([[6, 6, 6, 6], [0, 4, 9, 6]], "uint8")   # water x4 / none, land, cloud, water
    swir16 = np.array([[-0.001, 0.002, 0.002, 0.06], [np.nan, 0.2, 0.2, 0.004]], "float32")   # [0, 3] is hazy
    return {"red": red, "green": red.copy(), "blue": red.copy(), "swir16": swir16, "scl": scl}


def test_ramp_is_clipped_to_the_fixed_range_and_monotonic_in_brightness():
    cols = pv.ramp_colours(np.array([[-1.0, 0.0, 0.03, 0.06, 9.0]], "float32"))[0]
    assert tuple(cols[0]) == tuple(cols[1]) == pv.PROXY_RAMP[0][1]
    assert tuple(cols[3]) == tuple(cols[4]) == pv.PROXY_RAMP[-1][1]
    brightness = cols.astype(int).sum(axis=1)
    assert list(brightness) == sorted(brightness)


def test_water_colour_paints_only_classified_water_without_haze():
    bands = _bands()
    base = pv.true_colour(bands)
    img, stats = pv.water_colour(bands, base)
    assert tuple(img[1, 0]) == (16, 18, 22)                       # no tile data
    assert tuple(img[1, 2]) == (118, 124, 134)                    # cloud stays flat grey
    assert img[1, 1, 0] == img[1, 1, 1] == img[1, 1, 2]           # land is grey, never on the colour scale
    assert tuple(img[0, 2]) == pv.PROXY_RAMP[-1][1]
    # Dark water whose red came out slightly below zero is water: painted at the dark end and counted.
    assert tuple(img[0, 0]) == pv.PROXY_RAMP[0][1]
    # Bright at 1.6 um over water is haze, cloud, glint or foam: flat grey, never the bright end of the scale.
    assert tuple(img[0, 3]) == pv.HAZE_COLOUR
    assert stats["water_pixels"] == 5 and stats["haze_pixels"] == 1
    assert stats["cloud_pixels"] == 1 and stats["data_pixels"] == 7
    assert abs(stats["red_median_water"] - 0.03) < 1e-6


def test_water_without_a_value_at_1_6_um_is_not_painted():
    bands = _bands()
    bands["swir16"][0, 2] = np.nan                                # cannot be judged for haze
    img, stats = pv.water_colour(bands, pv.true_colour(bands))
    assert tuple(img[0, 2]) == pv.HAZE_COLOUR
    assert stats["haze_pixels"] == 2
    assert abs(stats["red_median_water"] - 0.03) < 1e-6 and stats["red_p95_water"] < 0.031


def test_mosaic_leaves_out_no_data_and_values_clamped_at_the_floor(monkeypatch):
    # First tile: no data (0), the clamped floor (1), the lowest measured value (2), water. Second tile: 1300.
    raw = {"a": np.array([[0, 1, 2, 1300]], "uint16"), "b": np.array([[1, 1300, 1300, 1300]], "uint16")}
    monkeypatch.setattr(pv, "_valid_asset_href", lambda asset: asset["href"])
    monkeypatch.setattr(pv, "read_on_grid", lambda href, grid, nearest=False:
                        np.full((1, 4), 6, "uint8") if nearest else raw[href])
    asset = lambda href: {"href": href, "raster:bands": [{"scale": 0.0001, "offset": -0.1}]}
    tiles = [{"assets": {name: asset(href) for name in ("red", "green", "blue", "swir16", "scl")}} for href in raw]
    red = pv.mosaic(tiles[:1], {"width": 4, "height": 1})["red"][0]
    assert np.isnan(red[:2]).all() and np.allclose(red[2:], [-0.0998, 0.03], atol=1e-6)
    both = pv.mosaic(tiles, {"width": 4, "height": 1})["red"][0]
    assert np.isnan(both[0]) and abs(both[1] - 0.03) < 1e-6       # the overlapping tile fills what the first lacks
    assert abs(both[2] + 0.0998) < 1e-6


def test_a_rejected_scene_is_never_painted_on_the_colour_scale():
    bands = _bands()
    img, stats = pv.water_colour(bands, pv.true_colour(bands), rejected=True)
    assert {tuple(img[r, c]) for r, c in ((0, 0), (0, 1), (0, 2), (0, 3), (1, 3))} == {pv.HAZE_COLOUR}
    assert stats["red_median_water"] is None and stats["red_p95_water"] is None


def _record(offshore_water_pixels=60_000, **failed):
    checks = {name: True for name in ("clear_water_fraction_at_least_minimum", "water_level_matched", "wind_matched",
                                      "discharge_matched", "tile_covers_aoi", "offshore_haze_measure_within_limit")}
    checks.update({name: False for name in failed})
    return {"usability": {"checks": checks, "manual_review": "pending: inspect the preview", "min_water_pixels": 50_000,
                          "haze_check": {"offshore_water_pixels": offshore_water_pixels}}}


def test_scene_status_separates_a_rejected_image_from_a_missing_station_reading():
    passed = pv.scene_status(_record())
    assert passed == {"image_rejected": False, "image_failed": [], "station_missing": []}
    hazy = pv.scene_status(_record(offshore_haze_measure_within_limit=False, wind_matched=False))
    assert hazy["image_rejected"] is True
    # The reason given for a rejected image names only what is wrong with the image.
    assert hazy["image_failed"] == ["haze, thin cloud or sun glint over most of the offshore water in view"]
    assert hazy["station_missing"] == ["no wind reading"]
    # The same check fails when there is too little offshore water to judge; that is not called haze.
    hidden = pv.scene_status(_record(offshore_water_pixels=49_999, offshore_haze_measure_within_limit=False))
    assert hidden["image_failed"] == ["too little offshore water in view to judge haze or sun glint"]
    calm = pv.scene_status(_record(wind_matched=False))
    assert calm["image_rejected"] is False and calm["station_missing"] == ["no wind reading"]
    # A check this page has no wording for is shown by its own name and rejects the image.
    unknown = _record()
    unknown["usability"]["checks"]["synthetic_new_check"] = False
    assert pv.scene_status(unknown)["image_failed"] == ["synthetic_new_check"]
    assert pv.scene_status(unknown)["image_rejected"] is True


def test_page_and_video_wording_says_what_is_measured_and_shows_rejections():
    page = pv.TEMPLATE.read_text(encoding="utf-8")
    text = page.lower()
    for claim in ("more turbid", "clearer", "clear sentinel-2 passes", "muddy"):
        assert claim not in text, claim
    for needed in ("lower red reflectance", "higher red reflectance", "passed the automated image checks",
                   "rejected by automated checks", "rejected by a person"):
        assert needed in text, needed


def test_no_video_is_written_when_no_image_passed(tmp_path):
    with pytest.raises(RuntimeError, match="every image was rejected"):
        pv.write_video([], tmp_path / "plume.mp4")


def test_same_pass_keeps_only_tiles_of_that_acquisition_inshore_first():
    items = [{"id": "S2C_T10TCS_20250414T191846_L2A"}, {"id": "S2C_T10TDS_20250414T191846_L2A"},
             {"id": "S2A_T10TDS_20250414T191846_L2A"}, {"id": "S2C_T10TDS_20250415T191846_L2A"}]
    got = [i["id"] for i in pv.same_pass(items, "S2C_T10TDS_20250414T191846_L2A")]
    assert got == ["S2C_T10TDS_20250414T191846_L2A", "S2C_T10TCS_20250414T191846_L2A"]


REJECTED, PASSED, ALSO_PASSED = ("S2C_T10TDS_20250713T192138_L2A", "S2B_T10TDS_20250916T191932_L2A",
                                 "S2C_T10TDS_20251001T191946_L2A")


@pytest.fixture
def build(tmp_path, monkeypatch):
    """The whole build with a stubbed catalog and bands: ``build(records, reviews)`` returns the payload, the page
    and the days in the video."""
    monkeypatch.setattr(pv, "target_grid", lambda: {"bounds": (380000.0, 5100000.0, 380120.0, 5100060.0), "width": 4, "height": 2})
    monkeypatch.setattr(pv, "search_scenes", lambda aoi, start, end, cloud, session=None: [
        {"id": scene_id, "properties": {}} for scene_id in (REJECTED, PASSED, ALSO_PASSED) if start.strftime("%Y%m%d") in scene_id])
    monkeypatch.setattr(pv, "mosaic", lambda items, grid: _bands())     # the same bands for every scene
    monkeypatch.setattr(pv, "video_frame", lambda base, proxy, acquired, context: acquired[:10])

    def run(records: dict, reviews=()):
        for scene_id, record in records.items():
            stamp = f"{scene_id[11:15]}-{scene_id[15:17]}-{scene_id[17:19]}T19:22:00+00:00"
            record.update(provider="sentinel-2-l2a", selection={"considered": [{"id": scene_id, "acquired": stamp}]})
            folder = tmp_path / "records" / scene_id
            folder.mkdir(parents=True)
            (folder / "first_scene_record.json").write_text(json.dumps(record))
        lines = [{"provider": "sentinel-2-l2a", "provider_scene_id": scene_id, "status": status, "note": note, "reviewed_at_utc": when,
                  "record_sha256": sha or hashlib.sha256((tmp_path / "records" / scene_id / "first_scene_record.json").read_bytes()).hexdigest()}
                 for scene_id, status, note, when, sha in reviews]
        file = tmp_path / "scene_reviews.jsonl"
        if lines:
            file.write_text("".join(json.dumps(line) + "\n" for line in lines))
        page, shown = tmp_path / "index.html", []
        monkeypatch.setattr(pv, "write_video", lambda frames, output: shown.extend(frames))
        payload = pv.build(tmp_path / "records", page, video=tmp_path / "plume.mp4", reviews_file=file, log=lambda text: None)
        return payload, page.read_text(encoding="utf-8"), shown
    return run


def test_page_gives_no_water_value_for_a_rejected_scene_and_does_for_a_passed_one(build):
    """The record's rejection reaches the picture and the numbers. There is no reviews file: nobody reviewed anything."""
    payload, page, shown = build({REJECTED: _record(offshore_haze_measure_within_limit=False), PASSED: _record(wind_matched=False)})
    rejected, passed = payload["scenes"]
    assert shown == ["2025-09-16"]                                      # the video does not play the rejected image
    assert rejected["status"]["image_rejected"] is True and passed["status"]["image_rejected"] is False
    assert rejected["stats"]["red_median_water"] is None and rejected["stats"]["red_p95_water"] is None
    assert abs(passed["stats"]["red_median_water"] - 0.03) < 1e-6
    assert rejected["true_colour"] == passed["true_colour"] and rejected["water_colour"] != passed["water_colour"]
    assert rejected["review"] is None and passed["review"] is None
    assert json.dumps(payload["scenes"], separators=(",", ":")).replace("</", "<\\/") in page


def test_an_image_that_a_person_rejected_is_not_in_the_video_and_the_page_knows_why(build):
    note, when = "TEST: </script><b>haze</b> in the west", "2026-12-27T12:00:00Z"
    payload, page, shown = build({PASSED: _record(), ALSO_PASSED: _record()},
                                 [(PASSED, "accepted", "TEST: clear", "2026-12-26T12:00:00Z", None), (PASSED, "rejected", note, when, None),
                                  (ALSO_PASSED, "accepted", "TEST: clear", when, None)])
    first, second = payload["scenes"]
    assert shown == ["2025-10-01"]
    # In the words of GET /scenes, so the page reads both in the same way.
    assert first["review"] == {"manual_review_status": "rejected", "manual_review_note": note, "manual_reviewed_at_utc": when}
    assert second["review"]["manual_review_status"] == "accepted"
    # The image stays as it is: only the slideshow leaves it out, and the person can change their mind without a new build.
    assert first["water_colour"] == second["water_colour"] and first["stats"] == second["stats"]
    assert page.count("</script>") == 1                                 # a note cannot end the script


@pytest.mark.parametrize("review", [(PASSED, "rejected", "TEST: haze", "2026-12-27T12:00:00Z", "b" * 64),
                                    (PASSED, "pending", None, "2026-12-27T12:00:00Z", None)], ids=["of an earlier record", "taken back"])
def test_a_review_that_is_due_again_counts_as_none(build, review):
    payload, _, shown = build({PASSED: _record()}, [review])
    assert shown == ["2025-09-16"] and payload["scenes"][0]["review"] is None


def test_a_reviews_file_that_cannot_be_read_stops_the_build_before_it_downloads(tmp_path, monkeypatch):
    monkeypatch.setattr(pv, "search_scenes", lambda *a, **k: pytest.fail("a download"))
    (tmp_path / "scene_reviews.jsonl").write_text("{}\n")
    with pytest.raises(RuntimeError, match="scene_reviews.jsonl line 1 is not a review"):
        pv.build(Path("results/first_scenes"), tmp_path / "index.html", reviews_file=tmp_path / "scene_reviews.jsonl")


def test_the_command_reads_the_reviews_of_this_checkout_unless_it_gets_another_file(tmp_path, monkeypatch):
    used = []
    monkeypatch.setattr(pv, "build", lambda *a, **k: used.append(k["reviews_file"]) or {"scenes": [], "width": 1, "height": 1})
    assert pv.main([]) == 0 and pv.main(["--reviews-file", str(tmp_path / "trial.jsonl")]) == 0
    root = Path(__file__).resolve().parents[1]
    assert used == [root / "results" / "scene_reviews.jsonl", tmp_path / "trial.jsonl"]


def test_the_page_is_built_without_the_database_package():
    code = ("import sys; sys.modules['psycopg'] = None\nfrom pathlib import Path\nfrom estuary_intelligence import plume_view as pv\n"
            "assert pv.read_reviews(Path('no-such-file')) == {}")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr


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
    scenes = pv.recorded_scenes(Path(__file__).resolve().parents[1] / "results" / "first_scenes")
    assert len(scenes) >= 5
    stamps = [s["acquired_utc"] for s in scenes]
    assert stamps == sorted(stamps) and all("T10TDS" in s["scene_id"] for s in scenes)


def test_a_review_is_found_under_the_names_that_the_database_has_for_the_scene():
    folder = Path(__file__).resolve().parents[1] / "results" / "first_scenes"
    loaded = [read_record_file(path).scene for path in find_record_files(folder)]
    assert {(s["provider"], s["scene_id"], s["record_sha256"]) for s in pv.recorded_scenes(folder)} == {
        (s["provider"], s["provider_scene_id"], s["record_sha256"]) for s in loaded}


def test_video_caption_states_missing_readings_instead_of_filling_them():
    when, conditions = pv.caption_text("2025-04-14T19:22:02.954000+00:00", {"flow_ft3s": 310000.0, "tide_direction": "rising"})
    assert when == "14 April 2025"
    assert conditions == "River flow 310,000 cubic feet per second  ·  Rising tide at Astoria"
    _, blank = pv.caption_text("2025-04-14T19:22:02+00:00", {"flow_ft3s": None, "tide_direction": None})
    assert blank == "River flow: no reading  ·  Tide: no reading"


def test_video_frame_has_both_pictures_and_an_even_size_for_the_encoder():
    bands = _bands()
    base = pv.true_colour(bands)
    proxy, _ = pv.water_colour(bands, base)
    context = {"flow_ft3s": 1.0, "tide_direction": "falling"}
    frame = pv.video_frame(base, proxy, "2025-04-14T19:22:02+00:00", context)
    w, h = pv.VIDEO_PANEL
    assert frame.size == (2 * w, h + pv.VIDEO_CAPTION_H) and frame.size[0] % 8 == 0 and frame.size[1] % 8 == 0
    assert frame.getpixel((w + w // 4, h // 8)) == pv.PROXY_RAMP[1][1] or frame.getpixel((w + 10, h - 10)) != (12, 14, 18)


def test_video_holds_each_pass_and_writes_a_playable_file(tmp_path):
    pytest.importorskip("imageio_ffmpeg")
    from PIL import Image
    frames = [Image.new("RGB", (64, 48), c) for c in ((200, 0, 0), (0, 0, 200))]
    out = tmp_path / "v" / "plume.mp4"
    pv.write_video(frames, out)
    assert out.stat().st_size > 500 and out.read_bytes()[4:8] == b"ftyp"
