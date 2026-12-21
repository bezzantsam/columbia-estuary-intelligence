"""Plume viewer: true-colour and water-colour images of the Columbia River mouth.

    python -m estuary_intelligence.plume_view            # outputs/plume/index.html

For each scene already recorded under ``results/first_scenes`` this reads the
same Sentinel-2 L2A acquisition from the public Earth Search catalog, over a
wider box than the analysis AOI so the water off the mouth is in frame, and
joins the two tiles that cover it (10TCS offshore, 10TDS inshore; both UTM 10N).

Two pictures per scene, on one 30 m grid:

* true colour: red, green and blue surface reflectance, one fixed stretch;
* water colour: red-band surface reflectance over pixels the scene
  classification calls water, on one fixed colour scale for every scene.

Red reflectance is an optical proxy. Brighter red usually means more
suspended sediment near the surface, but it is not calibrated turbidity or
sediment concentration, sun glint and thin cloud raise it too, and nothing
here has been compared with water samples. The page says so next to the image.

Station context (tide, river flow, wind at the overpass) is copied from each
scene's ``first_scene_record.json``; nothing is re-derived or filled in.
"""
from __future__ import annotations

import argparse
import base64
from datetime import date
import io
import json
from pathlib import Path
from typing import Any

import numpy as np

from .sentinel import _asset_scale_offset, _valid_asset_href, search_scenes

BOX = (-124.55, 46.05, -123.75, 46.42)        # lon_min, lat_min, lon_max, lat_max
GRID_CRS = "EPSG:32610"                        # both tiles are delivered in UTM 10N
RESOLUTION_M = 30
TRUE_COLOUR_MAX = 0.16                         # reflectance mapped to full brightness
TRUE_COLOUR_GAMMA = 2.0
PROXY_RANGE = (0.0, 0.06)                      # red reflectance at the ends of the colour scale
PROXY_RAMP = ((0.00, (8, 29, 58)), (0.30, (20, 92, 128)), (0.55, (62, 160, 152)),
              (0.78, (178, 214, 150)), (1.00, (250, 240, 178)))
WATER_SCL = 6
CLOUD_SCL = (3, 8, 9, 10)                      # shadow, cloud medium/high, thin cirrus
FT3_TO_M3 = 0.028316846592
PLACES = (("Astoria", -123.831, 46.188), ("Cape Disappointment", -124.052, 46.277),
          ("Clatsop Spit", -123.99, 46.215), ("Long Beach Peninsula", -124.045, 46.385),
          ("Pacific Ocean", -124.40, 46.33), ("Columbia River", -123.82, 46.245))
TEMPLATE = Path(__file__).with_name("plume_template.html")
DATA_MARKER = "/*__PLUME_DATA__*/null"


def box_polygon() -> dict:
    w, s, e, n = BOX
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def target_grid() -> dict[str, Any]:
    from rasterio.warp import transform_bounds
    left, bottom, right, top = transform_bounds("EPSG:4326", GRID_CRS, *BOX)
    snap = lambda v, up: (np.ceil if up else np.floor)(v / RESOLUTION_M) * RESOLUTION_M
    left, bottom, right, top = snap(left, False), snap(bottom, False), snap(right, True), snap(top, True)
    return {"bounds": (float(left), float(bottom), float(right), float(top)),
            "width": int((right - left) / RESOLUTION_M), "height": int((top - bottom) / RESOLUTION_M)}


