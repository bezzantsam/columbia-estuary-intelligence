"""Scene viewer: true-colour and water-colour images of the Columbia River mouth.

    python -m estuary_intelligence.plume_view            # outputs/plume/index.html
    python -m estuary_intelligence.plume_view --video outputs/plume/plume.mp4

The page's slideshow and the video show the passes whose image neither the
automated checks nor a person rejected, in date order, true colour beside water
colour, each held still for a moment.
The passes are days to months apart, so it is a sequence of separate pictures:
nothing is blended or drawn in between them.
Writing it needs the ``video`` extra (``pip install -e '.[video]'``).

For each scene already recorded under ``results/first_scenes`` this reads the
same Sentinel-2 L2A acquisition from the public Earth Search catalog, over a
wider box than the analysis AOI so the water off the mouth is in frame, and
joins the two tiles that cover it (10TCS offshore, 10TDS inshore; both UTM 10N).

Two pictures per scene, on one 30 m grid:

* true colour: red, green and blue surface reflectance, one fixed stretch;
* water colour: red-band surface reflectance over pixels the scene
  classification calls water, on one fixed colour scale for every scene.
  Water that is bright at 1.6 um (above ``sentinel.HAZE_SWIR16_LIMIT``) is
  haze, thin cloud, sun glint or foam and is drawn flat grey instead.

A scene whose image failed an automated check is marked as rejected and folded
away on the page; none of its water is put on the colour scale. A scene that
only lacks a station reading keeps its image and names the missing reading.

An image that a person rejected (``python -m estuary_intelligence.pg review``)
is folded away too. The build reads the reviews from
``results/scene_reviews.jsonl``, and the page asks the server that it came from
(``/app/plume``) for them when it is opened and when a person comes back to it,
so a review needs no new page.
The video has only what was known when it was written.

Red reflectance is an optical proxy. Suspended sediment raises it, and so do
haze, glint, foam and a shallow bottom. It is not calibrated turbidity or
sediment concentration, and nothing here has been compared with water samples.
The page says so next to the image.

Station context (tide, river flow, wind at the overpass) is copied from each
scene's ``first_scene_record.json``; nothing is re-derived or filled in.
"""
from __future__ import annotations

import argparse
import base64
from datetime import date
import hashlib
import io
import json
from pathlib import Path
from typing import Any

import numpy as np

from .pg.scenes import REVIEWS_FILE, read_reviews
from .pg.store import iso_z
from .sentinel import (FLOOR_DN, HAZE_SWIR16_LIMIT, WATER_SCL, _asset_scale_offset, _valid_asset_href,
                       search_scenes)

BOX = (-124.55, 46.05, -123.75, 46.42)        # lon_min, lat_min, lon_max, lat_max
GRID_CRS = "EPSG:32610"                        # both tiles are delivered in UTM 10N
RESOLUTION_M = 30
TRUE_COLOUR_MAX = 0.16                         # reflectance mapped to full brightness
TRUE_COLOUR_GAMMA = 2.0
PROXY_RANGE = (0.0, 0.06)                      # red reflectance at the ends of the colour scale
PROXY_RAMP = ((0.00, (8, 29, 58)), (0.30, (20, 92, 128)), (0.55, (62, 160, 152)),
              (0.78, (178, 214, 150)), (1.00, (250, 240, 178)))
CLOUD_SCL = (3, 8, 9, 10)                      # shadow, cloud medium/high, thin cirrus
CLOUD_COLOUR = (118, 124, 134)
HAZE_COLOUR = (150, 141, 130)
# Wording for a failed check. The station checks say nothing about the image; any other failed check,
# known here or not, rejects it.
STATION_CHECK_TEXT = {"water_level_matched": "no water-level reading", "wind_matched": "no wind reading",
                      "discharge_matched": "no river-flow reading"}
