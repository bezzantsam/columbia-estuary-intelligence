"""Replay the July 2026 public-raster QA pilot with bounded native-window reads."""
from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import socket
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, unquote_plus, urlsplit
from urllib.request import Request, urlopen

import certifi
import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.errors import RasterioError
from rasterio.features import geometry_mask
from rasterio.transform import Affine, array_bounds
from rasterio.warp import Resampling, reproject, transform, transform_bounds
from rasterio.windows import Window, from_bounds

from .provenance import file_sha256


SECRET_QUERY_KEYS = {"sig", "signature", "token", "x-amz-signature", "x-amz-credential", "x-amz-security-token"}
SECRET_PARAMETER = re.compile(r"(?i)((?:^|[?&;\s'\"])(?:" + "|".join(re.escape(k) for k in sorted(SECRET_QUERY_KEYS))
                              + r")(?:=|%3D))[^&\s'\"<>]+")

OCCURRENCE = (
    "https://s3.waw4-1.cloudferro.com/swift/v1/global-surface-water/"
    "download2024/Aggregated/VER1-5/occurrence/occurrence_130W_50N_v1_5_2024.tif"
)
PC = "https://planetarycomputer.microsoft.com/api"
SITE_CRS = CRS.from_epsg(32610)
WGS84 = CRS.from_epsg(4326)
WATER_OCCURRENCE = 75
MIN_WATER_FRACTION = 0.25
MIN_WATER_KM2 = 5.0
MIN_DIVISOR = 1e-6
# Lowest digital number that is a measurement. Sentinel-2 (baseline 04.00 on) stores reflectance down
# to -0.0999 so that dark water is not cut off: 0 is fill, 1 is where darker values are clamped, and
# the rest is valid, as in sentinel.FLOOR_DN. For Landsat Collection 2 surface reflectance USGS gives
# 7273-43636, reflectance 0 to 1, as the valid range.
LOWEST_VALID_DN = {"sentinel": 2, "landsat": 7273}
MAX_WINDOW_PIXELS = 5_000_000
RANGE_END = 16383
PROBE_ATTEMPTS = 2
BANDS = ("red", "green", "nir")
TILE_GROUPS = {
    "2026-07-03/Sentinel-2B": (
        "S2B_T10TDS_20260703T191912_L2A", "S2B_T10TCS_20260703T191912_L2A",
    ),
    "2026-07-05/Landsat-8": ("LC08_L2SP_048028_20260705_20260716_02_T1_SR",),
    "2026-07-06/Landsat-9": ("LC09_L2SP_047028_20260706_20260707_02_T1_SR",),
}
TLS = ssl.create_default_context(cafile=certifi.where())
READ_ERRORS = (ValueError, RasterioError, OSError)
COUNT_FIELDS = (
    "aoi_pixels", "water_reference_unknown_pixels", "water_reference_below_threshold_pixels",
    "eligible_water_pixels", "eligible_water_km2", "footprint_eligible_water_pixels",
    "usable_water_pixels", "usable_water_km2", "usable_fraction",
    "tile_overlap_aoi_pixels", "tile_overlap_eligible_water_pixels",
    "interior_eligible_water_pixels", "interior_usable_water_pixels", "interior_usable_fraction",
    "scene_water_label_agreement_usable_pixels", "ndwi_sample_pixels", "red_green_sample_pixels",
)


def public_url(url):
    """Remove expiring credentials from every saved URI."""
    return urlsplit(url)._replace(query="", fragment="").geturl()


def request_with_retry(url, reader, attempts, headers=None):
    for attempt in range(1, PROBE_ATTEMPTS + 1):
        record = {"endpoint": public_url(url), "attempt": attempt}
        try:
            with urlopen(Request(url, headers=headers or {}), context=TLS, timeout=12) as response:
                record.update(http_status=response.status, redirected_endpoint=public_url(response.url))
                result = reader(response, record)
        except HTTPError as error:
            record.update(error="http", http_status=error.code)
            retry = error.code in (408, 429, 500, 502, 503, 504)
            error.close()
        except (URLError, TimeoutError, OSError) as error:
            cause = error.reason if isinstance(error, URLError) else error
            record.update(error="dns" if isinstance(cause, socket.gaierror) else "transport",
                          cause=type(cause).__name__, errno=getattr(cause, "errno", None),
                          detail=getattr(cause, "strerror", None))
            retry = not isinstance(cause, ssl.SSLCertVerificationError)
        except ValueError as error:
            record.update(error="invalid_response", detail=str(error))
            retry = False
        else:
            record["status"] = "ok"
            attempts.append(record)
            return result
        record["status"] = "failed"
        attempts.append(record)
        if not retry or attempt == PROBE_ATTEMPTS:
            return None
        time.sleep(0.5)


