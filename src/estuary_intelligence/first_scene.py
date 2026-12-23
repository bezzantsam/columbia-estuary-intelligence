"""Acquire and process one PlanetScope scene with matching station observations.

One command for the first real scene: check the account, search the catalog,
pick one scene, read NOAA/USGS observations for its acquisition time, download
its surface reflectance and UDM2, compute the masked optical features and write
one provenance-tracked record.

A live run downloads exactly one surface-reflectance/UDM2 pair and therefore
uses Planet quota. ``--dry-run`` runs the same code against built-in synthetic
responses and synthetic rasters: no credentials, no network, no real result.
The features are uncalibrated optical proxies, not turbidity or plume extent.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import time
from urllib.parse import urlsplit

import requests

from . import analyze
from .insitu import ASTORIA, PORT_WESTWARD, fetch_noaa, fetch_usgs
from .pilot import MAX_CANDIDATES, MAX_CATALOG_PAGES, PilotRequestError, list_scene_assets, summarize_assets
from .provenance import acquisition_timestamp_utc
from .search import build_query, load_aoi, search_catalog

SUBSCRIPTIONS_URL = "https://api.planet.com/auth/v1/experimental/public/my/subscriptions"
KEY_VARIABLES = ("PLANET_API_KEY", "PL_API_KEY")
# (record name, fetcher, keyword arguments, matching tolerance in minutes)
STATION_SOURCES = (
    ("noaa_water_level", fetch_noaa, {"product": "water_level"}, 10),
    ("noaa_wind", fetch_noaa, {"product": "wind"}, 60),
    ("usgs_tidally_filtered_discharge", fetch_usgs, {"parameter": "72137"}, 60),
    ("usgs_instantaneous_discharge", fetch_usgs, {"parameter": "00060"}, 60),
)
DISCHARGE_SOURCES = ("usgs_tidally_filtered_discharge", "usgs_instantaneous_discharge")
# Proposed automated minimums for a "usable" scene; change them with the CLI flags.
MIN_CLEAR_WATER_FRACTION = 0.05
MIN_WATER_PIXELS = 50_000


class FirstSceneError(RuntimeError):
    """A sanitized, user-facing failure; never contains keys, URLs or response bodies."""


def resolve_api_key(environ=None) -> str:
    environ = os.environ if environ is None else environ
    return next((environ[name].strip() for name in KEY_VARIABLES if environ.get(name, "").strip()), "")


def _planet_url(url) -> bool:
    if not isinstance(url, str):
        return False
    u = urlsplit(url)
    return (u.scheme == "https" and u.hostname == "api.planet.com" and u.port in (None, 443)
            and not u.username and not u.password)


def check_account(api_key: str, *, session=None) -> dict:
    """Read plan state, validity dates and quota from Planet's experimental endpoint.

    Only allowlisted fields are kept. An unreadable or changed response is
    reported as unverified, never as "quota available".
    """
    client = session if session is not None else requests
    try:
        response = client.get(SUBSCRIPTIONS_URL, auth=(api_key, ""), timeout=30, allow_redirects=False)
    except requests.RequestException:
        raise FirstSceneError("Cannot reach api.planet.com. Check the network connection; nothing was downloaded.") from None
    if response.status_code in (401, 403):
        raise FirstSceneError(f"Planet rejected the API key (HTTP {response.status_code}). "
                              "Copy the key again from your Planet account settings; nothing was downloaded.")
    result = {"endpoint": "auth/v1/experimental/public/my/subscriptions", "verified": False,
              "subscriptions": [], "active_quota_remaining_sqkm": None}
    if response.status_code != 200:
        result["error_code"] = f"account_http_{response.status_code}"
        return result
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, list):
        result["error_code"] = "account_response_unrecognized"
        return result
    now = datetime.now(timezone.utc)
    remaining = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        plan = item.get("plan") if isinstance(item.get("plan"), dict) else {}
        total, used = item.get("quota_sqkm"), item.get("quota_used", item.get("quota_usage"))
        numeric = all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (total, used))
        entry = {
            "plan_name": plan.get("name") if isinstance(plan.get("name"), str) else None,
            "state": item.get("state") if isinstance(item.get("state"), str) else None,
            "active_from": item.get("active_from") if isinstance(item.get("active_from"), str) else None,
            "active_to": item.get("active_to") if isinstance(item.get("active_to"), str) else None,
            "quota_sqkm": total if numeric else None,
            "quota_used": used if numeric else None,
            "quota_remaining_sqkm": (total - used) if numeric else None,
            "expired": None,
        }
        if entry["active_to"]:
            try:
                ends = datetime.fromisoformat(entry["active_to"].replace("Z", "+00:00"))
                # A date or naive time from the provider is read as UTC rather than left unknown.
                entry["expired"] = (ends if ends.tzinfo else ends.replace(tzinfo=timezone.utc)) <= now
            except (ValueError, TypeError):
                pass
        result["subscriptions"].append(entry)
        if numeric and entry["state"] == "active" and entry["expired"] is not True:
            remaining.append(total - used)
    if remaining:
        result["verified"] = True
        result["active_quota_remaining_sqkm"] = max(remaining)
    else:
        result["error_code"] = "no_active_subscription_with_readable_quota"
    return result


def rank_candidates(scenes: list[dict]) -> list[dict]:
    """Order by catalog clear_percent, then cloud cover, then recency.

    clear_percent is scene-wide catalog metadata, used as the pre-download proxy
    for clear water. The measured clear-water fraction exists only after the
    UDM2 has been downloaded and is recorded separately.
    """
    def number(value, default):
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else default
    by_recency = sorted(scenes, key=lambda s: str(s.get("acquired") or ""), reverse=True)
    return sorted(by_recency, key=lambda s: (-number(s.get("clear_percent"), -1.0),
                                             number(s.get("cloud_cover"), 2.0)))


def choose_scene(api_key: str, scenes: list[dict], *, session=None) -> tuple[dict, dict, list[dict]]:
    """Return the best-ranked scene whose SR/UDM2 pair has confirmed download permission."""
    considered = []
    for scene in rank_candidates(scenes)[:MAX_CANDIDATES]:
        try:
            summary = summarize_assets(list_scene_assets(api_key, scene.get("id"), session=session))
        except PilotRequestError as exc:
            if str(exc) in ("asset_http_401", "asset_request_failed"):
                raise FirstSceneError(f"Planet asset check failed ({exc}); check the key and network. "
                                      "Nothing was downloaded.") from None
            summary = {"readiness": "inspection_failed", "pair_download_permission_confirmed": False}
        considered.append({"id": scene.get("id"), "acquired": scene.get("acquired"),
                           "clear_percent": scene.get("clear_percent"), "cloud_cover": scene.get("cloud_cover"),
                           "readiness": summary["readiness"]})
        if summary["pair_download_permission_confirmed"]:
            return scene, summary, considered
    raise FirstSceneError(
        f"None of the {len(considered)} catalog scenes has confirmed download permission for both surface "
        "reflectance and UDM2. This is an entitlement question for the ASU/Planet account; nothing was downloaded.")


def match_station(rows: list[dict], acquired_utc: str, tolerance_minutes: int) -> dict:
    """Nearest non-null observation to the acquisition instant; never interpolated."""
    target = datetime.fromisoformat(acquired_utc)
    best = None
    for row in rows:
        if row.get("value") is None:
            continue
        delta = abs((datetime.fromisoformat(row["timestamp_utc"]) - target).total_seconds()) / 60.0
        if best is None or delta < best[0]:
            best = (delta, row)
    matched = best is not None and best[0] <= tolerance_minutes
    return {
        "matched": matched,
        "tolerance_minutes": tolerance_minutes,
        "records_returned": len(rows),
        "non_null_records": sum(row.get("value") is not None for row in rows),
        "nearest_offset_minutes": round(best[0], 2) if best else None,
        "observation": best[1] if matched else None,
    }


def collect_station_context(acquired_utc: str, *, session=None) -> dict:
    """Read NOAA 9439040 and USGS 14246900 around the acquisition time (UTC)."""
    target = datetime.fromisoformat(acquired_utc)
    context = {}
    for name, fetch, kwargs, tolerance in STATION_SOURCES:
        window = timedelta(minutes=tolerance)
        try:
            rows = fetch((target - window).date(), (target + window).date(), session=session, **kwargs)
        except requests.RequestException:
            raise FirstSceneError(f"Station request failed for {name}; check the network connection. "
                                  "No imagery was downloaded.") from None
        except (ValueError, KeyError) as exc:
            # Provider answered but with no usable data; keep the gap explicit.
            context[name] = {"matched": False, "tolerance_minutes": tolerance, "records_returned": 0,
                             "non_null_records": 0, "nearest_offset_minutes": None, "observation": None,
                             "error": type(exc).__name__}
            continue
        context[name] = match_station(rows, acquired_utc, tolerance)
    context["stations"] = {"noaa": ASTORIA, "usgs": PORT_WESTWARD}
    return context


def download_asset(api_key: str, scene_id: str, asset_name: str, destination: Path, *,
                   session=None, poll_seconds: float = 10.0, max_wait_seconds: float = 900.0) -> Path:
    """Activate one asset, wait until it is active and stream it to a new file.

    The signed location is used once and never returned, logged or stored.
    """
    client = session if session is not None else requests
    deadline = time.monotonic() + max_wait_seconds
    activation_requested = False
    while True:
        try:
            asset = list_scene_assets(api_key, scene_id, session=session).get(asset_name)
        except PilotRequestError as exc:
            raise FirstSceneError(f"Could not read {asset_name} status ({exc}).") from None
        if not isinstance(asset, dict):
            raise FirstSceneError(f"Asset {asset_name} is not listed for the selected scene.")
        status = asset.get("status")
        if status == "active":
            break
        if status == "failed":
            raise FirstSceneError(f"Planet reports that activation of {asset_name} failed.")
        if not activation_requested:
            link = (asset.get("_links") or {}).get("activate")
            if not _planet_url(link):
                raise FirstSceneError(f"Asset {asset_name} has no valid activation link.")
            try:
                reply = client.get(link, auth=(api_key, ""), timeout=30, allow_redirects=False)
            except requests.RequestException:
                raise FirstSceneError(f"Activation request for {asset_name} failed; check the network.") from None
            if reply.status_code not in (200, 202, 204):
                raise FirstSceneError(f"Activation of {asset_name} was refused (HTTP {reply.status_code}).")
            activation_requested = True
        if time.monotonic() >= deadline:
            raise FirstSceneError(f"Asset {asset_name} was not active after {int(max_wait_seconds)} seconds; "
                                  "run the command again later.")
        time.sleep(poll_seconds)
    location = asset.get("location")
    if not _planet_url(location):
        raise FirstSceneError(f"Asset {asset_name} has no valid download location.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    try:
        # The download endpoint redirects to storage; requests drops the key on a host change.
        reply = client.get(location, auth=(api_key, ""), timeout=300, stream=True)
        if reply.status_code != 200:
            raise FirstSceneError(f"Download of {asset_name} failed (HTTP {reply.status_code}).")
        with partial.open("wb") as f:
            for chunk in reply.iter_content(chunk_size=1024 * 1024):
                f.write(chunk)
    except requests.RequestException:
        partial.unlink(missing_ok=True)
        raise FirstSceneError(f"Download of {asset_name} was interrupted; check the network.") from None
    if partial.stat().st_size == 0:
        partial.unlink()
        raise FirstSceneError(f"Download of {asset_name} returned an empty file.")
    partial.replace(destination)
    return destination


def assess_usability(features: dict, stations: dict, *, min_clear_water_fraction: float,
                     min_water_pixels: int) -> dict:
    """Automated minimums only; a person must still inspect the scene."""
    water, pixels = features["water_pixel_count"], features["pixel_count"]
    clear_water_fraction = water / pixels if pixels else 0.0
    checks = {
        "clear_water_fraction_at_least_minimum": clear_water_fraction >= min_clear_water_fraction,
        "water_pixels_at_least_minimum": water >= min_water_pixels,
        "red_and_green_medians_present": (features["median_red_reflectance_water"] is not None
                                          and features["median_green_reflectance_water"] is not None),
        "water_level_matched": stations["noaa_water_level"]["matched"],
        "wind_matched": stations["noaa_wind"]["matched"],
        "discharge_matched": any(stations[name]["matched"] for name in DISCHARGE_SOURCES),
    }
    return {
        "clear_water_fraction": clear_water_fraction,
        "min_clear_water_fraction": min_clear_water_fraction,
        "min_water_pixels": min_water_pixels,
        "checks": checks,
        "failed_checks": [name for name, ok in checks.items() if not ok],
        "usable_by_automated_criteria": all(checks.values()),
        "manual_review": "pending: inspect the preview for cloud, haze, glint and footprint before using this scene",
    }


def run_first_scene(*, aoi: dict, start: date, end: date, max_cloud: float = 0.25,
                    limit: int = 10, api_key: str = "", dry_run: bool = False,
                    output_dir: str | Path = "outputs/first_scene", raw_dir: str | Path = "data/raw",
                    accept_unverified_quota: bool = False,
                    min_clear_water_fraction: float = MIN_CLEAR_WATER_FRACTION,
                    min_water_pixels: int = MIN_WATER_PIXELS,
                    session=None, poll_seconds: float = 10.0) -> tuple[dict, Path]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_CANDIDATES:
        raise ValueError(f"limit must be an integer between 1 and {MAX_CANDIDATES}")
    if dry_run:
        from .synthetic import SYNTHETIC_API_KEY, SyntheticSession
        api_key, session, poll_seconds = SYNTHETIC_API_KEY, SyntheticSession(start), 0.0
    elif not api_key:
        raise FirstSceneError("No Planet API key found. Set PLANET_API_KEY (or PL_API_KEY) in the environment, "
                              "or use --dry-run for the synthetic rehearsal. Nothing was requested.")

    account = check_account(api_key, session=session)
    if any(s["expired"] for s in account["subscriptions"]) and not account["verified"]:
        raise FirstSceneError("Planet reports that the account's access period has ended; nothing was downloaded.")
    if account["verified"] and account["active_quota_remaining_sqkm"] <= 0:
        raise FirstSceneError("Planet reports no remaining quota; nothing was downloaded.")
    if not account["verified"] and not accept_unverified_quota:
        raise FirstSceneError(
            f"Quota and expiry could not be read from the Planet account endpoint ({account.get('error_code')}). "
            "Check them in the Planet account pages, then repeat with --accept-unverified-quota. Nothing was downloaded.")

    try:
        catalog = search_catalog(api_key, build_query(aoi, start, end, max_cloud), limit=limit,
                                 page_size=limit, max_pages=MAX_CATALOG_PAGES, session=session)
    except requests.RequestException:
        raise FirstSceneError("Planet catalog request failed; check the key, access and network. "
                              "Nothing was downloaded.") from None
    if not catalog["scenes"]:
        raise FirstSceneError("The catalog returned no scenes for this AOI, date range and cloud limit. "
                              "Widen the dates or raise --max-cloud; nothing was downloaded.")
    scene, assets, considered = choose_scene(api_key, catalog["scenes"], session=session)
    scene_id = scene["id"]
    try:
        acquired_utc = acquisition_timestamp_utc(scene.get("acquired"))
    except ValueError:
        raise FirstSceneError("The selected scene has no usable acquisition timestamp; nothing was downloaded.") from None

    # Station data is read before any download so a station outage costs no quota.
    stations = collect_station_context(acquired_utc, session=session)

    scene_out, scene_raw = Path(output_dir) / scene_id, Path(raw_dir) / scene_id
    record_path = scene_out / "first_scene_record.json"
    if dry_run:
        for folder in (scene_out, scene_raw):
            # Only the synthetic rehearsal is ever replaced.
            shutil.rmtree(folder, ignore_errors=True)
    elif record_path.exists():
        raise FirstSceneError(f"A record already exists at {record_path}; it was not overwritten and "
                              "nothing was downloaded.")
    sr_asset = assets["selected_surface_reflectance_asset"]
    sr_path, udm_path = scene_raw / f"{scene_id}_{sr_asset}.tif", scene_raw / f"{scene_id}_ortho_udm2.tif"
    for name, path in ((sr_asset, sr_path), (assets["quality_mask_asset"], udm_path)):
        if not path.exists():
            download_asset(api_key, scene_id, name, path, session=session, poll_seconds=poll_seconds)

    provenance_path = scene_out / "scene_provenance.json"
    analyze.main([
        "--surface-reflectance", str(sr_path), "--udm2", str(udm_path),
        "--scene-id", scene_id, "--acquired", acquired_utc,
        "--output-csv", str(scene_out / "scene_features.csv"),
        "--output-png", str(scene_out / "scene_preview.png"),
        "--output-provenance", str(provenance_path),
    ])
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    record = {
        "schema_version": "1.0",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "dry_run_synthetic" if dry_run else "live",
        "data_origin": ("SYNTHETIC rehearsal: fabricated catalog, rasters and station values. "
                        "Not a satellite or station observation.") if dry_run else
                       "PlanetScope scene via Planet Data API; NOAA CO-OPS and USGS station observations.",
        "request": {"start": start.isoformat(), "end_exclusive": end.isoformat(), "max_cloud": max_cloud,
                    "candidate_limit": limit, "aoi": aoi},
        "account_check": account,
        "catalog": {"returned_count": catalog["count"], "truncated": catalog["truncated"]},
        "selection": {
            "rule": "highest catalog clear_percent, then lowest cloud_cover, then most recent, "
                    "among scenes with confirmed SR+UDM2 download permission",
            "caveat": "clear_percent is scene-wide catalog metadata; the measured clear-water fraction is under usability",
            "considered": considered,
            "scene": {name: scene.get(name) for name in ("id", "item_type", "acquired", "cloud_cover",
                                                         "clear_percent", "instrument", "quality_category")},
            "assets": assets,
        },
        "station_context": stations,
        "scene_provenance": provenance,
        "usability": assess_usability(provenance["features"], stations,
                                      min_clear_water_fraction=min_clear_water_fraction,
                                      min_water_pixels=min_water_pixels),
        "attribution": "Imagery source: Planet Labs PBC. Station data: NOAA CO-OPS and USGS.",
        "scientific_caveat": "Uncalibrated optical proxies over the full downloaded raster, not clipped to the AOI. "
                             "Station values are context, not pixel-level validation.",
    }
    with record_path.open("w" if dry_run else "x", encoding="utf-8") as f:
        f.write(json.dumps(record, indent=2, allow_nan=False) + "\n")
    return record, record_path


def _main_sentinel(parser, args) -> None:
    from .first_scene_sentinel import run_sentinel_scene

    if args.dry_run:
        parser.error("--dry-run is the synthetic Planet rehearsal; the Sentinel path reads open data and has none")
    try:
        record, path = run_sentinel_scene(
            aoi=load_aoi(args.aoi), start=args.start, end=args.end, max_cloud=args.max_cloud, limit=args.limit,
            output_dir=args.output_dir or "outputs/first_scene_sentinel", scene_id=args.scene_id,
            min_clear_water_fraction=args.min_clear_water_fraction, min_water_pixels=args.min_water_pixels)
    except FirstSceneError as exc:
        parser.exit(1, f"FIRST SCENE RUN FAILED: {exc}\n")
    except (ValueError, OSError, RuntimeError) as exc:
        # Run with ``python -m`` this module is ``__main__``, so the sentinel path raises the
        # package's FirstSceneError, a different class object; its message is already safe to show.
        if type(exc).__name__ == "FirstSceneError":
            parser.exit(1, f"FIRST SCENE RUN FAILED: {exc}\n")
        parser.exit(1, f"FIRST SCENE RUN FAILED ({type(exc).__name__}). Check the AOI, dates and network; "
                       "see docs/FIRST_SCENE.md.\n")
    usability = record["usability"]
    print(f"LIVE (Sentinel-2, open data): scene {record['selection']['scene']['id']} processed. "
          f"Clear-water fraction of the AOI {usability['clear_water_fraction']:.3f}; "
          f"usable by automated criteria: {usability['usable_by_automated_criteria']}"
          + (f" (failed: {', '.join(usability['failed_checks'])})" if usability["failed_checks"] else "")
          + f". Record: {path}. Manual review still required; unvalidated reflectance proxies, not turbidity.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True, help="Exclusive end date")
    parser.add_argument("--aoi", default="config/aoi.geojson")
    parser.add_argument("--max-cloud", type=float, default=0.25)
    parser.add_argument("--limit", type=int, default=10, help="Rank at most 1-20 catalog candidates (default: 10)")
    parser.add_argument("--provider", choices=("planet", "sentinel"), default="planet",
                        help="planet: one PlanetScope scene, needs a key and uses quota (default). "
                             "sentinel: one open Sentinel-2 L2A scene, no account")
    parser.add_argument("--scene-id", help="Sentinel only: process this scene id from the search results")
    parser.add_argument("--dry-run", action="store_true",
                        help="Rehearse the whole path on synthetic data without credentials or network calls")
    parser.add_argument("--accept-unverified-quota", action="store_true",
                        help="Proceed when quota/expiry cannot be read from the API; check the account pages first")
    parser.add_argument("--min-clear-water-fraction", type=float, default=MIN_CLEAR_WATER_FRACTION)
    parser.add_argument("--min-water-pixels", type=int, default=MIN_WATER_PIXELS)
    parser.add_argument("--output-dir", help="Default outputs/first_scene (outputs/first_scene_dry_run for --dry-run)")
    parser.add_argument("--raw-dir", help="Default data/raw (the dry-run output folder for --dry-run)")
    args = parser.parse_args(argv)
    if args.provider == "sentinel":
        _main_sentinel(parser, args)
        return
    if args.scene_id:
        parser.error("--scene-id applies to --provider sentinel only")
    default_out = "outputs/first_scene_dry_run" if args.dry_run else "outputs/first_scene"
    output_dir = args.output_dir or default_out
    raw_dir = args.raw_dir or (str(Path(output_dir) / "synthetic_raw") if args.dry_run else "data/raw")
    try:
        record, path = run_first_scene(
            aoi=load_aoi(args.aoi), start=args.start, end=args.end, max_cloud=args.max_cloud,
            limit=args.limit, api_key="" if args.dry_run else resolve_api_key(), dry_run=args.dry_run,
            output_dir=output_dir, raw_dir=raw_dir, accept_unverified_quota=args.accept_unverified_quota,
            min_clear_water_fraction=args.min_clear_water_fraction, min_water_pixels=args.min_water_pixels,
        )
    except FirstSceneError as exc:
        parser.exit(1, f"FIRST SCENE RUN FAILED: {exc}\n")
    except (ValueError, OSError, RuntimeError) as exc:
        # Raw request errors can contain tokens; report only the error type.
        parser.exit(1, f"FIRST SCENE RUN FAILED ({type(exc).__name__}). Check the AOI, dates, limit, "
                       "key and network; see docs/FIRST_SCENE.md.\n")
    usability = record["usability"]
    label = "SYNTHETIC DRY RUN (no real data)" if args.dry_run else "LIVE"
    print(f"{label}: scene {record['selection']['scene']['id']} processed. "
          f"Clear-water fraction {usability['clear_water_fraction']:.3f}; "
          f"usable by automated criteria: {usability['usable_by_automated_criteria']}"
          + (f" (failed: {', '.join(usability['failed_checks'])})" if usability["failed_checks"] else "")
          + f". Record: {path}. Manual review still required; not a calibrated sediment estimate.")


if __name__ == "__main__":
    main()