IMAGE_CHECK_TEXT = {
    "offshore_haze_measure_within_limit": "haze, thin cloud or sun glint over most of the offshore water in view",
    "tile_covers_aoi": "the image does not cover the whole study area",
    "clear_water_fraction_at_least_minimum": "too little of the study area is clear water",
    "water_pixels_at_least_minimum": "too few water pixels",
    "red_and_green_medians_present": "no reflectance values over water",
}
TOO_LITTLE_OFFSHORE_WATER_TEXT = "too little offshore water in view to judge haze or sun glint"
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
    """Reflectance (NaN where no tile has data) for red/green/blue/1.6 um, and the SCL class grid."""
    out = {name: np.full((grid["height"], grid["width"]), np.nan, "float32")
           for name in ("red", "green", "blue", "swir16")}
    scl = np.zeros((grid["height"], grid["width"]), "uint8")
    for item in items:
        assets = item["assets"]
        for name in out:
            raw = read_on_grid(_valid_asset_href(assets[name]), grid).astype("float32")
            scale, offset = _asset_scale_offset(assets[name])
            fill = np.isnan(out[name]) & (raw > FLOOR_DN)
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


def water_colour(bands: dict[str, np.ndarray], base: np.ndarray, *, rejected: bool = False) -> tuple[np.ndarray, dict]:
    """Red reflectance over classified water; land dimmed; cloud and haze in flat greys.

    With ``rejected`` no water goes on the colour scale and no statistic is given.
    """
    red, scl = bands["red"], bands["scl"]
    water = (scl == WATER_SCL) & np.isfinite(red)
    haze = water & ~(bands["swir16"] <= HAZE_SWIR16_LIMIT)       # no 1.6 um value: not judged, so not painted
    cloud = np.isin(scl, CLOUD_SCL)
    painted = np.zeros_like(water) if rejected else water & ~haze
    grey = base.astype("float32").mean(axis=2, keepdims=True)
    img = np.clip(grey * 0.55 + 14, 0, 255).repeat(3, axis=2).astype("uint8")
    img[cloud] = CLOUD_COLOUR
    img[water] = HAZE_COLOUR
    img[painted] = ramp_colours(red)[painted]
    img[scl == 0] = (16, 18, 22)
    total = int((scl > 0).sum())
    stats = {"water_pixels": int(water.sum()), "haze_pixels": int(haze.sum()), "cloud_pixels": int(cloud.sum()),
             "data_pixels": total,
             "red_median_water": float(np.median(red[painted])) if painted.any() else None,
             "red_p95_water": float(np.percentile(red[painted], 95)) if painted.any() else None}
    return img, stats


def jpeg_data_uri(img: np.ndarray, quality: int = 84) -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, "JPEG", quality=quality, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


VIDEO_PANEL = (960, 648)                       # each picture in the video frame, px
VIDEO_CAPTION_H = 112
VIDEO_HOLD_S = 1.5                             # seconds each pass stays on screen
VIDEO_FPS = 10


def caption_text(acquired_utc: str, context: dict) -> tuple[str, str]:
    """Date line and conditions line for a video frame; a missing reading is said, not filled."""
    from datetime import datetime
    when = datetime.fromisoformat(acquired_utc).strftime("%-d %B %Y")
    flow = context.get("flow_ft3s")
    tide = context.get("tide_direction")
    parts = [f"River flow {flow:,.0f} cubic feet per second" if flow is not None else "River flow: no reading",
             f"{tide.capitalize()} tide at Astoria" if tide else "Tide: no reading"]
    return when, "  ·  ".join(parts)


