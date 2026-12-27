"""First-scene run on open Sentinel-2 Level-2A data (no account, no quota).

Used by ``python -m estuary_intelligence.first_scene --provider sentinel``.
One command: search the public Earth Search STAC catalog, pick one scene, read
NOAA and USGS observations for its acquisition time, read only the AOI window
of the public cloud-optimized GeoTIFFs, apply the Scene Classification Layer
quality mask, compute the optical proxies and write one record.

No raster is saved. The outputs are a feature CSV, an NDWI preview, a
quality-mask image with per-class pixel counts, and the JSON record. The
features are uncalibrated reflectance proxies, not turbidity.
"""
from __future__ import annotations

import csv
import os
import re
import shutil
import tempfile
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm, ListedColormap
import numpy as np
import requests

from . import sentinel
from .insitu import ASTORIA, fetch_noaa
from .provenance import acquisition_timestamp_utc

CAPE_DISAPPOINTMENT = "9440581"
TIDE_STATIONS = (("astoria_9439040", ASTORIA), ("cape_disappointment_9440581", CAPE_DISAPPOINTMENT))
TIDE_LOOKBACK_HOURS = 3
TIDE_MATCH_MINUTES = 10
# ESA Scene Classification Layer classes (Sentinel-2 Level-2A product definition).
SCL_CLASSES = {
    0: "no_data", 1: "saturated_or_defective", 2: "dark_area", 3: "cloud_shadow", 4: "vegetation",
    5: "not_vegetated", 6: "water", 7: "unclassified", 8: "cloud_medium_probability",
    9: "cloud_high_probability", 10: "thin_cirrus", 11: "snow_or_ice",
}
MIN_TILE_COVERAGE_OF_AOI = 0.99
MASK_LEGEND = ("outside AOI", "excluded by quality mask", "clear, not NDWI water", "clear NDWI water")


def _nearest(rows: list[dict], target: datetime, tolerance_minutes: float):
    best = None
    for row in rows:
        if row.get("value") is None:
            continue
        delta = abs((datetime.fromisoformat(row["timestamp_utc"]) - target).total_seconds()) / 60.0
        if best is None or delta < best[0]:
            best = (delta, row)
    return best[1] if best and best[0] <= tolerance_minutes else None


def tide_change(rows: list[dict], acquired_utc: str) -> dict:
    """Observed water-level change over the three hours before the overpass.

    Difference of two observed values, each the nearest non-null reading within
    ten minutes. Nothing is interpolated; a missing reading leaves the change null.
    """
    target = datetime.fromisoformat(acquired_utc)
    now = _nearest(rows, target, TIDE_MATCH_MINUTES)
    before = _nearest(rows, target - timedelta(hours=TIDE_LOOKBACK_HOURS), TIDE_MATCH_MINUTES)
    result = {"lookback_hours": TIDE_LOOKBACK_HOURS, "match_tolerance_minutes": TIDE_MATCH_MINUTES,
              "at_overpass": now, "before": before, "change_m": None, "direction": None}
    if now and before:
        change = round(now["value"] - before["value"], 3)
        result["change_m"] = change
        result["direction"] = "falling" if change < 0 else "rising" if change > 0 else "steady"
    return result


def collect_tide_context(acquired_utc: str, *, session=None) -> dict:
    target = datetime.fromisoformat(acquired_utc)
    start = (target - timedelta(hours=TIDE_LOOKBACK_HOURS, minutes=TIDE_MATCH_MINUTES)).date()
    end = (target + timedelta(minutes=TIDE_MATCH_MINUTES)).date()
    context = {}
    for name, station in TIDE_STATIONS:
        try:
            rows = fetch_noaa(start, end, product="water_level", station=station, session=session)
        except requests.RequestException:
            raise
        except (ValueError, KeyError) as exc:
            context[name] = {"change_m": None, "direction": None, "error": type(exc).__name__}
            continue
        context[name] = tide_change(rows, acquired_utc)
    return context


