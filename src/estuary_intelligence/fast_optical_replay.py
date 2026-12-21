"""Find two additional independent Sentinel-2 dates with the July pilot QA."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

import requests

from . import public_optical_qa as qa
from .insitu import NOAA_URL, SOURCE_FETCHERS, USGS_URL
from .provenance import file_sha256
from .public_acquisitions import CATALOGS, _collect_scenes, _features, _fetch_stac, _pilot_bounds, _search_url
from .station_match import _utc, build_report


ROOT, COLLECTION = CATALOGS["sentinel2"]
SEEDS = ("S2B_T10TDS_20260713T191733_L2A", "S2A_T10TDS_20260710T191830_L2A")
WINDOWS = ((date(2026, 7, 8), date(2026, 8, 1)), (date(2026, 8, 1), date(2026, 8, 16)))
BANDS = {"red": "B04.tif", "green": "B03.tif", "nir": "B08.tif", "scl": "SCL.tif"}
ASSET_HOST = "e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com"
ID_PATTERN = re.compile(r"(S2[A-Z])_T(\d\d[A-Z]{3})_(\d{8}T\d{6})_L2A")
TARGET_COUNT = 2
# Archived baselines were made with public_optical_qa.py as committed in 0b14068 (2026-12-06).
# The module was later changed only in how fetch_raster redacts error text; window reads, masks and
# decisions are identical. The old hash is accepted only while the module is exactly that reviewed
# successor, so any later change to the module makes old baselines fail again.
EQUIVALENT_QA_MODULE_SHA256 = {
    "f020a6195d549c26aa27c644a9035699cde9c4229f1fb39baf9c419d7b573f95": "0a54fb3a6546d6a8892a64d3177032dc6e207f9fd1894ba2bbd86b00aa68cd2c",
}


def item_url(scene_id):
    return f"{ROOT}/collections/{COLLECTION}/items/{scene_id}"


def identity(scene_id):
    match = ID_PATTERN.fullmatch(scene_id)
    if not match:
        raise ValueError(f"Unexpected Collection 1 item ID: {scene_id}")
    return match.groups()


def day_bounds(first, exclusive_end):
    return (_utc(first.isoformat() + "T00:00:00Z"), _utc(exclusive_end.isoformat() + "T00:00:00Z"))


def rank_groups(items, bounds, start, end):
    by_id = {}
    for item in items:
        previous = by_id.setdefault(item["id"], item)
        if previous.get("assets") != item.get("assets"):
            raise ValueError(f"Conflicting STAC asset metadata for {item['id']}")
    groups = defaultdict(list)
    for scene in _collect_scenes(items, ROOT, COLLECTION, bounds, start, end):
        item = by_id[scene["id"]]
        spacecraft, _, sensing = identity(scene["id"])
        groups[spacecraft, sensing].append((scene, item))

    def rank(pair):
        scene, _ = pair
        cloud = scene["cloud_cover_percent"]
        return (-round(scene["aoi_overlap_fraction"], 8), cloud if cloud is not None else 101,
                scene["acquired"], scene["id"])

    ordered = [sorted(group, key=rank) for group in groups.values()]
    return sorted(ordered, key=lambda group: rank(group[0]))


def search(first, exclusive_end, bounds):
    start, end = day_bounds(first, exclusive_end)
    url = _search_url(ROOT, COLLECTION, bounds, start, end)
    receipt = {"query_url": url, "start_utc": start.isoformat(), "end_utc_exclusive": end.isoformat()}
    try:
        pages = _fetch_stac(url)
        groups = rank_groups([item for page in pages for item in _features(page)], bounds, start, end)
    except (requests.RequestException, OSError, KeyError, TypeError, ValueError) as error:
        response = getattr(error, "response", None)
        receipt.update(status="blocked", error_type=type(error).__name__,
                       http_status=response.status_code if response is not None else None)
        return receipt, []
    receipt.update(status="complete", pages=len(pages), ranked_groups=[
        [{key: scene[key] for key in ("id", "acquired", "aoi_overlap_fraction", "cloud_cover_percent")}
         for scene, _ in group] for group in groups])
    return receipt, groups


def optical_item(item):
    assets = {}
    for role, filename in BANDS.items():
        source = item["assets"][role]
        url = urlsplit(source["href"])
        if ((url.scheme, url.netloc) != ("https", ASSET_HOST)
                or not url.path.endswith(f"/{item['id']}/{filename}") or url.query or url.fragment):
            raise ValueError(f"Unexpected public {role} asset for {item['id']}")
        assets[role] = {"href": source["href"], "raster_bands": source.get("raster:bands", [])}
    digest = hashlib.sha256(json.dumps(item, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"source_url": item_url(item["id"]), "item_sha256": digest, "spectral_and_quality_assets": assets}


def probe_seed_assets(scene_id):
    """Audit known COG paths when catalog access prevents full item verification."""
    _, tile, sensing = identity(scene_id)
    year, month = sensing[:4], int(sensing[4:6])
    prefix = f"https://{ASSET_HOST}/{COLLECTION}/{tile[:2]}/{tile[2]}/{tile[3:]}/{year}/{month}/{scene_id}"
    records = {}
    for role, filename in BANDS.items():
        endpoint, attempts = f"{prefix}/{filename}", []
        reachable = qa.range_probe(endpoint, attempts)
        records[role] = {"catalog_url": endpoint, "status": "range_verified_only" if reachable else "blocked",
                         "attempts": attempts}
    return {"scene_id": scene_id, "assets": records}


def station_context(group):
    acquisitions = [(scene["id"], _utc(scene["acquired"])) for scene, _ in group]
    first, last = min(t.date() for _, t in acquisitions), max(t.date() for _, t in acquisitions)
    observations, receipts = {}, {}
    with ThreadPoolExecutor(max_workers=len(SOURCE_FETCHERS)) as pool:
        jobs = {feed: pool.submit(fetch, first, last) for feed, fetch in SOURCE_FETCHERS.items()}
        for feed, job in jobs.items():
            source = NOAA_URL if feed.startswith("noaa-") else USGS_URL
            try:
                observations[feed] = job.result()
            except (requests.RequestException, OSError, KeyError, TypeError, ValueError) as error:
                response = getattr(error, "response", None)
                receipts[feed] = {"endpoint": source, "status": "blocked", "error_type": type(error).__name__,
                                  "http_status": response.status_code if response is not None else None}
                observations[feed] = []
            else:
                receipts[feed] = {"endpoint": source, "status": "retrieved", "rows": len(observations[feed])}
    report = build_report(first, acquisitions, observations, end_day=last)
    report["feed_fetches"] = receipts
    report["all_feeds_retrieved"] = all(r["status"] == "retrieved" for r in receipts.values())
    report["offset_convention"] = "observation UTC minus acquisition UTC, in seconds"
    for feed, receipt in receipts.items():
        if receipt["status"] == "blocked":
            report["coverage"][feed] = None
            report["match_summary"][feed]["status_counts"] = {"provider_blocked": len(acquisitions)}
            for match in report["matches"]:
                match["stations"][feed]["status"] = "provider_blocked"
    return report


def baseline_inputs(aoi_path, baseline):
    source = json.loads((baseline / "asset-manifest.json").read_text())
    optical = json.loads((baseline / "overpass-qa.json").read_text())
    if source["inputs_sha256"][aoi_path.name] != file_sha256(aoi_path):
        raise ValueError("AOI differs from the network-enabled Mac baseline")
    if (optical["minimum_usable_fraction"], optical["minimum_usable_km2"]) != (qa.MIN_WATER_FRACTION, qa.MIN_WATER_KM2):
        raise ValueError("QA gate differs from the Mac baseline")
    current = file_sha256(qa.__file__)
    if source["module_sha256"] != current and EQUIVALENT_QA_MODULE_SHA256.get(source["module_sha256"]) != current:
        raise ValueError("Optical QA module differs from the Mac baseline implementation")
    water = source["water_reference"]
    if water["status"] != "window_read" or water["catalog_url"] != qa.OCCURRENCE:
        raise ValueError("Baseline must include the accepted JRC water reference")
    accepted = [row for row in optical["overpasses"] if row["decision"] == "accept"]
    if not accepted:
        raise ValueError("Expected the accepted July 3 Mac baseline")
    aoi = json.loads(aoi_path.read_text())
    return aoi, water, accepted, [s for s in source["scenes"] if s["collection"] != COLLECTION]


def evaluate_group(group, bounds, polygon, water):
    grouped, missing, records = [], [], []
    for scene, item in group:
        try:
            normalized = optical_item(item)
        except (KeyError, TypeError, ValueError) as error:
            missing.append(f"{scene['id']}: {error}")
            records.append({"scene_id": scene["id"], "status": "blocked", "reason": str(error)})
            continue
        rasters, record = qa.scene_assets(scene, normalized, bounds)
        missing.extend(f"{scene['id']}/{role}" for role, raster in rasters.items() if raster is None)
        records.append(record)
        grouped.append((scene, rasters, record))
    if water is None:
        missing.append("JRC occurrence window matching the Mac baseline")
    if missing:
        return qa.blocked("Required raster inputs unavailable: " + ", ".join(missing)), records
    try:
        return qa.evaluate(polygon, bounds, grouped, water, "sentinel"), records
    except qa.READ_ERRORS as error:
        return qa.blocked(f"Raster, grid or calibration validation failed: {error}"), records


def read_water(bounds, baseline):
    record = {"catalog_url": qa.OCCURRENCE, "status": "blocked", "baseline_raster": baseline["raster"]}
    raster = qa.fetch_raster(qa.OCCURRENCE, bounds, record, padding=3)
    keys = ("crs", "dtype", "window", "window_transform", "window_data_sha256", "window_mask_sha256")
    if raster is not None and any(raster[2][key] != baseline["raster"][key] for key in keys):
        record.update(status="blocked", reason="Replayed JRC water window differs from baseline")
        raster = None
    return raster, record


def find_seed(scene_id, bounds):
    _, _, sensing = identity(scene_id)
    day = datetime.strptime(sensing, "%Y%m%dT%H%M%S").date()
    attempts = []
    item = qa.request_with_retry(item_url(scene_id), qa.read_json_response, attempts)
    receipt, groups = search(day, day + timedelta(days=1), bounds)
    receipt.update(seed_id=scene_id, exact_item_attempts=attempts)
    for group in groups:
        if any(scene["id"] == scene_id for scene, _ in group):
            if item and (item.get("id"), item.get("collection")) != (scene_id, COLLECTION):
                receipt.update(status="blocked", detail="Exact item endpoint returned a different product")
                break
            return day, receipt, group
    return day, receipt, []


def run(args):
    aoi, water_baseline, baseline, landsat = baseline_inputs(args.aoi, args.baseline)
    args.output.mkdir(parents=True, exist_ok=False)
    out = args.output
    log = out / "checkpoints.jsonl"
    bounds = _pilot_bounds(aoi)
    polygon = qa.projected_polygon(aoi["features"][0]["geometry"])
    landed_dates = {row["first_acquired_utc"][:10] for row in baseline}
    accepted_dates = []
    search_receipts, rows, assets, station_jobs = [], [], [], []
    attempted_items = set()
    qa.checkpoint(log, "started", seed_ids=SEEDS, baseline_dates=sorted(landed_dates))
    qa.write_json(out / "landsat-access.json", {"status": "no_authorized_route_found_in_baseline",
                                                "new_attempts": 0, "baseline_assets": landsat})

    def record(day, group, result, records, seed=None):
        ids = [scene["id"] for scene, _ in group] or [seed]
        row = {"date_utc": day.isoformat(), "scene_ids": ids,
               "first_acquired_utc": min((scene["acquired"] for scene, _ in group), default=None),
               "catalog_rank_metadata": [{key: scene[key] for key in ("id", "aoi_overlap_fraction", "cloud_cover_percent")}
                                         for scene, _ in group], **result}
        rows.append(row)
        attempted_items.update(ids)
        assets.append({"scene_ids": ids, "assets": records})
        if row["decision"] == "accept":
            accepted_dates.append(row["date_utc"])
            landed_dates.add(row["date_utc"])
        qa.checkpoint(log, "overpass decision", scene_ids=ids, date_utc=row["date_utc"],
                      decision=row["decision"], usable_water_pixels=row["usable_water_pixels"],
                      additional_accepted=len(accepted_dates))
        qa.write_json(out / "overpass-qa.json", {"overpasses": rows})
        qa.write_json(out / "candidate-inventory.json", {"seed_order": SEEDS, "catalog_searches": search_receipts})
        qa.write_json(out / "asset-manifest.json", {"water_reference": water_record, "groups": assets,
                                                    "baseline_manifest_sha256": file_sha256(args.baseline / "asset-manifest.json")})
        flat = [{**item, "scene_ids": ";".join(item["scene_ids"])} for item in rows]
        qa.write_csv(out / "overpass-qa.csv", flat,
                     ("date_utc", "scene_ids", "first_acquired_utc", "decision", "reason", *qa.COUNT_FIELDS))
        print(f"{row['date_utc']} {row['decision']} ({', '.join(ids)})", flush=True)
        if row["decision"] == "accept":
            station_jobs.append((row, pool.submit(station_context, group)))

    with ThreadPoolExecutor(max_workers=3) as pool:
        water_job = pool.submit(read_water, bounds, water_baseline)
        for seed in SEEDS:
            day, receipt, group = find_seed(seed, bounds)
            search_receipts.append(receipt)
            water, water_record = water_job.result()
            if day.isoformat() in landed_dates:
                continue
            if group:
                result, records = evaluate_group(group, bounds, polygon, water)
            else:
                result = qa.blocked("Earth Search could not verify the seed item and all AOI-intersecting tiles")
                records = [probe_seed_assets(seed)]
            record(day, group, result, records, seed)

        for first, exclusive_end in WINDOWS:
            if len(accepted_dates) >= TARGET_COUNT:
                break
            receipt, groups = search(first, exclusive_end, bounds)
            search_receipts.append(receipt)
            qa.checkpoint(log, "fallback catalog search", status=receipt["status"],
                          start=first.isoformat(), end_exclusive=exclusive_end.isoformat(), ranked_groups=len(groups))
            for group in groups:
                if len(accepted_dates) >= TARGET_COUNT:
                    break
                day = _utc(group[0][0]["acquired"]).date()
                if day.isoformat() in landed_dates or any(scene["id"] in attempted_items for scene, _ in group):
                    continue
                if water is None:
                    result, records = qa.blocked("Mac-baseline JRC occurrence window unavailable"), []
                else:
                    result, records = evaluate_group(group, bounds, polygon, water)
                record(day, group, result, records)

        contexts = []
        for row, job in station_jobs:
            contexts.append({"date_utc": row["date_utc"], "scene_ids": row["scene_ids"],
                             "features": row["features"], "station_context": job.result()})
            qa.write_json(out / "features-and-station-context.json", {"accepted": contexts})
    qa.write_json(out / "features-and-station-context.json", {"accepted": contexts})
    qa.write_json(out / "candidate-inventory.json", {"seed_order": SEEDS, "catalog_searches": search_receipts})
    status = "target_reached" if len(accepted_dates) >= TARGET_COUNT else (
        "blocked" if any(row["decision"] == "blocked" for row in rows)
        or any(receipt["status"] == "blocked" for receipt in search_receipts) else "windows_exhausted")
    qa.write_json(out / "summary.json", {"status": status, "target": TARGET_COUNT, "accepted_dates": accepted_dates,
                                        "baseline": baseline, "independent_overpasses_evaluated": len(rows),
                                        "dispositions": {decision: sum(row["decision"] == decision for row in rows)
                                                         for decision in ("accept", "reject", "blocked")}})
    qa.checkpoint(log, "finished", status=status, additional_accepted_dates=accepted_dates)
    print(f"{status}: {len(accepted_dates)}/{TARGET_COUNT} additional dates", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aoi", type=Path, default=Path("config/aoi.geojson"))
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(parser.parse_args(argv))


if __name__ == "__main__":
    main()