def video_frame(base: np.ndarray, proxy: np.ndarray, acquired_utc: str, context: dict):
    """One still: true colour left, water colour right, caption strip underneath."""
    from PIL import Image, ImageDraw, ImageFont
    w, h = VIDEO_PANEL
    frame = Image.new("RGB", (w * 2, h + VIDEO_CAPTION_H), (12, 14, 18))
    for k, img in enumerate((base, proxy)):
        frame.paste(Image.fromarray(img).resize((w, h), Image.LANCZOS), (k * w, 0))
    draw = ImageDraw.Draw(frame)
    big, mid, small = (ImageFont.load_default(size=n) for n in (40, 24, 18))
    for k, label in enumerate(("True colour", "Water colour (red reflectance)")):
        box = draw.textbbox((0, 0), label, font=small)
        draw.rectangle((k * w + 12, 12, k * w + 28 + box[2], 44), fill=(12, 14, 18))
        draw.text((k * w + 20, 17), label, font=small, fill=(232, 236, 240))
    when, conditions = caption_text(acquired_utc, context)
    draw.text((24, h + 10), when, font=big, fill=(240, 243, 246))
    draw.text((24, h + 66), conditions, font=mid, fill=(170, 180, 190))
    note = "Uncalibrated optical proxy, not measured turbidity. Separate passes, nothing drawn in between."
    credit = "Contains modified Copernicus Sentinel data. Flow: USGS Port Westward. Tide: NOAA."
    for row, text in enumerate((note, credit)):
        box = draw.textbbox((0, 0), text, font=small)
        draw.text((w * 2 - 24 - box[2], h + 22 + row * 34), text, font=small, fill=(140, 150, 160))
    return frame


def write_video(frames: list, output: Path) -> None:
    """Encode the stills as H.264 MP4, each held VIDEO_HOLD_S seconds, hard cuts between."""
    if not frames:
        raise RuntimeError("every image was rejected, so there is no video to write")
    try:
        import imageio_ffmpeg
    except ImportError as exc:   # the page itself does not need it
        raise RuntimeError("writing the video needs imageio-ffmpeg: pip install -e '.[video]'") from exc
    output.parent.mkdir(parents=True, exist_ok=True)
    writer = imageio_ffmpeg.write_frames(str(output), frames[0].size, fps=VIDEO_FPS, codec="libx264",
                                         pix_fmt_out="yuv420p", quality=8, macro_block_size=8)
    writer.send(None)
    try:
        for frame in frames:
            data = frame.tobytes()
            for _ in range(round(VIDEO_HOLD_S * VIDEO_FPS)):
                writer.send(data)
    finally:
        writer.close()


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


def scene_status(record: dict) -> dict[str, Any]:
    """What the record's automated checks say, in words, and whether they reject the image itself."""
    usability = record["usability"]
    failed = [name for name, passed in usability["checks"].items() if not passed]
    wording = dict(IMAGE_CHECK_TEXT)
    if ("offshore_haze_measure_within_limit" in failed
            and usability["haze_check"]["offshore_water_pixels"] < usability["min_water_pixels"]):
        wording["offshore_haze_measure_within_limit"] = TOO_LITTLE_OFFSHORE_WATER_TEXT
    image = [wording.get(name, name) for name in failed if name not in STATION_CHECK_TEXT]
    return {"image_rejected": bool(image), "image_failed": image,
            "station_missing": [STATION_CHECK_TEXT[name] for name in failed if name in STATION_CHECK_TEXT]}


def scene_review(scene: dict, reviews: dict) -> dict[str, Any] | None:
    """What a person decided about this scene, in the names of ``GET /scenes``.

    ``None`` when the review is due: nobody made one, it was taken back, or the record changed after it.
    """
    review = reviews.get((scene["provider"], scene["scene_id"]))
    if review is None or review["status"] == "pending" or review["record_sha256"] != scene["record_sha256"]:
        return None
    return {"manual_review_status": review["status"], "manual_review_note": review["note"],
            "manual_reviewed_at_utc": iso_z(review["reviewed_at_utc"])}