def mask_summary(masks: dict, ndwi_water: np.ndarray) -> dict:
    inside, scl, valid = masks["inside"], masks["scl"], masks["valid"]
    total = int(inside.sum())
    counts = {name: int(((scl == code) & inside).sum()) for code, name in SCL_CLASSES.items()}
    counts["unknown_class"] = int((inside & ~np.isin(scl, list(SCL_CLASSES))).sum())
    clear_class = inside & np.isin(scl, sentinel.CLEAR_SCL)
    return {
        "aoi_pixels_full": int(masks.get("aoi_pixels_full", total)),
        "source": "Sentinel-2 L2A Scene Classification Layer (20 m, nearest neighbour on the 10 m grid)",
        "kept_classes": [SCL_CLASSES[c] for c in sentinel.CLEAR_SCL],
        "pixels_in_aoi": total,
        "scl_class_pixel_counts_in_aoi": counts,
        "clear_valid_pixels": int(valid.sum()),
        "excluded_pixels": total - int(valid.sum()),
        "excluded_by_scene_classification": total - int(clear_class.sum()),
        "reflectance_rule": "green, red and NIR each above the lowest storable value (reflectance -0.0999) and at "
                            "most 1.5; slightly negative values over dark water are kept",
        # Kept class, but a band has no data, is clamped at the lowest storable value or is above 1.5.
        "excluded_by_band_presence_or_reflectance_range": int((clear_class & ~valid).sum()),
        "clear_ndwi_water_pixels": int(ndwi_water.sum()),
        "pixel_size_m": 10,
    }


def save_mask_image(masks: dict, ndwi_water: np.ndarray, item: dict, dest: Path) -> Path:
    inside, valid = masks["inside"], masks["valid"]
    layer = np.zeros(inside.shape, dtype="uint8")
    layer[inside] = 1
    layer[valid] = 2
    layer[ndwi_water] = 3
    fig, ax = plt.subplots(figsize=(9, 6))
    cmap = ListedColormap(["#ffffff", "#b3b3b3", "#c9a66b", "#2b6ca3"])
    image = ax.imshow(layer, cmap=cmap, norm=BoundaryNorm([-0.5, 0.5, 1.5, 2.5, 3.5], cmap.N), interpolation="nearest")
    bar = fig.colorbar(image, ax=ax, ticks=[0, 1, 2, 3])
    bar.ax.set_yticklabels(MASK_LEGEND)
    ax.set_title(f"Quality mask | {item.get('id')} | {item.get('properties', {}).get('datetime')}")
    ax.set_xlabel("Clipped image column")
    ax.set_ylabel("Clipped image row")
    fig.text(0.5, 0.01, "Derived from the Sentinel-2 L2A scene classification • contains modified Copernicus Sentinel data",
             ha="center", fontsize=8)
    fig.tight_layout(rect=[0, 0.04, 1, 1])
    fig.savefig(dest, dpi=150)
    plt.close(fig)
    return dest


def choose_item(items: list[dict], aoi: dict, scene_id: str | None) -> dict:
    if scene_id:
        for item in items:
            if item.get("id") == scene_id:
                return item
        raise ValueError("requested scene id is not in the search results")
    return sentinel.select_scene(items, aoi)