def range_probe(url, attempts):
    def verify(response, record):
        content_range = response.headers.get("Content-Range", "")
        record.update(content_range=content_range, etag=response.headers.get("ETag"),
                      last_modified=response.headers.get("Last-Modified"))
        match = re.fullmatch(r"bytes 0-(\d+)/(\d+)", content_range)
        if response.status != 206 or not match:
            raise ValueError("Expected an HTTP 206 byte-range response")
        end, size = map(int, match.groups())
        if size < 4 or end != min(RANGE_END, size - 1):
            raise ValueError("Wrong range or object length in Content-Range")
        if response.read(4) not in (b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"):
            raise ValueError("Object did not start with a TIFF signature")
        return True

    return request_with_retry(url, verify, attempts, {"Range": f"bytes=0-{RANGE_END}"})


def read_json_response(response, _record):
    body = response.read(1_000_001)
    if len(body) > 1_000_000:
        raise ValueError("Metadata response exceeded 1 MB")
    return json.loads(body)


def landsat_mirror(scene_id, failed_keys, attempts):
    """Resolve a matching public MS Planetary Computer catalog item and read-only SAS."""
    product_id = scene_id.removesuffix("_SR")
    endpoint = f"{PC}/stac/v1/collections/landsat-c2-l2/items/{product_id}"
    item = request_with_retry(endpoint, read_json_response, attempts)
    if item is None:
        return {}
    if item.get("id") != product_id or item.get("collection") != "landsat-c2-l2":
        raise ValueError("Alternate catalog did not return the exact Collection 2 product ID")
    assets = item["assets"]
    urls = {}
    tokens = {}
    for key in failed_keys:
        href = assets.get(key, {}).get("href", "")
        parsed = urlsplit(href)
        if (parsed.scheme != "https" or not parsed.netloc.endswith(".blob.core.windows.net")
                or not Path(parsed.path).name.startswith(product_id + "_") or parsed.query):
            continue
        account = parsed.netloc.split(".")[0]
        container = parsed.path.split("/")[1]
        token_endpoint = f"{PC}/sas/v1/token/{account}/{container}"
        if token_endpoint not in tokens:
            tokens[token_endpoint] = request_with_retry(token_endpoint, read_json_response, attempts)
        token = (tokens[token_endpoint] or {}).get("token")
        if token:
            urls[key] = href + "?" + token.lstrip("?")
    return urls


def read_window(url, bounds_wgs84, padding=0):
    """Return only a bounded source AOI window plus metadata for replay and validation."""
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="20",
                      GDAL_HTTP_CONNECTTIMEOUT="8", GDAL_HTTP_MAX_RETRY="0",
                      CPL_VSIL_CURL_USE_HEAD="YES", GDAL_HTTP_MULTIRANGE="SERIAL",
                      CURL_CA_BUNDLE=certifi.where()):
        with rasterio.open("/vsicurl/" + url) as src:
            t = src.transform
            if src.driver != "GTiff" or src.count != 1 or src.crs is None:
                raise ValueError("Expected a georeferenced single-band GeoTIFF")
            if not (t.a > 0 and t.e < 0 and t.b == t.d == 0):
                raise ValueError("Expected a north-up, nonrotated source grid")
            bounds = transform_bounds(WGS84, src.crs, *bounds_wgs84, densify_pts=81)
            fractional = from_bounds(*bounds, transform=t)
            left, top = math.floor(fractional.col_off) - padding, math.floor(fractional.row_off) - padding
            right = math.ceil(fractional.col_off + fractional.width) + padding
            bottom = math.ceil(fractional.row_off + fractional.height) + padding
            left, top = max(0, left), max(0, top)
            right, bottom = min(src.width, right), min(src.height, bottom)
            width, height = right - left, bottom - top
            if width <= 0 or height <= 0:
                raise ValueError("Raster grid does not intersect the AOI bounds")
            if width * height > MAX_WINDOW_PIXELS or width * height >= src.width * src.height:
                raise ValueError("Window exceeded the bounded-read policy")
            block_h, block_w = src.block_shapes[0]
            block_pixels = ((right - 1) // block_w - left // block_w + 1) * block_w
            block_pixels *= ((bottom - 1) // block_h - top // block_h + 1) * block_h
            if block_pixels > 4 * MAX_WINDOW_PIXELS:
                raise ValueError("Source block layout would read over 20 million pixels")
            window = Window(left, top, width, height)
            data = src.read(1, window=window)
            # USGS QA_RADSAT = 0 is a valid, unsaturated code even if TIFF metadata
            # declares zero as nodata. Its use is gated by QA_PIXEL and SR data.
            mask = src.read_masks(1, window=window) > 0
            meta = {
                "crs": src.crs.to_string(), "shape": list(src.shape), "transform": list(t)[:6],
                "bounds": list(src.bounds), "dtype": src.dtypes[0], "nodata": src.nodata,
                "tiff_scale": src.scales[0], "tiff_offset": src.offsets[0],
                "block_shape": [block_h, block_w], "max_decoded_block_pixels": block_pixels,
                "window": [left, top, width, height],
                "window_transform": list(src.window_transform(window))[:6],
                "window_data_sha256": hashlib.sha256(data.tobytes()).hexdigest(),
                "window_mask_sha256": hashlib.sha256(mask.tobytes()).hexdigest(),
            }
    return data, mask, meta


def redact_signed_text(text, url):
    """Remove a signed URL's query, and each query value in raw or percent-decoded form, from text."""
    query = urlsplit(url).query
    text = text.replace(url, public_url(url))
    if not query:
        return text
    text = text.replace(query, "[redacted]")
    secrets = set()
    for pair in query.split("&"):
        key, _, value = pair.partition("=")
        forms = {value, unquote(value), unquote_plus(value)}
        if key.lower() in SECRET_QUERY_KEYS or len(value) >= 16:
            secrets |= {form for form in forms if form}
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, "[redacted]")
    # Whatever the URL in hand says, a signature-like parameter anywhere in the text (from a
    # redirect, another case of percent-encoding, or a truncated echo) loses its value.
    return SECRET_PARAMETER.sub(lambda m: m.group(1) + "[redacted]", text)


def fetch_raster(url, bounds, record, padding=0):
    record.setdefault("attempts", [])
    if not range_probe(url, record["attempts"]):
        return None
    for attempt in range(1, PROBE_ATTEMPTS + 1):
        try:
            data, mask, meta = read_window(url, bounds, padding)
        except READ_ERRORS as error:
            # GDAL can echo a signed URL in its error text.
            detail = redact_signed_text(str(error), url)
            record["attempts"].append({"endpoint": public_url(url), "stage": "window",
                                       "attempt": attempt, "error": type(error).__name__, "detail": detail})
            if isinstance(error, ValueError):
                break
        else:
            record.update(status="window_read", read_endpoint=public_url(url), raster=meta)
            return data, mask, meta
    return None


def scene_assets(scene, item, bounds):
    sentinel = scene["collection"] == "sentinel-2-c1-l2a"
    keys = {"red": "red", "green": "green", "nir": "nir" if sentinel else "nir08"}
    keys.update({"scl": "scl"} if sentinel else {"qa_pixel": "qa_pixel", "qa_radsat": "qa_radsat"})
    rasters, records = {}, {}
    for role, key in keys.items():
        asset = item["spectral_and_quality_assets"][key]
        record = {"stac_asset_key": key, "catalog_url": public_url(asset["href"]),
                  "stac_raster_bands": asset["raster_bands"], "status": "blocked"}
        records[role] = record
        rasters[role] = fetch_raster(asset["href"], bounds, record)
    failed = {role for role in keys if rasters[role] is None}
    mirror_attempts = []
    if not sentinel and failed:
        try:
            urls = landsat_mirror(scene["id"], (keys[role] for role in sorted(failed)), mirror_attempts)
        except (KeyError, TypeError, ValueError) as error:
            mirror_attempts.append({"status": "failed", "error": type(error).__name__, "detail": str(error)})
            urls = {}
        for role in sorted(failed):
            if keys[role] in urls:
                rasters[role] = fetch_raster(urls[keys[role]], bounds, records[role])
    return rasters, {
        "scene_id": scene["id"], "catalog_item_url": item["source_url"],
        "saved_item_sha256": item["item_sha256"], "collection": scene["collection"],
        "catalog_overlap_fraction": scene["aoi_overlap_fraction"],
        "acquired_utc": scene["acquired"], "assets": records, "alternate_catalog_attempts": mirror_attempts,
    }


def same_grid(first, other):
    return (first["crs"] == other["crs"] and first["shape"] == other["shape"]
            and Affine(*first["transform"]).almost_equals(Affine(*other["transform"]), 1e-7))


def check_lattice(reference, source, reference_size, source_size):
    a, b = Affine(*reference["transform"]), Affine(*source["transform"])
    if reference["crs"] != SITE_CRS.to_string() or source["crs"] != reference["crs"]:
        raise ValueError("Raster CRS must match the native UTM zone 10N grid")
    if (a.a, a.e, b.a, b.e) != (reference_size, -reference_size, source_size, -source_size):
        raise ValueError("Raster pixel sizes do not match the product grid")
    for delta in ((b.c - a.c) / reference_size, (b.f - a.f) / reference_size):
        if abs(delta - round(delta)) > 1e-7:
            raise ValueError("Raster origins do not share an integer-aligned native lattice")


def calibration(product, record, meta):
    expected = (0.0001, -0.1) if product == "sentinel" else (0.0000275, -0.2)
    if meta["dtype"] != "uint16" or meta["nodata"] not in (0, None):
        raise ValueError("Reflectance bands must be uint16 with product fill DN 0")
    bands = record["stac_raster_bands"]
    if product == "sentinel":
        if len(bands) != 1:
            raise ValueError("Missing Sentinel-2 STAC raster packing")
        declared = bands[0]
        if (declared.get("scale"), declared.get("offset"), declared.get("nodata"),
                declared.get("spatial_resolution"), declared.get("data_type")) != (*expected, 0, 10, "uint16"):
            raise ValueError("Sentinel-2 STAC packing differs from this Collection 1 pilot")
    tiff = meta["tiff_scale"], meta["tiff_offset"]
    if not all(math.isclose(observed, target, rel_tol=1e-6, abs_tol=1e-10)
               for observed, target in zip(tiff, expected)):
        if tiff != (1.0, 0.0):
            raise ValueError("GeoTIFF calibration conflicts with product packing")
        source = "saved Earth Search STAC packing" if product == "sentinel" else "USGS Collection 2 product specification"
    else:
        source = "GeoTIFF packing agrees with product and available STAC metadata"
    record["effective_calibration"] = {"scale": expected[0], "offset": expected[1], "fill": 0, "source": source}
    return expected


def projected_polygon(geom):
    # Densify lon/lat edges before projecting so wide footprint edges follow
    # the same interpretation used in the saved WGS84 catalog overlap.
    rings = []
    for ring in geom["coordinates"]:
        vertices = []
        for first, second in zip(ring, ring[1:]):
            pieces = max(1, math.ceil(max(abs(b - a) for a, b in zip(first, second)) / 0.01))
            for step in range(pieces):
                vertices.append(tuple(a + (b - a) * step / pieces for a, b in zip(first, second)))
        vertices.append(tuple(ring[-1]))
        x, y = transform(WGS84, SITE_CRS, *zip(*vertices))
        rings.append(list(zip(x, y)))
    return {"type": "Polygon", "coordinates": rings}


def target_grid(aoi, reference):
    anchor = Affine(*reference["transform"])
    points = [point for ring in aoi["coordinates"] for point in ring]
    x, y = zip(*points)
    window = from_bounds(min(x), min(y), max(x), max(y), transform=anchor)
    left, top = math.floor(window.col_off) - 1, math.floor(window.row_off) - 1
    right = math.ceil(window.col_off + window.width) + 1
    bottom = math.ceil(window.row_off + window.height) + 1
    shape = bottom - top, right - left
    if math.prod(shape) > MAX_WINDOW_PIXELS:
        raise ValueError("Target grid exceeds 5 million AOI-window pixels")
    return shape, anchor @ Affine.translation(left, top)


def on_grid(data, meta, shape, affine, fill):
    target = np.full(shape, fill, dtype=data.dtype)
    reproject(data, target, src_transform=Affine(*meta["window_transform"]),
              src_crs=meta["crs"], dst_transform=affine, dst_crs=SITE_CRS,
              src_nodata=fill, dst_nodata=fill, resampling=Resampling.nearest)
    return target


def bit(values, index):
    return (values & (1 << index)) != 0


def quality_flags(product, quality):
    if product == "sentinel":
        scl = quality["scl"]
        return {
            "quality_fill": scl == 0,
            "saturation_or_defective": scl == 1,
            "cast_or_terrain_shadow": scl == 2,
            "cloud_shadow": scl == 3,
            "cloud_medium_or_high": (scl == 8) | (scl == 9),
            "cirrus": scl == 10,
            "snow_or_ice": scl == 11,
            "unclassified_or_unknown": (scl == 7) | (scl > 11),
        }, scl == 6
    qa, rad = quality["qa_pixel"], quality["qa_radsat"]
    return {
        "quality_fill": bit(qa, 0),
        "saturation_or_defective": (rad & 0b11100) != 0,
        "terrain_occlusion": bit(rad, 11),
        "cloud_shadow": bit(qa, 4),
        "cloud_high_or_medium": bit(qa, 3) | (((qa >> 8) & 3) >= 2),
        "dilated_cloud": bit(qa, 1),
        "cirrus": bit(qa, 2),
        "snow_or_ice": bit(qa, 5),
    }, bit(qa, 7)


def water_index(green, nir):
    """NDWI of the pixels where it has a value, each band floored at zero as in sentinel.water_index."""
    green, nir = np.maximum(green, 0), np.maximum(nir, 0)
    total = green + nir
    ok = total > MIN_DIVISOR
    return (green[ok] - nir[ok]) / total[ok]


def prepare_tile(scene, rasters, record, product, reference, grid):
    shape, affine = grid
    native = rasters["red"][2]
    size = 10 if product == "sentinel" else 30
    check_lattice(reference, native, size, size)
    footprint = geometry_mask([projected_polygon(scene["footprint"])], out_shape=shape,
                              transform=affine, invert=True)
    quality, reflectance = {}, {}
    fill, out_of_range = np.zeros(shape, dtype=bool), np.zeros(shape, dtype=bool)
    for role, (raw, mask, meta) in rasters.items():
        if role == "scl":
            check_lattice(native, meta, 10, 20)
            if meta["bounds"] != native["bounds"] or meta["dtype"] != "uint8" or meta["nodata"] not in (0, None):
                raise ValueError("Sentinel SCL bounds, type or nodata conflicts with the paired spectral tile")
            quality[role] = on_grid(np.where(mask, raw, 0), meta, shape, affine, 0)
            continue
        if not same_grid(native, meta):
            raise ValueError(f"{role} does not match the native reflectance grid")
        if role == "qa_pixel":
            if meta["dtype"] != "uint16":
                raise ValueError("Expected unsigned 16-bit Landsat QA_PIXEL")
            quality[role] = on_grid(np.where(mask, raw, 1), meta, shape, affine, 1)
        elif role == "qa_radsat":
            if meta["dtype"] != "uint16" or meta["nodata"] not in (0, None):
                raise ValueError("Unexpected QA_RADSAT type or nodata")
            quality[role] = on_grid(raw, meta, shape, affine, 0)
        else:
            gain, offset = calibration(product, record["assets"][role], meta)
            dn = on_grid(np.where(mask, raw, 0), meta, shape, affine, 0)
            fill |= dn == 0
            reflectance[role] = (dn.astype("float64") * gain + offset).astype("float32")
            out_of_range |= (dn < LOWEST_VALID_DN[product]) | (reflectance[role] > 1)
    flags, water_label = quality_flags(product, quality)
    # DN=0 and QA fill can coincide with other QA flags. Keep the flags for
    # independent counts, but prefer these losses after cloud/shadow attribution.
    flags["spectral_fill_or_nodata"] = fill
    flags["reflectance_outside_valid_range"] = out_of_range
    return footprint, flags, water_label, reflectance


def interior(mask):
    """One native cell of eight-neighbor erosion, including diagonal shorelines."""
    padded = np.pad(mask, 1, constant_values=False)
    height, width = mask.shape
    result = mask.copy()
    for y in range(3):
        for x in range(3):
            result &= padded[y:y + height, x:x + width]
    return result


def combine_tiles(tiles, aoi, occurrence):
    """Build disjoint source ownership, with a fallback for missing primary data."""
    owners = np.zeros(aoi.shape, dtype="uint8")
    footprint_count = np.zeros(aoi.shape, dtype="uint8")
    has_samples = np.zeros(aoi.shape, dtype=bool)
    for index, (footprint, flags, _, _) in enumerate(tiles, 1):
        covered = footprint & aoi
        footprint_count += covered
        populated = covered & ~flags["quality_fill"] & ~flags["spectral_fill_or_nodata"]
        owners[covered & (owners == 0)] = index
        owners[populated & ~has_samples] = index
        has_samples |= populated

    eligible = aoi & (occurrence >= WATER_OCCURRENCE) & (occurrence <= 100)
    # Erode the occurrence map with its one-cell halo before cropping to AOI.
    inner = interior((occurrence >= WATER_OCCURRENCE) & (occurrence <= 100)) & aoi
    overlap = footprint_count > 1
    remaining = eligible & (owners != 0)
    losses = {"outside_footprint": int(np.count_nonzero(eligible & (owners == 0)))}
    flagged = {}
    for reason in tiles[0][1]:
        failed = np.zeros(aoi.shape, dtype=bool)
        for index, (_, flags, _, _) in enumerate(tiles, 1):
            failed |= flags[reason] & (owners == index)
        flagged[reason] = int(np.count_nonzero(failed & eligible))
        losses[reason] = int(np.count_nonzero(failed & remaining))
        remaining &= ~failed

    values = {role: [] for role in BANDS}
    water_label_count = 0
    details = []
    for index, (footprint, flags, labels, reflectance) in enumerate(tiles, 1):
        owned = owners == index
        usable = remaining & owned
        water_label_count += int(np.count_nonzero(usable & labels))
        for role in BANDS:
            values[role].append(reflectance[role][usable])
        details.append({
            "footprint_aoi_pixels": int(np.count_nonzero(footprint & aoi)),
            "footprint_eligible_water_pixels": int(np.count_nonzero(footprint & eligible)),
            "populated_eligible_water_pixels_before_stitch": int(np.count_nonzero(
                footprint & eligible & ~flags["quality_fill"] & ~flags["spectral_fill_or_nodata"])),
            "assigned_eligible_water_pixels": int(np.count_nonzero(owned & eligible)),
            "usable_water_pixels": int(np.count_nonzero(usable)),
            "usable_water_pixels_in_overlap": int(np.count_nonzero(usable & overlap)),
            "usable_water_pixels_outside_overlap": int(np.count_nonzero(usable & ~overlap)),
        })
    counts = {
        "aoi_pixels": int(np.count_nonzero(aoi)),
        "water_reference_unknown_pixels": int(np.count_nonzero(aoi & (occurrence > 100))),
        "water_reference_below_threshold_pixels": int(np.count_nonzero(aoi & (occurrence < WATER_OCCURRENCE))),
        "eligible_water_pixels": int(np.count_nonzero(eligible)),
        "footprint_eligible_water_pixels": int(np.count_nonzero(eligible & (owners != 0))),
        "usable_water_pixels": int(np.count_nonzero(remaining)),
        "tile_overlap_aoi_pixels": int(np.count_nonzero(overlap)),
        "tile_overlap_eligible_water_pixels": int(np.count_nonzero(overlap & eligible)),
        "interior_eligible_water_pixels": int(np.count_nonzero(inner)),
        "interior_usable_water_pixels": int(np.count_nonzero(inner & remaining)),
        "scene_water_label_agreement_usable_pixels": water_label_count,
    }
    if counts["eligible_water_pixels"] != counts["usable_water_pixels"] + sum(losses.values()):
        raise RuntimeError("Exclusive losses do not reconcile to eligible water count")
    return counts, losses, flagged, details, {role: np.concatenate(parts) for role, parts in values.items()}


def evaluate(aoi, aoi_bounds, grouped, water_raster, product):
    reference = grouped[0][1]["red"][2]
    shape, affine = grid = target_grid(aoi, reference)
    inside = geometry_mask([aoi], out_shape=shape, transform=affine, invert=True)
    occurrence, available, meta = water_raster
    if (meta["crs"] != WGS84.to_string() or meta["dtype"] != "uint8"
            or meta["nodata"] not in (None, 255) or np.any(available & (occurrence > 100) & (occurrence != 255))):
        raise ValueError("Unexpected JRC occurrence CRS, range or nodata")
    occurrence = on_grid(np.where(available, occurrence, 255), meta, shape, affine, 255)
    tiles = [prepare_tile(scene, rasters, record, product, reference, grid) for scene, rasters, record in grouped]
    counts, losses, flagged, details, values = combine_tiles(tiles, inside, occurrence)
    for detail, (scene, _, _) in zip(details, grouped):
        detail["scene_id"] = scene["id"]

    pixel_km2 = abs(affine.a * affine.e) / 1e6
    eligible, usable = counts["eligible_water_pixels"], counts["usable_water_pixels"]
    interior_eligible = counts["interior_eligible_water_pixels"]
    counts.update(eligible_water_km2=eligible * pixel_km2, usable_water_km2=usable * pixel_km2,
                  usable_fraction=usable / eligible if eligible else None,
                  interior_usable_fraction=counts["interior_usable_water_pixels"] / interior_eligible
                  if interior_eligible else None)
    green, red, nir = values["green"], values["red"], values["nir"]
    ndwi, ratio_ok = water_index(green, nir), green > MIN_DIVISOR
    counts.update(ndwi_sample_pixels=int(ndwi.size),
                  red_green_sample_pixels=int(np.count_nonzero(ratio_ok)))
    reason = None
    features = None
    if not eligible:
        decision, reason = "blocked", "JRC occurrence yielded no eligible reference water in the AOI"
    elif counts["usable_fraction"] < MIN_WATER_FRACTION or counts["usable_water_km2"] < MIN_WATER_KM2:
        decision, reason = "reject", "Did not meet usable-water fraction and/or area thresholds"
    elif not (ndwi.size and ratio_ok.any()):
        decision, reason = "reject", "No stable denominator sample for NDWI and/or red/green"
    else:
        decision = "accept"
        features = {
            "median_red_reflectance": float(np.median(red)),
            "median_green_reflectance": float(np.median(green)),
            "median_ndwi": float(np.median(ndwi)),
            "median_red_green_ratio": float(np.median(red[ratio_ok] / green[ratio_ok])),
        }
    return {
        **counts, "decision": decision, "reason": reason, "exclusive_losses": losses,
        "independent_flags": flagged, "tiles": details, "features": features,
        "grid": {"crs": SITE_CRS.to_string(), "shape": list(shape), "transform": list(affine)[:6],
                 "bounds": list(array_bounds(*shape, affine)), "aoi_bounds_wgs84": aoi_bounds,
                 "pixel_area_m2": pixel_km2 * 1e6},
    }


def load_inputs(items_path, join_path, aoi_path):
    optics, join, aoi = (json.loads(p.read_text()) for p in (items_path, join_path, aoi_path))
    catalog_path = join_path.with_name(join["acquisition_input"]["filename"])
    station_path = join_path.with_name(join["station_input"]["filename"])
    hashes = {p.name: file_sha256(p) for p in (items_path, join_path, aoi_path, catalog_path, station_path)}
    catalog = json.loads(catalog_path.read_text())
    if hashes[catalog_path.name] != join["acquisition_input"]["sha256"] or hashes[catalog_path.name] != optics["manifest_sha256"]:
        raise ValueError("Saved optical metadata and station join reference different catalog manifests")
    if hashes[station_path.name] != join["station_input"]["sha256"] or hashes[aoi_path.name] != catalog["aoi_input"]["sha256"]:
        raise ValueError("Saved station or AOI source differs from the recorded manifest hash")
    geometry, = (feature["geometry"] for feature in aoi["features"])
    items = {row["scene_id"]: row for row in optics["items"]}
    scenes = {row["id"]: row for row in catalog["scenes"]}
    matches = {row["id"]: row for row in join["matches"]}
    expected = {item for group in TILE_GROUPS.values() for item in group}
    if not (len(expected) == len(optics["items"]) == len(catalog["scenes"]) == len(join["matches"])
            and expected == set(items) == set(scenes) == set(matches)):
        raise ValueError("Scene identity differs across the saved pilot inputs")
    for item_id in expected:
        if items[item_id]["source_url"] != scenes[item_id]["source_url"] or scenes[item_id]["acquired"] != matches[item_id]["acquired_utc"]:
            raise ValueError(f"Saved URL or acquisition time differs for {item_id}")
        if set(matches[item_id]["stations"]) != set(join["tolerance_seconds"]):
            raise ValueError(f"Station feed identity differs for {item_id}")
    station_context = {"coverage": join["coverage"], "tolerance_seconds": join["tolerance_seconds"],
                       "join_status": join["join_status"], "observation_window": join["observation_window"],
                       "match_summary": join["match_summary"],
                       "offset_convention": "observation UTC minus acquisition UTC, in seconds"}
    tidal = json.loads(station_path.read_text())["observations"]["usgs-tidal-flow"]
    tidal_times = sorted({datetime.fromisoformat(row["timestamp_utc"]) for row in tidal})
    hour = timedelta(hours=1)
    intervals = [(previous, current) for previous, current in zip(tidal_times, tidal_times[1:])
                 if current - previous > hour and (current - previous) % hour == timedelta(0)]
    station_context["tidal_flow_gap_audit"] = {
        "reference_interval_seconds": 3600,
        "series_ids": sorted({row["timeseries_id"] for row in tidal}),
        "observed_gaps": [{"last_before_utc": previous.isoformat(), "first_after_utc": current.isoformat(),
                           "first_missing_utc": (previous + hour).isoformat(),
                           "last_missing_utc": (current - hour).isoformat(),
                           "missing_hourly_slots": (current - previous) // hour - 1}
                          for previous, current in intervals],
    }
    return items, scenes, matches, geometry, catalog["aoi_bbox_wgs84"], station_context, hashes


def blocked(reason):
    return {**dict.fromkeys(COUNT_FIELDS), "decision": "blocked", "reason": reason, "exclusive_losses": None,
            "independent_flags": None, "tiles": None, "features": None, "grid": None}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def write_csv(path, rows, fields):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: row.get(key) for key in fields} for row in rows)