def recorded_scenes(results_dir: Path) -> list[dict]:
    out = []
    for path in sorted(results_dir.glob("*/first_scene_record.json")):
        data = path.read_bytes()
        record = json.loads(data)
        chosen = next((c for c in record["selection"]["considered"]
                       if (record.get("features") or {}).get("scene_id") == c["id"]), None)
        if chosen is None:   # older records: take the tile named in the folder
            chosen = record["selection"]["considered"][-1]
        out.append({"scene_id": chosen["id"], "acquired_utc": chosen["acquired"], "record": record,
                    "provider": record.get("provider"), "record_sha256": hashlib.sha256(data).hexdigest()})
    return sorted(out, key=lambda s: s["acquired_utc"])


def same_pass(items: list[dict], scene_id: str) -> list[dict]:
    """Tiles of the acquisition named by scene_id (same platform and datatake stamp)."""
    platform, _, stamp, _ = scene_id.split("_", 3)
    keep = [i for i in items if i["id"].startswith(platform + "_") and f"_{stamp}_" in i["id"]]
    # The inshore tile first, so it wins where the two overlap.
    return sorted(keep, key=lambda i: i["id"] != scene_id)


def build(results_dir: Path, output: Path, *, video: Path | None = None, reviews_file: Path = REVIEWS_FILE,
          session=None, log=print) -> dict[str, Any]:
    reviews = read_reviews(reviews_file)
    grid = target_grid()
    scenes, frames = [], []
    for scene in recorded_scenes(results_dir):
        day = date.fromisoformat(scene["acquired_utc"][:10])
        items = same_pass(search_scenes(box_polygon(), day, day, 100, session=session), scene["scene_id"])
        if not items:
            log(f"[skip] {scene['scene_id']}: catalog returned no tile for this pass")
            continue
        log(f"{scene['scene_id']}: reading {len(items)} tile(s)")
        bands = mosaic(items, grid)
        base = true_colour(bands)
        status, review = scene_status(scene["record"]), scene_review(scene, reviews)
        rejected_by_person = review is not None and review["manual_review_status"] == "rejected"
        proxy, stats = water_colour(bands, base, rejected=status["image_rejected"])
        if video is not None and not status["image_rejected"] and not rejected_by_person:
            frames.append(video_frame(base, proxy, scene["acquired_utc"], scene_context(scene["record"])))
        scenes.append({
            "scene_id": scene["scene_id"], "acquired_utc": scene["acquired_utc"],
            "tiles": [i["id"] for i in items],
            "platform": items[0]["properties"].get("platform"),
            "context": scene_context(scene["record"]), "status": status, "review": review, "stats": stats,
            "true_colour": jpeg_data_uri(base), "water_colour": jpeg_data_uri(proxy),
        })
    if not scenes:
        raise RuntimeError("no scene could be read; nothing written")
    payload = {
        "box": BOX, "resolution_m": RESOLUTION_M, "width": grid["width"], "height": grid["height"],
        "width_km": (grid["bounds"][2] - grid["bounds"][0]) / 1000,
        "haze_limit": HAZE_SWIR16_LIMIT, "cloud_colour": "#%02x%02x%02x" % CLOUD_COLOUR,
        "haze_colour": "#%02x%02x%02x" % HAZE_COLOUR,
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
    if video is not None:
        write_video(frames, video)
    return payload


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results-dir", type=Path, default=Path("results/first_scenes"))
    p.add_argument("--output", type=Path, default=Path("outputs/plume/index.html"))
    p.add_argument("--video", type=Path, default=None, help="also write the passes as an MP4, e.g. outputs/plume/plume.mp4")
    p.add_argument("--reviews-file", type=Path, default=REVIEWS_FILE,
                   help="the reviews that a person made (default: results/scene_reviews.jsonl of this checkout)")
    args = p.parse_args(argv)
    payload = build(args.results_dir, args.output, video=args.video, reviews_file=args.reviews_file)
    if args.video:
        print(f"wrote {args.video}")
    print(f"wrote {args.output} ({len(payload['scenes'])} scenes, {payload['width']}x{payload['height']} px)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