def run_sentinel_scene(*, aoi: dict, start: date, end: date, max_cloud: float, limit: int,
                       output_dir: str | Path, min_clear_water_fraction: float, min_water_pixels: int,
                       scene_id: str | None = None, session=None):
    """Search [start, end), process one scene and write its record. Returns (record, path)."""
    from .first_scene import FirstSceneError, assess_usability, collect_station_context

    if end <= start:
        raise ValueError("end must be after start")
    try:
        items = sentinel.search_scenes(aoi, start, end - timedelta(days=1), max_cloud * 100, limit, session=session)
    except requests.RequestException:
        raise FirstSceneError("Earth Search catalog request failed; check the network. Nothing was read.") from None
    if not items:
        raise FirstSceneError("The public catalog returned no Sentinel-2 scenes for this AOI, date range and cloud "
                              "limit. Widen the dates or raise --max-cloud.")
    try:
        item = choose_item(items, aoi, scene_id)
    except ValueError as exc:
        raise FirstSceneError(f"No scene could be selected: {exc}.") from None
    # The id becomes a folder name, and the catalog's answer is not ours: same rule as for Planet ids.
    found = item.get("id")
    if not isinstance(found, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", found):
        raise FirstSceneError(f"The catalog's scene id {found!r} is not a plain name; nothing was written.")
    acquired_utc = acquisition_timestamp_utc(item.get("properties", {}).get("datetime"))

    scene_out = Path(output_dir) / item["id"]
    record_path = scene_out / "first_scene_record.json"
    if record_path.exists():
        raise FirstSceneError(f"A record already exists at {record_path}; it was not overwritten.")

    stations = collect_station_context(acquired_utc, session=session)
    try:
        tide = collect_tide_context(acquired_utc, session=session)
    except requests.RequestException:
        raise FirstSceneError("Station request failed for the tide context; check the network.") from None

    row, ndwi, ndwi_water, masks = sentinel.process_item_with_masks(item, aoi)
    masks = {**masks, "aoi_pixels_full": row.get("aoi_pixels_full", row["pixel_count_in_aoi"])}
    if scene_out.exists():
        raise FirstSceneError(f"An output folder already exists at {scene_out}; it was not overwritten.")
    scene_out.parent.mkdir(parents=True, exist_ok=True)
    # Everything is written to a private folder first and moved into place only when complete,
    # so a crash or a second run never leaves a mixed or half-written bundle.
    staging = Path(tempfile.mkdtemp(prefix=f".{item['id']}.", dir=scene_out.parent))
    try:
        record = _write_bundle(staging, item, items, aoi, start, end, max_cloud, limit, scene_id, acquired_utc,
                               stations, tide, row, ndwi, ndwi_water, masks,
                               min_clear_water_fraction, min_water_pixels)
        os.rename(staging, scene_out)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return record, record_path


def _write_bundle(scene_out, item, items, aoi, start, end, max_cloud, limit, scene_id, acquired_utc,
                  stations, tide, row, ndwi, ndwi_water, masks, min_clear_water_fraction, min_water_pixels):
    from .first_scene import assess_usability

    with (scene_out / "scene_features.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    sentinel.save_plot(ndwi, ndwi_water, item, scene_out / "scene_preview.png")
    save_mask_image(masks, ndwi_water, item, scene_out / "quality_mask.png")

    features = {
        # Fractions are over the whole AOI, including any part the tile does not cover.
        "water_pixel_count": row["ndwi_water_pixel_count"], "pixel_count": masks["aoi_pixels_full"],
        "median_red_reflectance_water": row["median_red_reflectance_ndwi_water"],
        "median_green_reflectance_water": row["median_green_reflectance_ndwi_water"],
    }
    properties = item.get("properties", {})
    record = {
        # 1.2: water with slightly negative reflectance is kept (1.1 dropped it, which raised the
        # medians of dark scenes), and usability holds the offshore haze check.
        "schema_version": "1.2",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "live",
        "provider": "sentinel-2-l2a",
        "data_origin": "Sentinel-2 L2A scene from the public Earth Search STAC catalog (AOI window of public "
                       "cloud-optimized GeoTIFFs); NOAA CO-OPS and USGS station observations.",
        "request": {"start": start.isoformat(), "end_exclusive": end.isoformat(), "max_cloud": max_cloud,
                    "candidate_limit": limit, "requested_scene_id": scene_id, "aoi": aoi},
        "catalog": {"endpoint": sentinel.STAC_SEARCH, "collection": sentinel.COLLECTION, "returned_count": len(items)},
        "selection": {
            "rule": "requested scene id" if scene_id else
                    "latest scene whose footprint covers the AOI centre, then lowest catalog cloud cover",
            "considered": [{"id": x.get("id"), "acquired": x.get("properties", {}).get("datetime"),
                            "cloud_cover_percent": x.get("properties", {}).get("eo:cloud_cover")} for x in items],
            "scene": {"id": item.get("id"), "acquired": acquired_utc, "platform": properties.get("platform"),
                      "tile": properties.get("grid:code"), "cloud_cover_percent": properties.get("eo:cloud_cover"),
                      "processing_baseline": properties.get("s2:processing_baseline"),
                      "sun_elevation_degrees": properties.get("view:sun_elevation")},
        },
        "station_context": stations,
        "tide_context": tide,
        "quality_mask": mask_summary(masks, ndwi_water),
        "features": row,
        "usability": _usability(features, stations, row, min_clear_water_fraction, min_water_pixels),
        "outputs": ["scene_features.csv", "scene_preview.png", "quality_mask.png"],
        "attribution": f"Contains modified Copernicus Sentinel data {acquired_utc[:4]}. "
                       "Station data: NOAA CO-OPS and USGS.",
        "scientific_caveat": "Unvalidated reflectance proxies over AOI pixels that pass the scene-classification "
                             "mask and NDWI > 0. Not turbidity, not plume extent. Station values are context from "
                             "fixed instruments, not measurements at the pixels; Port Westward is about 56 km "
                             "upstream of the AOI.",
    }
    with (scene_out / "first_scene_record.json").open("x", encoding="utf-8") as f:
        f.write(json.dumps(record, indent=2, allow_nan=False) + "\n")
    return record


def _usability(features, stations, row, min_clear_water_fraction, min_water_pixels):
    from .first_scene import assess_usability

    result = assess_usability(features, stations, min_clear_water_fraction=min_clear_water_fraction,
                              min_water_pixels=min_water_pixels)
    coverage = row.get("tile_coverage_of_aoi", 1.0)
    result["tile_coverage_of_aoi"] = coverage
    result["checks"]["tile_covers_aoi"] = coverage >= MIN_TILE_COVERAGE_OF_AOI
    haze = row["median_swir16_reflectance_offshore_water"]
    result["haze_check"] = {
        "median_swir16_reflectance_offshore_water": haze, "limit": sentinel.HAZE_SWIR16_LIMIT,
        "offshore_water_fraction_above_limit": row["offshore_water_fraction_above_haze_limit"],
        "offshore_water_pixels": row["offshore_water_pixel_count"],
        "offshore_west_of_longitude": sentinel.OFFSHORE_WEST_OF_LON,
        "meaning": "above the limit, haze, thin cloud or sun glint covers more than half of the offshore water that "
                   "the scene classification calls clear; within it, some may still be present",
    }
    # Too little offshore water to judge is not a pass: under cloud, a few clear pixels cannot vouch for the scene.
    result["checks"]["offshore_haze_measure_within_limit"] = (
        haze is not None and haze <= sentinel.HAZE_SWIR16_LIMIT
        and row["offshore_water_pixel_count"] >= min_water_pixels)
    result["failed_checks"] = [name for name, ok in result["checks"].items() if not ok]
    result["usable_by_automated_criteria"] = all(result["checks"].values())
    return result


def survey_candidates(aoi: dict, start: date, end: date, max_cloud: float, *, limit: int = 300, session=None) -> list[dict]:
    """List candidate scenes with tide change and river flow, from catalog metadata and stations only.

    No pixel is read, so dates can be chosen across tide and flow before any image is looked at.
    """
    from .first_scene import match_station
    from .insitu import fetch_usgs

    items = sentinel.search_scenes(aoi, start, end - timedelta(days=1), max_cloud * 100, limit, session=session)
    by_day: dict[str, dict] = {}
    for item in items:
        try:
            chosen = sentinel.select_scene([item], aoi)
        except ValueError:
            continue
        day = chosen["properties"]["datetime"][:10]
        cloud = chosen["properties"].get("eo:cloud_cover")
        cloud = cloud if isinstance(cloud, (int, float)) else 100.0
        held = by_day.get(day)
        held_cloud = held["properties"].get("eo:cloud_cover") if held else None
        if held is None or cloud < (held_cloud if isinstance(held_cloud, (int, float)) else 100.0):
            by_day[day] = chosen
    rows = []
    for day in sorted(by_day):
        item = by_day[day]
        acquired = acquisition_timestamp_utc(item["properties"]["datetime"])
        target = datetime.fromisoformat(acquired)
        row = {"scene_id": item["id"], "acquired_utc": acquired, "platform": item["properties"].get("platform"),
               "catalog_cloud_cover_percent": item["properties"].get("eo:cloud_cover")}
        try:
            tide = collect_tide_context(acquired, session=session)
            for name, _ in TIDE_STATIONS:
                row[f"{name}_change_3h_m"] = tide[name].get("change_m")
            hour = timedelta(minutes=60)
            flow = match_station(fetch_usgs((target - hour).date(), (target + hour).date(), parameter="72137",
                                            session=session), acquired, 60)
            row["port_westward_tidally_filtered_discharge_ft3_s"] = (flow["observation"] or {}).get("value")
        except (requests.RequestException, ValueError, KeyError) as exc:
            row["station_error"] = type(exc).__name__
        rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Survey candidate Sentinel-2 dates by tide and river flow (no pixels read).")
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True, help="Exclusive end date")
    parser.add_argument("--aoi", default="config/aoi.geojson")
    parser.add_argument("--max-cloud", type=float, default=0.1, help="Catalog cloud cover limit as a fraction")
    parser.add_argument("--output", required=True, help="CSV path")
    args = parser.parse_args(argv)
    if Path(args.output).exists():
        parser.exit(1, f"Refusing to overwrite {args.output}; choose a new --output path.\n")
    rows = survey_candidates(sentinel.load_aoi(args.aoi), args.start, args.end, args.max_cloud)
    fields = sorted({key for row in rows for key in row}, key=lambda k: (k != "scene_id", k != "acquired_utc", k))
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    with Path(args.output).open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} candidate dates written to {args.output}. Catalog and station values only; no pixels were read.")


if __name__ == "__main__":
    main()