def read_on_grid(href: str, grid: dict, *, nearest: bool = False) -> np.ndarray:
    """One band of one tile, resampled onto the target grid; 0 where the tile has no data."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import from_bounds
    with rasterio.open(href) as ds:
        if str(ds.crs) != GRID_CRS:
            raise ValueError(f"tile is in {ds.crs}, expected {GRID_CRS}: {href}")
        window = from_bounds(*grid["bounds"], transform=ds.transform)
        return ds.read(1, window=window, boundless=True, fill_value=0,
                       out_shape=(grid["height"], grid["width"]),
                       resampling=Resampling.nearest if nearest else Resampling.average)


def mosaic(items: list[dict], grid: dict) -> dict[str, np.ndarray]:
    """Reflectance (NaN where no tile has data) for red/green/blue, and the SCL class grid."""
    out = {name: np.full((grid["height"], grid["width"]), np.nan, "float32") for name in ("red", "green", "blue")}
    scl = np.zeros((grid["height"], grid["width"]), "uint8")
    for item in items:
        assets = item["assets"]
        for name in out:
            raw = read_on_grid(_valid_asset_href(assets[name]), grid).astype("float32")
            scale, offset = _asset_scale_offset(assets[name])
            fill = np.isnan(out[name]) & (raw > 0)
            out[name][fill] = raw[fill] * scale + offset
        tile_scl = read_on_grid(_valid_asset_href(assets["scl"]), grid, nearest=True)
        fill = (scl == 0) & (tile_scl > 0)
        scl[fill] = tile_scl[fill]
    out["scl"] = scl
    return out


def true_colour(bands: dict[str, np.ndarray]) -> np.ndarray:
    rgb = np.dstack([bands[n] for n in ("red", "green", "blue")])
    missing = np.isnan(rgb).any(axis=2)
    scaled = np.clip(np.nan_to_num(rgb) / TRUE_COLOUR_MAX, 0, 1) ** (1 / TRUE_COLOUR_GAMMA)
    img = (scaled * 255).astype("uint8")
    img[missing] = (16, 18, 22)
    return img


def ramp_colours(values: np.ndarray) -> np.ndarray:
    """Map values in PROXY_RANGE onto PROXY_RAMP (clipped at both ends)."""
    lo, hi = PROXY_RANGE
    t = np.clip(np.nan_to_num((values - lo) / (hi - lo)), 0, 1)   # NaN pixels are masked by the caller
    stops = np.array([s for s, _ in PROXY_RAMP])
    cols = np.array([c for _, c in PROXY_RAMP], "float32")
    return np.dstack([np.interp(t, stops, cols[:, k]) for k in range(3)]).astype("uint8")


def water_colour(bands: dict[str, np.ndarray], base: np.ndarray) -> tuple[np.ndarray, dict]:
    """Red reflectance over classified water; land dimmed; cloud over the box in flat grey."""
    red, scl = bands["red"], bands["scl"]
    water = (scl == WATER_SCL) & np.isfinite(red) & (red > 0)
    cloud = np.isin(scl, CLOUD_SCL)
    grey = base.astype("float32").mean(axis=2, keepdims=True)
    img = np.clip(grey * 0.55 + 14, 0, 255).repeat(3, axis=2).astype("uint8")
    img[cloud] = (118, 124, 134)
    img[water] = ramp_colours(red)[water]
    img[scl == 0] = (16, 18, 22)
    total = int((scl > 0).sum())
    stats = {"water_pixels": int(water.sum()), "cloud_pixels": int(cloud.sum()), "data_pixels": total,
             "red_median_water": float(np.median(red[water])) if water.any() else None,
             "red_p95_water": float(np.percentile(red[water], 95)) if water.any() else None}
    return img, stats


def jpeg_data_uri(img: np.ndarray, quality: int = 84) -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, "JPEG", quality=quality, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def place_fractions(grid: dict) -> list[dict]:
    from rasterio.warp import transform
    left, bottom, right, top = grid["bounds"]
    xs, ys = transform("EPSG:4326", GRID_CRS, [p[1] for p in PLACES], [p[2] for p in PLACES])
    return [{"name": p[0], "x": (x - left) / (right - left), "y": (top - y) / (top - bottom)}
            for p, x, y in zip(PLACES, xs, ys)]


def scene_context(record: dict) -> dict[str, Any]:
    """Tide, flow and wind at the overpass, exactly as the scene record holds them."""
    stations, tide = record.get("station_context", {}), record.get("tide_context", {})
    def obs(key):
        entry = stations.get(key) or {}
        return entry.get("observation") if entry.get("matched") else None
    level, wind = obs("noaa_water_level"), obs("noaa_wind")
    flow, flow_now = obs("usgs_tidally_filtered_discharge"), obs("usgs_instantaneous_discharge")
    astoria = tide.get("astoria_9439040") or {}
    to_m3 = lambda o: round(o["value"] * FT3_TO_M3) if o and o.get("value") is not None else None
    return {
        "water_level_m": level["value"] if level else None,
        "tide_change_m": astoria.get("change_m"), "tide_direction": astoria.get("direction"),
        "tide_lookback_hours": astoria.get("lookback_hours"),
        "flow_m3s": to_m3(flow), "flow_ft3s": flow["value"] if flow else None,
        "flow_instant_m3s": to_m3(flow_now),
        "wind_ms": wind["value"] if wind else None,
        "wind_direction_deg": wind.get("wind_direction_degrees") if wind else None,
    }


def recorded_scenes(results_dir: Path) -> list[dict]:
    records = [json.loads(p.read_text()) for p in sorted(results_dir.glob("*/first_scene_record.json"))]
    out = []
    for record in records:
        chosen = next((c for c in record["selection"]["considered"]
                       if (record.get("features") or {}).get("scene_id") == c["id"]), None)
        if chosen is None:   # older records: take the tile named in the folder
            chosen = record["selection"]["considered"][-1]
        out.append({"scene_id": chosen["id"], "acquired_utc": chosen["acquired"], "record": record})
    return sorted(out, key=lambda s: s["acquired_utc"])


def same_pass(items: list[dict], scene_id: str) -> list[dict]:
    """Tiles of the acquisition named by scene_id (same platform and datatake stamp)."""
    platform, _, stamp, _ = scene_id.split("_", 3)
    keep = [i for i in items if i["id"].startswith(platform + "_") and f"_{stamp}_" in i["id"]]
    # The inshore tile first, so it wins where the two overlap.
    return sorted(keep, key=lambda i: i["id"] != scene_id)


def build(results_dir: Path, output: Path, *, session=None, log=print) -> dict[str, Any]:
    grid = target_grid()
    scenes = []
    for scene in recorded_scenes(results_dir):
        day = date.fromisoformat(scene["acquired_utc"][:10])
        items = same_pass(search_scenes(box_polygon(), day, day, 100, session=session), scene["scene_id"])
        if not items:
            log(f"[skip] {scene['scene_id']}: catalog returned no tile for this pass")
            continue
        log(f"{scene['scene_id']}: reading {len(items)} tile(s)")
        bands = mosaic(items, grid)
        base = true_colour(bands)
        proxy, stats = water_colour(bands, base)
        scenes.append({
            "scene_id": scene["scene_id"], "acquired_utc": scene["acquired_utc"],
            "tiles": [i["id"] for i in items],
            "platform": items[0]["properties"].get("platform"),
            "context": scene_context(scene["record"]), "stats": stats,
            "true_colour": jpeg_data_uri(base), "water_colour": jpeg_data_uri(proxy),
        })
    if not scenes:
        raise RuntimeError("no scene could be read; nothing written")
    payload = {
        "box": BOX, "resolution_m": RESOLUTION_M, "width": grid["width"], "height": grid["height"],
        "width_km": (grid["bounds"][2] - grid["bounds"][0]) / 1000,
        "proxy_range": PROXY_RANGE, "proxy_ramp": [[s, "#%02x%02x%02x" % c] for s, c in PROXY_RAMP],
        "places": place_fractions(grid), "scenes": scenes,
        "attribution": "Contains modified Copernicus Sentinel data 2025–2026. Station data: NOAA CO-OPS and USGS.",
    }
    template = TEMPLATE.read_text(encoding="utf-8")
    if DATA_MARKER not in template:
        raise RuntimeError("plume template is missing its data marker")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(template.replace(DATA_MARKER, json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")),
                      encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results-dir", type=Path, default=Path("results/first_scenes"))
    p.add_argument("--output", type=Path, default=Path("outputs/plume/index.html"))
    args = p.parse_args(argv)
    payload = build(args.results_dir, args.output)
    print(f"wrote {args.output} ({len(payload['scenes'])} scenes, {payload['width']}x{payload['height']} px)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