def checkpoint(path, milestone, **details):
    with path.open("a") as stream:
        record = {"at_utc": datetime.now(timezone.utc).isoformat(), "milestone": milestone, **details}
        print(json.dumps(record, allow_nan=False), file=stream)


def run(args):
    items, scenes, matches, aoi, bounds, station_context, hashes = load_inputs(args.items, args.station_join, args.aoi)
    args.output.mkdir(parents=True, exist_ok=False)
    out = args.output
    log = out / "checkpoints.jsonl"
    checkpoint(log, "verified saved catalog, station and AOI hashes", scene_records=len(items))
    water_record = {"catalog_url": OCCURRENCE, "status": "blocked", "version": "JRC GSW v1.5 (1984–2024)"}
    with ThreadPoolExecutor(max_workers=5) as pool:
        water_job = pool.submit(fetch_raster, OCCURRENCE, bounds, water_record, 3)
        scene_jobs = {key: pool.submit(scene_assets, scene, items[key], bounds) for key, scene in scenes.items()}
        pending = {water_job, *scene_jobs.values()}
        while pending:
            done, pending = wait(pending, timeout=1200, return_when=FIRST_COMPLETED)
            checkpoint(log, "raster read progress", jobs_pending=len(pending),
                       jobs_just_finished=len(done))
        water_raster = water_job.result()
        results = {key: job.result() for key, job in scene_jobs.items()}

    manifest = {
        "inputs_sha256": hashes, "module_sha256": file_sha256(__file__),
        "software": {"python": platform.python_version(), "numpy": np.__version__,
                     "rasterio": rasterio.__version__, "gdal": rasterio.__gdal_version__},
        "read_policy": {"probe_bytes": RANGE_END + 1, "attempt_limit_per_stage": PROBE_ATTEMPTS,
                        "max_native_window_pixels": MAX_WINDOW_PIXELS,
                        "max_decoded_block_pixels_per_asset": 4 * MAX_WINDOW_PIXELS},
        "water_reference": water_record, "scenes": [record for _, record in results.values()],
    }
    write_json(out / "asset-manifest.json", manifest)
    read_count = sum(raster is not None for rasters, _ in results.values() for raster in rasters.values())
    checkpoint(log, "finished bounded raster attempts", scene_windows_read=read_count,
               water_reference_read=water_raster is not None)

    qa = []
    joined = []
    aoi = projected_polygon(aoi)
    for overpass, group in TILE_GROUPS.items():
        grouped = [(scenes[key], *results[key]) for key in group]
        missing = [f"{scene['id']}/{role}" for scene, rasters, _ in grouped
                   for role, raster in rasters.items() if raster is None]
        if water_raster is None:
            missing.append("JRC occurrence reference")
        if missing:
            result = blocked("Bounded required raster read unavailable: " + ", ".join(missing))
        else:
            product = "sentinel" if len(group) == 2 else "landsat"
            try:
                result = evaluate(aoi, bounds, grouped, water_raster, product)
            except READ_ERRORS as error:
                result = blocked(f"Grid, calibration or reference validation failed: {error}")
        row = {"overpass": overpass, "scene_ids": ";".join(group),
               "first_acquired_utc": min(matches[key]["acquired_utc"] for key in group),
               "max_item_aoi_overlap_fraction": max(scenes[key]["aoi_overlap_fraction"] for key in group), **result}
        qa.append(row)
        joined.append({"overpass": overpass, "optical_decision": row["decision"], "features": row["features"],
                       "station_matches": [matches[key] for key in group]})
        checkpoint(log, "overpass disposition", overpass=overpass, decision=row["decision"],
                   eligible_water_pixels=row["eligible_water_pixels"], usable_water_pixels=row["usable_water_pixels"])

    write_json(out / "asset-manifest.json", manifest)  # Includes per-band calibration checks.
    write_json(out / "overpass-qa.json", {"minimum_usable_fraction": MIN_WATER_FRACTION,
                                         "minimum_usable_km2": MIN_WATER_KM2, "overpasses": qa})
    fields = ("overpass", "first_acquired_utc", "scene_ids", "max_item_aoi_overlap_fraction", "decision", "reason")
    write_csv(out / "overpass-qa.csv", qa, (*fields, *COUNT_FIELDS))
    losses = [{"overpass": row["overpass"], "mask": mask, "exclusive_water_pixels_removed": count,
               "independently_flagged_water_pixels": row["independent_flags"].get(mask)}
              for row in qa for mask, count in (row["exclusive_losses"] or {}).items()]
    write_csv(out / "mask-losses.csv", losses, ("overpass", "mask", "exclusive_water_pixels_removed",
                                                  "independently_flagged_water_pixels"))
    write_json(out / "features-and-station-context.json", {**station_context, "overpasses": joined})
    print("\n".join(f"{row['overpass']} {row['decision']}" for row in qa))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", required=True, type=Path)
    parser.add_argument("--station-join", required=True, type=Path)
    parser.add_argument("--aoi", default=Path("config/aoi.geojson"), type=Path)
    parser.add_argument("--output", required=True, type=Path, help="New folder for this replay")
    run(parser.parse_args(argv))


if __name__ == "__main__":
    main()
