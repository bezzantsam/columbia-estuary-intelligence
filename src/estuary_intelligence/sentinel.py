"""Open Sentinel-2 L2A research pilot for Columbia Estuary Intelligence.

This adapter uses public Sentinel-2 reflectance COGs from Earth Search. Its
outputs are exploratory spectral proxies, not calibrated turbidity or fishing
predictions. Sentinel scene classification is a quality mask, not a turbidity
label; residual haze, glint, adjacency, and shoreline contamination remain.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date
import json
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
import rasterio.errors
import rasterio.windows
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom, reproject
from rasterio.windows import from_bounds
import requests

STAC_SEARCH = "https://earth-search.aws.element84.com/v1/search"
COLLECTION = "sentinel-2-c1-l2a"
ASSETS = {"green": "green", "red": "red", "nir": "nir", "swir16": "swir16", "scl": "scl"}
# Exclude no-data, defective/saturated, cloud shadow, unclassified/cloud,
# cirrus, and snow/ice. Class 2 dark pixels are deliberately excluded because
# they can be shadow or dark water. Classes 4/5/6 remain as clear candidates.
CLEAR_SCL = (4, 5, 6)
WATER_SCL = 6
# Digital number 0 is the no-data code. 1 is the lowest number the product can store, reflectance
# -0.0999 after the -0.1 offset; anything darker is clamped to it, so it is a limit, not a measurement.
# Every number above it is one. ESA added the offset so that the slightly negative reflectances that
# noise and atmospheric correction leave over dark surfaces are kept: dropping them keeps only the
# brighter part of dark water and raises every median.
FLOOR_DN = 1
# Haze and sun-glint measure: median reflectance at 1.6 um (band B11) over offshore water.
# Water absorbs so strongly at 1.6 um that it stays dark even when loaded with sediment, so light
# that does come back there was added at or above the surface: haze, thin cloud, sun glint or foam.
# NIR cannot make that split, because sediment brightens it too. The limit is the published one for
# coastal water: 2.15% at 1640 nm, the equivalent of the 2.7% NIR cloud test used at sea (Wang and
# Shi 2006, doi:10.1109/TGRS.2006.876293); ACOLITE masks non-water at 0.0215 near 1600 nm by default.
# Both apply it before aerosol correction; this product has had some haze removed already, so what
# exceeds the limit here is what the correction left behind. Both also use it pixel by pixel, to mask
# cloud or non-water. Judging a whole scene by the median, so that it fails when more than half of
# its offshore water is above the limit, is this project's own choice (docs/FIRST_SCENE.md).
HAZE_SWIR16_LIMIT = 0.0215
# Seaward of both Columbia jetties and the surf line, so no tidal flat, beach or breaker is judged.
OFFSHORE_WEST_OF_LON = -124.09


def load_aoi(path: str | Path) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if payload.get("type") == "FeatureCollection":
        features = payload.get("features", [])
        if len(features) != 1:
            raise ValueError("AOI must contain exactly one feature")
        return features[0]["geometry"]
    if payload.get("type") == "Feature":
        return payload["geometry"]
    if payload.get("type") in ("Polygon", "MultiPolygon"):
        return payload
    raise ValueError("AOI must be a GeoJSON Polygon, Feature or one-feature FeatureCollection")


def search_scenes(aoi: dict, start: date, end: date, max_cloud_cover: float = 30,
                  limit: int = 100, session: Any = None) -> list[dict]:
    """Search public STAC catalog. End date is inclusive for user convenience."""
    if end < start:
        raise ValueError("end cannot precede start")
    if not 0 <= max_cloud_cover <= 100:
        raise ValueError("max_cloud_cover must be 0..100 percent")
    if not 1 <= limit <= 1000:
        raise ValueError("limit must be 1..1000")
    client = session or requests
    payload = {
        "collections": [COLLECTION], "intersects": aoi,
        "datetime": f"{start.isoformat()}T00:00:00Z/{end.isoformat()}T23:59:59Z",
        "limit": min(limit, 100),
        "query": {"eo:cloud_cover": {"lte": max_cloud_cover}},
        "sortby": [{"field": "properties.datetime", "direction": "desc"}],
    }
    items: list[dict] = []
    url = STAC_SEARCH
    method = "POST"
    params: dict | None = None
    body: dict | None = payload
    seen: set[str] = set()
    while url and len(items) < limit:
        # A POST next link keeps the same URL and changes only its body, so a loop is the same
        # request twice, not the same URL twice.
        key = json.dumps([method, url, body, params], sort_keys=True, default=str)
        if key in seen:
            raise ValueError("STAC pagination loop detected")
        seen.add(key)
        response = client.request(method, url, json=body, params=params, timeout=60)
        response.raise_for_status()
        page = response.json()
        if not isinstance(page.get("features"), list):
            raise ValueError("Earth Search returned no STAC feature list")
        items.extend(page["features"][:limit-len(items)])
        next_links = [x for x in page.get("links", []) if x.get("rel") == "next"]
        if not next_links or len(items) >= limit:
            break
        link = next_links[0]
        raw = link.get("href")
        if not raw:
            raise ValueError("STAC next link has no href")
        next_url = urljoin(STAC_SEARCH, raw)
        parsed = urlsplit(next_url)
        if parsed.scheme != "https" or parsed.hostname != "earth-search.aws.element84.com" or parsed.port not in (None, 443):
            raise ValueError("Unsafe Earth Search pagination URL")
        url = next_url
        method = link.get("method", "GET").upper()
        link_body = link.get("body") if isinstance(link.get("body"), dict) else {}
        if method == "POST":
            # STAC API: with merge true the link body is merged into the previous request body,
            # otherwise it replaces it.
            body = {**(body or {}), **link_body} if link.get("merge") is True else (link_body or body)
            params = None
        else:
            # A GET next link carries its parameters in the href itself.
            body, params = None, None
    return items


def select_scene(items: list[dict], aoi: dict) -> dict:
    """Choose latest scene covering the AOI centroid, then lowest cloud score."""
    minx, miny, maxx, maxy = rasterio.features.bounds(aoi)
    point = ((minx + maxx) / 2, (miny + maxy) / 2)
    def in_ring(ring: list[list[float]]) -> bool:
        x, y = point
        inside = False
        for j in range(len(ring) - 1):
            x1, y1 = ring[j]; x2, y2 = ring[j + 1]
            if ((y1 > y) != (y2 > y)) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                inside = not inside
        return inside
    def covers(geometry: dict) -> bool:
        kind, coords = geometry.get("type"), geometry.get("coordinates", [])
        polygons = [coords] if kind == "Polygon" else coords if kind == "MultiPolygon" else []
        for polygon in polygons:
            if polygon and in_ring(polygon[0]) and not any(in_ring(hole) for hole in polygon[1:]):
                return True
        return False
    candidates = [it for it in items if it.get("geometry") and covers(it["geometry"])]
    if not candidates:
        raise ValueError("No returned Sentinel-2 tile covers the AOI centroid; split/refine the AOI")
    def cloud(x: dict) -> float:
        value = x.get("properties", {}).get("eo:cloud_cover")
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 100.0
    candidates.sort(key=lambda x: (x.get("properties", {}).get("datetime", ""), -cloud(x)), reverse=True)
    return candidates[0]


def _asset_scale_offset(asset: dict) -> tuple[float, float]:
    bands = asset.get("raster:bands") or [{}]
    return float(bands[0].get("scale", 1)), float(bands[0].get("offset", 0))


def _valid_asset_href(asset: dict) -> str:
    href = asset.get("href")
    parsed = urlsplit(href or "")
    if parsed.scheme != "https" or parsed.hostname not in {
        "e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com",
        "sentinel-cogs.s3.us-west-2.amazonaws.com",
    }:
        raise ValueError("Unexpected Sentinel asset host; refusing non-public or signed asset URL")
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError("Sentinel asset URL carries a query or credentials; refusing a signed asset URL")
    return href


def water_index(green: np.ndarray, nir: np.ndarray) -> np.ndarray:
    """NDWI, (green - NIR) / (green + NIR), with each band floored at zero.

    A reflectance below zero means "not measurably above zero". Left negative it would push the index
    outside -1 to 1 and, near a zero sum, to any size. Floored, dark water with no measurable NIR
    reads 1, the ceiling. Where neither band is above zero the index has no value (NaN).
    """
    g, n = np.maximum(green, 0), np.maximum(nir, 0)
    total = g + n
    return np.divide(g - n, total, out=np.full(total.shape, np.nan, dtype="float32"), where=total > 1e-6)


def offshore_mask(aoi: dict, crs: Any, shape: tuple[int, int], affine: Any) -> np.ndarray:
    """Pixels of the grid west of OFFSHORE_WEST_OF_LON, within the bounds of the AOI."""
    west, south, east, north = rasterio.features.bounds(aoi)
    limit = min(east, OFFSHORE_WEST_OF_LON)
    if limit <= west:
        return np.zeros(shape, dtype=bool)
    ring = [[west, south], [limit, south], [limit, north], [west, north], [west, south]]
    box = transform_geom("EPSG:4326", crs, {"type": "Polygon", "coordinates": [ring]})
    return geometry_mask([box], out_shape=shape, transform=affine, invert=True)


def process_item(item: dict, aoi: dict, ndwi_threshold: float = 0.0) -> tuple[dict, np.ndarray, np.ndarray]:
    """Read only AOI windows from public COGs and calculate optical proxies."""
    row, ndwi, ndwi_water, _ = process_item_with_masks(item, aoi, ndwi_threshold)
    return row, ndwi, ndwi_water


def process_item_with_masks(item: dict, aoi: dict, ndwi_threshold: float = 0.0) -> tuple[dict, np.ndarray, np.ndarray, dict]:
    """As process_item, and also return the quality layers on the same grid.

    masks: ``scl`` (Scene Classification Layer, nearest-neighbour on the 10 m grid),
    ``inside`` (AOI), ``valid`` (inside, SCL class 4/5/6, a measured value in all
    three bands: above FLOOR_DN and at most reflectance 1.5).
    """
    assets = item.get("assets", {})
    missing = [name for name in ASSETS.values() if name not in assets]
    if missing:
        raise ValueError(f"STAC item lacks required assets: {missing}")
    source = {name: _valid_asset_href(assets[key]) for name, key in ASSETS.items()}
    with rasterio.open(source["red"]) as red_ds:
        geom_proj = transform_geom("EPSG:4326", red_ds.crs, aoi)
        full_window = from_bounds(*rasterio.features.bounds(geom_proj), transform=red_ds.transform).round_offsets().round_lengths()
        # Pixels of the whole AOI on this grid, whether or not the tile covers them, so a tile that
        # covers only part of the AOI cannot inflate any fraction computed over "the AOI".
        aoi_pixels_full = int(geometry_mask([geom_proj], out_shape=(int(full_window.height), int(full_window.width)),
                                            transform=red_ds.window_transform(full_window), invert=True).sum())
        try:
            window = full_window.intersection(rasterio.windows.Window(0, 0, red_ds.width, red_ds.height))
        except rasterio.errors.WindowError:
            raise ValueError("AOI does not overlap selected Sentinel tile") from None
        if window.width <= 0 or window.height <= 0:
            raise ValueError("AOI does not overlap selected Sentinel tile")
        out_transform = red_ds.window_transform(window)
        height, width = int(window.height), int(window.width)
        def read_scaled(name: str) -> tuple[np.ndarray, np.ndarray]:
            with rasterio.open(source[name]) as ds:
                if ds.crs != red_ds.crs:
                    raise ValueError(f"{name} band CRS differs from red band")
                raw = ds.read(1, window=window, boundless=True, fill_value=0).astype("float32")
                mask = (ds.read_masks(1, window=window, boundless=True) > 0) & (raw > FLOOR_DN)
                scale, offset = _asset_scale_offset(assets[ASSETS[name]])
                return raw * scale + offset, mask
        green, green_mask = read_scaled("green")
        red, red_mask = read_scaled("red")
        nir, nir_mask = read_scaled("nir")
        def read_20m(name: str) -> np.ndarray:
            """A 20 m layer as stored, nearest neighbour on the 10 m grid; 0 where it has no data."""
            with rasterio.open(source[name]) as ds:
                values = np.zeros((height, width), dtype=ds.dtypes[0])
                reproject(
                    source=rasterio.band(ds, 1), destination=values,
                    src_transform=ds.transform, src_crs=ds.crs,
                    dst_transform=out_transform, dst_crs=red_ds.crs,
                    resampling=Resampling.nearest, src_nodata=0, dst_nodata=0,
                )
            return values
        scl = read_20m("scl")
        swir16_dn = read_20m("swir16")
        scale, offset = _asset_scale_offset(assets[ASSETS["swir16"]])
        swir16 = swir16_dn.astype("float32") * scale + offset
        inside = geometry_mask([geom_proj], out_shape=(height, width), transform=out_transform, invert=True)
        valid = inside & green_mask & red_mask & nir_mask & np.isin(scl, CLEAR_SCL)
        valid &= (green <= 1.5) & (red <= 1.5) & (nir <= 1.5)
        ndwi = water_index(green, nir)
        ndwi[~valid] = np.nan
        ndwi_water = ndwi > ndwi_threshold
        scl_water = valid & (scl == WATER_SCL)
        # Judged on the scene classification's water, not on NDWI water: haze lifts NIR above green,
        # so NDWI drops exactly the hazy pixels this has to see.
        offshore = scl_water & (swir16_dn > FLOOR_DN) & offshore_mask(aoi, red_ds.crs, scl.shape, out_transform)
        def median(values: np.ndarray, mask: np.ndarray) -> float | None:
            return float(np.median(values[mask])) if mask.any() else None
        ratio = np.full(green.shape, np.nan, dtype="float32")
        ratio[ndwi_water] = red[ndwi_water] / np.maximum(green[ndwi_water], 1e-6)
        row = {
            "scene_id": item.get("id"),
            "acquired_utc": item.get("properties", {}).get("datetime"),
            "collection": COLLECTION,
            "tile": item.get("properties", {}).get("grid:code"),
            "catalog_cloud_cover_percent": item.get("properties", {}).get("eo:cloud_cover"),
            "pixel_count_in_aoi": int(inside.sum()),
            "aoi_pixels_full": aoi_pixels_full,
            "tile_coverage_of_aoi": float(inside.sum() / max(1, aoi_pixels_full)),
            "clear_valid_pixel_fraction": float(valid.sum() / max(1, inside.sum())),
            "scl_water_pixel_count": int(scl_water.sum()),
            "ndwi_water_pixel_count": int(ndwi_water.sum()),
            "scl_water_pixels_ndwi_would_exclude": int((scl_water & ~ndwi_water).sum()),
            "median_ndwi_ndwi_water": median(ndwi, ndwi_water),
            "median_red_reflectance_ndwi_water": median(red, ndwi_water),
            "median_green_reflectance_ndwi_water": median(green, ndwi_water),
            "median_red_green_ratio_ndwi_water": median(ratio, ndwi_water),
            "offshore_water_pixel_count": int(offshore.sum()),
            "median_swir16_reflectance_offshore_water": median(swir16, offshore),
            "offshore_water_fraction_above_haze_limit":
                float((swir16[offshore] > HAZE_SWIR16_LIMIT).mean()) if offshore.any() else None,
            "reflectance_scale_offset_source": "STAC raster:bands scale/offset, band-specific",
            "quality_mask": "SCL classes 4/5/6; class 2, clouds, shadow, cirrus, snow, defective excluded",
            "interpretation": "exploratory optical proxies only; not calibrated turbidity, plume extent, or fishing prediction",
        }
        return row, ndwi, ndwi_water, {"scl": scl, "inside": inside, "valid": valid}


def save_plot(ndwi: np.ndarray, water: np.ndarray, item: dict, dest: str | Path) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(9, 6))
    im = ax.imshow(np.ma.masked_invalid(ndwi), cmap="BrBG", vmin=-0.5, vmax=0.5)
    if water.any():
        ax.contour(water.astype("uint8"), levels=[0.5], colors="black", linewidths=0.35)
    props = item.get("properties", {})
    ax.set_title(f"Sentinel-2 exploratory NDWI | {item.get('id')} | {props.get('datetime')}")
    ax.set_xlabel("Clipped image column")
    ax.set_ylabel("Clipped image row")
    fig.colorbar(im, ax=ax, label="NDWI (unitless)")
    fig.text(0.5, 0.01, "Exploratory optical proxy • contains modified Copernicus Sentinel data • not calibrated turbidity", ha="center", fontsize=8)
    fig.tight_layout(rect=[0, 0.04, 1, 1])
    fig.savefig(dest, dpi=150)
    plt.close(fig)
    return dest


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--aoi", default="config/aoi.geojson")
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--max-cloud-cover", type=float, default=30)
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--ndwi-threshold", type=float, default=0)
    p.add_argument("--output-dir", default="outputs/sentinel_pilot")
    args = p.parse_args(argv)
    aoi = load_aoi(args.aoi)
    items = search_scenes(aoi, args.start, args.end, args.max_cloud_cover, args.limit)
    if not items:
        raise SystemExit("No Sentinel-2 scenes found for this AOI/date/cloud threshold")
    item = select_scene(items, aoi)
    row, ndwi, water = process_item(item, aoi, args.ndwi_threshold)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    existing = [name for name in ("scene_item.json", "search_results.json", "scene_features.csv", "sentinel_ndwi_proxy.png")
                if (out / name).exists()]
    if existing:
        raise SystemExit(f"Refusing to overwrite {', '.join(existing)} in {out}; choose a new --output-dir")
    # Keep the source feature metadata, but drop per-asset hrefs: public URLs
    # are discoverable and long term access should be re-resolved from STAC.
    sanitized = {**item, "assets": {k: {x: v for x, v in asset.items() if x != "href"} for k, asset in item.get("assets", {}).items()}}
    (out / "scene_item.json").write_text(json.dumps(sanitized, indent=2) + "\n", encoding="utf-8")
    (out / "search_results.json").write_text(json.dumps([
        {"id": x.get("id"), "datetime": x.get("properties", {}).get("datetime"),
         "eo:cloud_cover": x.get("properties", {}).get("eo:cloud_cover"),
         "collection": x.get("collection"), "bbox": x.get("bbox")}
        for x in items], indent=2) + "\n", encoding="utf-8")
    with (out / "scene_features.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        writer.writeheader(); writer.writerow(row)
    save_plot(ndwi, water, item, out / "sentinel_ndwi_proxy.png")
    print(f"Saved {len(items)} scene metadata records, selected {item.get('id')}, features and NDWI proxy plot to {out}")
    print("Research proxies only; not calibrated turbidity, plume extent, or a fishing prediction.")


if __name__ == "__main__":
    main()
