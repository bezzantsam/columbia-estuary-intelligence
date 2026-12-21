"""Search public STAC metadata for the pilot AOI and replay the saved station join."""
from __future__ import annotations

import argparse
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

import requests

from .station_match import _read_json, _utc, build_report, parse_acquisitions

CATALOGS = {
    "sentinel2": ("https://earth-search.aws.element84.com/v1", "sentinel-2-c1-l2a"),
    "landsat": ("https://landsatlook.usgs.gov/stac-server", "landsat-c2l2-sr"),
}


def _write(path, document):
    raw = (json.dumps(document, indent=2, allow_nan=False) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {"filename": path.name, "sha256": sha256(raw).hexdigest()}


def _pilot_bounds(document):
    geometry = document["features"][0]["geometry"]
    ring, = geometry["coordinates"]
    west, south = (min(axis) for axis in zip(*ring))
    east, north = (max(axis) for axis in zip(*ring))
    corners = {(west, south), (west, north), (east, south), (east, north)}
    if (len(document["features"]) != 1 or geometry["type"] != "Polygon"
            or len(ring) != 5 or ring[0] != ring[-1] or set(map(tuple, ring)) != corners
            or west >= east or south >= north):
        raise ValueError("Expected the rectangular pilot AOI in WGS84 longitude/latitude")
    return west, south, east, north


def _clip_ring(ring, bounds):
    """Clip a GeoJSON polygon ring to the pilot rectangle."""
    vertices = [tuple(point[:2]) for point in ring[:-1]]
    for axis, edge, direction in ((0, bounds[0], 1), (0, bounds[2], -1),
                                  (1, bounds[1], 1), (1, bounds[3], -1)):
        if not vertices:
            break
        clipped = []
        previous = vertices[-1]
        for current in vertices:
            inside = direction * (current[axis] - edge) >= 0
            previous_inside = direction * (previous[axis] - edge) >= 0
            if inside != previous_inside:
                fraction = (edge - previous[axis]) / (current[axis] - previous[axis])
                other = previous[1 - axis] + fraction * (current[1 - axis] - previous[1 - axis])
                clipped.append((edge, other) if axis == 0 else (other, edge))
            if inside:
                clipped.append(current)
            previous = current
        vertices = clipped
    return vertices


def _area(vertices, bounds):
    # Shift to the AOI origin before the shoelace sum to avoid subtracting large terms.
    shifted = [(x - bounds[0], y - bounds[1]) for x, y in vertices]
    return abs(sum(ax * by - bx * ay for (ax, ay), (bx, by)
                   in zip(shifted, shifted[1:] + shifted[:1]))) / 2


def overlap_fraction(geometry, bounds):
    """Return the fraction of this small AOI covered by the catalog footprint."""
    if geometry["type"] == "Polygon":
        polygons = [geometry["coordinates"]]
    elif geometry["type"] == "MultiPolygon":
        polygons = geometry["coordinates"]
    else:
        raise ValueError("A polygon footprint is required")
    area = 0
    for exterior, *holes in polygons:
        area += _area(_clip_ring(exterior, bounds), bounds)
        area -= sum(_area(_clip_ring(hole, bounds), bounds) for hole in holes)
    west, south, east, north = bounds
    return min(1.0, max(0.0, area / ((east - west) * (north - south))))


def _search_url(root, collection, bounds, start, end):
    params = {"collections": collection, "bbox": ",".join(map(str, bounds)), "limit": 100,
              "datetime": f"{start:%Y-%m-%dT%H:%M:%SZ}/{end:%Y-%m-%dT%H:%M:%SZ}"}
    return requests.Request("GET", root + "/search", params=params).prepare().url


def _next_page(page):
    return next((link for link in page.get("links", []) if link["rel"] == "next"), None)


def _features(page):
    if page.get("type") != "FeatureCollection" or not isinstance(page.get("features"), list):
        raise ValueError("Expected a STAC item collection")
    return page["features"]


def _missing_items(pages):
    # Some catalogs expose a match count even when a continuation link is missing.
    expected = pages[0].get("numberMatched", pages[0].get("context", {}).get("matched"))
    if expected is None:
        return False
    observed = {(item["collection"], item["id"]) for page in pages for item in _features(page)}
    return len(observed) < expected


def _fetch_stac(url):
    pages = []
    visited = set()
    first = urlsplit(url)
    while url:
        parsed = urlsplit(url)
        if (parsed.scheme, parsed.netloc, parsed.path) != (first.scheme, first.netloc, first.path):
            raise ValueError("STAC pagination link left the public search endpoint")
        if url in visited or len(pages) >= 20:
            raise ValueError("STAC pagination did not terminate")
        visited.add(url)
        response = requests.get(url, timeout=25, allow_redirects=False)
        response.raise_for_status()
        page = response.json()
        _features(page)
        pages.append(page)
        link = _next_page(page)
        if link and link.get("method", "GET").upper() != "GET":
            raise ValueError("STAC next page requires an unsupported request method")
        url = urljoin(url, link["href"]) if link else None
    if _missing_items(pages):
        raise ValueError("STAC pagination ended before all reported matches were returned")
    return pages


def _collect_scenes(items, root, collection, bounds, start, end):
    scenes = {}
    for item in items:
        if item.get("collection") != collection:
            raise ValueError("STAC item collection differs from the query")
        scene_id = item["id"]
        props = item["properties"]
        acquired = _utc(props["datetime"])
        if not start <= acquired < end:
            continue
        overlap = overlap_fraction(item["geometry"], bounds)
        if not overlap:
            continue
        source = next((link["href"] for link in item.get("links", []) if link["rel"] == "self"),
                      f"{root}/collections/{collection}/items/{quote(scene_id, safe='')}")
        scene = {
            "id": scene_id,
            "acquired": acquired.isoformat(),
            "collection": collection,
            "platform": props.get("platform"),
            "footprint": item["geometry"],
            "aoi_overlap_fraction": overlap,
            "cloud_cover_percent": props.get("eo:cloud_cover"),
            "land_cloud_cover_percent": props.get("landsat:cloud_cover_land"),
            "source_url": urljoin(root + "/", source),
        }
        if scene_id in scenes and scenes[scene_id] != scene:
            raise ValueError(f"Conflicting STAC items for {scene_id}")
        scenes[scene_id] = scene
    return list(scenes.values())


def _catalog_result(kind, bounds, start, end, stac_path=None):
    root, collection = CATALOGS[kind]
    query_url = _search_url(root, collection, bounds, start, end)
    receipt = {"catalog": kind, "method": "GET", "query_url": query_url, "collection": collection}
    try:
        if stac_path is None:
            pages = _fetch_stac(query_url)
        else:
            page, receipt["response_file"] = _read_json(stac_path)
            pages = [page]
        items = [item for page in pages for item in _features(page)]
        scenes = _collect_scenes(items, root, collection, bounds, start, end)
        incomplete = bool(_next_page(pages[-1])) or _missing_items(pages)
        receipt.update(status="incomplete" if incomplete else "ok", pages=len(pages),
                       returned_items=len(items), qualifying_scenes=len(scenes))
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        receipt.update(status="error", error_type=type(exc).__name__, error=str(exc),
                       returned_items=None, qualifying_scenes=None)
        scenes = []
    return receipt, scenes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--station-report", type=Path, required=True)
    parser.add_argument("--aoi", type=Path, default=Path("config/aoi.geojson"))
    parser.add_argument("--catalog", choices=CATALOGS, help="Provider to query (default: both)")
    parser.add_argument("--stac", type=Path, help="Replay a saved STAC response for --catalog")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--join-report", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.stac and not args.catalog:
        parser.error("--stac requires --catalog")
    audit, station_input = _read_json(args.station_report)
    if not audit.get("complete_observation_window"):
        parser.error("Use a station report with a complete requested observation window")
    start = _utc(audit["start_utc"])
    end = _utc(audit["end_utc_exclusive"])
    aoi, aoi_input = _read_json(args.aoi)
    bounds = _pilot_bounds(aoi)
    catalogs = [args.catalog] if args.catalog else CATALOGS
    receipts, scenes = [], []
    for kind in catalogs:
        receipt, candidates = _catalog_result(kind, bounds, start, end, args.stac)
        receipts.append(receipt)
        scenes.extend(candidates)
    scenes.sort(key=lambda scene: (scene["acquired"], scene["id"]))
    complete = all(receipt["status"] == "ok" for receipt in receipts)
    if scenes:
        status = "qualifying_scenes"
    elif complete:
        status = "no_qualifying_scenes"
    else:
        status = "catalog_unverified"
    manifest = {
        "status": status, "catalog_search_complete": complete,
        "start_utc": start.isoformat(), "end_utc_exclusive": end.isoformat(),
        "aoi_input": aoi_input, "aoi_bbox_wgs84": bounds,
        "overlap_method": "planar footprint intersection area divided by rectangular AOI area in WGS84",
        "catalog_queries": receipts, "scenes": scenes,
    }
    acquisition_input = _write(args.manifest, manifest)
    end_day = end.date() - timedelta(days=1)
    acquisitions = parse_acquisitions(manifest, start.date(), end_day) if scenes else []
    report = build_report(start.date(), acquisitions, audit["observations"], end_day=end_day)
    report.pop("observations")
    report["station_input"] = {**station_input, "kind": "saved_live_report"}
    report["acquisition_input"] = {**acquisition_input, "kind": "public-metadata", "status": status}
    report["join_status"] = "evaluated" if acquisitions else status
    report["catalog_search_complete"] = complete
    for match in report["matches"]:
        match["unmatched_feeds"] = [feed for feed, result in match["stations"].items()
                                     if result["observation"] is None]
    _write(args.join_report, report)
    print(f"{status}: {len(scenes)} scene records; manifest saved to {args.manifest}; join saved to {args.join_report}")
    if not complete:
        parser.exit(1)


if __name__ == "__main__":
    main()
