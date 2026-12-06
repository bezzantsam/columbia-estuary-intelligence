"""Synthetic checks for ordering, overlap grouping and partial station access."""
from datetime import date
import json
from types import SimpleNamespace

import requests
import pytest

from estuary_intelligence import fast_optical_replay as replay


def item(scene_id, acquired, cloud, right=1):
    footprint = {"type": "Polygon", "coordinates": [[(0, 0), (right, 0), (right, 1), (0, 1), (0, 0)]]}
    return {"id": scene_id, "collection": replay.COLLECTION, "geometry": footprint,
            "properties": {"datetime": acquired + "Z", "eo:cloud_cover": cloud}}


def test_ranking_groups_adjacent_tiles_and_prioritizes_full_footprints():
    preferred = item("S2B_T10TDS_20260713T191733_L2A", "2026-07-13T19:21:41", 0.1)
    companion = item("S2B_T10TCS_20260713T191733_L2A", "2026-07-13T19:21:45", 0.0, right=0.001)
    cloudier = item("S2A_T10TDS_20260710T191830_L2A", "2026-07-10T19:21:57", 56.8)
    partial = item("S2A_T10TDS_20260720T191830_L2A", "2026-07-20T19:21:57", 0, right=0.2)
    start, end = replay.day_bounds(date(2026, 7, 8), date(2026, 8, 1))
    groups = replay.rank_groups([companion, partial, cloudier, preferred], (0, 0, 1, 1), start, end)
    assert [[scene["id"] for scene, _ in group] for group in groups] == [
        [preferred["id"], companion["id"]], [cloudier["id"]], [partial["id"]],
    ]


def test_partial_station_access_distinguishes_blocked_empty_and_null(monkeypatch):
    def blocked(*_):
        raise requests.ConnectionError("synthetic failure")

    def empty(*_):
        return []

    def null(*_):
        return [{"timestamp_utc": "2026-07-13T19:24:00+00:00", "value": None, "datum": "MLLW"}]

    monkeypatch.setattr(replay, "SOURCE_FETCHERS", {name: empty for name in replay.SOURCE_FETCHERS} |
                        {"noaa-water": null, "usgs-tidal-flow": blocked})
    group = [({"id": replay.SEEDS[0], "acquired": "2026-07-13T19:21:41.448+00:00"}, {})]
    report = replay.station_context(group)
    matches = report["matches"][0]["stations"]
    assert matches["usgs-tidal-flow"] == {"status": "provider_blocked", "offset_seconds": None, "observation": None}
    assert matches["noaa-water"]["status"] == "null_value"
    assert matches["noaa-water"]["observation"]["value"] is None
    assert matches["noaa-water"]["offset_seconds"] == 138.552
    assert matches["usgs-discharge"]["status"] == "no_match"
    assert report["coverage"]["usgs-tidal-flow"] is None


def test_conflicting_tile_calibration_blocks_replay():
    scene = item(replay.SEEDS[0], "2026-07-13T19:21:41", 1)
    start, end = replay.day_bounds(date(2026, 7, 13), date(2026, 7, 14))
    items = [dict(scene, assets={"red": {"raster:bands": [{"offset": offset}]}}) for offset in (0, -0.1)]
    with pytest.raises(ValueError, match="Conflicting STAC asset metadata"):
        replay.rank_groups(items, (0, 0, 1, 1), start, end)


def test_blocked_search_omits_provider_exception_text(monkeypatch):
    def unavailable(_):
        raise requests.ConnectionError("synthetic private request detail")

    monkeypatch.setattr(replay, "_fetch_stac", unavailable)
    receipt, groups = replay.search(date(2026, 7, 13), date(2026, 7, 14), (0, 0, 1, 1))
    assert receipt["status"] == "blocked"
    assert groups == []
    assert "private request detail" not in json.dumps(receipt)


@pytest.mark.parametrize("baseline_day", ["2026-07-03", "2026-07-13"])
def test_seed_order_and_limit_with_fallback(tmp_path, monkeypatch, baseline_day):
    calls = []
    first_day, second_day = date(2026, 7, 13), date(2026, 7, 10)
    seed_days = dict(zip(replay.SEEDS, (first_day, second_day)))
    extra = "S2B_T10TDS_20260723T191733_L2A"
    following = "S2B_T10TDS_20260726T191733_L2A"
    aoi = {"features": [{"geometry": item("synthetic", "", 0)["geometry"]}]}
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    (baseline / "asset-manifest.json").write_text("{}")
    monkeypatch.setattr(replay, "baseline_inputs", lambda *_: (aoi, {}, [{"first_acquired_utc": baseline_day}], []))
    monkeypatch.setattr(replay, "read_water", lambda *_: (object(), {}))

    def group(scene_id, day):
        return [({"id": scene_id, "acquired": f"{day}T19:00:00+00:00", "aoi_overlap_fraction": 1.0,
                  "cloud_cover_percent": 0}, {})]

    monkeypatch.setattr(replay, "find_seed", lambda scene_id, _: (
        seed_days[scene_id], {"status": "complete"}, group(scene_id, seed_days[scene_id])))

    def search(first, end, _):
        calls.append((first, end))
        return {"status": "complete"}, [group(extra, "2026-07-23"), group(following, "2026-07-26")]

    def evaluate(group, *_):
        scene_id = group[0][0]["id"]
        calls.append(scene_id)
        accepted = scene_id != replay.SEEDS[1]
        return {"decision": "accept" if accepted else "reject", "usable_water_pixels": 500_000 if accepted else 0,
                "features": {"median_ndwi": 0.4} if accepted else None}, []

    def stations(group):
        scene, _ = group[0]
        lines = (out / "checkpoints.jsonl").read_text().splitlines()
        assert any(entry["decision"] == "accept" and scene["id"] in entry["scene_ids"]
                   for entry in map(json.loads, lines) if entry["milestone"] == "overpass decision")
        return {"matches": []}

    out = tmp_path / "results"
    monkeypatch.setattr(replay, "search", search)
    monkeypatch.setattr(replay, "evaluate_group", evaluate)
    monkeypatch.setattr(replay, "station_context", stations)
    replay.run(SimpleNamespace(aoi=tmp_path / "aoi.json", baseline=baseline, output=out))
    summary = json.loads((out / "summary.json").read_text())
    if baseline_day == "2026-07-13":
        assert calls == [replay.SEEDS[1], replay.WINDOWS[0], extra, following]
        assert summary["accepted_dates"] == ["2026-07-23", "2026-07-26"]
    else:
        assert calls == [*replay.SEEDS, replay.WINDOWS[0], extra]
        assert summary["accepted_dates"] == ["2026-07-13", "2026-07-23"]
    assert summary["status"] == "target_reached"
